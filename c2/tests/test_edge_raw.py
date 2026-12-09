"""CoT and NVG from an edge router: classified, checked, tagged; anything unsafe is refused."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT ))
sys.path.insert(0, str(ROOT / "protocols" / "vendors" / "random"))

import edge_raw  # noqa: E402

NOW = datetime.now(timezone.utc)


def stamp(delta: timedelta = timedelta()) -> str:
    return (NOW + delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def cot(**overrides) -> bytes:
    attributes = {"version": "2.0", "uid": "ADSB-4B1814", "type": "a-u-A-C-F", "time": stamp(), "start": stamp(),
                  "stale": stamp(timedelta(minutes=2)), "how": "m-g"}
    attributes.update(overrides)
    text = " ".join('{}="{}"'.format(key, value) for key, value in attributes.items() if value is not None)
    return ('<event {}><point lat="54.68" lon="25.28" hae="3000" ce="10" le="10"/>'
            '<detail><remarks>test</remarks></detail></event>'.format(text)).encode()


def test_classify_tells_cot_nvg_and_everything_else_apart():
    assert edge_raw.classify(cot()) == "cot"
    assert edge_raw.classify(b'<?xml version="1.0"?>\n<nvg xmlns="x"><point/></nvg>') == "nvg"
    assert edge_raw.classify(b"\xef\xbb\xbf <event/>") == "cot"
    for other in (b"", b"hello", bytes([48, 0, 5, 1, 2]), b"<gpx/>", b"<html><event/></html>"):
        assert edge_raw.classify(other) is None


def test_cot_is_checked_and_forwarded_byte_for_byte():
    original = cot()
    assert edge_raw.check_cot(original) == original and edge_raw.check_cot(original) is original
    odd = (b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<!-- sensor comment -->\n'
           + cot().replace(b"<detail>", b"<detail>\n   <contact callsign='A  B'/>   ") + b"\n")
    assert edge_raw.check_cot(odd) == odd                                  # BOM, declaration, comment, whitespace, single quotes: all kept exactly
    assert b"efdi_edge" not in edge_raw.check_cot(original) and b"[edge" not in edge_raw.check_cot(original)      # nothing is added to the event


def test_a_dtd_is_refused_even_without_entities_because_the_bytes_are_forwarded():
    with_dtd = b'<?xml version="1.0"?><!DOCTYPE event []>' + cot()
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.check_cot(with_dtd)


@pytest.mark.parametrize("payload", [
    cot(uid=""),
    cot(uid="x" * 200),
    cot(type="a b"),
    cot(stale=stamp(timedelta(seconds=-5))),
    cot(stale=stamp(timedelta(days=30))),
    cot(time="yesterday"),
    cot().replace(b'lat="54.68"', b'lat="123"'),
    cot().replace(b'lat="54.68"', b'lat="nan"'),
    cot().replace(b"<point", b"<pointx"),
    b"<event",
    cot() + b"x" * (edge_raw.MAX_BYTES + 1),
])
def test_unsafe_or_invalid_cot_is_refused(payload):
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.check_cot(payload)


def test_entities_and_dtds_are_refused():
    bomb = b'<?xml version="1.0"?><!DOCTYPE e [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]><event uid="x" type="a-u-G" time="t">&b;</event>'
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.check_cot(bomb)
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.parse_nvg(b'<!DOCTYPE nvg [<!ENTITY x SYSTEM "file:///etc/passwd">]><nvg>&x;</nvg>')


def test_nvg_items_are_keyed_by_uri_and_namespaced():
    document = b'<nvg version="2.0.2"><point uri="p1" symbol="app6d:SFGPUCI----D---" x="25.3" y="54.7"/><circle uri="c1" cx="1" cy="2" r="3"/></nvg>'
    items = edge_raw.parse_nvg(document)
    assert [key for key, _ in items] == ["p1", "c1"]
    assert all(edge_raw.NVG_NS in xml for _, xml in items)


def test_nvg_limits():
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.parse_nvg(b"<nvg/>")
    many = b"<nvg>" + b"<point/>" * (edge_raw.MAX_NVG_ITEMS + 1) + b"</nvg>"
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.parse_nvg(many)


def test_rate_limit_allows_a_burst_then_refills():
    clock = [0.0]
    bucket = edge_raw.TokenBucket(rate=2, burst=2, clock=lambda: clock[0])
    assert [bucket.allow() for _ in range(3)] == [True, True, False]
    clock[0] = 1.0
    assert [bucket.allow() for _ in range(3)] == [True, True, False]


def test_roots_are_literal_topic_prefixes_only():
    assert edge_raw.parse_roots("LTU/SP/SP-RUTC50-EDGE, other-edge/") == ["LTU/SP/SP-RUTC50-EDGE", "other-edge"]
    assert edge_raw.parse_roots("") == []
    for bad in ("**", "a/*", "a b", "../x", "/"):
        if bad == "/":
            assert edge_raw.parse_roots(bad) == []
            continue
        with pytest.raises(ValueError):
            edge_raw.parse_roots(bad)


def test_the_tak_sender_writes_bytes_exactly_as_given():
    import socket
    from protocols.vendors.random.tak_transport import TcpSender
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(10)
    sender = TcpSender([("127.0.0.1", server.getsockname()[1])])
    try:
        sample = b'\xef\xbb\xbf<?xml version="1.0"?>\n<event uid="u" type="a-u-G">   \xe9</event>'      # BOM, odd spacing, a byte that is not valid UTF-8
        sender.send(sample)
        conn, _ = server.accept()
        conn.settimeout(10)
        got = b""
        while not got.endswith(b"\n"):
            got += conn.recv(4096)
        assert got == sample + b"\n"
        sender.send("<event uid=\"t\">é</event>")                                                        # text is still encoded as UTF-8
        got = b""
        while not got.endswith(b"\n"):
            got += conn.recv(4096)
        assert got == "<event uid=\"t\">é</event>\n".encode()
        conn.close()
    finally:
        sender.close()
        server.close()
