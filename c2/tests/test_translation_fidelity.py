"""Doctrine for translation (project managers' answers, 2026-11-07):
position (with altitude), time, track id, identity/affiliation and source are never lost in a translation; extra detail may be,
but the loss is logged; a track translated from a feed that was already a common format is tagged `derived`."""

import json
import pathlib
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in (".", "protocols/vendors/random", "generated", "generated/protocols", "control"):
    sys.path.insert(0, str(ROOT / sub))

from protocols.vendors.random import dropped_fields, generic_json, geojson  # noqa: E402
from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack  # noqa: E402
from protocols.vendors.random.sapient_fallback import SapientFallback  # noqa: E402
from protocols.vendors.random.track_views import source_track_to_message  # noqa: E402
from protocols.vendors.sapient.flex335 import SapientDecoder, track_to_sapient  # noqa: E402

BASE = "EFDI/gateway1/air/radar/hostile/aircraft/unknown/x1"
NATIVE = {"_ts": 1762500000.25, "_src": "asterix:cat062:radar-7", "uid": "A-TRK-0042", "lat_deg": 54.7123456, "lon_deg": 25.3123456,
          "geo_alt_m": 3050.5, "speed_ms": 210.0, "heading_deg": 45.0, "affiliation": "hostile", "extra_vendor_field": "x"}


def test_sapient_view_keeps_the_five_fields():
    event = SapientDecoder().decode(track_to_sapient(NATIVE).SerializeToString())
    out = event.track
    assert out["lat_deg"] == pytest.approx(NATIVE["lat_deg"], abs=1e-6) and out["lon_deg"] == pytest.approx(NATIVE["lon_deg"], abs=1e-6)
    assert out["geo_alt_m"] == pytest.approx(NATIVE["geo_alt_m"], abs=0.01)           # altitude
    assert out["_ts"] == pytest.approx(NATIVE["_ts"], abs=0.001)                       # time
    assert out["uid"] == NATIVE["uid"]                                                 # track id
    assert out["affiliation"] == NATIVE["affiliation"]                                 # identity / affiliation
    assert out["_src"] == NATIVE["_src"]                                               # source


def test_the_sapient_object_id_is_stable_for_one_track():
    ids = {SapientDecoder().decode(track_to_sapient({**NATIVE, "_ts": NATIVE["_ts"] + n}).SerializeToString()).track["object_id"] for n in range(3)}
    assert len(ids) == 1


def test_protobuf_view_keeps_the_five_fields():
    message = source_track_to_message(NormalizedTrack, NATIVE)
    assert (message.lat_deg, message.lon_deg, message.geo_alt_m) == pytest.approx((NATIVE["lat_deg"], NATIVE["lon_deg"], NATIVE["geo_alt_m"]))
    assert message.timestamp == pytest.approx(NATIVE["_ts"])
    assert (message.uid, message.affiliation, message.source) == (NATIVE["uid"], "hostile", NATIVE["_src"])


def test_a_dropped_field_is_counted_and_logged_once(capsys):
    dropped_fields.reset()
    track_to_sapient(NATIVE)
    track_to_sapient(NATIVE)
    source_track_to_message(NormalizedTrack, NATIVE)
    counts = dropped_fields.snapshot()
    assert counts["sapient"]["extra_vendor_field"] == 2
    assert counts["proto:NormalizedTrack"]["extra_vendor_field"] == 1
    assert capsys.readouterr().out.count("sapient does not carry: extra_vendor_field") == 1      # logged once, counted every time


def test_nothing_dropped_means_nothing_logged(capsys):
    dropped_fields.reset()
    track_to_sapient({k: v for k, v in NATIVE.items() if k != "extra_vendor_field"})
    assert dropped_fields.snapshot() == {} and "does not carry" not in capsys.readouterr().out


def test_an_object_drawn_only_from_sapient_is_tagged_derived():
    got = []
    layer = SapientFallback(got.append, grace_s=0.05)
    layer(SimpleNamespace(key_expr=BASE + "/sapient/tracks/v1", payload=track_to_sapient(NATIVE).SerializeToString()))
    time.sleep(0.3)
    track = json.loads(got[0].payload)
    assert track["derived"] == "sapient" and track["uid"] == NATIVE["uid"] and track["affiliation"] == "hostile"


@pytest.mark.parametrize("record", [
    geojson.normalize({"type": "Feature", "geometry": {"type": "Point", "coordinates": [25.3, 54.7]}, "properties": {"id": "a"}}, "x")[0],
    generic_json.normalize({"id": "x1", "lat": 54.7, "lon": 25.3, "type": "drone"}, "EFDI/gateway1/raw/json/x"),
])
def test_ingest_translations_are_tagged_derived(record):
    record = record[0] if isinstance(record, tuple) else record
    assert record["derived"] in {"json", "geojson"}


def test_efdi_claims_are_honoured_only_from_a_trusted_node(monkeypatch):
    monkeypatch.delenv("SAPIENT_TRUSTED_NODES", raising=False)
    forged = {**NATIVE, "uid": "VICTIM-TRACK", "affiliation": "friendly"}
    out = SapientDecoder().decode(track_to_sapient(forged, node_id="some-partner").SerializeToString()).track
    assert out["uid"].startswith("sapient-some-partner-") and out.get("affiliation") != "friendly"       # claims ignored
    assert out["sapient_untrusted_claims"] == ["efdi_affiliation", "efdi_source", "efdi_uid"]
    monkeypatch.setenv("SAPIENT_TRUSTED_NODES", "some-partner, other")
    out = SapientDecoder().decode(track_to_sapient(forged, node_id="some-partner").SerializeToString()).track
    assert out["uid"] == "VICTIM-TRACK" and out["affiliation"] == "friendly"                              # listed on purpose


def test_remarks_say_when_a_track_is_derived():
    from layers.vendors.tak.tak_layer import _build_remarks
    assert "DERIVED from SAPIENT" in _build_remarks({**NATIVE, "derived": "sapient"}, "a-h-A-C-F")
    assert "DERIVED" not in _build_remarks(NATIVE, "a-h-A-C-F")


def test_air_tracks_get_a_cat062_view_and_ground_tracks_do_not(monkeypatch):
    from protocols.vendors.asterix.cat import _cat62_decode_cat62_record
    from protocols.vendors.random import track_views

    class Enc:
        APPLICATION_OCTET_STREAM = "octet"

    class Z:
        Encoding = Enc

    class Session:
        def __init__(self):
            self.puts = {}

        def put(self, key, payload, **_):
            self.puts[key] = payload

    monkeypatch.delenv("EFDI_ASTERIX_VIEW", raising=False)
    air = {**NATIVE, "track_num": 42, "callsign": "LAL123"}
    session = Session()
    track_views.publish_asterix(session, BASE + "/id1", air, Z)
    (key, payload), = session.puts.items()
    assert key == BASE + "/id1/asterix/tracks/v1" and payload[0] == 62
    out, _ = _cat62_decode_cat62_record(payload, 3)
    assert out["track_num"] == 42 and out["lat_deg"] == pytest.approx(NATIVE["lat_deg"], abs=1e-4)
    assert out["calc_geo_alt_ft"] * 0.3048 == pytest.approx(NATIVE["geo_alt_m"], abs=10)       # altitude survives (25 ft steps)

    for case in ((BASE.replace("/air/", "/land/") + "/id1", air), (BASE + "/id2", NATIVE)):      # not air / no 12-bit track number
        session = Session()
        track_views.publish_asterix(session, case[0], case[1], Z)
        assert session.puts == {}
    monkeypatch.setenv("EFDI_ASTERIX_VIEW", "0")
    session = Session()
    track_views.publish_asterix(session, BASE + "/id1", air, Z)
    assert session.puts == {}


def test_every_consumer_skips_the_asterix_view():
    from protocols.vendors.random.sapient_fallback import split_key
    assert split_key(BASE + "/asterix/tracks/v1") == (BASE, "asterix")
    for rel in ("../transformer/layers/vendors/tak/tak_layer.py",
                "../transformer/layers/vendors/sitaware/sitaware_layer.py", "protocols/vendors/random/fusion.py"):
        assert '"asterix"' in (ROOT / rel).read_text(encoding="utf-8"), rel
