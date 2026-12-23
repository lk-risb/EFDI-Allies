import importlib.util
import json
import os
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT
for extra in (COMPOSE, COMPOSE / "control", COMPOSE / "bridges" / "vendors" / "sitaware"):
    sys.path.insert(0, str(extra))

spec = importlib.util.spec_from_file_location(
    "sitaware_nvg_bridge", COMPOSE / "bridges" / "vendors" / "sitaware" / "sitaware_nvg_bridge.py")
bridge = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(bridge)

from protocols.vendors.sitaware import nvg as nvg_protocol  # noqa: E402

NS = "https://tide.act.nato.int/schemas/2012/10/nvg"


def nvg(*objects: str) -> bytes:
    return ('<nvg xmlns="%s" version="2.0.2">%s</nvg>' % (NS, "".join(objects))).encode()


def point(x="25.1", y="54.7", symbol="app06:SFGPUCI---*****", label="Alpha", uri="urn:partner:1", **extra):
    attrs = " ".join('%s="%s"' % item for item in extra.items())
    return '<point label="%s" uri="%s" symbol="%s" x="%s" y="%s" %s/>' % (label, uri, symbol, x, y, attrs)


def test_parse_point_to_track():
    tracks, counts = bridge.parse_nvg(nvg(point(course="450", speed="10")), "sitaware-nvg-x", now=100.0)
    assert counts["points"] == 1 and counts["echo"] == 0
    t = tracks[0]
    assert (t["uid"], t["callsign"], t["lat_deg"], t["lon_deg"]) == ("x:urn:partner:1", "Alpha", 54.7, 25.1)
    assert t["sidc"] == "SFGPUCI---*****" and t["_src"] == "sitaware-nvg-x" and t["_ts"] == 100.0
    assert t["heading_deg"] == 90.0          # course wraps into 0-360
    assert t["speed_ms"] == 5.14             # NVG speed is knots
    assert t["_ingress"] == "sitaware_nvg"   # the tag sitaware_layer.py never exports back to a SitaWare


def test_efdi_objects_are_not_taken_back():
    tracks, counts = bridge.parse_nvg(nvg(point(uri="urn:efdi:EFDI-UID-DS-UNIT-1"), point(uri="urn:other:2")), "s")
    assert [t["uid"] for t in tracks] == ["s:urn:other:2"] and counts["echo"] == 1


def test_polygons_and_bad_points_are_counted_not_published():
    doc = nvg('<polygon label="zone" uri="u:z" points="1,2 3,4 5,6" style="x"/>',
              point(x="999"), point(label="", uri=""), point(x="abc"), point())
    tracks, counts = bridge.parse_nvg(doc, "s")
    assert len(tracks) == 1
    assert counts["other_shapes"] == 1 and counts["bad"] == 3 and counts["objects"] == 5


def test_doctype_and_entities_are_refused():
    hostile = b'<?xml version="1.0"?><!DOCTYPE nvg [<!ENTITY a "aaaa">]><nvg version="2.0.2">&a;</nvg>'
    with pytest.raises(Exception):
        bridge.parse_nvg(hostile, "s")


def test_numeric_app6d_symbol_gives_topic_dimension_and_affiliation():
    friendly_air = "10" + "0" + "3" + "01" + "0" * 14
    hostile_sea = "10" + "0" + "6" + "30" + "0" * 14
    assert bridge._nvg._topic_sidc(friendly_air)[:3] == "SFA"
    assert bridge._nvg._topic_sidc(hostile_sea)[:3] == "SHS"
    assert bridge._nvg._topic_sidc("SFGPUCI---*****") == "SFGPUCI---*****"
    tracks, _ = bridge.parse_nvg(nvg(point(symbol="app06:" + friendly_air)), "s")
    assert tracks[0]["sidc"] == friendly_air   # the code itself is kept for the C2 layers


def test_load_targets_skips_disabled_rows_and_rejects_a_broken_config(tmp_path):
    path = tmp_path / "cfg.json"
    rows = [{"id": "1", "name": "a", "url": "https://x/1", "enabled": True},
            {"id": "2", "name": "b", "url": "https://x/2", "enabled": False}]
    path.write_text(json.dumps({"targets": rows}))
    assert [t["name"] for t in bridge.load_targets(path)] == ["a"]
    # a broken row makes the whole file invalid, so a bad read is never taken for "no targets" (that would retract everything)
    path.write_text(json.dumps({"targets": rows + [{"id": "3", "name": "c"}, "junk"]}))
    assert bridge.load_targets(path) == [] and bridge._read_targets(path)[1] is False
    assert bridge.load_targets(tmp_path / "missing.json") == []


def test_poll_publishes_changes_and_keepalive_only(monkeypatch):
    target = {"id": "1", "name": "sw", "url": "https://sw.example/export2.0/secretid", "enabled": True}
    monkeypatch.setattr(bridge, "fetch", lambda url, verify, ca=None: nvg(point()))
    sent: dict = {}
    first = bridge.poll_target(target, None, sent, False, dry_run=True)
    assert first["ok"] and first["published"] == 1 and first["host"] == "sw.example"
    again = bridge.poll_target(target, None, sent, False, dry_run=True)
    assert again["published"] == 0            # unchanged, inside the keep-alive window
    monkeypatch.setattr(bridge, "fetch", lambda url, verify, ca=None: nvg(point(x="26.0")))
    moved = bridge.poll_target(target, None, sent, False, dry_run=True)
    assert moved["published"] == 1            # moved, sent at once


def test_errors_never_carry_the_secret_url(monkeypatch):
    secret = "https://sw.example/export2.0/SECRETID123"

    def boom(request, context=None, timeout=None):
        raise urllib.error.URLError(ConnectionRefusedError("refused " + secret))

    monkeypatch.setattr(bridge.urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError) as caught:
        bridge.fetch(secret, True)
    assert "SECRETID123" not in str(caught.value) and "ConnectionRefusedError" in str(caught.value)

    def http_error(request, context=None, timeout=None):
        raise urllib.error.HTTPError(secret, 403, "no", {}, None)

    monkeypatch.setattr(bridge.urllib.request, "urlopen", http_error)
    with pytest.raises(RuntimeError) as caught:
        bridge.fetch(secret, True)
    assert str(caught.value) == "HTTP 403"

    target = {"id": "1", "name": "sw", "url": secret, "enabled": True}
    entry = bridge.poll_target(target, None, {}, False, dry_run=True)
    assert not entry["ok"] and "SECRETID123" not in json.dumps(entry)


def test_plain_http_is_refused_unless_allowed(monkeypatch):
    entry = bridge.poll_target({"id": "1", "name": "sw", "url": "http://sw.example/x"}, None, {}, False, dry_run=True)
    assert not entry["ok"] and "https" in entry["error"]


def test_status_file_is_private(tmp_path):
    path = tmp_path / "s.json"
    bridge.write_status({"1": {"ok": True}}, path)
    assert json.loads(path.read_text()) == {"1": {"ok": True}}
    assert path.stat().st_mode & 0o007 == 0 or os.name == "nt"      # Windows has no owner mode


def test_the_nvg_feed_really_refuses_the_ingress_tag():
    layer = (COMPOSE / "bridges" / "vendors" / "sitaware" / "sitaware_bridge.py").read_text(encoding="utf-8")
    assert 'track.get("_ingress") == "%s"' % bridge.INGRESS_TAG in layer


def test_marker_ids_are_namespaced_per_target():
    same_id = nvg(point(uri="urn:n:7"))
    a, _ = bridge.parse_nvg(same_id, "sitaware-nvg-sw-a")
    b, _ = bridge.parse_nvg(same_id, "sitaware-nvg-partner")
    assert a[0]["uid"] == "sw-a:urn:n:7" and b[0]["uid"] == "partner:urn:n:7" and a[0]["uid"] != b[0]["uid"]
    # the echo check still reads the original address, not the namespaced id
    mine, counts = bridge.parse_nvg(nvg(point(uri="urn:efdi:EFDI-UID-1")), "sitaware-nvg-sw-a")
    assert mine == [] and counts["echo"] == 1


def polygon(points="25,54 26,54 26,55 25,55", style="stroke:#ff0000;stroke-opacity:0.8;stroke-width:3;fill:#00ff00;fill-opacity:0.3", **extra):
    attrs = " ".join('%s="%s"' % item for item in extra.items())
    return '<polygon label="Zone A" uri="urn:partner:z1" points="%s" style="%s" %s/>' % (points, style, attrs)


def polyline(points="25,54 25.5,54.5 26,55", style="stroke:blue;stroke-width:2"):
    return '<polyline label="Route" uri="urn:partner:r1" points="%s" style="%s"/>' % (points, style)


def test_shapes_are_counted_but_not_published_unless_switched_on():
    doc = nvg(polygon(), polyline(), point())
    tracks, counts = bridge.parse_nvg(doc, "sitaware-nvg-x")
    assert len(tracks) == 1 and counts["other_shapes"] == 2 and counts["shapes"] == 0


def test_polygon_becomes_a_closed_overlay_track_with_the_partners_own_colours():
    tracks, counts = bridge.parse_nvg(nvg(polygon()), "sitaware-nvg-x", shapes=True)
    t = tracks[0]
    assert counts["shapes"] == 1 and counts["other_shapes"] == 0
    assert t["uid"] == "x:urn:partner:z1" and t["_ingress"] == "sitaware_nvg" and t["shape_style"] == "overlay"
    ring = t["geometry"]["coordinates"][0]
    assert t["geometry"]["type"] == "Polygon" and ring[0] == ring[-1] and len(ring) == 5     # closed
    assert (t["shape_stroke"], t["shape_fill"], t["shape_fill_opacity"], t["shape_stroke_opacity"]) == ("#FF0000", "#00FF00", 0.3, 0.8)
    assert (t["lon_deg"], t["lat_deg"]) == (25.5, 54.5)                                      # the centre of the square


def test_polyline_becomes_a_line_track_and_named_colours_work():
    tracks, _ = bridge.parse_nvg(nvg(polyline()), "sitaware-nvg-x", shapes=True)
    t = tracks[0]
    assert t["geometry"]["type"] == "LineString" and len(t["geometry"]["coordinates"]) == 3
    assert t["shape_stroke"] == "#0000FF" and t["shape_stroke_width"] == 2.0 and "shape_fill" not in t


def test_bad_shapes_and_our_own_shapes_are_not_imported():
    doc = nvg(polygon(points="25,54 26,54"), polyline(points="999,999 1,1"),
              '<polygon label="mine" uri="urn:efdi:EFDI-UID-ZONE-1" points="1,1 2,2 3,1"/>')
    tracks, counts = bridge.parse_nvg(doc, "s", shapes=True)
    assert tracks == [] and counts["bad"] == 2 and counts["echo"] == 1


def test_a_huge_ring_is_thinned_but_keeps_its_ends():
    many = " ".join("%s,%s" % (20 + i / 1000, 50 + (i % 7) / 100) for i in range(2000))
    pts = nvg_protocol._points(many)
    assert len(pts) == nvg_protocol.MAX_SHAPE_VERTICES and pts[0] == nvg_protocol._points(many.split()[0])[0]


def test_a_shape_that_moves_is_republished_and_one_that_does_not_is_not(monkeypatch):
    target = {"id": "1", "name": "sw", "url": "https://sw.example/e", "shapes": True}
    monkeypatch.setattr(bridge, "fetch", lambda url, verify, ca=None: nvg(polygon()))
    sent: dict = {}
    assert bridge.poll_target(target, None, sent, False, dry_run=True)["published"] == 1
    assert bridge.poll_target(target, None, sent, False, dry_run=True)["published"] == 0
    monkeypatch.setattr(bridge, "fetch", lambda url, verify, ca=None: nvg(polygon(points="25,54 27,54 27,55 25,55")))
    assert bridge.poll_target(target, None, sent, False, dry_run=True)["published"] == 1


def test_tak_draws_an_overlay_polygon_and_line_in_the_partners_colours():
    sys.path.insert(0, str(ROOT / "generated"))
    sys.path.insert(0, str(ROOT / "generated" / "protocols"))
    from layers.vendors.tak import tak_layer
    tracks, _ = bridge.parse_nvg(nvg(polygon(), polyline()), "sitaware-nvg-x", now=1.0, shapes=True)
    xml = {t["geometry"]["type"]: tak_layer.track_to_cot(t, "a-u-G") for t in tracks}
    area, line = xml["Polygon"], xml["LineString"]
    assert 'type="u-d-f"' in area and area.count("<link point=") == 5
    red = str(tak_layer._argb(round(0.8 * 255), 0xFF0000))
    green_fill = str(tak_layer._argb(round(0.3 * 255), 0x00FF00))
    assert 'strokeColor value="%s"' % red in area and 'fillColor value="%s"' % green_fill in area
    assert 'strokeWeight value="3.0"' in area
    assert 'type="u-d-f"' in line and line.count("<link point=") == 3 and 'strokeWeight value="2.0"' in line


def test_a_hostile_colour_value_cannot_reach_the_cot():
    from layers.vendors.tak import tak_layer
    track = {"shape_style": "overlay", "shape_stroke": "#12345G\"/><x", "shape_stroke_opacity": "abc",
             "shape_fill": "red", "shape_stroke_width": "99"}
    stroke, fill, weight = tak_layer._overlay_style(track)
    assert stroke == tak_layer._argb(0xCC, 0xB0B8C0) and fill == 0 and weight == "8.0"
