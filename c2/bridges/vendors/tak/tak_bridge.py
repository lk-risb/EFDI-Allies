#!/usr/bin/env python3
"""TAK CoT ingress → Zenoh.

This bridge is the reverse side of the CoT output path: it consumes
Cursor-on-Target XML from a TAK-visible TCP feed, normalizes the event into the
same JSON track model used by the rest of the EFDI fabric, and republishes it to
Zenoh.

The bridge is intentionally conservative:
- it publishes the raw CoT XML on a raw topic for future decoders
- it republishes a normalized JSON track when the event carries a point
- it tags the record as TAK ingress so the CoT output layer can avoid echoing it
  straight back into the same TAK connection

The CoT feed is assumed to be line- or stream-delimited XML over a TAK Server
TCP connection or a forwarded TAK-visible socket.  If the feed is absent, the
bridge reconnects and the downstream Zenoh-native bridges keep operating from
their own direct sources.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import os
import socket
import ssl
import threading
import time
import xml.etree.ElementTree as ET
from namespace_prefix import topic_root
from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack

import zenoh
from protocols.vendors.random.data_stats import record_in
from protocols.vendors.random import edge_raw
from protocols.vendors.random.gateway import open_session, payload_bytes
from protocols.vendors.random.proto.raw_envelope_pb2 import RawEnvelope
from protocols.vendors.random.track_views import publish_dual
from protocols.vendors.tak import cot
from protocols.vendors.tak.cot import (_child, _describe_detail, _is_fabric_reflection, _local_name, _parse_event_xml, _parse_time, _text,  # noqa: F401
                                       _to_float, _affiliation_from_cot, _entity_from_cot)

ORG = os.environ.get("PARTNER_NAMESPACE", "")
TOPIC_ROOT = topic_root()
HERE = os.path.dirname(os.path.abspath(__file__))

_TAK_SOURCE = os.environ.get("TAK_COT_SOURCE", "tak").strip() or "tak"
_TAK_PROTOCOL = os.environ.get("TAK_COT_PROTOCOL", "cot").strip() or "cot"
_TAK_DEFAULT_DOMAIN = os.environ.get("TAK_COT_DEFAULT_DOMAIN", "air").strip() or "air"
_TAK_DEFAULT_ENTITY = os.environ.get("TAK_COT_DEFAULT_ENTITY", "uav").strip() or "uav"
_RECONNECT_S = float(os.environ.get("TAK_COT_RECONNECT_S", "10"))
_READ_CHUNK = int(os.environ.get("TAK_COT_READ_CHUNK", "65536"))
_RAW_TOPIC = "{}/raw/tak/cot".format(TOPIC_ROOT)






















def _domain_from_cot(cot_type: str) -> str:
    return cot._domain_from_cot(cot_type, _TAK_DEFAULT_DOMAIN)


def _normalize_event(event: ET.Element) -> tuple[str, dict[str, object]] | None:
    record = cot.normalize(event, _TAK_SOURCE, "tak_server", _TAK_DEFAULT_DOMAIN)
    return None if record is None else (_topic_for_record(record), record)


_ROW_SUFFIX = "-" + os.environ["TAK_ROW"] if os.environ.get("TAK_ROW") else ""   # one stats file per TAK server row (admin_control)


def _overlay_topic() -> str:
    """Where a TAK user's drawing goes: land/unknown/overlay, as a SitaWare drawing (nvg.hints_for). Never _topic_for_record: u-d-f
    would read as an air track ("f" in the domain place)."""
    h = cot.OVERLAY_HINTS
    return "{}/{}/{}/{}/{}/{}".format(TOPIC_ROOT, h["domain"], _TAK_SOURCE, _TAK_PROTOCOL, h["affiliation"], h["entity"])


def _ingest_drawing(session, elem, server_tags, known, known_lock, verbose: bool = False) -> None:
    """A TAK drawing-tool shape is published as an overlay track (SitaWare draws it; TakEchoGuard keeps it out of the same TAK) and
    repeated like a position until its CoT stale time; a TAK delete of it retracts it everywhere."""
    from protocols.vendors.random.track_views import semantic_topic, view_key
    shape = cot.drawing(elem, _TAK_SOURCE, "tak_server")
    if shape is not None:
        shape["_tak_server"] = server_tags
        topic = _overlay_topic()
        with known_lock:
            known[str(shape["uid"])] = (topic, shape, time.time())
            _save_drawings(known)
        publish_dual(session, topic, shape, NormalizedTrack, zenoh)
        if verbose:
            print("TAK DRAWING {} uid={} {}".format(topic, shape["uid"], shape["geometry"]["type"]), flush=True)
        return
    gone = cot.deleted_uid(elem)
    if not gone:
        return
    with known_lock:
        held = known.get(gone)
        if held is None or not held[1].get("geometry"):
            return                                   # only drawings are retracted here: a position expires by its stale time
        known.pop(gone, None)
        _save_drawings(known)                    # at once: a restart in the next 30 s must not bring a deleted drawing back
    topic, shape, _ = held
    session.put(view_key(semantic_topic(topic, shape), "json"),
                json.dumps({"uid": shape["uid"], "_delete": True, "_ts": time.time(), "_src": shape.get("_src")}).encode())
    if verbose:
        print("TAK DRAWING DELETED uid={}".format(gone), flush=True)


def _server_tags(cert_der: bytes | None, host: str) -> list[str]:
    """Which TAK Server a TAK-ingress track came from (`_tak_server`): the dialled host and, with TLS, its certificate (the same from
    every gateway whatever address it dials). No port: the in and out legs of one server may use different ports and TLS settings
    (TAK_INGEST_PORT/TAK_INGEST_TLS), and two servers on one host are then treated as one (never relayed to each other: the safe
    side). Hashed: the tag rides in the JSON view."""
    tags = [hashlib.sha256("host:{}".format(str(host).lower()).encode()).hexdigest()[:16]]
    if cert_der:
        tags.append(hashlib.sha256(cert_der).hexdigest()[:16])
    return tags


class TakEchoGuard:
    """Which TAK-ingress tracks may go out on one TAK connection. A TAK user is relayed to the OTHER TAK servers, never back to its own:
    a track is the own server's when its `_tak_server` tags share one with this connection (its dialled hosts, and its certificate
    `sender.peer_fingerprint` once known), a uid once seen from the own server is never sent back (federated servers carry the same
    user), and a foreign user waits HOLD_S first so its federated twin can show up as ours. Untagged, or TLS before the handshake
    (own certificate unknown) = not sent (the old rule)."""

    HOLD_S = 5.0
    MAX_UIDS = 50000

    def __init__(self, sender, hosts, tls: bool):
        self._sender = sender
        self._tls = tls
        self._hosts = {t for h, _ in hosts for t in _server_tags(None, h)}
        self._own_uids: set[str] = set()
        self._first: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, track: dict, now: float | None = None) -> bool:
        if track.get("_ingress") != "tak_server":
            return True
        fingerprint = getattr(self._sender, "peer_fingerprint", None)
        own = self._hosts | ({fingerprint[:16]} if fingerprint else set())
        tags = track.get("_tak_server")
        tags = set(tags) if isinstance(tags, list) else set()
        uid = str(track.get("uid") or "")
        now = time.time() if now is None else now
        with self._lock:
            if len(self._first) > self.MAX_UIDS or len(self._own_uids) > self.MAX_UIDS:
                self._first.clear()
                self._own_uids.clear()
            if tags & own:
                self._own_uids.add(uid)
                return False
            if not tags or (self._tls and not fingerprint) or uid in self._own_uids:
                return False
            return now - self._first.setdefault(uid, now) >= self.HOLD_S


def _topic_for_record(record: dict[str, object]) -> str:
    cot_type = str(record.get("cot_type") or "")
    domain = _domain_from_cot(cot_type)
    affiliation = _affiliation_from_cot(cot_type)
    entity = _entity_from_cot(domain, cot_type, record.get("cot_detail", {}) if isinstance(record.get("cot_detail"), dict) else {})
    return "{}/{}/{}/{}/{}/{}".format(
        TOPIC_ROOT, domain, _TAK_SOURCE, _TAK_PROTOCOL, affiliation, entity
    )


_EMERGENCY_TYPES = {"b-a-o-tbl": "911 ALERT", "b-a-o-pan": "RING THE BELL", "b-a-o-opn": "IN CONTACT", "b-a-o-c": "TROOPS IN CONTACT",
                    "b-a-g": "GEOFENCE BREACH"}


def _emergency(event: ET.Element) -> tuple[str, str | None] | None:
    """(client uid, emergency text) of a TAK emergency frame, text None when it cancels one; None for any other frame. TAK sends an
    emergency as its own b-a-o-... event next to the client's position, linked to the client by a p-p link (or a uid ending -9-1-1)."""
    cot_type = _text(event.get("type")) or ""
    detail = _child(event, "detail")
    marker = _child(detail, "emergency")
    if not cot_type.startswith(("b-a-o", "b-a-g")) and marker is None:
        return None
    uid = ""
    if detail is not None:
        for link in detail:
            if _local_name(link.tag) == "link" and link.get("relation") == "p-p" and link.get("uid"):
                uid = link.get("uid") or ""
    uid = uid or re.sub(r"-9-1-1$", "", _text(event.get("uid")) or "")
    if not uid:
        return None
    if cot_type == "b-a-o-can" or (marker is not None and (marker.get("cancel") or "").lower() == "true"):
        return uid, None
    text = (marker.get("type") if marker is not None else "") or _EMERGENCY_TYPES.get(cot_type) or ""
    return (uid, _text(text, 48) or "ALERT") if (marker is not None or cot_type in _EMERGENCY_TYPES) else None






def _connect(
    host: str,
    port: int,
    tls: bool,
    certfile: str | None,
    keyfile: str | None,
    cafile: str | None,
    server_name: str | None = None,
) -> socket.socket:
    raw = socket.create_connection((host, port), timeout=30)
    raw.settimeout(60.0)
    # Detect a silently-dropped TAK peer (a NetBird tunnel dying mid-stream)
    # instead of blocking on recv() forever against a half-open socket.
    try:
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, name):
                raw.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
        if hasattr(socket, "TCP_USER_TIMEOUT"):
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 20000)
    except OSError:
        pass
    if not tls:
        return raw
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=cafile)
    ctx.check_hostname = True
    if certfile and keyfile:
        ctx.load_cert_chain(certfile, keyfile)
    return ctx.wrap_socket(raw, server_hostname=server_name or host)


def _raw_topic_message(xml: str) -> bytes:
    return xml.encode("utf-8", errors="replace")


def _extract_events(buffer: list[str]) -> list[str]:
    """Extract complete CoT <event> frames from a rolling text buffer."""

    text = buffer[0]
    frames: list[str] = []
    while True:
        start = text.find("<event")
        if start < 0:
            buffer[0] = text[-64:]
            return frames
        end = text.find("</event>", start)
        if end < 0:
            buffer[0] = text[start:]
            return frames
        frames.append(text[start:end + len("</event>")])
        text = text[end + len("</event>"):]
        buffer[0] = text


_REPUBLISH_S = float(os.environ.get("TAK_INGEST_REPUBLISH_S", "30"))
_DEFAULT_STALE_S = 300.0


# TAK Server never sends a stored drawing again, so the drawings this input heard are kept in a file and read back at start: a restart
# (an update) otherwise forgot every TAK drawing until its author sent it again (2026-12-16). Positions are not kept: TAK repeats them.
_DRAWING_STATE = os.environ.get("TAK_DRAWING_STATE") or os.path.join(
    os.environ.get("POD_STATE_DIR") or "/tmp",
    "tak-ingest-drawings{}.json".format("-" + os.environ["TAK_ROW"] if os.environ.get("TAK_ROW") else ""))


def _save_drawings(known: dict, path: str = "") -> None:
    """Write the remembered drawings (entries with a geometry) atomically, readable by the service group only."""
    path = path or _DRAWING_STATE
    rows = [[uid, topic, record, received] for uid, (topic, record, received) in known.items() if record.get("geometry")]
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(rows, handle)
        os.replace(tmp, path)
    except OSError as exc:
        print("TAK drawing state not saved: {}".format(exc), flush=True)


def _load_drawings(known: dict, now: float, path: str = "") -> int:
    """Put the saved drawings that are not stale yet back into `known`; a missing or broken file is an empty one."""
    try:
        with open(path or _DRAWING_STATE, encoding="utf-8") as handle:
            rows = json.load(handle)
    except (OSError, ValueError):
        return 0
    count = 0
    for row in rows if isinstance(rows, list) else []:
        try:
            uid, topic, record, received = row
            alive = isinstance(record, dict) and record.get("geometry") and received + float(record.get("stale_s") or 0) > now
        except (TypeError, ValueError):
            continue
        if alive:
            known[str(uid)] = (str(topic), record, float(received))
            count += 1
    return count


def _due_republish(known: dict, now: float) -> list:
    """(topic, record) of every remembered client position that is not stale yet, as a fresh sample: TAK sends a position only every
    few minutes, and the layers (and the NFFI feed) expire what they have not seen for a short while, so what TAK last said is
    repeated until its own stale time. known is uid -> (topic, record, received at); a spent entry is dropped."""
    out = []
    for uid in list(known):
        topic, record, received = known[uid]
        left = received + float(record.get("stale_s") or _DEFAULT_STALE_S) - now
        if left <= 0:
            known.pop(uid, None)
            continue
        out.append((topic, dict(record, _ts=now, stale_s=left)))
    return out


def run(args) -> None:
    hosts = [h for h in args.host if h]
    if not hosts:
        env_hosts = [
            os.environ.get("TAK_HOST", "").strip(),
            os.environ.get("TAK_HOST_FALLBACK", "").strip(),
        ]
        hosts = [h for h in env_hosts if h]
    if not hosts:
        raise SystemExit("Set TAK_HOST or pass one or more --host values")
    if args.tls and not args.ca:
        raise SystemExit("--ca / TAK_CA is required when --tls is specified")

    # Unlike aartos_bridge.py's own open_session() call, this had no retry —
    # any transient Zenoh hiccup (router restart, brief network blip) raised
    # an uncaught exception here and killed the whole process, with nothing
    # to bring it back except the next external health-check sweep. Real
    # outage observed: a brief zenoh-admin container bounce left this bridge
    # dead for several minutes while every other bridge's own retry loop
    # rode it out and kept running.
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("TAK bridge Zenoh connect failed: {} — retry in {}s".format(exc, _RECONNECT_S), flush=True)
            time.sleep(_RECONNECT_S)
    raw_pub = session.declare_publisher(_RAW_TOPIC)

    print("TAK CoT ingress bridge started", flush=True)
    print("  Hosts  : {}".format(", ".join("{}:{}".format(h, args.port) for h in hosts)), flush=True)
    print("  TLS    : {}".format("on" if args.tls else "off"), flush=True)
    print("  Raw    : {}".format(_RAW_TOPIC), flush=True)

    known: dict = {}                   # uid -> (topic, record, received at), repeated until the CoT's own stale time
    known_lock = threading.Lock()
    loaded = _load_drawings(known, time.time())
    if loaded:
        print("TAK drawings read back from {}: {}".format(_DRAWING_STATE, loaded), flush=True)
    emergencies: dict = {}             # client uid -> its open emergency, until TAK cancels it

    def republish():
        while True:
            time.sleep(_REPUBLISH_S)
            with known_lock:
                due = _due_republish(known, time.time())
                _save_drawings(known)
            for topic, record in due:
                try:
                    publish_dual(session, topic, record, NormalizedTrack, zenoh)
                except Exception as exc:
                    print("TAK republish failed: {}".format(exc), flush=True)
    threading.Thread(target=republish, daemon=True).start()

    idx = 0
    while True:
        host = hosts[idx % len(hosts)]
        idx += 1
        sock = None
        try:
            sock = _connect(
                host,
                args.port,
                args.tls,
                args.cert,
                args.key,
                args.ca,
                args.tls_server_name,
            )
            mode = "mTLS" if args.tls else "TCP"
            server_tags = _server_tags(sock.getpeercert(binary_form=True) if args.tls else None, host)
            print("TAK {} connected → {}:{}".format(mode, host, args.port), flush=True)
            text_buffer = [""]
            while True:
                chunk = sock.recv(_READ_CHUNK)
                if not chunk:
                    break
                record_in("c2-tak-pull-tak_bridge" + _ROW_SUFFIX, len(chunk))
                text_buffer[0] += chunk.decode("utf-8", errors="replace")
                for xml in _extract_events(text_buffer):
                    elem = _parse_event_xml(xml)
                    if elem is None:
                        continue
                    if _local_name(elem.tag) != "event":
                        continue
                    raw_pub.put(_raw_topic_message(xml), encoding=zenoh.Encoding.APPLICATION_OCTET_STREAM)
                    alarm = _emergency(elem)
                    if alarm is not None:
                        client, text = alarm
                        if text:
                            emergencies[client] = text
                        else:
                            emergencies.pop(client, None)
                        with known_lock:
                            held = known.get(client)
                            if held is not None:                 # show it now, not at the client's next position
                                topic, record, received = held
                                record = {k: v for k, v in record.items() if k != "emergency_str"}
                                if text:
                                    record["emergency_str"] = text
                                known[client] = (topic, record, received)
                                publish_dual(session, topic, dict(record, _ts=time.time()), NormalizedTrack, zenoh)
                    normalized = _normalize_event(elem)
                    if normalized is not None and str(normalized[1].get("uid")) in emergencies:
                        normalized[1]["emergency_str"] = emergencies[str(normalized[1].get("uid"))]
                    if normalized is not None:
                        topic, record = normalized
                        record["_tak_server"] = server_tags     # the out leg to this same server must not send it back (TakEchoGuard)
                        with known_lock:
                            known[str(record.get("uid"))] = (topic, record, time.time())
                        publish_dual(session, topic, record, NormalizedTrack, zenoh)
                        if args.verbose:
                            print("TAK PUB {} uid={} type={}".format(
                                topic, record.get("uid"), record.get("cot_type", "")), flush=True)
                    else:
                        _ingest_drawing(session, elem, server_tags, known, known_lock, args.verbose)
                    elem.clear()
        except KeyboardInterrupt:
            break
        except Exception as exc:
            print("TAK ingest error on {}:{} — {} — retry in {}s".format(
                host, args.port, exc, _RECONNECT_S), flush=True)
            time.sleep(_RECONNECT_S)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass

    raw_pub.undeclare()
    session.close()


# ---- outbound: Zenoh -> TAK Server (CoT out) ----
import argparse as _argparse  # noqa: F401  (main_out parser)
import signal
import zenoh.ext
from datetime import timedelta
from protocols.vendors.random.sapient_fallback import SapientFallback
from protocols.vendors.random.gateway import subscribe
from protocols.vendors.random.tak_transport import TcpSender, RECONNECT_S
from protocols.vendors.random import release_rules, track_hook
from protocols.vendors.random.fusion import MarkerMemory, TwinSuppressions
from protocols.vendors.random.latency_report import StageReporter, sample_age_s as _latency_sample_age
try:
    from layers.vendors.tak import radar_marker
except ImportError:
    import radar_marker
from layers.vendors.tak.tak_layer import (
    COT_STALE_S, LAND_STALE_S, _DR_MIN_MS, _DR_TICK_S, _NON_JSON_VIEWS, _RADAR_COT_TYPE, _TOPIC_COT,
    _course, _delete_point_cot, _extrapolate_pos, _is_adsb_surface_vehicle, _is_ground_station,
    _is_unfused_sensor_track, _radar_cot_type, _radar_status, _radar_status_lock, _speed_ms,
    _terminal_view, _track_stale_s, _uid, shape_cots, track_to_cot,
)

# (Re)connect catch-up + mid-session gap-healing for this layer's subscriptions.
# A network blip or this process's own restart (SIGTERM'd on every supervisor/
# config-apply cycle) previously meant whatever was published while this
# process was down or reconnecting was gone for good — the mechanism behind
# "WinTAK map looks sparse after a restart". 300s covers every _TOPIC_COT
# stale_s value except the 3600s weather-station one; a longer window would
# mostly replay tracks the handlers' own staleness logic immediately discards.
_TRACK_HISTORY = zenoh.ext.HistoryConfig(detect_late_publishers=True, max_age=300.0)
_TRACK_RECOVERY = zenoh.ext.RecoveryConfig(periodic_queries=timedelta(seconds=10))


# Module-level stores — initialised once, shared across all handler threads
_dr_lock     = threading.Lock()
_dr_store:   dict[str, dict] = {}
_drawn_uids: set = set()      # uids sent as drawing-tool shapes (u-d-f), whose delete must name that type
# A trail line belongs to its marker (uid + _TRAIL): when the marker is withdrawn or stops being reported the
# line must go too. ATAK/WinTAK never expire drawing-tool shapes by their stale time, so the layer does it.
_marker_memory = MarkerMemory()   # a marker does not flip back to unknown when an undeclared copy arrives
_twins = TwinSuppressions()   # loose copies of ICAO-keyed aircraft that track fusion asked us to hold back
_TRAIL_SUFFIX = "-TRAIL"
_TRAIL_ORPHAN_S = float(os.environ.get("TAK_TRAIL_ORPHAN_S", "180"))
_marker_seen: dict[str, float] = {}      # uid -> when a marker (not a trail) was last sent
_trail_sent: dict[str, float] = {}       # trail uid -> when it was last sent
# The trail table survives a restart: a layer that forgot its trails could never retract the lines it had
# already drawn, and they stayed on the clients for good.
_TRAIL_STATE = os.environ.get("TAK_TRAIL_STATE") or os.path.join(os.environ.get("POD_STATE_DIR") or "/tmp", "tak-layer-trails.json")
_TRAIL_STATE_EVERY_S = 30.0
_trail_saved_at = 0.0

def _load_trail_state() -> None:
    try:
        with open(_TRAIL_STATE, encoding="utf-8") as handle:
            saved = json.load(handle)
        for uid, sent in saved.items():
            _trail_sent.setdefault(str(uid), float(sent))
            _drawn_uids.add(str(uid))
    except (OSError, ValueError, AttributeError):
        pass                                # no file yet, or an unreadable one: start empty


def _save_trail_state(now: float) -> None:
    global _trail_saved_at
    if now - _trail_saved_at < _TRAIL_STATE_EVERY_S:
        return
    _trail_saved_at = now
    try:
        temporary = _TRAIL_STATE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(dict(_trail_sent), handle)
        os.replace(temporary, _TRAIL_STATE)
    except OSError:
        pass


def _retract_orphan_trails(sender, now: float) -> None:
    """Delete the trail line of every marker that has not been sent for _TRAIL_ORPHAN_S (it was withdrawn
    without a tombstone, for instance by a bridge restart) and forget markers unseen for an hour."""
    for trail_uid, sent in list(_trail_sent.items()):
        parent = trail_uid[:-len(_TRAIL_SUFFIX)]
        if now - max(_marker_seen.get(parent, 0.0), sent if parent not in _marker_seen else 0.0) > _TRAIL_ORPHAN_S:
            sender.send(_delete_point_cot(trail_uid, now, "u-d-f"))
            _trail_sent.pop(trail_uid, None)
            _drawn_uids.discard(trail_uid)
    for uid in [u for u, seen in _marker_seen.items() if now - seen > 3600]:
        _marker_seen.pop(uid, None)
    _save_trail_state(now)


def _start_dr_thread(sender):
    """Background thread: dead-reckon contacts that haven't sent a real update."""
    _load_trail_state()

    def _loop():
        while True:
            time.sleep(_DR_TICK_S)
            now = time.time()
            _retract_orphan_trails(sender, now)
            with _dr_lock:
                items = list(_dr_store.items())
            for uid, st in items:
                age    = now - st["base_ts"]
                max_dr = st["stale_s"] * 0.85
                if age < _DR_TICK_S or age > max_dr:
                    continue
                spd = _speed_ms(st["track"])
                if spd < _DR_MIN_MS:
                    continue
                hdg  = _course(st["track"])
                blat = st["base_lat"]
                blon = st["base_lon"]
                if blat is None or blon is None:
                    continue
                elat, elon = _extrapolate_pos(blat, blon, spd, hdg, age)
                et = dict(st["track"])
                et["lat_deg"] = elat
                et["lon_deg"] = elon
                et["_ts"]     = now
                et["_extrap"] = True
                xml = track_to_cot(et, st["cot_type"], stale_s=_DR_TICK_S * 3)
                if xml:
                    sender.send(xml)
    threading.Thread(target=_loop, daemon=True).start()


_LATENCY = StageReporter(os.environ.get("TAK_LATENCY_NAME") or "tak_layer")      # started in main(); published to <root>/_meta/latency/tak_layer for the console's Latency panel


def make_handler(cot_type_or_fn, sender, verbose: bool, stale_s: float = COT_STALE_S):
    def handler(sample):
        # An object published via publish_dual appears in several views
        # (sapient/json/proto) and the topic wildcards match all of them; CoT is
        # built from the flat JSON, so the non-JSON views are skipped rather
        # than left to fail json.loads.
        #
        # Skip by DENYING the redundant views, not by requiring "/json": several
        # bridges (weather, ADS-B, dronuradaras) publish a single flat JSON
        # sample on a bare topic with no view suffix at all. Requiring "/json"
        # silently discarded every one of them, so TAK stayed empty while the
        # SitaWare feed — which has no such filter — showed them all.
        if _terminal_view(str(sample.key_expr)) in _NON_JSON_VIEWS:
            return
        try:
            track = json.loads(bytes(sample.payload).decode())
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return
        # Raw sensor sources and ADS-B relay sources must pass through
        # fusion (compose/protocols/fusion.py) before reaching ATAK.  Exception:
        # anything arriving on an air/fused/** topic was already processed by
        # fusion and must be allowed through — this includes ADS-B fallback
        # tracks that fusion publishes when no radar is covering that aircraft.
        src = track.get("_src", "")
        key = str(sample.key_expr)
        if not release_rules.allowed(track, "tak"):
            return                                  # the console says this source may not go to TAK (protocols/vendors/random/release_rules.py)
        track = track_hook.apply("TAK", track)       # the partner's own changes (TAK_OUT_HOOK), None keeps it off TAK
        if track is None:
            return
        # TAK Server connections are bidirectional. Never send a TAK-ingress
        # track straight back into its own server; other TAK servers and SitaWare
        # (via the NVG layer) still receive it (TakEchoGuard).
        if track.get("_ingress") == "tak_server" and getattr(sender, "drop_tak_ingress", False):
            guard = getattr(sender, "echo_guard", None)
            if guard is None or not guard.allow(track):
                return
        if src == "dronuradaras.lt" and track.get("_delete"):
            uid = _uid(track)
            xml = track_to_cot(track, "a-n-G-E-S", stale_s=1.0)
            if xml is not None:
                sender.send(xml)
            with _dr_lock:
                _dr_store.pop(uid, None)
            if verbose:
                print("CoT expired offline sensor {}".format(uid), flush=True)
            return
        # Generic tombstone: any OTHER vendor's plain {"uid", "_delete": true}
        # (e.g. aartos_json.py's per-track tombstones) — this was previously
        # silently dropped since only the dronuradaras.lt case above was
        # handled, leaving expired markers to linger for a full stale_s
        # instead of disappearing immediately.
        if track.get("_delete"):
            uid = _uid(track)
            sender.send(_delete_point_cot(uid, track.get("_ts"), "u-d-f" if uid in _drawn_uids or uid.endswith(_TRAIL_SUFFIX) else "a-u-G"))
            _drawn_uids.discard(uid)
            with _dr_lock:
                _dr_store.pop(uid, None)            # or dead reckoning would send the deleted marker again
            _marker_seen.pop(uid, None)
            if uid + _TRAIL_SUFFIX in _trail_sent:  # the trail goes with its marker
                sender.send(_delete_point_cot(uid + _TRAIL_SUFFIX, track.get("_ts"), "u-d-f"))
                _trail_sent.pop(uid + _TRAIL_SUFFIX, None)
                _drawn_uids.discard(uid + _TRAIL_SUFFIX)
            if verbose:
                print("CoT deleted {}".format(uid), flush=True)
            return
        if _is_unfused_sensor_track(track, key):
            return
        if _twins.is_civil_copy(track, key):
            return                                  # the same aircraft is military by another feed: one marker, not civil
        if _twins.is_suppressed(track):
            uid = _uid(track)                       # the same aircraft is already drawn from its ICAO key
            sender.send(_delete_point_cot(uid, track.get("_ts")))
            with _dr_lock:
                _dr_store.pop(uid, None)
            return
        also = _twins.also_reported_by(track)
        if also:
            track["also_reported_by"] = also        # another source reported this target and was merged into it: say so on the marker
            fused = _twins.fused_position(track)
            if fused:
                track.update(fused)                 # drawn at the copies' combined position (weighted by their errors), not the kept copy's own
        # ATC towers / ground vehicles show up in ADS-B with "TWR", "GND" etc.
        # Reclassify as neutral ground radar/radio station instead of aircraft.
        if _is_adsb_surface_vehicle(track):
            cot_type = "a-n-G-E-V"
            stale_s_used = LAND_STALE_S
        elif _is_ground_station(track):
            cot_type     = _RADAR_COT_TYPE
            stale_s_used = LAND_STALE_S
        else:
            cot_type     = cot_type_or_fn(track) if callable(cot_type_or_fn) else cot_type_or_fn
            stale_s_used = _track_stale_s(track, stale_s)
        cot_type = _marker_memory.settle(_uid(track), cot_type)

        # Broadcasting an emergency/status GeoChat alert to every connected
        # TAK client is a separate concern from translating this track to
        # CoT — see layers/tak_alert_layer.py, which subscribes to the same
        # tracks independently and owns that entirely.
        events = shape_cots(track, cot_type, stale_s=stale_s_used)
        if not events:
            return
        for xml in events:
            sender.send(xml)
        sent_uid = _uid(track)
        if 'type="u-d-f"' in events[0][:400]:
            _drawn_uids.add(sent_uid)
        if sent_uid.endswith(_TRAIL_SUFFIX):
            _trail_sent[sent_uid] = time.time()
        else:
            _marker_seen[sent_uid] = time.time()

        # Update dead-reckoning state (skip extrapolated updates to prevent feedback).
        # Also skip AARTOS entirely: its own reported speed/heading come from
        # the same weak-GDOP triangulation already known to jitter position by
        # hundreds of meters between samples, so DR's straight-line projection
        # just confidently amplifies that noise into a fabricated trajectory
        # between real (also noisy) fixes instead of smoothing anything.
        uid = _uid(track)
        lat = track.get("lat_deg")
        lon = track.get("lon_deg")
        now = float(track.get("_ts", time.time()))
        if lat is not None and lon is not None and not track.get("_extrap") \
                and track.get("_src") != "AARTOS":
            with _dr_lock:
                _dr_store[uid] = {
                    "track":    track,
                    "cot_type": cot_type,
                    "stale_s":  stale_s_used,
                    "base_ts":  now,
                    "base_lat": lat,
                    "base_lon": lon,
                }

        if verbose:
            cs = track.get("callsign") or track.get("registration") or track.get("mmsi") or "?"
            print("CoT {} {} uid={} src={}".format(cot_type, cs, uid, track.get("_src", "?")), flush=True)

    def measured(sample):
        # In-layer latency: how old the sample already was when this handler got it (router stamp to now), and how long the handler took to send it.
        started = time.time()
        age = _latency_sample_age(sample, started)
        if age is not None:
            _LATENCY.observe("input-age", age, started)
        handler(sample)
        _LATENCY.observe("handle", time.time() - started, started)
    return SapientFallback(measured)


RADAR_BEAM_HZ = float(os.environ.get("TAK_RADAR_BEAM_HZ", "5") or 5)        # how often the beam entity is refreshed in TAK; no fabric traffic
RADAR_KEEPALIVE_S = float(os.environ.get("TAK_RADAR_KEEPALIVE_S", "60") or 60)   # a silent radar's site marker is sent again this often
_radar_markers = radar_marker.RadarMarkers()


def _radar_beam_cot(status: dict, azimuth: float, rotation: float, civil: bool):
    """The beam as its own entity (different UID), so the site marker keeps its permanent 360-degree coverage ring at the same time."""
    beam = dict(status, sweep_azimuth_deg=azimuth, _ts=time.time())
    beam["sensor_id"] = "BEAM-" + str(status.get("sensor_id", "RADAR"))
    beam["sensor_name"] = (status.get("sensor_name") or "RADAR") + " BEAM"
    return track_to_cot(beam, _radar_cot_type(status, civil), stale_s=max(rotation * 0.6, 1.0))


def _radar_ticker(sender, civil_keys: set) -> None:
    """What the layer adds for display, on its own clock: the rotating beam (computed from the radar's north marker and rotation period) and
    the keepalive of a silent radar's site marker. The decoder publishes neither."""
    period, last_keepalive = 1.0 / max(RADAR_BEAM_HZ, 0.1), 0.0
    while True:
        time.sleep(period)
        try:
            for status, azimuth, rotation in _radar_markers.beams():
                xml = _radar_beam_cot(status, azimuth, rotation, radar_marker.radar_key(status) in civil_keys)
                if xml:
                    sender.send(xml)
            if time.time() - last_keepalive >= 1.0:
                last_keepalive = time.time()
                for status in _radar_markers.due(RADAR_KEEPALIVE_S):
                    xml = track_to_cot(status, _radar_cot_type(status, radar_marker.radar_key(status) in civil_keys), stale_s=LAND_STALE_S * 2)
                    if xml:
                        sender.send(xml)
        except Exception as exc:  # noqa: BLE001 — a display extra must never stop the layer
            print("radar beam/keepalive error: {}".format(exc), flush=True)


def make_radar_status_handler(sender, verbose: bool, ticker: bool = True):
    """Handler for CAT-34 radar sensor status topics.
    Stores status for AIR stat card enrichment and forwards a CoT radar-site marker. With `ticker` it also starts the layer's own clock for
    the beam and the marker keepalive (off in tests that only look at the marker)."""
    civil_keys: set = set()
    if ticker:
        threading.Thread(target=_radar_ticker, args=(sender, civil_keys), name="radar-beam", daemon=True).start()

    def handler(sample):
        # CAT-34 status also ships in several views; consume the flat JSON only
        # (bare-topic publishers have no view suffix — see make_handler).
        if _terminal_view(str(sample.key_expr)) in _NON_JSON_VIEWS:
            return
        try:
            track = json.loads(bytes(sample.payload).decode())
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return
        civil = "/radar/neutral/radar" in str(sample.key_expr)
        sac = track.get("sac"); sic = track.get("sic")
        track = _radar_markers.update(track)          # online_since, speed/course of a moving site; beam timing kept for the ticker
        if sac is not None:
            key = "{}-{}".format(sac, sic if sic is not None else 0)
            (civil_keys.add if civil else civil_keys.discard)(key)
            if track.get("msg_type") in (None, "north_marker"):
                with _radar_status_lock:
                    _radar_status[key] = track
        if track.get("lat_deg") is None or track.get("lon_deg") is None:
            return   # no site marker, ring or beam: the gateway withholds a radar's position unless the admin console shows it on C2
        if track.get("msg_type") not in (None, "north_marker"):
            return   # a sector crossing only re-synchronises the beam
        # Full status: site marker with permanent 360° coverage ring
        xml = track_to_cot(track, _radar_cot_type(track, civil), stale_s=LAND_STALE_S * 2)
        if xml:
            sender.send(xml)
        if verbose:
            print("CoT {} {}  psr={} ssr={} mds={}".format(
                _radar_cot_type(track, civil), track.get("sensor_name", "RADAR"),
                track.get("psr_status", "-"), track.get("ssr_status", "-"),
                track.get("mds_status", "-")), flush=True)
    return handler


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

# CoT that an EFDI-Edge router relayed raw (EDGE_RAW_ROOTS): checked by edge_raw and sent on over THIS bridge's TAK session, the bytes unchanged.
_EDGE_LOG_EVERY_S = 30.0


class EdgeCounters:
    def __init__(self):
        self.forwarded = 0
        self.refused = 0
        self.rate_limited = 0
        self.last_log = 0.0


def make_edge_handler(root: str, sender, bucket, counters: EdgeCounters, verbose: bool):
    def on_sample(sample):
        try:
            data = RawEnvelope.FromString(payload_bytes(sample)).payload
        except Exception:                                  # a message that is not a RawEnvelope is not ours
            return
        if edge_raw.classify(data) != "cot":
            return
        if not bucket.allow():
            counters.rate_limited += 1
            return
        try:
            xml = edge_raw.check_cot(data)
        except edge_raw.EdgeRawError as exc:
            counters.refused += 1
            now = time.monotonic()
            if verbose or now - counters.last_log > _EDGE_LOG_EVERY_S:
                counters.last_log = now
                print("refused CoT from {}: {} ({} refused, {} rate-limited so far)".format(
                    root, exc, counters.refused, counters.rate_limited), flush=True)
            return
        sender.send(xml)                                   # the received bytes, unchanged
        counters.forwarded += 1
        if verbose:
            print("CoT from {} -> TAK ({} bytes)".format(root, len(xml)), flush=True)
    return on_sample


def run_out(args):
    hosts = [(h, args.port) for h in args.host]
    tls = getattr(args, "tls", False)
    if tls and not getattr(args, "ca", None):
        raise SystemExit("--ca / TAK_CA is required when --tls is specified")
    sender = TcpSender(hosts,
                       tls=tls,
                       certfile=getattr(args, "cert", None),
                       keyfile=getattr(args, "key", None),
                       cafile=getattr(args, "ca", None),
                       server_name=getattr(args, "tls_server_name", None))
    mode = "TLS mTLS" if tls else "TCP plaintext"
    if not tls:
        print("WARNING: sending CoT to TAK Server over plaintext TCP. Port 8087 is the anonymous input: no TLS and no "
              "client certificate. Use --tls on port 8089.", flush=True)
    print("CoT → {} candidates: {} (TAK Server, first reachable wins)".format(
        mode, ", ".join("{}:{}".format(h, p) for h, p in hosts)), flush=True)

    # No retry here previously — a transient Zenoh hiccup (router restart,
    # brief network blip) raised uncaught and killed the whole process, with
    # nothing to bring it back except the next external health-check sweep.
    # Real outage observed: a brief zenoh-admin container bounce left
    # tak_bridge.py (this file's ingress counterpart) dead for several
    # minutes from exactly this gap while other bridges' own retry loops
    # rode it out.
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("tak_layer Zenoh connect failed: {} — retry in {}s".format(exc, RECONNECT_S), flush=True)
            time.sleep(RECONNECT_S)
    from protocols.vendors.random.feed_lease import FeedLease, gate_for_sender, target_id
    sender.gate = gate_for_sender(FeedLease(session, TOPIC_ROOT, target_id("tak", hosts), TOPIC_ROOT.rsplit("/", 1)[-1]).start(), sender, "tak")
    sender.echo_guard = TakEchoGuard(sender, hosts, tls)
    _start_dr_thread(sender)
    _LATENCY.start(session)
    subs = []
    twin_key = "{}/air/trackfusion/suppress/twin/*".format(TOPIC_ROOT)
    subs.append(subscribe(session, twin_key, _twins.on_sample))
    print("SUB {} → [duplicate suppression from track fusion]".format(twin_key), flush=True)
    subs.append(subscribe(session, "{}/air/trackfusion/suppress/civil/*".format(TOPIC_ROOT), _twins.on_military))
    for suffix, (cot_type, stale_s) in _TOPIC_COT.items():
        key = "{}/{}".format(TOPIC_ROOT, suffix)
        fn = cot_type.__name__ if callable(cot_type) else str(cot_type)
        subs.append(subscribe(session,
            key, make_handler(cot_type, sender, args.verbose, stale_s=stale_s),
            history=_TRACK_HISTORY, recovery=_TRACK_RECOVERY))
        print("SUB {} → {} stale={}s".format(key, fn, stale_s), flush=True)

    # Radar sensor site status (CAT-34) — updates _radar_status dict + renders CoT marker
    # The source segment is a wildcard: a radar names itself by SAC/SIC, so its
    # topic is only known once a record has been decoded.
    radar_key = "{}/land/*/radar/*/radar/**".format(TOPIC_ROOT)
    subs.append(subscribe(session, radar_key,
                make_radar_status_handler(sender, args.verbose),
                history=_TRACK_HISTORY, recovery=_TRACK_RECOVERY))
    print("SUB {} → [radar sensor sites]".format(radar_key), flush=True)

    # CoT that edge routers relayed raw: only the routers listed in EDGE_RAW_ROOTS, each rate limited. Nothing is accepted when the list is empty.
    edge_counters = EdgeCounters()
    for root in edge_raw.parse_roots(os.environ.get("EDGE_RAW_ROOTS", "")):
        key = "{}/raw/udp/ingress".format(root)
        rate = float(os.environ.get("EDGE_RAW_RATE_PER_S", "200"))
        subs.append(subscribe(session, key, make_edge_handler(root, sender, edge_raw.TokenBucket(rate), edge_counters, args.verbose)))
        print("SUB {} -> edge CoT to TAK (max {}/s)".format(key, rate), flush=True)

    # The subscribers run on Zenoh's threads; this thread exists only to hold
    # the process open. It used to do that by waking once a second to sleep
    # again — 86400 no-op wakeups a day, and worse, nothing was watching for
    # the signal that actually ends this process. Python's default SIGTERM
    # disposition kills the interpreter with no traceback and no log line,
    # which is why every one of these exits looked like an unexplained
    # disappearance. Block until told to stop, and say who told us.
    stop = threading.Event()

    def _on_signal(signum, _frame):
        print("shutting down on {}".format(signal.Signals(signum).name), flush=True)
        stop.set()

    for _sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(_sig, _on_signal)
        except (OSError, ValueError):
            pass  # not the main thread, or the platform lacks this signal

    print("Bridge running — Ctrl-C to stop", flush=True)
    try:
        stop.wait()
    except KeyboardInterrupt:
        print("shutting down on KeyboardInterrupt", flush=True)
    finally:
        for sub in subs:
            sub.undeclare()
        session.close()
        sender.close()


def main_out(argv=None):
    ap = argparse.ArgumentParser(description="Zenoh tracks → TAK Server / ATAK CoT bridge")
    ap.add_argument("--host", action="append", default=None,
                    help="TAK Server host — repeatable (e.g. --host <lan-ip> --host <netbird-ip>) "
                         "to try multiple network paths; falls back to TAK_HOST/TAK_HOST_FALLBACK/"
                         "TAK_HOST_TAILSCALE env or 127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("TAK_PORT", "8089")),
                    help="TAK Server port (default: 8089, the mTLS streaming port — the "
                         "anonymous 8087 input is not distributed to 8089 subscribers)")
    ap.add_argument("--tls", action="store_true",
                    default=os.environ.get("TAK_TLS", "") == "1",
                    help="Enable mutual TLS — Option B, port 8089 (requires --cert, --key, --ca)")
    ap.add_argument("--cert", default=os.environ.get("TAK_CERT"),
                    help="Client certificate PEM (mTLS Option B)")
    ap.add_argument("--key", default=os.environ.get("TAK_KEY"),
                    help="Client private key PEM (mTLS Option B)")
    ap.add_argument("--ca", default=os.environ.get("TAK_CA"),
                    help="CA certificate PEM (mTLS Option B)")
    ap.add_argument("--tls-server-name", default=os.environ.get("TAK_TLS_SERVER_NAME"),
                    help="DNS SAN expected in the TAK server certificate; defaults to the dial host")
    ap.add_argument("--verbose", "-v", action="store_true",
                    help="Print each CoT message sent")
    args = ap.parse_args(argv)
    if not args.host:
        args.host = [
            host
            for host in (
                os.environ.get("TAK_HOST", "").strip(),
                os.environ.get("TAK_HOST_FALLBACK", "").strip(),
                os.environ.get("TAK_HOST_TAILSCALE", "").strip(),
            )
            if host
        ] or ["127.0.0.1"]
    run_out(args)



def main_in(argv=None) -> None:
    parser = argparse.ArgumentParser(description="TAK CoT → Zenoh bridge")
    parser.add_argument("--host", action="append", default=[], help="TAK host / IP (repeatable; fallback path supported)")
    # The same connection as tak_layer unless TAK_INGEST_* says otherwise: mTLS on 8089 with the EFDI service account certificate,
    # which TAK Server puts in the clients' group, so every client's CoT reaches this bridge. TAK's plaintext port 8087 is published
    # on the TAK VM's loopback only and is not reachable from the gateway.
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAK_INGEST_PORT") or os.environ.get("TAK_PORT") or "8089"))
    parser.add_argument("--tls", action="store_true", default=(os.environ.get("TAK_INGEST_TLS") or os.environ.get("TAK_TLS", "1")) == "1")
    parser.add_argument("--cert", default=os.environ.get("TAK_INGEST_CERT") or os.environ.get("TAK_CERT"))
    parser.add_argument("--key", default=os.environ.get("TAK_INGEST_KEY") or os.environ.get("TAK_KEY"))
    parser.add_argument("--ca", default=os.environ.get("TAK_INGEST_CA") or os.environ.get("TAK_CA"))
    parser.add_argument(
        "--tls-server-name",
        default=os.environ.get("TAK_TLS_SERVER_NAME"),
        help="DNS SAN expected in the TAK server certificate; defaults to the dial host",
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)
    run(args)


def main(argv=None) -> None:
    """One program for the TAK connection, both ways. `--direction out` sends tracks to TAK (CoT out),
    `in` reads TAK users' CoT into the fabric, `both` (default) runs the two in one process."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    direction = "both"
    for i, a in enumerate(args):
        if a == "--direction" and i + 1 < len(args):
            direction = args[i + 1]
            del args[i:i + 2]
            break
        if a.startswith("--direction="):
            direction = a.split("=", 1)[1]
            del args[i]
            break
    if direction not in ("in", "out", "both"):
        raise SystemExit("--direction must be in, out or both")
    if direction == "out":
        return main_out(args)
    if direction == "in":
        return main_in(args)
    worker = threading.Thread(target=main_in, args=(args,), daemon=True, name="tak-in")
    worker.start()
    main_out(args)


if __name__ == "__main__":
    main()
