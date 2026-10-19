#!/usr/bin/env python3
"""fusion.py — Multi-source track correlation and enrichment protocol.

Subscribes to all air track topics in the Zenoh fabric, correlates tracks
from multiple sensors, and publishes enriched fused tracks. Self-contained —
no dependency on a second file or module, matching every other translator in
this repo (`open_session()`/`publish_collection()`/`subscribe()` are defined
once near the top of this file, not imported).

Fusion strategy (in priority order):
  1. ICAO 24-bit key match (exact)
       Radar (CAT-48 Mode-S) already decodes ICAO hex from SSR responses.
       Partner ADS-B and CAT-21 sources provide the same key.
       When both have the same ICAO hex, the fused track takes:
         • Position, speed, heading → from the radar (higher accuracy, lower latency)
         • callsign, registration, aircraft_type, squawk → from ADS-B (richer metadata)

  2. Squawk + altitude match
       For Mode-C transponders (no Mode-S): radar gets squawk + baro altitude.
       Match ADS-B tracks with same squawk code within 500 ft vertical tolerance.

  3. Spatial proximity match (fallback for PSR-only / non-cooperative targets)
       Radar track with no transponder: compare position against all ADS-B tracks.
       If the nearest ADS-B track is within SPATIAL_THRESHOLD_NM nautical miles
       AND the age difference is within 30 s, merge identities.
       Marks the track as "probable" rather than confirmed.

Cross-radar handoff (same-protocol, PSR-only targets):
  When multiple radars of the same type (e.g., two CAT-48 sites) cover overlapping
  areas, a PSR-only target crossing the boundary would otherwise create two separate
  ATAK markers. The fusion bridge prevents this by:

    Overlap zone (both radars tracking):
      Both tracks are within FUSION_HANDOFF_NM (default 2 NM) after dead-reckoning
      each to a common time, AND their headings agree within 45°.
      → Both share the primary radar's radar_id.  Single ATAK marker updated by
        whichever radar sent the most recent report.

    Handoff (target leaves primary radar's coverage):
      Primary track ages out of the cache.  The surviving secondary is promoted:
      its radar_id becomes the new stable ID.  One ATAK UID change occurs at this
      moment; the marker then stays stable under the new radar.

    Mode-S targets are unaffected — ICAO24 is a global stable key across all radars.

Fused tracks are published on the collection key, in every view:
  <ORG>/air/trackfusion/fused/<affiliation>/aircraft/{sapient,json,proto}
→ tak_layer.py picks these up and shows them in ATAK with full identity.

Non-correlated radar tracks (truly non-cooperative, no ID possible) are
re-published as-is under:
  <ORG>/air/trackfusion/fused/unknown/aircraft/{sapient,json,proto}
so they still appear in ATAK but without enrichment.

`source` is `trackfusion` (this bridge) and `modality` is `fused`; the pair is
also what keeps our own output out of the radar-source subscription — see
_OWN_PREFIX below.

Config (env):
  FUSION_SPATIAL_NM=2.0    Max distance for spatial match (default 2 NM)
  FUSION_MAX_AGE_S=60      Drop tracks older than this from the cache
  FUSION_RADAR_PREF=1      Set 0 to prefer ADS-B position (e.g. for GPS accuracy)
  FUSION_HANDOFF_NM=2.0    Max distance for cross-radar PSR association

Run:
  python3 protocols/fusion.py
  python3 protocols/fusion.py --verbose
"""

import argparse
import json
import math
import os
import re
import threading
import time

try:
    import zenoh
except ImportError:
    zenoh = None

_ORG      = os.environ.get("PARTNER_NAMESPACE", "")
_HERE     = os.path.dirname(os.path.abspath(__file__))
_CERT_DIR = os.environ.get("EFDI_CERT_DIR", _HERE)
_ENDPOINT = os.environ.get("ZENOH_LOCAL_ENDPOINT", "tcp/127.0.0.1:7448")


def apply_zenoh_auth(config) -> None:
    """Stub — configure your own Zenoh transport credentials here."""
    return


def make_config() -> "zenoh.Config":
    conf = zenoh.Config()
    conf.insert_json5("mode", '"client"')
    conf.insert_json5("connect/endpoints", json.dumps([_ENDPOINT]))
    apply_zenoh_auth(conf)
    if _ENDPOINT.startswith("tls"):
        conf.insert_json5("transport/link/tls", json.dumps({
            "root_ca_certificate": os.path.join(_CERT_DIR, "efdi-ca-root.pem"),
            "connect_certificate": os.path.join(_CERT_DIR, _ORG + "-cert.pem"),
            "connect_private_key": os.path.join(_CERT_DIR, _ORG + "-key.pem"),
            "enable_mtls": True,
            "verify_name_on_connect": True,
        }))
    return conf


def open_session():
    return zenoh.open(make_config())


def subscribe(session, topic: str, callback):
    return session.declare_subscriber(topic, callback)


def topic_root() -> str:
    return os.environ.get("PARTNER_NAMESPACE_PREFIX", "EFDI")


_FORMATS = ("json", "sapient", "proto", "raw")
_VERSION_TAIL = "tracks/v1"


def strip_version(topic: str) -> str:
    parts = topic.split("/")
    if (len(parts) >= 2 and parts[-2] == "tracks"
            and parts[-1][:1] == "v" and parts[-1][1:].isdigit()):
        return "/".join(parts[:-2])
    return topic


def view_key(topic: str, fmt: str) -> str:
    parts = strip_version(topic).split("/")
    if parts and parts[-1] in _FORMATS:
        parts = parts[:-1]
    base = "/".join(parts)
    stem = base if fmt == "json" else base + "/" + fmt
    return stem + "/" + _VERSION_TAIL


def dual_topic(topic: str) -> str:
    return view_key(topic, "proto")


def proto_encoding(message):
    return zenoh.Encoding.APPLICATION_PROTOBUF.with_schema(message.DESCRIPTOR.full_name)


def _assign(message, descriptor, key: str, value) -> None:
    repeated = getattr(descriptor, "is_repeated", None)
    if repeated is None:
        repeated = getattr(descriptor, "label", None) == 3  # LABEL_REPEATED
    try:
        if repeated:
            if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
                return
            getattr(message, key).extend(value)
        else:
            setattr(message, key, value)
    except (TypeError, ValueError, AttributeError):
        return


def source_track_to_message(message_class, track: dict):
    message = message_class()
    fields = message.DESCRIPTOR.fields_by_name
    for key, value in track.items():
        name = "timestamp" if key == "_ts" else "source" if key == "_src" else key
        if name not in fields or value is None:
            continue
        _assign(message, fields[name], name, value)
    return message


_NORMALIZED_TRACK_MESSAGE_DIRECT = {"callsign": "callsign", "heading_deg": "heading_deg", "vertical_rate_ms": "vertical_rate_ms", "speed_ms": "speed_ms"}


def normalized_track_message(message_class, track: dict, affiliation: str):
    message = message_class(
        timestamp=float(track.get("_ts", 0.0)),
        source=str(track.get("_src", "unknown")),
        uid=str(next((track.get(key) for key in ("icao24", "uid", "track_num", "radar_id", "mmsi") if track.get(key)), "unknown")),
        lat_deg=float(track["lat_deg"]),
        lon_deg=float(track["lon_deg"]),
        affiliation=affiliation,
    )
    direct = _NORMALIZED_TRACK_MESSAGE_DIRECT
    for target, source in direct.items():
        if source in track and track[source] is not None:
            setattr(message, target, track[source])
    if isinstance(track.get("on_ground"), bool):
        message.on_ground = track["on_ground"]
    if isinstance(track.get("emergency"), bool):
        message.emergency = track["emergency"]
    if "baro_alt_m" in track:
        message.baro_alt_m = float(track["baro_alt_m"])
    elif "alt_baro_ft" in track:
        message.baro_alt_m = float(track["alt_baro_ft"]) * 0.3048
    elif "alt_m" in track:
        message.baro_alt_m = float(track["alt_m"])
    if "geo_alt_m" in track:
        message.geo_alt_m = float(track["geo_alt_m"])
    elif "alt_geom_ft" in track:
        message.geo_alt_m = float(track["alt_geom_ft"]) * 0.3048
    if "speed_ms" not in track and "ground_speed_kts" in track:
        message.speed_ms = float(track["ground_speed_kts"]) * 0.514444
    if "heading_deg" not in track and "track_deg" in track:
        message.heading_deg = float(track["track_deg"])
    if "vertical_rate_ms" not in track and "baro_vr_fpm" in track:
        message.vertical_rate_ms = float(track["baro_vr_fpm"]) * 0.00508
    if "ias_kt" in track:
        message.airspeed_ms = float(track["ias_kt"]) * 0.514444
    for key in ("icao24", "registration", "aircraft_type", "squawk", "route", "radar_id"):
        value = track.get(key)
        if value not in (None, ""):
            message.source_metadata[key] = str(value)[:256]
    return message


def wrapped_track_message(message_class, track: dict, affiliation: str = "unknown",
                          wrapper_field: str = "track"):
    from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack

    message = message_class()
    getattr(message, wrapper_field).CopyFrom(
        normalized_track_message(NormalizedTrack, track, affiliation)
    )
    fields = message.DESCRIPTOR.fields_by_name
    for key, value in track.items():
        if key == wrapper_field or key not in fields or value is None:
            continue
        _assign(message, fields[key], key, value)
    return message


def publish_collection(session, topic: str, track: dict, message_class,
                       wrapper_field: str = "track") -> None:
    """Publish all typed views on one stable collection key (no per-object
    /{type}/{id} suffix — identity stays in the payload). Every aircraft under
    one affiliation shares this key; that's what makes it a fabric-registry-
    friendly key rather than a high-cardinality object key."""
    key = strip_version(topic)
    if key.rsplit("/", 1)[-1] in _FORMATS:
        key = key.rsplit("/", 1)[0]

    try:
        from protocols.vendors.sapient.flex335 import publish_sapient
        publish_sapient(session, key, track)
    except Exception as exc:  # noqa: BLE001
        print("sapient collection view failed for {}: {}".format(key, exc), flush=True)

    session.put(
        view_key(key, "json"),
        json.dumps(track, separators=(",", ":")).encode(),
        encoding=zenoh.Encoding.APPLICATION_JSON,
    )

    try:
        fields = message_class.DESCRIPTOR.fields_by_name
        if wrapper_field in fields and fields[wrapper_field].message_type is not None:
            message = wrapped_track_message(
                message_class, track, str(track.get("affiliation", "unknown")),
                wrapper_field=wrapper_field,
            )
        else:
            message = source_track_to_message(message_class, track)
        payload = message.SerializeToString()
    except Exception as exc:  # noqa: BLE001
        print("protobuf collection encode failed for {}: {}".format(key, exc), flush=True)
        return
    session.put(dual_topic(key), payload, encoding=proto_encoding(message))


TOPIC_ROOT = topic_root()

_SPATIAL_NM      = float(os.environ.get("FUSION_SPATIAL_NM",  "2.0"))
_MAX_AGE_S       = float(os.environ.get("FUSION_MAX_AGE_S",   "60"))
_RADAR_PREF      = os.environ.get("FUSION_RADAR_PREF", "1") != "0"

# Cross-radar handoff — PSR-only targets seen by multiple radars simultaneously
_HANDOFF_NM      = float(os.environ.get("FUSION_HANDOFF_NM",  "2.0"))  # spatial tolerance
_HANDOFF_HDG_TOL = 45.0   # heading difference tolerance in degrees

TOPIC_FUSED = "{}/air/trackfusion/fused/{}/aircraft"

# Everything this bridge publishes lives under here — used to reject our own
# output when re-subscribing by modality.
_OWN_PREFIX = "{}/air/trackfusion/".format(TOPIC_ROOT)

# Radar and ADS-B are separated by MODALITY, not by source name. The source
# segment is a wildcard because a radar names itself by SAC/SIC, so its topic
# is not knowable at startup — and two radars must both be picked up.
#
# This split is the whole point of the bridge: ASTERIX CAT-048 (radar) is the
# positional authority, CAT-021 (ADS-B relayed by a ground station) only
# enriches identity. While both published under the literal `asterix` these
# two lists were identical and every ASTERIX track was fed in as both.

# Positional authority
_RADAR_TOPICS = [
    "{}/air/*/radar/**".format(TOPIC_ROOT),
    "{}/air/*/mlat/**".format(TOPIC_ROOT),
    "{}/air/*/fused/**".format(TOPIC_ROOT),
    "{}/air/stanag_4586/telemetry/**".format(TOPIC_ROOT),
]

# Identity enrichment only
_ADSB_TOPICS = [
    "{}/air/*/adsb/**".format(TOPIC_ROOT),
]

# Fields that carry identity (we prefer ADS-B values for these)
_ID_FIELDS = ("callsign", "registration", "aircraft_type", "icao24",
              "squawk", "origin", "destination", "operator",
              "route", "rssi_db", "emitter_category_str", "on_ground")

# ADS-B fields taken as supplement only when radar cannot provide them
_ADSB_SUPPLEMENT = ("vertical_rate_ms",)

# Fields where radar is the authority (position, kinematics)
_RADAR_FIELDS = ("lat_deg", "lon_deg", "alt_m", "alt_baro_ft", "alt_3d_ft",
                 "speed_ms", "heading_deg", "range_nm", "azimuth_deg",
                 "range_nm", "sac", "sic", "track_num", "radar_id", "tod_s")


def _extrapolate_pos(lat, lon, speed_ms, heading_deg, dt_s):
    """Dead-reckon lat/lon forward by dt_s seconds. Returns (lat, lon) unchanged if no speed."""
    if lat is None or lon is None or not speed_ms:
        return lat, lon
    d  = speed_ms * dt_s
    R  = 6_371_000.0
    az = math.radians(heading_deg or 0)
    la = math.radians(lat)
    lo = math.radians(lon)
    la2 = math.asin(math.sin(la) * math.cos(d / R) +
                    math.cos(la) * math.sin(d / R) * math.cos(az))
    lo2 = lo + math.atan2(math.sin(az) * math.sin(d / R) * math.cos(la),
                          math.cos(d / R) - math.sin(la) * math.sin(la2))
    return math.degrees(la2), math.degrees(lo2)


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 3440.065   # Earth radius in NM
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _uid_of(track: dict) -> str:
    for f in ("icao24", "uid", "track_num", "radar_id", "mmsi"):
        v = track.get(f)
        if v:
            return str(v)
    return "unknown"


# ── Loose copies of an ICAO-keyed aircraft (one aircraft, one marker, whatever feeds it) ──────────
# An aircraft can reach the fabric twice: keyed by its ICAO address (icao24) and as a unit whose id or
# callsign only looks like that address. Fusion sees every source, so it announces the loose copy on
# <ORG>/air/trackfusion/suppress/twin/<uid> and the output layers hold back a track that has no icao24
# and whose uid is announced.
TWIN_FRESH_S = 120.0         # a keyed or loose track counts for this long after it was last seen
TWIN_NEAR_KM = 10.0
_HEX = re.compile(r"^(?:[A-Za-z]+[:_-])?([0-9A-Fa-f]{6})$")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def twin_topic(topic_root: str, uid: str) -> str:
    return "{}/air/trackfusion/suppress/twin/{}".format(topic_root, _UNSAFE.sub("_", str(uid)))


def _address(text) -> str | None:
    match = _HEX.match(str(text or "").strip())
    return match.group(1).lower() if match else None


def _callsign(track: dict) -> str:
    return str(track.get("callsign") or "").strip().upper()


def _km(lat1, lon1, lat2, lon2) -> float:
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


class TwinIndex:
    """Fusion side: feed every track to observe(); it returns the uids of loose copies to announce."""

    def __init__(self):
        self._keyed: dict = {}      # icao24 -> (seen, lat, lon, callsign)
        self._by_call: dict = {}    # callsign -> (seen, lat, lon, icao24)
        self._loose: dict = {}      # uid -> (seen, address read from uid/callsign, lat, lon, callsign)
        self._lock = threading.Lock()

    def observe(self, track: dict, now: float | None = None) -> list:
        now = time.time() if now is None else now
        lat, lon, uid = track.get("lat_deg"), track.get("lon_deg"), track.get("uid")
        if (track.get("_delete") or lat is None or lon is None or not uid or track.get("geometry")
                or str(uid).endswith("-TRAIL")):
            return []
        callsign = _callsign(track)
        icao = str(track.get("icao24") or "").strip().lower()
        with self._lock:
            if icao:
                self._keyed[icao] = (now, lat, lon, callsign)
                if len(callsign) >= 4:
                    self._by_call[callsign] = (now, lat, lon, icao)
                return [u for u, entry in list(self._loose.items()) if self._is_twin(entry, now)]
            self._loose[str(uid)] = (now, _address(uid) or _address(track.get("callsign")), lat, lon, callsign)
            self._forget(now)
            return [str(uid)] if self._is_twin(self._loose[str(uid)], now) else []

    def _is_twin(self, entry, now) -> bool:
        seen, address, lat, lon, callsign = entry
        if now - seen > TWIN_FRESH_S:
            return False
        keyed = self._keyed.get(address) if address else None
        if keyed and now - keyed[0] <= TWIN_FRESH_S:
            return True
        same = self._by_call.get(callsign) if len(callsign) >= 4 else None
        return bool(same and now - same[0] <= TWIN_FRESH_S and _km(lat, lon, same[1], same[2]) <= TWIN_NEAR_KM)

    def _forget(self, now) -> None:
        for table in (self._keyed, self._by_call, self._loose):
            for key in [k for k, v in table.items() if now - v[0] > 3600]:
                table.pop(key, None)


class TrackFuser:
    def __init__(self, session: "zenoh.Session", verbose: bool):
        self._session = session
        self._verbose = verbose
        self._lock    = threading.Lock()
        # uid → {track, topic, ts}
        self._radar_tracks: dict[str, dict] = {}
        self._adsb_tracks:  dict[str, dict] = {}
        # icao24 → uid in adsb_tracks
        self._adsb_by_icao:   dict[str, str] = {}
        # icao24 → uid in radar_tracks (for fast coverage check in on_adsb)
        self._radar_by_icao:  dict[str, str] = {}
        # squawk → list of adsb uids
        self._adsb_by_squawk: dict[str, list] = {}
        # PSR cross-radar handoff: uid → primary_uid (stable ID across radar boundaries)
        # Key = any radar uid; value = whichever radar uid was first to own this target.
        # When the primary ages out, the surviving secondary is promoted automatically.
        self._radar_primary: dict[str, str] = {}
        # Periodic age-out: ensures _radar_by_icao is cleaned even when radar goes
        # silent (no on_radar() calls), so ADS-B fallback kicks in automatically.
        self._twins = TwinIndex()
        self._twin_sent: dict[str, float] = {}
        self._start_age_timer()

    # ------------------------------------------------------------------
    # Ingest handlers
    # ------------------------------------------------------------------

    def on_radar(self, sample):
        topic = str(sample.key_expr)
        # A track is published in three views; the fusion model is dict-based,
        # so only the JSON view is consumed. The `**` subscription matches all
        # of them, so the others are skipped here rather than left to fail json.loads.
        if not topic.endswith("/tracks/v1"):
            return
        base = strip_version(topic)
        if base.rsplit("/", 1)[-1] in {"sapient", "proto", "raw"}:
            return
        # _RADAR_TOPICS matches `/air/*/fused/**` to pick up ASTERIX CAT-062
        # system tracks — which also matches THIS bridge's own output, so a
        # fused track would be re-ingested as a radar source and fused with
        # itself. Drop our own publications before anything else.
        if topic.startswith(_OWN_PREFIX):
            return
        try:
            track = json.loads(bytes(sample.payload).decode())
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return
        self._age_out()
        now = time.time()
        with self._lock:
            uid = _uid_of(track)
            self._radar_tracks[uid] = {"track": track, "topic": topic, "ts": now}
            icao = track.get("icao24", "").strip().lower()
            if icao:
                self._radar_by_icao[icao] = uid

            # Cross-radar handoff for PSR-only targets
            primary_uid = self._cross_radar_associate(track, uid, now)
            if primary_uid != uid:
                # Borrow the primary radar's radar_id so tak_layer produces the
                # same ATAK UID throughout the overlap and across the handoff.
                primary_entry = self._radar_tracks.get(primary_uid)
                if primary_entry and primary_entry["track"].get("radar_id"):
                    track = dict(track)
                    track["radar_id"] = primary_entry["track"]["radar_id"]
                    if self._verbose:
                        print("HANDOFF {} → {}".format(
                            uid, primary_uid), flush=True)

        self._fuse_and_publish(track, topic)

    def _start_age_timer(self):
        self._age_out()
        t = threading.Timer(_MAX_AGE_S / 2, self._start_age_timer)
        t.daemon = True
        t.start()

    # ------------------------------------------------------------------
    # Cross-radar handoff (PSR-only targets)
    # ------------------------------------------------------------------

    def _cross_radar_associate(self, track: dict, uid: str, now: float) -> str:
        """Called under self._lock.

        For PSR-only targets (no ICAO24): search all other-radar tracks for a
        spatially + kinematically consistent match.  If found, both tracks share
        the same primary uid → same radar_id in the fused output → single ATAK
        marker throughout the overlap zone and across the handoff boundary.

        Returns the stable primary uid to use for fused publication.
        """
        # Mode-S: already stable by ICAO — no cross-radar association needed
        if track.get("icao24"):
            return uid

        r_lat = track.get("lat_deg")
        r_lon = track.get("lon_deg")
        if r_lat is None or r_lon is None:
            return self._radar_primary.setdefault(uid, uid)

        r_sac = track.get("sac")
        r_sic = track.get("sic")
        r_hdg = track.get("heading_deg")

        best_d       = _HANDOFF_NM
        best_primary = None

        for other_uid, entry in self._radar_tracks.items():
            if other_uid == uid:
                continue
            other = entry["track"]
            # Same radar — skip (different tracks on the same sensor are not handoffs)
            if other.get("sac") == r_sac and other.get("sic") == r_sic:
                continue
            # Mode-S tracks have their own stable ID — don't pull them into PSR handoff
            if other.get("icao24"):
                continue
            dt = now - entry["ts"]
            if dt > _MAX_AGE_S:
                continue

            # Extrapolate the other track forward to align timestamps
            o_lat, o_lon = _extrapolate_pos(
                other.get("lat_deg"), other.get("lon_deg"),
                other.get("speed_ms", 0) or 0,
                other.get("heading_deg", 0) or 0,
                dt)
            if o_lat is None:
                continue

            d = _haversine_nm(r_lat, r_lon, o_lat, o_lon)
            if d >= best_d:
                continue

            # Heading consistency gate (skip if headings diverge > tolerance)
            o_hdg = other.get("heading_deg")
            if r_hdg is not None and o_hdg is not None:
                diff = abs(r_hdg - o_hdg) % 360
                if diff > 180:
                    diff = 360 - diff
                if diff > _HANDOFF_HDG_TOL:
                    continue

            best_d       = d
            best_primary = self._radar_primary.get(other_uid, other_uid)

        if best_primary is not None:
            self._radar_primary[uid] = best_primary
        else:
            self._radar_primary.setdefault(uid, uid)

        return self._radar_primary[uid]

    def on_any_track(self, sample):
        """Every track on the fabric, whatever its source: announce the loose copies of aircraft that
        another feed already reports by their ICAO address, so the output layers draw one marker."""
        topic = str(sample.key_expr)
        if not topic.endswith("/tracks/v1") or topic.startswith(_OWN_PREFIX):
            return
        if strip_version(topic).rsplit("/", 1)[-1] in {"sapient", "proto", "raw"}:
            return
        try:
            track = json.loads(bytes(sample.payload).decode())
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(track, dict):
            return
        now = time.time()
        for uid in self._twins.observe(track, now):
            with self._lock:
                if now - self._twin_sent.get(uid, 0) < 5.0:
                    continue
                self._twin_sent[uid] = now
            self._session.put(twin_topic(TOPIC_ROOT, uid), json.dumps({"uid": uid, "ts": now}).encode())
            if self._verbose:
                print("twin of an ICAO-keyed aircraft: {}".format(uid), flush=True)

    def on_adsb(self, sample):
        topic = str(sample.key_expr)
        # Enrichment tracks are consumed from the JSON view only — see on_radar.
        if not topic.endswith("/json"):
            return
        try:
            track = json.loads(bytes(sample.payload).decode())
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return
        self._age_out()   # clean stale radar entries before checking coverage
        radar_covers = False
        with self._lock:
            uid = _uid_of(track)
            self._adsb_tracks[uid] = {"track": track, "topic": topic, "ts": time.time()}
            icao = track.get("icao24", "").strip().lower()
            if icao:
                self._adsb_by_icao[icao] = uid
                radar_covers = icao in self._radar_by_icao
            sq = track.get("squawk", "")
            if sq and sq not in ("0000", "7500", "7600", "7700"):
                self._adsb_by_squawk.setdefault(sq, [])
                if uid not in self._adsb_by_squawk[sq]:
                    self._adsb_by_squawk[sq].append(uid)

        if not radar_covers:
            # No radar covering this aircraft — publish ADS-B track as fallback so
            # it appears in ATAK. When radar picks it up, the fused track takes over
            # seamlessly (same ICAO-based UID, same marker in ATAK).
            affiliation = "mil" if track.get("is_military") else "civ"
            pub_topic = TOPIC_FUSED.format(TOPIC_ROOT, affiliation)
            from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack
            publish_collection(self._session, pub_topic, track, NormalizedTrack)
            if self._verbose:
                ident = track.get("callsign") or track.get("icao24") or "?"
                print("ADSB fallback [no radar] {}".format(ident), flush=True)

    # ------------------------------------------------------------------
    # Fusion logic
    # ------------------------------------------------------------------

    def _fuse_and_publish(self, radar: dict, radar_topic: str):
        adsb = self._find_match(radar)
        if adsb is not None:
            fused, method = self._merge(radar, adsb)
        else:
            fused, method = dict(radar), "radar-only"

        # Matched tracks retain the ADS-B database's civil/military category;
        # tak_layer.py then applies the scenario ICAO affiliation classifier.
        # Unmatched radar-only contacts stay unknown.
        if adsb is None:
            aff_slot = "unknown"
        else:
            aff_slot = "mil" if adsb.get("is_military") else "civ"
        topic = TOPIC_FUSED.format(TOPIC_ROOT, aff_slot)
        from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack
        publish_collection(self._session, topic, fused, NormalizedTrack)
        if self._verbose:
            ident = (fused.get("callsign") or fused.get("icao24") or
                     fused.get("radar_id") or "?")
            print("FUSE [{}] {} → {}".format(method, ident,
                  "/".join(topic.split("/")[1:4])), flush=True)

    def _find_match(self, radar: dict) -> dict | None:
        """Return the best-matching ADS-B track or None."""
        now = time.time()
        with self._lock:
            # 1. ICAO exact match
            icao = radar.get("icao24", "").strip().lower()
            if icao:
                uid = self._adsb_by_icao.get(icao)
                if uid and uid in self._adsb_tracks:
                    entry = self._adsb_tracks[uid]
                    if now - entry["ts"] < _MAX_AGE_S:
                        return entry["track"]

            # 2. Squawk + altitude match
            sq = radar.get("squawk", "")
            if sq and sq not in ("0000", "7500", "7600", "7700"):
                uids = self._adsb_by_squawk.get(sq, [])
                r_alt = radar.get("alt_baro_ft")
                for uid in uids:
                    if uid not in self._adsb_tracks:
                        continue
                    entry = self._adsb_tracks[uid]
                    if now - entry["ts"] >= _MAX_AGE_S:
                        continue
                    a_alt = entry["track"].get("alt_baro_ft")
                    if r_alt and a_alt and abs(r_alt - a_alt) < 500:
                        return entry["track"]
                    elif r_alt is None and a_alt is None:
                        return entry["track"]

            # 3. Spatial proximity
            r_lat = radar.get("lat_deg")
            r_lon = radar.get("lon_deg")
            if r_lat is None or r_lon is None:
                return None
            best_d, best_t = _SPATIAL_NM, None
            for uid, entry in self._adsb_tracks.items():
                if now - entry["ts"] >= _MAX_AGE_S:
                    continue
                t = entry["track"]
                a_lat = t.get("lat_deg")
                a_lon = t.get("lon_deg")
                if a_lat is None or a_lon is None:
                    continue
                d = _haversine_nm(r_lat, r_lon, a_lat, a_lon)
                if d < best_d:
                    best_d, best_t = d, t
            if best_t is not None:
                best_t = dict(best_t)
                best_t["_fusion_method"] = "spatial-{:.2f}NM".format(best_d)
                return best_t

        return None

    def _merge(self, radar: dict, adsb: dict) -> tuple[dict, str]:
        fused  = {}
        method = adsb.get("_fusion_method", "icao-exact")

        if _RADAR_PREF:
            # Radar is authoritative for all kinematics — start from radar entirely,
            # then layer on only the identity fields from ADS-B.
            fused.update(radar)
            for k in _ID_FIELDS:
                if k in adsb:
                    fused[k] = adsb[k]
            # Supplement: take kinematic fields from ADS-B only if radar cannot
            # provide them (e.g. vertical rate — not available in CAT-48).
            for k in _ADSB_SUPPLEMENT:
                if k not in fused and k in adsb:
                    fused[k] = adsb[k]
        else:
            # ADS-B pref: start from ADS-B, overwrite kinematics with radar
            fused.update(adsb)
            for k in _RADAR_FIELDS:
                if k in radar:
                    fused[k] = radar[k]

        # Always use the fresher timestamp
        fused["_ts"]  = max(radar.get("_ts", 0), adsb.get("_ts", 0))
        fused["_src"] = "{} + {}".format(
            radar.get("_src", "radar"), adsb.get("_src", "adsb"))
        fused.pop("_fusion_method", None)
        return fused, method

    # ------------------------------------------------------------------
    # Cache maintenance
    # ------------------------------------------------------------------

    def _age_out(self):
        now = time.time()
        with self._lock:
            stale_r = [k for k, v in self._radar_tracks.items()
                       if now - v["ts"] > _MAX_AGE_S]
            stale_a = [k for k, v in self._adsb_tracks.items()
                       if now - v["ts"] > _MAX_AGE_S]
            stale_set = set(stale_r)

            for k in stale_r:
                entry = self._radar_tracks.pop(k)
                icao = entry["track"].get("icao24", "").strip().lower()
                if icao and self._radar_by_icao.get(icao) == k:
                    del self._radar_by_icao[icao]

                # Cross-radar handoff promotion:
                # If k was a primary, elect the first surviving secondary as the
                # new primary so the ATAK marker transfers cleanly.
                if self._radar_primary.get(k) == k:
                    new_primary = None
                    for other_uid, p in list(self._radar_primary.items()):
                        if p == k and other_uid not in stale_set and other_uid in self._radar_tracks:
                            new_primary = other_uid
                            break
                    if new_primary:
                        # Repoint every uid that referenced old primary → new primary
                        for uid2 in list(self._radar_primary):
                            if self._radar_primary[uid2] == k:
                                self._radar_primary[uid2] = new_primary
                        self._radar_primary[new_primary] = new_primary
                        if self._verbose:
                            print("HANDOFF promote {} → {}".format(k, new_primary), flush=True)
                self._radar_primary.pop(k, None)

            for k in stale_a:
                entry = self._adsb_tracks.pop(k)
                icao = entry["track"].get("icao24", "").strip().lower()
                self._adsb_by_icao.pop(icao, None)
                sq = entry["track"].get("squawk", "")
                if sq in self._adsb_by_squawk:
                    try:
                        self._adsb_by_squawk[sq].remove(k)
                    except ValueError:
                        pass


def run(args):
    session = open_session()
    fuser   = TrackFuser(session, args.verbose)
    subs    = []

    print("Track fusion bridge started", flush=True)
    print("  Spatial threshold: {} NM".format(_SPATIAL_NM), flush=True)
    print("  Max track age:     {} s".format(_MAX_AGE_S), flush=True)
    print("  Position source:   {}".format("radar" if _RADAR_PREF else "ADS-B"), flush=True)

    for topic in _RADAR_TOPICS:
        subs.append(subscribe(session, topic, fuser.on_radar))
        print("  SUB radar: {}".format(topic), flush=True)
    for topic in _ADSB_TOPICS:
        subs.append(subscribe(session, topic, fuser.on_adsb))
        print("  SUB adsb:  {}".format(topic), flush=True)
    for domain in ("air", "land", "sea"):
        topic = "{}/{}/**".format(TOPIC_ROOT, domain)
        subs.append(subscribe(session, topic, fuser.on_any_track))
        print("  SUB twins:  {}".format(topic), flush=True)

    print("Fusion running — Ctrl-C to stop", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for sub in subs:
            sub.undeclare()
        session.close()


def main():
    ap = argparse.ArgumentParser(description="Multi-source track fusion bridge")
    ap.add_argument("--spatial-nm", type=float,
                    default=_SPATIAL_NM,
                    help="Spatial correlation threshold in NM (default {})".format(_SPATIAL_NM))
    ap.add_argument("--max-age", type=float,
                    default=_MAX_AGE_S,
                    help="Track cache age limit in seconds (default {})".format(_MAX_AGE_S))
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
