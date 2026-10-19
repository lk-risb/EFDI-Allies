#!/usr/bin/env python3
"""Raw NATO NFFI XML on Zenoh -> normalized friendly-force track records.

Subscribes to complete NFFI XML documents already published on this pod's
own Zenoh router (by a partner's bridge, or a relay like this repo's
bridges/vendors/tak/tak_bridge.py upstream feed). This module owns no source socket,
endpoint, or vendor-specific connection logic.

NFFI is the Friendly Force Tracking exchange used by ADatP-36 / STANAG 5527.
STANAG 4677 is a separate dismounted-soldier interoperability family; one of
its profiles can use an NFFI transport, but this generic NFFI translator does
not claim to decode the STANAG 4677 JDSSDM profile.

Targets the real STANAG 5527 / NFFI 1.4 schema (namespace
urn:nato:fft:protocols:nffi14, root NFFIMessage/track*) — see the parent
EFDI project's docs/references/nffi/NFFI.md for the source and how it was
confirmed; this file is a straight port of that repo's protocols/random/
nffi.py, not an independent re-verification.

Reference mirror of EFDI's own nffi.py translator: fully self-contained, no
dependency on EFDI's own operational plumbing (deployment-specific
namespace/auth state). Same "inlined runtime helpers" convention as
protocols/vendors/aartos/aartos_json.py and protocols/vendors/sapient/
flex335.py in this repo — see aartos_json.py's own comment for why. Compile
nffi.proto with your own protoc/grpc_tools setup to produce nffi_pb2.

============================================================================
CONFIGURATION — nothing here is hardcoded to EFDI's own deployment
============================================================================
Every address, port, and topic below is read from an environment variable
with a documented default; nothing about a specific partner's network
topology is assumed. Set what your deployment needs and leave the rest:

  ZENOH_LOCAL_ENDPOINT   Where THIS pod's own Zenoh router listens.
                         Default: tcp/127.0.0.1:7448
  NFFI_INPUT_TOPIC       Override the raw-XML subscribe topic entirely if
                         your deployment's bridge publishes somewhere other
                         than the default below.
  PARTNER_NAMESPACE_PREFIX
                         This pod's own topic root segment (see
                         topic_root() below). Default: "EFDI".
  EFDI_CERT_DIR, PARTNER_NAMESPACE
                         Only read if ZENOH_LOCAL_ENDPOINT starts with
                         "tls" (mTLS to your own local router) — see
                         make_config() below. Plaintext (the default)
                         ignores both.

Run:
  python3 nffi.py
"""

from __future__ import annotations

import json
import os
import re
import time

import defusedxml.ElementTree as ET

try:
    import zenoh
except ImportError:
    zenoh = None


# ==========================================================================
# Inlined runtime helpers (normally EFDI's protocols/gateway.py,
# protocols/track_views.py, control/namespace_prefix.py, control/zenoh_auth.py)
# — kept in this one file so nffi.py has no dependency beyond the generated
# nffi_pb2 bindings. zenoh itself is optional (guarded import above); only
# open_session()/subscribe()/session.put() touch it. Identical to
# aartos_json.py's own copy of this block — see that file's comment for why
# it's duplicated per vendor file instead of shared.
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


from protocols.vendors.random.proto.nffi_pb2 import NffiTrack

MAX_NFFI_XML = 10_000_000
INPUT_TOPIC = os.environ.get("NFFI_INPUT_TOPIC") or TOPIC_ROOT + "/raw/nffi/**"

# APP-6(A)/2525B SIDC position 3 (0-based index 2) is the Battle Dimension.
# NFFI itself is domain-agnostic — identificationData/unitSymbol is documented
# as a general APP-6(A) SIDC, not a land-only code — so the output topic's
# domain segment is derived from that character instead of being assumed.
# See the parent EFDI project's docs/references/nffi/NFFI.md for sourcing.
_SIDC_BATTLE_DIMENSION_INDEX = 2
_DOMAIN_BY_BATTLE_DIMENSION = {
    "P": "space",
    "A": "air",
    "G": "land",
    "S": "sea",
    "U": "sea",   # subsurface: no distinct topic domain, sea covers it
    "F": "land",  # special operations forces: ground-based by convention
}
_DEFAULT_DOMAIN = "land"  # unitSymbol absent or an unrecognized/unknown ('X') dimension

OUTPUT_TOPICS = {
    domain: "{}/{}/nato/c2/friendly/unit".format(TOPIC_ROOT, domain)
    for domain in ("space", "air", "land", "sea")
}


def _output_topic(unit_symbol) -> str:
    domain = _DEFAULT_DOMAIN
    if unit_symbol and len(unit_symbol) > _SIDC_BATTLE_DIMENSION_INDEX:
        domain = _DOMAIN_BY_BATTLE_DIMENSION.get(
            unit_symbol[_SIDC_BATTLE_DIMENSION_INDEX].upper(), _DEFAULT_DOMAIN
        )
    return OUTPUT_TOPICS[domain]


# Symbol Modifier: Echelon/Size, SIDC positions 11-12 (0-based index 10:12).
# Source: MIL-STD-2525B Appendix B SIDC field breakdown, as implemented by
# Carmenta Engine (a GIS vendor whose product decodes this exact standard) —
# https://docs.carmenta.com/pages/milstd2525b_sidc_appendix_b.html. Not
# independently cross-checked against the DoD's own MIL-STD-2525B/APP-6A PDF
# text — same single-vendor-source caution as noted in the parent EFDI
# project's docs/references/nffi/NFFI.md. The two placeholder forms
# ("--" = not displayed, "**" seen in wildcard/unspecified SIDCs) and any
# other unrecognized code are left undecoded.
_SIDC_ECHELON_INDEX = slice(10, 12)
_ECHELON_BY_SIDC_CODE = {
    "-A": "Team/Crew",
    "-B": "Squad",
    "-C": "Section",
    "-D": "Platoon/Detachment",
    "-E": "Company/Battery/Troop",
    "-F": "Battalion/Squadron",
    "-G": "Regiment/Group",
    "-H": "Brigade",
    "-I": "Division",
    "-J": "Corps/MEF",
    "-K": "Army",
    "-L": "Army Group/Front",
    "-M": "Region",
}


def _echelon(unit_symbol) -> str | None:
    if not unit_symbol:
        return None
    return _ECHELON_BY_SIDC_CODE.get(unit_symbol[_SIDC_ECHELON_INDEX])

# The real STANAG 5527 / NFFI 1.4 namespace, per the primary NC3A-authored
# XSD — see the parent EFDI project's docs/references/nffi/NFFI.md.
_NFFI_NS = "urn:nato:fft:protocols:nffi14"


# ---------------------------------------------------------------------------
# NFFI XML parser
# ---------------------------------------------------------------------------

def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(elem, tag):
    """Find a direct child by local tag name, whatever the NFFI namespace (1.3 or 1.4) or none."""
    for e in elem:
        if _local(e.tag) == tag:
            return e
    return None


def own_force_track_system() -> str:
    """The source system of this pod's force tracks (nffi_layer.py): "EFDI-" and the pod's namespace, cut to the 30 characters NFFI takes."""
    tag = re.sub(r"[^A-Z0-9]+", "-", (ORG.strip("/") or TOPIC_ROOT).upper()).strip("-")
    return ("EFDI-" + tag).rstrip("-")[:30] if tag else "EFDI"


def is_own_force_track(track: dict) -> bool:
    """True for a decoded track that this pod itself sent to SitaWare (its own system and subsystem TAK) and SitaWare sends back; another
    pod's tracks, or any other system's, are kept."""
    return (str(track.get("source_system") or "").upper(), str(track.get("source_subsystem") or "").upper()) == (own_force_track_system(), "TAK")


def _child_text(elem, tag) -> str | None:
    e = _child(elem, tag)
    if e is not None and e.text and e.text.strip():
        return e.text.strip()
    return None


def _first_attr(elems, name: str) -> str | None:
    """First non-empty value of `name` across `elems`, in order."""
    for elem in elems:
        if elem is None:
            continue
        value = elem.get(name)
        if value:
            return value
    return None


def _parse_track(track_elem) -> dict | None:
    """Decode one NFFI 1.4 <track> element (trackType) into a track dict.

    Structure per the schema: positionalData (mandatory: trackSource,
    dateTime, coordinates, optional bearing/speed/reliability/inclination),
    identificationData (optional: unitSymbol, unitShortName), operStatusData
    (optional: footprint/strength/statusCode/alert/remarks). detailData is a
    security-only extension point in this edition and carries no payload.

    Every section also independently carries secPolicyName/secClassification/
    secCategory attributes — NFFI's own flattening of the same confidentiality
    -label vocabulary (PolicyIdentifier/Classification/Category) STANAG 4778's
    Metadata Binding schema defines for NATO Core Metadata generally. Checked
    positionalData (always present) first, then identificationData, then
    operStatusData, per attribute independently.
    """
    positional = _child(track_elem, "positionalData")
    if positional is None:
        return None

    coordinates = _child(positional, "coordinates")
    if coordinates is None:
        return None
    lat = _child_text(coordinates, "latitude")
    lon = _child_text(coordinates, "longitude")
    if lat is None or lon is None:
        return None
    try:
        lat_f, lon_f = float(lat), float(lon)
    except ValueError:
        return None

    # trackSource (sourceSystem.system/.subsystem + transponderId) is the
    # schema's own "unambiguous identification of data source" — the stable
    # per-device identity. dateTime is deliberately NOT folded into uid: the
    # schema pairs it with trackSource only to dedupe identical retransmitted
    # records, and every uid using it would create a new "track" per update.
    system = subsystem = transponder_id = None
    track_source = _child(positional, "trackSource")
    if track_source is not None:
        source_system = _child(track_source, "sourceSystem")
        if source_system is not None:
            system = _child_text(source_system, "system")
            subsystem = _child_text(source_system, "subsystem")
        transponder_id = _child_text(track_source, "transponderId")

    identification = _child(track_elem, "identificationData")
    unit_symbol = unit_short_name = None
    if identification is not None:
        unit_symbol = _child_text(identification, "unitSymbol")
        unit_short_name = _child_text(identification, "unitShortName")

    uid_parts = [p for p in (system, subsystem, transponder_id) if p]
    stable_id = "-".join(uid_parts) if uid_parts else (unit_short_name or "unknown")

    track = {
        "_ts":  time.time(),
        "_src": "nffi",
        "uid":  "NFFI-" + stable_id,
        "sensor_id": stable_id,
        "callsign": unit_short_name or stable_id,
        "lat_deg": round(lat_f, 6),
        "lon_deg": round(lon_f, 6),
        # NFFI 1.4 carries no affiliation field at all — a Friendly Force
        # Tracking exchange is friendly-force-only by definition, the same
        # reasoning stanag.py applies to PPLI (see that file's own comment).
        "affiliation": "friendly",
        "nffi_affiliation": "FRIEND",
        "source_system": system,
        "source_subsystem": subsystem,
        "transponder_id": transponder_id,
    }

    altitude = _child_text(coordinates, "altitude")
    if altitude is not None:
        try:
            track["geo_alt_m"] = round(float(altitude), 1)  # schema unit: metres MSL
        except ValueError:
            pass

    bearing = _child_text(positional, "bearing")
    if bearing is not None:
        try:
            track["heading_deg"] = round(float(bearing), 1)
        except ValueError:
            pass

    speed = _child_text(positional, "speed")
    if speed is not None:
        try:
            track["speed_ms"] = round(float(speed) / 3.6, 2)  # schema unit: km/h
        except ValueError:
            pass

    date_time = _child_text(positional, "dateTime")
    if date_time:
        track["nffi_date_time"] = date_time  # schema format: YYYYMMDDhhmmss

    if unit_symbol:
        track["unit_type"] = unit_symbol  # raw 15-char APP-6(A) SIDC
        echelon = _echelon(unit_symbol)
        if echelon:
            track["nffi_echelon"] = echelon

    oper_status = _child(track_elem, "operStatusData")
    if oper_status is not None:
        alert = _child_text(oper_status, "alert")
        if alert is not None:
            track["emergency"] = alert.strip().lower() == "true"
        strength = _child_text(oper_status, "strength")
        if strength is not None:
            try:
                track["nffi_strength"] = int(strength)
            except ValueError:
                pass
        status_code = _child_text(oper_status, "statusCode")
        if status_code:
            track["nffi_status"] = status_code

    sections = (positional, identification, oper_status)
    policy = _first_attr(sections, "secPolicyName")
    if policy:
        track["nffi_sec_policy"] = policy
    classification = _first_attr(sections, "secClassification")
    if classification:
        track["nffi_sec_classification"] = classification
        # Generic keys tak_layer.py (CoT "access") and sitaware_layer.py
        # (NVG root "classification") both read — any source protocol that
        # decodes classification data sets these, not just NFFI.
        track["classification"] = classification
    category = _first_attr(sections, "secCategory")
    if category:
        track["nffi_sec_category"] = category
        track["classification_caveat"] = category  # -> CoT "caveat"

    return track


def parse_nffi(xml_bytes: bytes) -> list[dict]:
    """Parse an NFFI 1.4 XML document (NFFIMessage/track*); return track dicts."""
    try:
        root = ET.fromstring(xml_bytes)
    except (ET.ParseError, ValueError) as exc:
        # defusedxml raises DefusedXmlException (a ValueError subclass, not
        # ET.ParseError) on entity-expansion/external-reference attacks.
        print("NFFI XML parse error:", exc, flush=True)
        return []

    track_elems = [e for e in root if _local(e.tag) == "track"]
    if not track_elems and _local(root.tag) == "track":
        track_elems = [root]

    tracks = []
    for track_elem in track_elems:
        parsed = _parse_track(track_elem)
        if parsed is not None:
            tracks.append(parsed)
    return tracks


def make_handler(session, verbose: bool = False, parse=None, label: str = "NFFI", domain_of=None):
    """Zenoh callback for raw documents. ffi.py reuses this with its own `parse`, `label` and `domain_of`."""
    parse = parse or parse_nffi
    domain_of = domain_of or _output_topic

    def on_sample(sample) -> None:
        xml_bytes = payload_bytes(sample)
        if not xml_bytes or len(xml_bytes) > MAX_NFFI_XML:
            if verbose:
                print("NFFI ignored invalid payload size from", sample.key_expr, flush=True)
            return
        for track in parse(xml_bytes):
            if is_own_force_track(track):       # a TAK user of this pod that SitaWare sends back
                continue
            topic = domain_of(track.get("unit_type"))
            publish_dual(session, topic, track, NffiTrack)
            if verbose:
                print(
                    "{} {} lat={} lon={}".format(
                        label,
                        track["callsign"],
                        track["lat_deg"],
                        track["lon_deg"],
                    ),
                    flush=True,
                )

    return on_sample


def run() -> None:
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("NFFI translator Zenoh connect failed: {} — retry in 10s".format(exc), flush=True)
            time.sleep(10)

    subscriber = subscribe(session, INPUT_TOPIC, make_handler(session, verbose=False))
    print("NFFI raw Zenoh input:", INPUT_TOPIC, flush=True)
    print(
        "NFFI normalized output (domain-routed by unitSymbol battle dimension):",
        ", ".join(OUTPUT_TOPICS.values()),
        flush=True,
    )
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
