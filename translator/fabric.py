"""translator/fabric.py: the Zenoh side of this repo, in one place: what translator/engine.py needs (session, publish, key helpers, the checks a route can
name). EFDI-Allies is self-contained, so this file carries the helpers the protocol files used to inline each for themselves; the protocol files are
now pure. engine.py, main.py and the route files are identical to EFDI-Core's and EFDI-Edge's; this file is the one that differs between repos.
Zenoh itself is optional (guarded import): decode/encode never need it."""

from __future__ import annotations

import json
import threading
import math
import os
import sys
import re
import time

try:
    import zenoh
except ImportError:
    zenoh = None


# ==========================================================================
# Inlined runtime helpers (normally EFDI's protocols/protobuf_codec.py,
# zenoh_auth.py, namespace_prefix.py) — kept in this one file so flex335.py
# has no dependency beyond the vendored sapient_msg schema and the
# generated flex335_pb2 bindings. zenoh itself is optional (guarded import
# above) — decode/encode never touch it; only the session lifecycle and
# the one Zenoh subscribe/publish path do, and those run only if you
# actually select --zenoh-raw. Simplified for a reference deployment: no
# deployment-specific credential/namespace state-file cascade, no byte
# telemetry.
# ==========================================================================


def apply_zenoh_auth(config) -> None:
    """Stub — configure your own Zenoh transport credentials here."""
    return


def topic_root() -> str:
    return os.environ.get("PARTNER_NAMESPACE_PREFIX", "EFDI")


_FORMATS = ("json", "sapient", "proto", "raw")
_VERSION_TAIL = "tracks/v1"
_LEGACY_TAIL = ("json", "sapient", "proto", "raw", "native", "tracks", "status",
                "alerts", "features", "routes", "observations")
_ID_KEYS = ("registration", "icao24", "mmsi", "uid", "callsign",
            "track_num", "track_number", "radar_id", "object_id")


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


def native_topic(topic: str) -> str:
    return view_key(topic, "raw")


def proto_encoding(message, zenoh):
    return zenoh.Encoding.APPLICATION_PROTOBUF.with_schema(message.DESCRIPTOR.full_name)


def _slug(value, fallback: str = "unknown") -> str:
    text = str(value).strip().lower() if value is not None else ""
    out = "".join(c if (c.isalnum() or c in "._-") else "-" for c in text).strip("-")
    return out[:64] or fallback


def object_type(track: dict) -> str:
    for key in ("aircraft_type", "type", "vehicle_type", "sapient_class",
                "remote_id_ua_type", "object_class", "ship_type"):
        value = track.get(key)
        if isinstance(value, str) and value.strip():
            return _slug(value)
    return "unknown"


def object_id(track: dict) -> str:
    for key in _ID_KEYS:
        value = track.get(key)
        if value not in (None, "", 0):
            return _slug(value)
    return "unknown"


def semantic_topic(prefix: str, track: dict) -> str:
    parts = [p for p in strip_version(prefix).split("/") if p != ""]
    while parts and parts[-1] in _LEGACY_TAIL:
        parts.pop()
    parts.append(object_type(track))
    parts.append(object_id(track))
    return "/".join(parts)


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


def publish_dual(session, topic: str, track: dict, message_class,
                 wrapper_field: str = "track") -> None:
    key = semantic_topic(topic, track)
    try:
        publish_sapient(session, key, track)
    except Exception as exc:  # noqa: BLE001
        print("sapient view failed for {}: {}".format(key, exc), flush=True)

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
        print("protobuf encode failed for {}: {}".format(key, exc), flush=True)
        return
    session.put(dual_topic(key), payload, encoding=proto_encoding(message, zenoh))


def publish_native(session, topic: str, payload: bytes, protocol: str,
                   profile: str = "", content_type: str = "application/octet-stream",
                   received_timestamp: float = 0.0) -> None:
    from protocols.vendors.random.proto.raw_envelope_pb2 import RawEnvelope

    try:
        envelope = RawEnvelope(
            received_timestamp=received_timestamp or time.time(),
            source=protocol,
            protocol=protocol,
            payload=bytes(payload),
            content_type=content_type,
        )
        if profile:
            envelope.profile = profile
        data = envelope.SerializeToString()
    except Exception as exc:  # noqa: BLE001
        print("native envelope failed for {}: {}".format(topic, exc), flush=True)
        return
    session.put(topic, data, encoding=proto_encoding(envelope, zenoh))


def sapient_topic(topic: str) -> str:
    """SAPIENT view of an object key (.../{id} -> .../{id}/sapient/tracks/v1).

    Named like every other view so no format is implicit — a consumer reading
    the key always knows what the bytes are — and versioned like every other
    view so a registry that requires exact key registration admits it.
    """
    return view_key(topic, "sapient")


def publish_sapient(session, topic: str, track: dict, zenoh_module=None, node_id: str = "") -> None:
    """Publish the SAPIENT view of a track. Best-effort, like the other tiers:
    a conversion failure must never take down the JSON or protobuf legs."""
    try:
        from protocols.vendors.sapient.flex335 import track_to_sapient
        message = track_to_sapient(track, node_id=node_id)
        if message is None:
            return
        payload = message.SerializeToString()
    except Exception as exc:  # noqa: BLE001 — never break the other tiers
        print("sapient encode failed for {}: {}".format(topic, exc), flush=True)
        return
    session.put(sapient_topic(topic), payload, encoding=proto_encoding(message, zenoh_module or zenoh))


# ---------------------------------------------------------------------------
# Session and subscription
# ---------------------------------------------------------------------------

ORG = os.environ.get("PARTNER_NAMESPACE", "")
TOPIC_ROOT = topic_root()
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
            json.dumps(
                {
                    "root_ca_certificate": os.path.join(_CERT_DIR, "efdi-ca-root.pem"),
                    "connect_certificate": os.path.join(_CERT_DIR, ORG + "-cert.pem"),
                    "connect_private_key": os.path.join(_CERT_DIR, ORG + "-key.pem"),
                    "enable_mtls": True,
                    "verify_name_on_connect": True,
                }
            ),
        )
    return conf


ZError = zenoh.ZError if zenoh else Exception


def open_session():
    return zenoh.open(make_config())


def subscribe(session, topic: str, callback):
    return session.declare_subscriber(topic, callback)


def payload_bytes(sample) -> bytes:
    payload = getattr(sample, "payload", sample)
    if hasattr(payload, "to_bytes"):
        return payload.to_bytes()
    return bytes(payload)


def connect(name: str):
    """A session, retried until the router is up."""
    while True:
        try:
            return open_session()
        except Exception as exc:  # noqa: BLE001
            print("{} Zenoh connect failed: {} - retry in 10s".format(name, exc), flush=True)
            time.sleep(10)


def add_version(topic: str) -> str:
    return strip_version(topic) + "/" + _VERSION_TAIL


from translator.checks import is_own_force_track, make_stages  # noqa: E402,F401  (the checks a route can name: translator/checks.py)
