#!/usr/bin/env python3
"""Aaronia AARTOS drone-tracking JSON on Zenoh -> normalized track records.

bridges/vendors/aaronia/aartos_bridge.py (this repo's relay variant) lands raw samples
republished from the upstream EFDI router, verbatim, under
``.../raw/aartos/<host>``. This translator decodes the vendor's documented
schema (Aaronia's "Drone Tracking JSON Format": Sample -> TrackState ->
trackings[]) into one canonical EFDI track record per currently-tracked
drone, and each antenna's own surveyed position into a radar/sensor-site
marker — same split as protocols/vendors/asterix/cat.py's CAT-34 handling.

Reference mirror of EFDI's own aartos_json.py translator: fully
self-contained, no dependency on EFDI's own operational plumbing
(deployment-specific namespace/auth state). Same "inlined runtime helpers"
convention as protocols/vendors/sapient/flex335.py in this repo — see that
file's own comment for why. Compile aartos_json.proto with your own
protoc/grpc_tools setup to produce aartos_json_pb2.

============================================================================
CONFIGURATION — nothing here is hardcoded to EFDI's own deployment
============================================================================
Every address, port, and topic below is read from an environment variable
with a documented default; nothing about a specific partner's network
topology is assumed. Set what your deployment needs and leave the rest:

  ZENOH_LOCAL_ENDPOINT   Where THIS pod's own Zenoh router listens.
                         Default: tcp/127.0.0.1:7448
  AARTOS_INPUT_TOPIC     Override the raw-sample subscribe topic entirely
                         if your deployment's bridge publishes somewhere
                         other than the default below. Rarely needed —
                         only set this if bridges/vendors/aaronia/aartos_bridge.py's own
                         AARTOS_ZENOH_UPSTREAM_ROOT/local topic_root()
                         don't already line up with this translator's
                         default (<topic_root>/raw/aartos/**).
  PARTNER_NAMESPACE_PREFIX
                         This pod's own topic root segment (see
                         topic_root() below). Default: "EFDI".
  EFDI_CERT_DIR, PARTNER_NAMESPACE
                         Only read if ZENOH_LOCAL_ENDPOINT starts with
                         "tls" (mTLS to your own local router) — see
                         make_config() below. Plaintext (the default)
                         ignores both.

Nothing here needs to know the AARTOS laptop's own IP/port at all — that
address only exists in bridges/vendors/aaronia/aartos_bridge.py's AARTOS_HOST/AARTOS_PORT
config (or, for a relay setup like this repo's, in whichever upstream
EFDI router's AARTOS_HOST/PORT config actually reaches that laptop). This
translator only ever talks to your own local Zenoh router.

Run:
  python3 aartos_json.py
"""

from __future__ import annotations

import json
import math
import os
import time

try:
    import zenoh
except ImportError:
    zenoh = None


# ==========================================================================
# Inlined runtime helpers (normally EFDI's protocols/gateway.py,
# protocols/track_views.py, control/namespace_prefix.py, control/zenoh_auth.py)
# — kept in this one file so aartos_json.py has no dependency beyond the
# generated aartos_json_pb2 bindings. zenoh itself is optional (guarded
# import above); only open_session()/subscribe()/session.put() touch it.
# ==========================================================================

def apply_zenoh_auth(config) -> None:
    """Stub — configure your own Zenoh transport credentials here."""
    return


def topic_root() -> str:
    return os.environ.get("PARTNER_NAMESPACE_PREFIX", "EFDI")


_FORMATS = ("json", "proto", "raw")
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


def proto_encoding(message, zenoh):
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


def publish_dual(session, topic: str, track: dict, message_class) -> None:
    session.put(
        view_key(topic, "json"),
        json.dumps(track, separators=(",", ":")).encode(),
        encoding=zenoh.Encoding.APPLICATION_JSON,
    )
    try:
        message = source_track_to_message(message_class, track)
        payload = message.SerializeToString()
    except Exception as exc:  # noqa: BLE001
        print("protobuf encode failed for {}: {}".format(topic, exc), flush=True)
        return
    session.put(dual_topic(topic), payload, encoding=proto_encoding(message, zenoh))


TOPIC_ROOT = topic_root()
ORG = os.environ.get("PARTNER_NAMESPACE", "")
HERE = os.path.dirname(os.path.abspath(__file__))
_CERT_DIR = os.environ.get("EFDI_CERT_DIR", HERE)
_ENDPOINT = os.environ.get("ZENOH_LOCAL_ENDPOINT", "tcp/127.0.0.1:7448")


def make_config() -> "zenoh.Config":
    conf = zenoh.Config()
    conf.insert_json5("mode", '"client"')
    conf.insert_json5("connect/endpoints", json.dumps([_ENDPOINT]))
    apply_zenoh_auth(conf)
    if _ENDPOINT.startswith("tls"):
        conf.insert_json5(
            "transport/link/tls",
            json.dumps({
                "root_ca_certificate": os.path.join(_CERT_DIR, "efdi-ca-root.pem"),
                "connect_certificate": os.path.join(_CERT_DIR, ORG + "-cert.pem"),
                "connect_private_key": os.path.join(_CERT_DIR, ORG + "-key.pem"),
                "enable_mtls": True,
                "verify_name_on_connect": True,
            }),
        )
    return conf


def open_session():
    return zenoh.open(make_config())


def subscribe(session, topic: str, callback):
    return session.declare_subscriber(topic, callback)


def payload_bytes(sample) -> bytes:
    payload = getattr(sample, "payload", sample)
    if hasattr(payload, "to_bytes"):
        return payload.to_bytes()
    return bytes(payload)


from protocols.vendors.random.proto.aartos_json_pb2 import AartosTrack

INPUT_TOPIC = os.environ.get("AARTOS_INPUT_TOPIC") or TOPIC_ROOT + "/raw/aartos/**"
RAW_PREFIX = TOPIC_ROOT + "/raw/aartos/"

# alertLevel (vendor's own threat classification) -> the affiliation segment
# tak_layer's _TOPIC_COT wildcards key off of on the EFDI side. A different
# partner's own C2 translation layer only needs to honor the same
# air/aartos/passive_rf/<affiliation>/uav topic shape — the affiliation values
# themselves (friendly/hostile/unknown) are the vendor's own vocabulary,
# not an EFDI-specific one, so no partner-side change should be needed here.
_AFFILIATION = {
    "friendly": "friendly",
    "warning": "hostile",
    "defend": "hostile",
    "panic": "hostile",
    "unknown": "unknown",
    "info": "unknown",
    "ignore": "unknown",
}

# categoryName values that identify the drone OPERATOR/controller position
# (RF/WiFi direction-finding of the control link) rather than the airframe
# itself — seen in AARTOS's own /dronesdb category list, alongside airframe
# types like Drone/Fixedwing/Glider. These render as a ground unit, not a
# UAV, using the same alertLevel-derived affiliation as the drone. Matched
# case-insensitively — /dronesdb lists them capitalized ("WLAN", "Remote",
# "POA") but this set stays lowercase.
_OPERATOR_CATEGORIES = {"wlan", "remote", "poa"}


def _is_operator_track(tracking: dict) -> bool:
    return str(tracking.get("categoryName") or "").strip().lower() in _OPERATOR_CATEGORIES


# Stable per-(host, object_class) identity, so a churned AARTOS trackID
# keeps the SAME uid instead of minting a fresh one. RTSA-Suite PRO
# reassigns a new trackID to the same physical drone almost every poll
# cycle; diffing raw trackIDs meant every reassignment forced a
# delete-then-recreate cycle on the receiving translation layer, which
# raced against its own rendering and could leave two or three markers
# visible for one real aircraft. Keying identity by object_class ("uav" vs
# "unit") instead means the SAME marker just keeps updating in place across
# a trackID churn — no delete, no recreate, nothing for the client to race.
# host -> object_class -> {"track_id": str, "uid": str, "last_seen": float}
_class_identity: dict[str, dict[str, dict]] = {}

# Seconds a class must be absent (using AARTOS's own sample timestamp, not
# wall-clock) before its identity is actually tombstoned. AARTOS's own
# detection is noisy enough to skip a class for one poll and pick it back up
# a second later even while the physical object never left; without this
# grace window that single-sample gap alone re-triggers the same
# delete/recreate churn the class-based identity exists to prevent.
_CLASS_GONE_GRACE_S = 5.0


def _distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters (haversine)."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# A single-antenna bearing-only fix (no real cross-fix from a second
# antenna) appears to default to reporting that antenna's own surveyed
# coordinates rather than a real triangulated point — confirmed live: a
# stationary drone's reported position repeatedly landed within a few
# meters of whichever IsoLOG site last reported a usable bearing. A
# reported drone position this close to any antenna site in the SAME
# sample is almost certainly this degenerate fallback, not a real fix —
# publishing it would visibly snap the marker onto a radar site. Skipped
# instead of relayed, so the marker holds its last real position rather
# than jumping to wherever a single antenna happens to be.
_ANTENNA_FALLBACK_RADIUS_M = 40.0

# object_class -> the exact topic its last live publish went to, kept
# alongside _class_identity. A tombstone must reach the same subscription
# the live track did on the receiving translation layer (each
# affiliation/domain combination is typically its own separate subscription
# there, as it is in EFDI's own tak_layer.py) — publishing every tombstone
# to one fixed topic meant a hostile or friendly track's delete never
# reached its own subscriber and only ever cleared an unrelated "unknown"
# one, leaving expired hostile/friendly markers stuck until their stale
# timer ran out.
_last_topic: dict[str, dict[str, str]] = {}


def _velocity(tracking: dict) -> tuple[float | None, float | None]:
    """(speed_ms, heading_deg) from AARTOS's ENU (xyz)velocity, or (None, None)."""
    if not tracking.get("velocityValid"):
        return None, None
    east = tracking.get("xvelocity")
    north = tracking.get("yvelocity")
    if east is None or north is None:
        return None, None
    speed = math.hypot(east, north)
    heading = math.degrees(math.atan2(east, north)) % 360.0
    return round(speed, 3), round(heading, 2)


def tracking_to_track(tracking: dict, ref_ts: float) -> dict | None:
    """Map one AARTOS Tracking entry onto the fabric's canonical track dict.

    Position comes straight from the vendor's own lat/lon (already
    triangulated or projected by RTSA-Suite PRO) — no re-projection needed.
    """
    if not tracking.get("positionValid"):
        return None
    lat, lon = tracking.get("latitude"), tracking.get("longitude")
    if lat is None or lon is None or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None

    track_id = tracking.get("trackID")
    alert = str(tracking.get("alertLevel") or "unknown").lower()
    track = {
        "_ts": ref_ts,
        "_src": "AARTOS",
        "uid": "aartos-{}".format(track_id),
        "lat_deg": round(lat, 7),
        "lon_deg": round(lon, 7),
        "callsign": tracking.get("droneName") or tracking.get("categoryName") or "AARTOS-{}".format(track_id),
        "object_class": "unit" if _is_operator_track(tracking) else "uav",
        "aartos_category": tracking.get("categoryName"),
        "aartos_alert_level": alert,
        "aartos_probability": tracking.get("probability"),
        "aartos_zone_ids": tracking.get("zoneIDs") or None,
    }
    elevation = tracking.get("elevation")
    if elevation is not None:
        track["geo_alt_m"] = round(elevation, 2)
    speed, heading = _velocity(tracking)
    if speed is not None:
        track["speed_ms"] = speed
        track["heading_deg"] = heading
    # predxpos/predypos are local ENU offsets in meters (same family as
    # xpos/ypos/zpos, all 0 for a stationary reference), NOT degrees — a
    # prior version of this decoder mislabeled them as
    # aartos_predicted_lat_deg/lon_deg and published them as if they were
    # real coordinates. Left out entirely rather than mistranslated:
    # projecting them into real lat/lon would need the antenna's own
    # azimuth/heading, which this decoder does not currently derive.
    return track


def topic_for_track(track: dict) -> str:
    """Semantic prefix (domain/source/modality/affiliation/entity) — see
    docs/13-topic-taxonomy.md on the EFDI side this mirrors.

    modality is `passive_rf`: AARTOS/IsoLOG antennas are RF direction-finders,
    never active radar.
    """
    affiliation = _AFFILIATION.get(track.get("aartos_alert_level", "unknown"), "unknown")
    # An operator/controller position is a person standing on the ground, not
    # an airframe — route it onto the land/**/{aff}/unit/** wildcard instead
    # of the air/**/{aff}/uav/** one every other AARTOS track uses (matches
    # EFDI's own tak_layer.py's _TOPIC_COT entries).
    if track.get("object_class") == "unit":
        return "{}/land/aartos/passive_rf/{}/unit".format(TOPIC_ROOT, affiliation)
    return "{}/air/aartos/passive_rf/{}/uav".format(TOPIC_ROOT, affiliation)


def _key_segment(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value) or "_"


def _site_key(antenna_id) -> str:
    return "aartos-{}".format(_key_segment(str(antenna_id)))


# Each antenna in a Sample carries its own surveyed position — publish it as
# a radar/sensor-site marker on the exact topic shape a C2 translation layer
# expects for a passive RF direction-finder ("land/<sensor_id>/radar/
# neutral/radar" — see protocols/vendors/asterix/cat.py's own CAT-34 site
# publisher for the same field names). Bare JSON, no protobuf view — there
# is no per-vendor schema for this and a translation layer reading it
# should never require one.
def antenna_to_site(antenna: dict, ref_ts: float) -> dict | None:
    lat, lon = antenna.get("latitude"), antenna.get("longitude")
    if lat is None or lon is None or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None
    antenna_id = antenna.get("antennaID")
    if antenna_id is None:
        return None
    site = {
        "_ts": ref_ts,
        "_src": "AARTOS",
        "sensor_id": _site_key(antenna_id),
        "sensor_name": antenna.get("antennaName") or "AARTOS",
        "lat_deg": round(lat, 7),
        "lon_deg": round(lon, 7),
        # IsoLOG antennas are RF direction-finders — they listen, they never
        # transmit. A translation layer distinguishing passive vs emitting
        # radar icons should key off this flag, not the sensor's identity.
        "passive": True,
    }
    elevation = antenna.get("elevation")
    if elevation is not None:
        site["geo_alt_m"] = round(elevation, 2)
    return site


def site_topic(site: dict) -> str:
    return "{}/land/{}/radar/neutral/radar".format(TOPIC_ROOT, site["sensor_id"])


def run() -> None:
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("AARTOS translator Zenoh connect failed: {} — retry in 10s".format(exc), flush=True)
            time.sleep(10)

    def on_sample(sample) -> None:
        try:
            payload = json.loads(payload_bytes(sample).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        key = str(sample.key_expr)
        host = key[len(RAW_PREFIX):] if key.startswith(RAW_PREFIX) else "unknown"
        class_identity = _class_identity.setdefault(host, {})

        ref_ts = payload.get("startTime") or time.time()
        data = payload.get("data") or {}
        trackings = data.get("trackings") or []
        now_classes: set[str] = set()

        antenna_positions: list[tuple[float, float]] = []
        for antenna in data.get("antennas") or []:
            site = antenna_to_site(antenna, ref_ts)
            if site is None:
                continue
            antenna_positions.append((site["lat_deg"], site["lon_deg"]))
            session.put(site_topic(site), json.dumps(site).encode(), encoding="application/json")

        last_topic = _last_topic.setdefault(host, {})

        for tracking in trackings:
            track_id = tracking.get("trackID")
            if track_id is None:
                continue
            if not tracking.get("trackValid", True):
                continue
            track = tracking_to_track(tracking, ref_ts)
            if track is None:
                continue
            cls = track.get("object_class") or "uav"
            tid_str = str(track_id)
            lat, lon = track.get("lat_deg"), track.get("lon_deg")
            if lat is not None and lon is not None and any(
                    _distance_m(lat, lon, alat, alon) < _ANTENNA_FALLBACK_RADIUS_M
                    for alat, alon in antenna_positions):
                # Degenerate single-antenna fallback fix — keep the
                # identity alive (same bookkeeping a normal update would
                # do) so a filtered sample never tombstones it, but don't
                # publish this position.
                ident = class_identity.get(cls)
                if ident is None:
                    ident = {"track_id": tid_str, "uid": "aartos-{}-{}".format(host, tid_str)}
                    class_identity[cls] = ident
                ident["last_seen"] = ref_ts
                ident["track_id"] = tid_str
                now_classes.add(cls)
                continue
            ident = class_identity.get(cls)
            if ident is not None:
                # Same class already has a stable identity — reuse its uid
                # even if the raw trackID just churned to a new value, so
                # the marker keeps updating in place instead of being
                # deleted and recreated.
                uid = ident["uid"]
                ident["track_id"] = tid_str
            else:
                uid = "aartos-{}-{}".format(host, tid_str)
                ident = {"track_id": tid_str, "uid": uid}
                class_identity[cls] = ident
            ident["last_seen"] = ref_ts
            track["uid"] = uid
            topic = topic_for_track(track)
            publish_dual(session, topic, track, AartosTrack)
            last_topic[cls] = topic
            now_classes.add(cls)

        # Tombstone a class's stable identity only after it has been absent
        # for a full grace window, not the instant one sample is missing it.
        # AARTOS's own detection is noisy enough that a single poll can
        # briefly report zero trackings for a class that is still genuinely
        # present — tombstoning on that first miss just recreated the exact
        # delete/recreate churn this identity scheme exists to avoid, only
        # now triggered by a one-sample detection gap instead of a trackID
        # change. Must go to the SAME topic the identity's live publishes
        # used — a translation layer typically holds one separate
        # subscription per affiliation/domain (EFDI's own tak_layer.py
        # does), so a tombstone sent anywhere else (e.g. a fixed
        # "unknown/uav" regardless of the track's real affiliation) never
        # reaches the subscriber that actually rendered the marker, and it
        # never gets cleared.
        for cls in list(class_identity):
            if cls in now_classes:
                continue
            ident = class_identity[cls]
            if ref_ts - ident.get("last_seen", 0) < _CLASS_GONE_GRACE_S:
                continue
            class_identity.pop(cls)
            tombstone = {
                "uid": ident["uid"],
                "_ts": time.time(),
                "_delete": True,
            }
            # An identity that only ever matched the antenna-fallback filter
            # (never published a real position) has no last_topic entry —
            # the fallback below must still route by domain (unit -> land,
            # everything else -> air), not always assume "air/uav".
            default_topic = "{}/land/aartos/passive_rf/unknown/unit".format(TOPIC_ROOT) if cls == "unit" \
                else "{}/air/aartos/passive_rf/unknown/uav".format(TOPIC_ROOT)
            topic = last_topic.pop(cls, default_topic)
            session.put(topic, json.dumps(tombstone).encode(), encoding="application/json")

    subscriber = subscribe(session, INPUT_TOPIC, on_sample)
    print("AARTOS translator: {} -> {}/air/aartos/passive_rf/*/uav".format(INPUT_TOPIC, TOPIC_ROOT), flush=True)
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        pass
    finally:
        subscriber.undeclare()
        session.close()


if __name__ == "__main__":
    run()
