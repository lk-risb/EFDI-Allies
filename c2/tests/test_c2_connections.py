"""The C2 programs keep going: a server that closes at once, letters cut in two, a receiver that does not read, a clean-up that fails, a start that fails."""
import argparse
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import types

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "compose" if (_ROOT / "compose").is_dir() else _ROOT))

from bridges.vendors.nffi import nffi_bridge  # noqa: E402
from bridges.vendors.sitaware import sitaware_bridge  # noqa: E402
from bridges.vendors.tak import tak_bridge  # noqa: E402
from layers.vendors.sitaware import nffi_layer  # noqa: E402

EVENT = '<event uid="U1" type="a-f-G" time="2026-01-01T00:00:00Z" start="2026-01-01T00:00:00Z" stale="2026-01-01T00:05:00Z" how="m-g">' \
        '<point lat="54.7" lon="25.3" hae="0" ce="1" le="1"/><detail><contact callsign="Šarūnas"/></detail></event>'
TRACK = '<track xmlns="ns"><name>Šarūnas</name></track>'


class _Session:
    def __init__(self):
        self.raw = []

    def declare_publisher(self, key):
        return types.SimpleNamespace(put=lambda data, **_: self.raw.append(bytes(data)), undeclare=lambda: None)

    def put(self, *_, **__):
        pass

    def close(self):
        pass


def _args(**more):
    return argparse.Namespace(**{"host": "h", "port": 1, "tls": False, "cert": None, "key": None, "ca": None, "tls_server_name": None, "verbose": False, **more})


def _run(monkeypatch, module, chunks):
    """Run the input against a server that sends `chunks` and closes, until it waits or dials for the third time. -> (dials, waits, raw messages)"""
    session, dials, waits = _Session(), [], []

    def connect(*_):
        dials.append(1)
        if len(dials) > 2:
            raise KeyboardInterrupt
        left = list(chunks)
        return types.SimpleNamespace(recv=lambda _size: left.pop(0) if left else b"", settimeout=lambda _seconds: None, close=lambda: None, getpeercert=lambda **_: None)

    def sleep(seconds):
        if threading.current_thread() is not threading.main_thread():
            threading.Event().wait()                         # the thread that repeats what it knows
        waits.append(seconds)

    monkeypatch.setattr(module, "open_session", lambda *_: session)
    monkeypatch.setattr(module, "open_tak", connect)
    monkeypatch.setattr(module, "time", types.SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=sleep, strftime=time.strftime, gmtime=time.gmtime))
    return dials, waits, session.raw


@pytest.fixture
def tak(monkeypatch, tmp_path):
    monkeypatch.setattr(tak_bridge, "_DRAWING_STATE", str(tmp_path / "drawings.json"))
    return lambda chunks: (monkeypatch.setenv("TAK_TLS", "0"), _run(monkeypatch, tak_bridge, chunks), tak_bridge.main_in(["--host", "h", "--port", "1"]))[1]


@pytest.fixture
def nffi(monkeypatch):
    return lambda chunks: (_run(monkeypatch, nffi_bridge, chunks), nffi_bridge.run(_args()))[0]


@pytest.fixture(scope="module")
def cert(tmp_path_factory):
    """One certificate for c2.example that is its own CA, for the server and the client."""
    if not shutil.which("openssl"):
        pytest.skip("needs openssl")
    folder = tmp_path_factory.mktemp("cert")
    files = str(folder / "cert.pem"), str(folder / "key.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=c2.example", "-addext", "subjectAltName=DNS:c2.example",
                    "-out", files[0], "-keyout", files[1]], check=True, capture_output=True)
    return files


def _dial(monkeypatch, tmp_path, name, context=None, **more):
    """One dial of the real input at a real server, then a stop. -> (what the server saw, the client's socket while it reads)"""
    module = {"tak": tak_bridge, "nffi": nffi_bridge}[name]
    dialled, server_saw, reading = [], [], {}
    real_dial, real_wrap = socket.create_connection, ssl.SSLContext.wrap_socket

    def dial(*args, **kwargs):
        dialled.append(real_dial(*args, **kwargs))
        return dialled[-1]

    def wrap(self, sock, *args, **kwargs):
        wrapped = real_wrap(self, sock, *args, **kwargs)
        if not kwargs.get("server_side"):
            dialled.append(wrapped)
        return wrapped

    def serve(server):
        client, _ = server.accept()
        try:
            if context:
                client = context.wrap_socket(client, server_side=True)
                server_saw.append(client.getpeercert()["subject"][0][0][1])
            end = time.time() + 5
            while not (dialled and isinstance(dialled[-1], ssl.SSLSocket) == bool(context) and dialled[-1].gettimeout() == 60) and time.time() < end:
                time.sleep(0.01)
            time.sleep(0.2)                                  # the options that are set after the time limit
            reading["timeout"] = dialled[-1].gettimeout()
            reading["keepalive"] = dialled[-1].getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
            if hasattr(socket, "TCP_USER_TIMEOUT"):
                reading["unanswered"] = dialled[-1].getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT)
        except OSError as exc:
            server_saw.append(type(exc).__name__)
        finally:
            client.close()

    def sleep(_seconds):
        if threading.current_thread() is not threading.main_thread():
            threading.Event().wait()
        raise KeyboardInterrupt
    monkeypatch.setattr(module, "open_session", lambda *_: _Session())
    monkeypatch.setattr(module, "time", types.SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=sleep, strftime=time.strftime, gmtime=time.gmtime))
    monkeypatch.setattr(socket, "create_connection", dial)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    monkeypatch.setattr(tak_bridge, "_DRAWING_STATE", str(tmp_path / "drawings.json"))
    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=serve, args=(server,), daemon=True)
        thread.start()
        with pytest.raises(KeyboardInterrupt):
            module.run(_args(host={"tak": ["127.0.0.1"], "nffi": "127.0.0.1"}[name], port=server.getsockname()[1], **more))
        thread.join(10)
    return server_saw, reading


def _is_a_reading_connection(reading):
    return reading["timeout"] == 60 and reading["keepalive"] and reading.get("unanswered", 20000) == 20000


@pytest.mark.parametrize("name", ["tak", "nffi"])
def test_a_connection_notices_a_dead_peer(name, monkeypatch, tmp_path):
    assert _is_a_reading_connection(_dial(monkeypatch, tmp_path, name)[1])


@pytest.mark.parametrize("name", ["tak", "nffi"])
def test_tls_shows_the_own_certificate_and_takes_only_the_right_server_name(name, cert, monkeypatch, tmp_path, capsys):
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=cert[0])
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_cert_chain(*cert)
    more = {"tls": True, "cert": cert[0], "key": cert[1], "ca": cert[0]}
    with monkeypatch.context() as patch:
        saw, reading = _dial(patch, tmp_path, name, context, tls_server_name="c2.example", **more)
    assert saw == ["c2.example"] and _is_a_reading_connection(reading)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        saw, reading = _dial(patch, tmp_path, name, context, **more)               # the name it dials, 127.0.0.1, is not in the certificate
    assert saw != ["c2.example"] and not reading
    out = capsys.readouterr().out
    assert "certificate verify failed" in out and "connected" not in out


@pytest.mark.parametrize("name", ["tak", "nffi"])
def test_a_server_that_closes_at_once_is_not_dialled_again_at_once(name, request):
    dials, waits, _ = request.getfixturevalue(name)([])
    assert len(dials) == 3 and waits == [10.0, 10.0]


@pytest.mark.parametrize("name, text", [("tak", EVENT), ("nffi", TRACK)], ids=["tak", "nffi"])
def test_a_letter_cut_in_two_arrives_whole(name, text, request):
    data = text.encode()
    cut = data.index("Š".encode()) + 1
    raw = request.getfixturevalue(name)([data[:cut], data[cut:]])[2]
    assert raw and all(message.decode() == text for message in raw)


def test_an_empty_event_does_not_swallow_the_next_one(tak):
    assert tak([b'<event uid="E1" type="t-x-c-t"/>' + EVENT.encode()])[2][0].decode() == EVENT


def test_a_byte_that_is_not_utf8_spoils_the_letter_and_not_the_track(tak, monkeypatch):
    placed = []
    monkeypatch.setattr(tak_bridge, "publish_dual", lambda _session, _topic, record, *_: placed.append(record))
    data = EVENT.encode().replace("Š".encode(), b"\xd0")                 # cp1257
    assert tak([data])[2][0] == data
    assert placed and placed[0]["callsign"] == "\ufffdarūnas"


def test_one_failed_clean_up_does_not_end_the_tak_output(monkeypatch):
    seen, both = [], threading.Event()

    def reckon(_sender, _now):
        seen.append(1)
        if len(seen) == 1:
            raise RuntimeError("dictionary changed size during iteration")
        both.set()
    monkeypatch.setattr(tak_bridge, "_DR_TICK_S", 0.01)
    monkeypatch.setattr(tak_bridge, "_retract_orphan_trails", lambda *_: None)
    monkeypatch.setattr(tak_bridge, "sweep_unchanged", lambda *_: None)
    monkeypatch.setattr(tak_bridge, "dead_reckon", reckon)
    tak_bridge._start_dr_thread(types.SimpleNamespace(send=lambda _: None, connects=1, gate=None))
    assert both.wait(5)


def test_a_sitaware_feed_that_cannot_start_ends(monkeypatch):
    """The supervisor starts a program again only when it ends."""
    def refused(*_):
        raise RuntimeError("the router is gone")
    monkeypatch.setattr(sitaware_bridge.poll_runner, "connect", lambda *_: types.SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(sitaware_bridge, "subscribe", refused)
    monkeypatch.setattr(sitaware_bridge._gate, "subscribe", lambda *_: [])
    monkeypatch.setattr(sitaware_bridge._LATENCY, "start", lambda *_: None)
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    ended = []

    def start():
        try:
            sitaware_bridge.main(["--port", str(port), "--allow-anonymous"])
        except RuntimeError as exc:
            ended.append(str(exc))
    thread = threading.Thread(target=start, daemon=True)
    thread.start()
    thread.join(5)
    assert ended == ["the router is gone"]


def test_a_receiver_that_does_not_read_is_dropped():
    """Else one of them holds up the positions for all."""
    stop, got = threading.Event(), []
    feed = types.SimpleNamespace(add_client=got.append)
    server = nffi_layer.NffiFeed.serve(feed, "127.0.0.1", 0, stop)
    try:
        with socket.create_connection(server.getsockname()):
            end = time.time() + 5
            while not got and time.time() < end:
                time.sleep(0.02)
            assert got[0].gettimeout() == 10
    finally:
        stop.set()
        for client in got:
            client.close()


def test_two_threads_never_write_to_one_receiver_at_once():
    """Else the parts of two messages are mixed on the wire: a new connection gets the whole table while updates go on."""
    busy, mixed = threading.Lock(), []

    def sendall(_data):
        if not busy.acquire(blocking=False):
            mixed.append(1)
            return
        time.sleep(0.005)
        busy.release()
    feed = nffi_layer.NffiFeed(builder=lambda track, _now: track["uid"].encode(), keepalive_s=0)
    for uid in "abcdefgh":
        feed.update({"uid": uid})
    client = types.SimpleNamespace(sendall=sendall, close=lambda: None)
    new = threading.Thread(target=feed.add_client, args=(client,))
    new.start()
    for _ in range(8):
        feed.update({"uid": "a"})
    new.join(5)
    assert mixed == []
