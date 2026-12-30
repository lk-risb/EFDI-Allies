"""The AARTOS relay reaches your router with your certificates, as the other programs do; the other router never gets them."""
import json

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
