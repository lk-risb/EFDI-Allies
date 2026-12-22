"""Layers draw an object that exists only as SAPIENT, and never twice when its JSON twin is there."""

import json
import pathlib
import sys
import time
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/protocols/vendors/random", "compose/generated", "compose/generated/protocols", "compose/control"):
    sys.path.insert(0, str(ROOT / sub))

from protocols.vendors.random.sapient_fallback import SapientFallback, split_key  # noqa: E402
from protocols.vendors.sapient.flex335 import track_to_sapient  # noqa: E402

BASE = "EFDI/gateway1/land/mqtt/iot/unknown/sensor/unknown/mqtt-dev1"
TRACK = {"_ts": time.time(), "_src": "mqtt", "uid": "MQTT-dev1", "lat_deg": 54.7, "lon_deg": 25.3, "geo_alt_m": 120.0,
         "speed_ms": 5.0, "heading_deg": 90.0, "sensor_type": "drone", "source_kind": "mqtt_sensor"}


def _sample(key, payload):
    return SimpleNamespace(key_expr=key, payload=payload)


def _sapient_bytes():
    return track_to_sapient(TRACK).SerializeToString()


def test_split_key():
    assert split_key(BASE + "/sapient/tracks/v1") == (BASE, "sapient")
    assert split_key(BASE + "/tracks/v1") == (BASE, "json")
    assert split_key(BASE + "/proto/tracks/v1") == (BASE, "proto")
    assert split_key("EFDI/x/weather/stations") == ("EFDI/x/weather/stations", "json")      # a bare topic is the JSON view


def test_sapient_only_object_reaches_the_handler_as_json():
    got = []
    layer = SapientFallback(got.append, grace_s=0.05)
    layer(_sample(BASE + "/sapient/tracks/v1", _sapient_bytes()))
    time.sleep(0.3)
    assert len(got) == 1 and got[0].key_expr == BASE + "/tracks/v1"
    track = json.loads(got[0].payload)
    assert abs(track["lat_deg"] - 54.7) < 1e-6 and abs(track["lon_deg"] - 25.3) < 1e-6


def test_json_twin_wins_and_the_object_is_drawn_once():
    got = []
    layer = SapientFallback(got.append, grace_s=0.1)
    layer(_sample(BASE + "/sapient/tracks/v1", _sapient_bytes()))          # SAPIENT is published first
    layer(_sample(BASE + "/tracks/v1", json.dumps(TRACK).encode()))        # its JSON twin follows inside the grace time
    layer(_sample(BASE + "/proto/tracks/v1", b"\x00"))
    time.sleep(0.4)
    assert [s.key_expr for s in got] == [BASE + "/tracks/v1"] and json.loads(got[0].payload)["uid"] == "MQTT-dev1"
    layer(_sample(BASE + "/sapient/tracks/v1", _sapient_bytes()))          # later updates: JSON already seen, SAPIENT ignored
    time.sleep(0.3)
    assert len(got) == 1


def test_a_bad_sapient_frame_is_ignored():
    got = []
    layer = SapientFallback(got.append, grace_s=0.01)
    layer(_sample(BASE + "/sapient/tracks/v1", b"not protobuf"))
    time.sleep(0.2)
    assert got == []


def test_tak_layer_draws_a_sapient_only_object():
    sys.path.insert(0, str(ROOT / "compose" / "layers" / "vendors" / "tak"))
    from bridges.vendors.tak import tak_bridge
    sent = []
    handler = tak_bridge.make_handler("a-n-A-M-F-Q", SimpleNamespace(send=sent.append), False)
    handler._grace_s = 0.05
    handler(_sample(BASE + "/sapient/tracks/v1", _sapient_bytes()))
    time.sleep(0.4)
    assert len(sent) == 1 and b"54.7" in (sent[0] if isinstance(sent[0], bytes) else str(sent[0]).encode())
