"""SitaWare REST bridge against a self-signed server named `sw` that is dialled by IP: pin its certificate, and say why discovery fails."""
import http.server
import importlib
import pathlib
import shutil
import ssl
import subprocess
import sys
import threading

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in (".", "control", "bridges"):
    sys.path.insert(0, str(ROOT / sub))
pytest.importorskip("zenoh")
pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
bridge = importlib.import_module("bridges.vendors.sitaware.sitaware_bridge")


@pytest.fixture
def server(tmp_path):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "k.pem", "-out", "sw.pem", "-days", "2", "-subj", "/CN=sw",
                    "-addext", "subjectAltName=DNS:sw"], cwd=tmp_path, check=True, capture_output=True)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"[]" if self.path == "/rest/v2/units" else b""
            self.send_response(200 if body else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "sw.pem", tmp_path / "k.pem")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{httpd.server_port}", str(tmp_path / "sw.pem")
    httpd.shutdown()


def test_the_pinned_certificate_is_trusted_although_the_name_is_not_the_ip(server, monkeypatch):
    base, pem = server
    monkeypatch.setattr(bridge, "_BASE_URL", base)
    monkeypatch.setattr(bridge, "_CA_FILE", pem)
    assert bridge._discover_api_path() == "/rest/v2/units"


def test_without_the_pin_discovery_says_the_certificate_is_not_trusted(server, monkeypatch):
    base, _ = server
    monkeypatch.setattr(bridge, "_BASE_URL", base)
    monkeypatch.setattr(bridge, "_CA_FILE", "")
    monkeypatch.setattr(bridge, "_TLS_VERIFY", True)
    with pytest.raises(RuntimeError) as err:
        bridge._discover_api_path()
    assert "certificate not trusted" in str(err.value) and "SITAWARE_CA_FILE" in str(err.value)


def test_another_certificate_is_not_accepted_by_a_pin(server, monkeypatch, tmp_path):
    base, _ = server
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "o.key", "-out", "other.pem", "-days", "2", "-subj", "/CN=sw"],
                   cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.setattr(bridge, "_BASE_URL", base)
    monkeypatch.setattr(bridge, "_CA_FILE", str(tmp_path / "other.pem"))
    with pytest.raises(RuntimeError, match="certificate not trusted"):
        bridge._discover_api_path()


def test_a_full_url_in_the_api_path_is_refused_and_never_logged(monkeypatch):
    monkeypatch.setattr(bridge, "_BASE_URL", "https://192.0.2.10")
    secret = "https://sw.example/track-server/rest/v1/nvg/SECRETKEY"
    with pytest.raises(RuntimeError) as err:
        bridge._http_get("https://192.0.2.10" + secret)
    assert "SITAWARE_API_PATH must be a path" in str(err.value) and "SECRETKEY" not in str(err.value)


def test_a_failing_get_logs_the_host_only(monkeypatch):
    with pytest.raises(RuntimeError) as err:
        bridge._http_get("https://127.0.0.1:1/rest/v2/units?key=SECRETKEY")
    assert "SECRETKEY" not in str(err.value) and "/rest/v2/units" not in str(err.value) and "127.0.0.1" in str(err.value)


@pytest.fixture
def keycloak_like(tmp_path):
    """HTTPS server: POST /token (password grant) -> access token; GET /rest/v2/units answers only with `Bearer tok-1`, else a login redirect."""
    import json
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "k.pem", "-out", "sw.pem", "-days", "2", "-subj", "/CN=sw",
                    "-addext", "subjectAltName=DNS:sw"], cwd=tmp_path, check=True, capture_output=True)
    seen = {"token_posts": [], "units_auth": []}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["token_posts"].append(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
            ok = "password=right" in seen["token_posts"][-1]
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(json.dumps({"access_token": "tok-1", "expires_in": 300}).encode() if ok else b"{}")

        def do_GET(self):
            seen["units_auth"].append(self.headers.get("Authorization"))
            good = self.headers.get("Authorization") == "Bearer tok-1"
            self.send_response(200 if good else 400)
            self.end_headers()
            self.wfile.write(b"[]" if good else b"login")

        def log_message(self, *a):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "sw.pem", tmp_path / "k.pem")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{httpd.server_port}", str(tmp_path / "sw.pem"), seen
    httpd.shutdown()


def _oauth(monkeypatch, base, pem, password="right"):
    monkeypatch.setattr(bridge, "_BASE_URL", base)
    monkeypatch.setattr(bridge, "_CA_FILE", pem)
    monkeypatch.setattr(bridge, "_USER", "efdi")
    monkeypatch.setattr(bridge, "_PASS", password)
    monkeypatch.setattr(bridge, "_OAUTH_TOKEN_URL", base + "/token")
    monkeypatch.setattr(bridge, "_OAUTH_CLIENT_ID", "efdi-bridge")
    bridge._token.update(value="", until=0.0)


def test_oauth_signs_in_once_and_sends_the_bearer(keycloak_like, monkeypatch):
    base, pem, seen = keycloak_like
    _oauth(monkeypatch, base, pem)
    assert bridge._http_get(base + "/rest/v2/units") == []
    assert bridge._http_get(base + "/rest/v2/units") == []
    assert len(seen["token_posts"]) == 1 and "grant_type=password" in seen["token_posts"][0] and "client_id=efdi-bridge" in seen["token_posts"][0]
    assert seen["units_auth"] == ["Bearer tok-1", "Bearer tok-1"]


def test_a_refused_sign_in_says_so_and_never_shows_the_password(keycloak_like, monkeypatch):
    base, pem, _ = keycloak_like
    _oauth(monkeypatch, base, pem, password="wrong")
    with pytest.raises(RuntimeError) as err:
        bridge._http_get(base + "/rest/v2/units")
    text = str(err.value)
    assert "refused: HTTP 401" in text and "Direct access grants" in text and "wrong" not in text
