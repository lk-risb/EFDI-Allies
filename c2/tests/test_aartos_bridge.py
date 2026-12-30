"""The AARTOS relay reaches your router with your certificates, as the other programs do; the other router never gets them."""
import importlib
import json
import types

import pytest

from bridges.vendors.aaronia import aartos_bridge
from protocols.vendors.random import gateway


def test_the_certificates_go_to_the_own_router_only(monkeypatch):
    opened = []

    def remember(config):
        opened.append(json.loads(config.get_json("transport/link/tls/root_ca_certificate")))
        if len(opened) == 2:
            raise KeyboardInterrupt
    monkeypatch.setattr(gateway.zenoh, "open", remember)
    monkeypatch.setenv("ZENOH_TLS_CA", "/my/ca.pem")
    monkeypatch.setenv("ZENOH_LOCAL_ENDPOINT", "tls/127.0.0.1:7448")
    monkeypatch.setattr(aartos_bridge, "LOCAL_ENDPOINT", "tls/127.0.0.1:7448")
    monkeypatch.setattr(aartos_bridge, "UPSTREAM_ENDPOINT", "tls/router.example:7447")
    with pytest.raises(KeyboardInterrupt):
        aartos_bridge.run()
    assert opened == ["/my/ca.pem", None]


class _Session:
    def __init__(self):
        self.puts, self.handler, self.selector = [], None, None

    def put(self, key, payload, *, encoding):
        self.puts.append((key, payload, encoding))

    def declare_subscriber(self, selector, handler):
        self.selector, self.handler = selector, handler
        return types.SimpleNamespace(undeclare=lambda: None)

    def close(self):
        pass


def test_the_relay_passes_the_exact_bytes_once_and_counts_what_it_refuses(monkeypatch, capsys):
    """Run whole: what the other router sends arrives under the own root, a reflection within a second does not, a key without a host is refused."""
    monkeypatch.setenv("AARTOS_ZENOH_UPSTREAM_ENDPOINT", "tcp/router.example:7448")
    monkeypatch.setenv("AARTOS_ZENOH_UPSTREAM_ROOT", "/xx/upstream/")
    monkeypatch.setenv("DATA_NAMESPACE_PREFIX", "yy")
    monkeypatch.setenv("PARTNER_NAMESPACE", "own")
    importlib.reload(aartos_bridge)
    own, other = _Session(), _Session()
    monkeypatch.setattr(aartos_bridge, "open_session", lambda _endpoint, local=True: own if local else other)

    def samples(_seconds):
        for key, payload in (("xx/upstream/raw/aartos/laptop-1", b"\xff\x00{1}"), ("xx/upstream/raw/aartos/laptop-1", b"\xff\x00{1}"),
                             ("xx/upstream/raw/aartos/laptop-2", b"\xff\x00{1}"), ("zz/raw/aartos/laptop-1", b"{2}"), ("xx/upstream/raw/aartos/", b"{3}")):
            other.handler(types.SimpleNamespace(key_expr=key, payload=payload))
        raise KeyboardInterrupt
    monkeypatch.setattr(aartos_bridge.time, "sleep", samples)
    aartos_bridge.run()
    assert other.selector == "xx/upstream/raw/aartos/**"
    assert [(key, payload) for key, payload, _ in own.puts] == [("yy/own/raw/aartos/laptop-1", b"\xff\x00{1}"), ("yy/own/raw/aartos/laptop-2", b"\xff\x00{1}")]
    out = capsys.readouterr().out
    assert "AARTOS upstream frame rejected on zz/raw/aartos/laptop-1: key is outside the configured AARTOS raw root" in out
    assert "AARTOS upstream relay: 1 frame(s), latest yy/own/raw/aartos/laptop-1" in out
    assert "AARTOS Zenoh ingress stopped: 2 relayed, 2 rejected" in out
