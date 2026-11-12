"""Radar-site CoT compatibility regressions."""

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT ))
sys.path.insert(0, str(ROOT / "control"))
sys.path.insert(0, str(ROOT / "layers" / "vendors" / "tak"))

from layers.vendors.tak import tak_layer  # noqa: E402

from bridges.vendors.tak import tak_bridge


class _Sender:
    def __init__(self):
        self.frames = []

    def send(self, xml):
        self.frames.append(xml)


class _Sample:
    key_expr = "test/land/112-64/radar/friendly/radar/CAT34-112-64"

    def __init__(self, track):
        self.payload = json.dumps(track).encode()


def test_cat34_radar_has_one_dedicated_route_and_friendly_affiliation():
    assert "land/**/neutral/radar/**" not in tak_layer._TOPIC_COT
    assert tak_layer._MIL_RADAR_COT_TYPE == "a-f-G-E-S-R" and tak_layer._RADAR_COT_TYPE == "a-n-G-E-S-R"   # ATC stations stay neutral

    sender = _Sender()
    handler = tak_bridge.make_radar_status_handler(sender, verbose=False, ticker=False)
    handler(_Sample({
        "_src": "ASTERIX CAT-34 Ed.1.29",
        "_ts": 1_721_000_000,
        "sensor_id": "CAT34-112-64",
        "sensor_name": "VERA-NG 1",
        "sensor_type": "radar",
        "sac": 112,
        "sic": 64,
        "lat_deg": 54.9,
        "lon_deg": 24.1,
        "radar_range_m": 100_000,
    }))

    assert len(sender.frames) == 1
    event = ET.fromstring(sender.frames[0])
    assert event.attrib["uid"] == "EFDI-SENS-CAT34-112-64"
    assert event.attrib["type"] == "a-f-G-E-S-R"
    assert event.find("./detail/contact").attrib["callsign"] == "VERA-NG 1"
    sensor = event.find("./detail/sensor")
    assert sensor.attrib["type"] == "radar"
    assert sensor.attrib["fov"] == "360"
    assert sensor.attrib["azimuth"] == "0"
    assert sensor.attrib["range"] == "100000"


def test_cat34_beam_uses_separate_uid_without_changing_affiliation():
    """The beam is the layer's own entity, drawn from the status the radar sent (no sweep angle arrives on the fabric any more)."""
    sender = _Sender()
    sender.frames.append(tak_bridge._radar_beam_cot({
        "_ts": 1_721_000_000,
        "sensor_id": "CAT34-112-64",
        "sensor_name": "VERA-NG 1",
        "lat_deg": 54.9,
        "lon_deg": 24.1,
        "radar_range_m": 100_000,
        "rotation_s": 4,
    }, 90.0, 4.0, False))

    event = ET.fromstring(sender.frames[0])
    assert event.attrib["uid"] == "EFDI-SENS-BEAM-CAT34-112-64"
    assert event.attrib["type"] == tak_layer._MIL_RADAR_COT_TYPE
    sensor = event.find("./detail/sensor")
    assert sensor.attrib["fov"] == "5"
    assert sensor.attrib["azimuth"] == "90"
    assert sensor.attrib["range"] == "100000"


def test_a_site_on_the_neutral_slot_is_a_civil_radar_and_is_drawn_neutral():
    class _Civil(_Sample):
        key_expr = "test/land/048-010/radar/neutral/radar/CAT34-48-10"
    sender = _Sender()
    tak_bridge.make_radar_status_handler(sender, verbose=False, ticker=False)(_Civil({
        "_ts": 1_721_000_000, "sensor_id": "CAT34-48-10", "sensor_name": "ATC 1", "sac": 48, "sic": 10,
        "lat_deg": 54.9, "lon_deg": 24.1, "radar_range_m": 100_000}))
    assert ET.fromstring(sender.frames[0]).attrib["type"] == "a-n-G-E-S-R"


def test_asterix_radar_sites_publish_friendly_unless_listed_as_civil():
    """The civil radars are the route's `civil_radars` option (ASTERIX_CIVIL_RADARS); cat.py itself reads no environment."""
    from protocols.vendors.asterix import cat
    from translator import engine
    assert cat._radar_site_affil("112-064") == "friendly"
    civil = "48-10, 049-011, junk"
    assert cat._radar_site_affil("048-010", civil) == "neutral" and cat._radar_site_affil("049-011", civil) == "neutral"
    assert cat._radar_site_affil("112-064", civil) == "friendly"
    route = engine.load_routes()["cat34"]
    assert route["options"]["civil_radars"] == {"env": "ASTERIX_CIVIL_RADARS"}
    assert route["outputs"]["site"]["key"].format(root="R", source="048-010", affil="neutral") == "R/land/048-010/radar/neutral/radar"


def test_the_layer_computes_the_beam_from_the_radars_own_timing():
    """The decoder hands on the north marker and the rotation period; the angle between markers, the silence cut-off and the keepalive are the
    layers' (radar_marker)."""
    from layers.vendors.tak import radar_marker
    clock = [1000.0]
    markers = radar_marker.RadarMarkers(clock=lambda: clock[0])
    status = {"sac": 112, "sic": 64, "msg_type": "north_marker", "_ts": 1000.0, "rotation_s": 4.0, "lat_deg": 54.9, "lon_deg": 24.1, "radar_range_m": 100_000}
    shown = markers.update(status)
    assert shown["online_since"] == 1000.0 and "speed_ms" not in shown
    assert markers.azimuth("112-64", 1001.0) == 90.0 and markers.azimuth("112-64", 1003.0) == 270.0
    (beam, angle, rotation), = markers.beams(1002.0)
    assert angle == 180.0 and rotation == 4.0 and beam["lat_deg"] == 54.9
    assert markers.azimuth("112-64", 1000.0 + 4.0 * 3 + 0.1) is None        # three rotations without a marker: the radar is silent, no beam

    markers.update({"sac": 112, "sic": 64, "msg_type": "sector_crossing", "_ts": 1001.5, "sector_deg": 90.0})   # the radar says: 90 degrees now
    assert markers.azimuth("112-64", 1001.5) == 90.0

    silent = radar_marker.RadarMarkers(clock=lambda: clock[0])
    silent.update({"sac": 1, "sic": 2, "msg_type": "north_marker", "_ts": 1000.0, "lat_deg": 54.9, "lon_deg": 24.1, "radar_range_m": 5})
    assert silent.azimuth("1-2", 1001.0) is None and silent.beams(1001.0) == []   # no rotation period from the radar: none is assumed

    assert markers.due(60.0, 1030.0) == []                                   # sent 30 s ago
    again, = markers.due(60.0, 1061.0)
    assert again["sensor_id" if "sensor_id" in again else "sac"] and again["_ts"] == 1061.0 and markers.due(60.0, 1062.0) == []

    hidden = radar_marker.RadarMarkers(clock=lambda: clock[0])
    hidden.update({"sac": 9, "sic": 9, "msg_type": "north_marker", "_ts": 1000.0, "rotation_s": 4.0})          # position withheld by the gateway
    assert hidden.beams(1001.0) == [] and hidden.due(0.0, 2000.0) == []       # nothing to sweep or keep alive


def test_tak_beam_entity_is_separate_from_the_site_marker():
    status = {"sac": 112, "sic": 64, "sensor_id": "CAT34-112-64", "sensor_name": "R1", "sensor_type": "radar", "lat_deg": 54.9, "lon_deg": 24.1,
              "radar_range_m": 100_000, "_ts": 1_721_000_000}
    xml = tak_bridge._radar_beam_cot(status, 123.4, 4.0, False)
    event = ET.fromstring(xml)
    assert event.attrib["uid"] != ET.fromstring(tak_layer.track_to_cot(status, tak_layer._radar_cot_type(status, False))).attrib["uid"]
    assert event.find("detail/sensor").attrib["azimuth"] == "123" and event.find("detail/sensor").attrib["fov"] == "5"


def test_a_radar_silent_past_the_hold_is_no_longer_repeated(monkeypatch):
    from layers.vendors.tak import radar_marker
    clock = [1000.0]
    markers = radar_marker.RadarMarkers(clock=lambda: clock[0])
    markers.update({"sac": 1, "sic": 2, "lat_deg": 54.0, "lon_deg": 25.0, "radar_range_m": 1000, "rotation_s": 4.0})
    clock[0] += radar_marker.SILENT_HOLD_S - 1
    assert len(markers.due(60.0)) == 1                       # still inside the hold: the marker is repeated
    clock[0] += 120
    assert markers.due(60.0) == []                           # silent for longer than the hold: it is left to expire


def test_peer_source_is_shown_in_capitals_next_to_the_protocol():
    from layers.vendors.tak import tak_layer as tl
    assert tl._shown_source("peer-pl-ASTERIX") == "PEER-PL-ASTERIX"
    assert tl._shown_source("peer-ro-demo-SAPIENT") == "PEER-RO-DEMO-SAPIENT"
    assert tl._shown_source("efdi-ASTERIX") == "efdi-ASTERIX"       # ours stays as it is


def test_url_like_sources_are_left_alone():
    from layers.vendors.tak import tak_layer as tl
    for src in ("dangausakis.lt", "dronuradaras.lt", "peer-dangausakis.lt-ASTERIX"):
        assert tl._shown_source(src) == src


def test_sitaware_additional_information_shows_the_peer_in_capitals():
    from layers.vendors.sitaware import sitaware_layer as sl
    out = sl._nvg_modifiers({"_src": "peer-pl-ASTERIX", "icao24": "502d1a"}, "x")
    assert "SRC PEER-PL-ASTERIX" in out and "peer-pl" not in out
