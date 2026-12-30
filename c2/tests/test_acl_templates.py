"""The access-rule templates in examples/zenoh-acl/ on a real Zenoh router with mTLS, unchanged and (when it is built) from zenoh-router/: what must cross, crosses; nothing else does.
Everything runs on loopback, so the interface named in a template is replaced by `lo`: the split by interface itself is not shown here."""
import contextlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import pytest

zenoh = pytest.importorskip("zenoh")
ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "examples" / "zenoh-acl"
IMAGE = "eclipse/zenoh:1.10.2@sha256:1885c59e7df9f38f73cc3ec0ba5b8efccb566b059a9ae3dd9c3095dcf760b86f"
OURS = "efdi-zenoh-router:1.10.2-pq-crl-acl-3"
pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("docker") or not shutil.which("openssl"), reason="needs Linux containers and openssl")


@pytest.fixture(params=[IMAGE, OURS], ids=["unchanged", "ours"])
def image(request):
    if request.param == OURS and subprocess.run(["docker", "image", "inspect", OURS], capture_output=True).returncode:
        pytest.skip(f"not built: docker build -t {OURS} zenoh-router")
    return request.param


def certificates(d, issued):
    """{file name: (CA, common name)} -> <file>.pem, <file>-key.pem and <CA>.pem"""
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True)
    for ca in {ca for ca, _ in issued.values()}:
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{ca}-key.pem", "-out", f"{ca}.pem", "-days", "2", "-subj", f"/CN={ca}")
    (d / "ext").write_text("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth,clientAuth\nauthorityKeyIdentifier=keyid:always\n")
    for name, (ca, cn) in issued.items():
        openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}-key.pem", "-out", f"{name}.csr", "-subj", f"/CN={cn}")
        openssl("x509", "-req", "-in", f"{name}.csr", "-CA", f"{ca}.pem", "-CAkey", f"{ca}-key.pem", "-CAcreateserial", "-out", f"{name}.pem", "-days", "2", "-extfile", "ext")
    for f in d.iterdir():
        f.chmod(0o644)


@contextlib.contextmanager
def router(d, template, port_shift, image):
    text = (TEMPLATES / template).read_text(encoding="utf-8")
    text = re.sub(r"0\.0\.0\.0:(\d+)", lambda m: f"127.0.0.1:{int(m[1]) + port_shift}", text)
    text = re.sub(r"interfaces: \[[^\]]*\]", 'interfaces: ["lo"]', text)
    (d / "router.json5").write_text(text)
    (d / "router.json5").chmod(0o644)
    name = f"acl-template-{os.getpid()}-{port_shift}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}", "--network", "host", "-v", f"{d}:/etc/zenoh/tls:ro", image, "-c", "/etc/zenoh/tls/router.json5"],
                   check=True, capture_output=True)
    try:
        time.sleep(3)
        yield
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def client(d, name, ca, port):
    c = zenoh.Config()
    for key, value in (("mode", "client"), ("connect/endpoints", [f"tls/127.0.0.1:{port}"]), ("transport/link/tls/root_ca_certificate", str(d / f"{ca}.pem")),
                       ("transport/link/tls/connect_certificate", str(d / f"{name}.pem")), ("transport/link/tls/connect_private_key", str(d / f"{name}-key.pem")),
                       ("transport/link/tls/enable_mtls", True), ("scouting/multicast/enabled", False)):
        c.insert_json5(key, json.dumps(value))
    return zenoh.open(c)


def crosses(sender, receiver, key):
    """Does a sample put by one side on this key reach a subscriber of exactly this key on the other side?"""
    got = []
    subscriber = receiver.declare_subscriber(key, lambda sample: got.append(str(sample.key_expr)))
    time.sleep(0.5)
    sender.put(key, b"x")
    time.sleep(0.5)
    subscriber.undeclare()
    return got == [key]


def test_border_router(tmp_path, image):
    certificates(tmp_path, {"router": ("own-ca", "border1"), "own": ("own-ca", "own-router1"), "partner": ("partner-ca", "partner-router1"),
                            "stranger": ("partner-ca", "someone-else")})
    with router(tmp_path, "border-router.json5", 10000, image):
        own, partner, stranger = client(tmp_path, "own", "own-ca", 17448), client(tmp_path, "partner", "own-ca", 17447), client(tmp_path, "stranger", "own-ca", 17447)
        try:
            table = [   # who sends, who listens, key, crosses
                (own, partner, "from/aa/org-a/air/t1/tracks/v1", True),
                (partner, own, "from/bb/org-b/air/t1/tracks/v1", True),
                (partner, own, "from/aa/org-a/air/t1/tracks/v1", False),        # a partner cannot write in our name
                (partner, own, "aa/org-a/inside/air/t1/tracks/v1", False),      # nor into our own data
                (own, partner, "aa/org-a/inside/air/t1/tracks/v1", False),      # which never leaves either
                (own, partner, "from/aa/org-a/raw/radar", False),               # raw frames can hold a radar's position
                (partner, own, "from/bb/org-b/ctl/cmd", False),                 # no commands across the border
                (stranger, own, "from/bb/org-b/air/t1/tracks/v1", False),       # the partner's CA is not enough: the name must be listed
                (own, stranger, "from/aa/org-a/air/t1/tracks/v1", False),
            ]
            assert [crosses(a, b, key) for a, b, key, _ in table] == [expected for *_, expected in table]
            wide = []
            listener = own.declare_subscriber("from/bb/org-b/**", lambda sample: wide.append(str(sample.key_expr)))
            time.sleep(0.5)
            partner.put("from/bb/org-b/**", b"x")                               # touches the denied key without lying inside it
            time.sleep(0.5)
            listener.undeclare()
            assert wide == ([] if image == OURS else ["from/bb/org-b/**"])
        finally:
            for session in (own, partner, stranger):
                session.close()


def test_send_only_sensors(tmp_path, image):
    certificates(tmp_path, {"router": ("own-ca", "central1"), "one": ("own-ca", "sensor1-edge"), "two": ("own-ca", "sensor2-edge"), "user": ("own-ca", "c2-host1")})
    with router(tmp_path, "send-only-sensors.json5", 10100, image):
        one, two, user = (client(tmp_path, name, "own-ca", 17547) for name in ("one", "two", "user"))
        try:
            table = [
                (one, user, "aa/org-a/sensor1/raw/udp/ingress", True),
                (two, user, "aa/org-a/sensor2/raw/udp/ingress", True),
                (one, user, "aa/org-a/sensor2/raw/udp/ingress", False),         # a stolen sensor router cannot speak for another one
                (user, one, "aa/org-a/air/t1/tracks/v1", False),                # and gets no data
                (one, two, "aa/org-a/sensor1/raw/udp/ingress", False),
                (user, one, "aa/org-a/sensor1/ctl/cmd", True),                  # only commands for itself
                (user, two, "aa/org-a/sensor1/ctl/cmd", False),
                (one, two, "aa/org-a/sensor2/ctl/cmd", False),                  # a sensor router commands nobody
            ]
            assert [crosses(a, b, key) for a, b, key, _ in table] == [expected for *_, expected in table]
        finally:
            for session in (one, two, user):
                session.close()
