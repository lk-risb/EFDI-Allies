#!/usr/bin/env python3
"""sitaware_bridge.py — SitaWare REST API → Zenoh bridge.

Polls a SitaWare Headquarters server for unit positions and publishes each unit
as a JSON track to the EFDI Zenoh fabric so tak_layer.py can forward it to ATAK.

SitaWare uses MIL-STD-2525C / NATO APP-6 SIDC codes (15-char symbol ID) to
describe each unit's affiliation, battle dimension, and type.  This bridge maps
SIDCs to the correct Zenoh topic path so tak_layer.py assigns the right CoT type.

SIDC affiliation (char 2):
    F / A         → friendly   → a-f-
    H / S / J / K → hostile    → a-h-  (Suspect/Joker/Faker render hostile-side in 2525C)
    N / L         → neutral    → a-n-
    U / P / O     → unknown    → a-u-  (Pending/None-specified have no confirmed side yet)

SIDC battle dimension (char 3):
    A → air    → air/**/friendly|hostile|.../aircraft/json/tracks
    G → ground → land/**/friendly|hostile|.../unit/json/tracks
    S → sea    → sea/**/friendly|hostile|.../vessel/json/tracks
    U → subsurface → sea/**/…/vessel/json/tracks
    P → space  → space/**/friendly|hostile|.../satellite/json/tracks
    F → special operations forces → land/**/…/unit/json/tracks

NFFI and FFI with SitaWare (the generic nffi/ffi bridges and layers know nothing of SitaWare; what is specific to it is here)
Checked against a live SitaWare Headquarters 6.21 (docs/references/nffi/NFFI.md):
  Reading its force tracks: a SitaWare "NFFI and FFI Manager" IP1 Classic Server (Coalition Gateway, Servers) listens on the port its form
  asks for and writes its source layer as NFFI or FFI (its Payload Message setting), but only to a host that has a CONTRACT on the server
  (the "No contracts" link, Create New: this machine's host name, a snapshot and a delta interval); a host without a contract is accepted
  and closed again. Point nffi-bridge (NFFI_HOST/NFFI_PORT) or ffi-bridge (FFI_*) at the machine and the server's port.
  Sending TAK users to it: its "IP1 Client" form asks for a name, a destination layer and ONE port (no host, plus a reconnect delay), so
  nffi_layer/ffi_layer connect out to it (NFFI_LAYER_CONNECT=host:port); the layer's C2 name for the console counters is
  NFFI_LAYER_C2=sitaware (the default). Version 6.21 takes NFFI 1.3 and the letter symbol (APP-6(B)): drawn as "?" in NVG and as a plain
  frame in FFI for the numeric APP-6(D) individual. 6.22 is not measured. A SitaWare layer holding the tracks this pod sent sends them back
  and the decoders drop them (fusion.is_own_force_track); a layer of real force tracks is the better source layer.

Configuration (compose/.env):
    SITAWARE_URL=https://10.0.0.1          # base URL of SitaWare server (LAN, primary)
    SITAWARE_URL_FALLBACK=https://100.x.x.x  # optional second base URL (e.g. NetBird mesh IP)
    SITAWARE_URL_TAILSCALE=https://100.x.x.x  # optional third base URL (Tailscale mesh IP)
    SITAWARE_USER=admin                    # basic-auth username
    SITAWARE_PASS=secret                   # basic-auth password
    SITAWARE_SOURCE=efdi-live              # source tag written into _src field
    SITAWARE_API_PATH=/deployment/path     # required deployment-specific resource path
    SITAWARE_POLL_S=2                       # poll interval in seconds (default 2)
    SITAWARE_TLS_VERIFY=1                  # set 0 to skip certificate check (self-signed)
    SITAWARE_CA_FILE=/path/sw.pem          # pin the server's self-signed certificate instead (preferred)
    SITAWARE_OAUTH_TOKEN_URL=https://sw/auth/realms/SitaWare/protocol/openid-connect/token   # Keycloak sign-in (SitaWare 6.22)
    SITAWARE_OAUTH_CLIENT_ID=efdi-bridge   # a public Keycloak client with Direct access grants; signs in as SITAWARE_USER/SITAWARE_PASS

All configured base URLs are tried every poll, preferring whichever one last
succeeded — so it survives losing the LAN path, the NetBird mesh path, or the
Tailscale mesh path without manual intervention.

Run:
    venv/bin/python3 sitaware_bridge.py
    venv/bin/python3 sitaware_bridge.py --verbose

The bridge handles several common REST response shapes once the deployment's
documented resource path and authentication method have been confirmed:
    { "units": [...] }        # HQ 2.x array wrapper
    { "data": [...] }         # alternative wrapper
    [...]                     # bare array
    { "unit": {...} }         # single-unit response

Each unit element is normalised using multiple common field name variants.
SitaWare HQ 6.22 maps a MIP4 servlet at /rest/v2/*, but that mapping alone does
not define a universal /rest/v2/units resource.  Do not infer an endpoint from
the servlet mapping; obtain the resource path from the deployment's API/ICD.
"""

import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from namespace_prefix import topic_root
import zenoh
from protocols.vendors.random.data_stats import record_in
from layers.vendors.tak import radar_marker  # noqa: F401
from layers.vendors.sitaware.sitaware_layer import (
    _ACCESS_LOG_INTERVAL_S,
    _TOPIC_SIDC,
    _TOPIC_STALE_S,
    MAX_ZENOH_PAYLOAD,
    NVGFeedCache,
    STALE_S,
    _env_true,
    _left_out_of_nvg,
    _radar_markers,
    _resolve_sidc,
)
from layers.vendors.tak.tak_layer import _is_unfused_sensor_track
from protocols.vendors.random import edge_raw, poll_runner, release_rules, track_hook
from protocols.vendors.random.fusion import MarkerMemory, TwinSuppressions
from protocols.vendors.random.gateway import open_session, payload_bytes, publish_dual, subscribe
from protocols.vendors.random.latency_report import StageReporter
from protocols.vendors.random.sapient_fallback import SapientFallback
from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack
from protocols.vendors.random.track_views import semantic_topic, add_version

TOPIC_ROOT = topic_root()

_BASE_URL_PRIMARY   = os.environ.get("SITAWARE_URL",           "").rstrip("/")
_BASE_URL_FALLBACK  = os.environ.get("SITAWARE_URL_FALLBACK",  "").rstrip("/")
_BASE_URL_TAILSCALE = os.environ.get("SITAWARE_URL_TAILSCALE", "").rstrip("/")
_BASE_URLS   = [u for u in (_BASE_URL_PRIMARY, _BASE_URL_FALLBACK, _BASE_URL_TAILSCALE) if u]
_BASE_URL    = _BASE_URL_PRIMARY   # kept for --discover, which only needs one host
_active_url_idx = 0                # index into _BASE_URLS of the last-known-good base
_USER        = os.environ.get("SITAWARE_USER",     "")
_PASS        = os.environ.get("SITAWARE_PASS",     "")
_SOURCE      = os.environ.get("SITAWARE_SOURCE",   "sitaware")
_API_PATH    = os.environ.get("SITAWARE_API_PATH", "").strip()
_POLL_S      = float(os.environ.get("SITAWARE_POLL_S", "2"))
_TLS_VERIFY  = os.environ.get("SITAWARE_TLS_VERIFY", "1") not in ("0", "false", "no")
# A SitaWare server usually has a self-signed certificate named for its host (CN/SAN "sw"), not for the IP we dial. Pin it: a PEM file with
# that one certificate. The chain is then verified against it alone (nothing else is trusted) and the name is not compared, because the
# pin already says which server it is. Preferred over SITAWARE_TLS_VERIFY=0.
_CA_FILE    = os.environ.get("SITAWARE_CA_FILE", "").strip()
# SitaWare 6.22 puts its REST API behind a Keycloak login (OAuth2): Basic auth is redirected to a login page. With a Keycloak client of our own
# (public, "Direct access grants" on) the bridge signs in with SITAWARE_USER/SITAWARE_PASS at the realm's token endpoint and sends the token as
# a Bearer. Off (Basic auth as before) unless both are set.
_OAUTH_TOKEN_URL = os.environ.get("SITAWARE_OAUTH_TOKEN_URL", "").strip()
_OAUTH_CLIENT_ID = os.environ.get("SITAWARE_OAUTH_CLIENT_ID", "").strip()
ZENOH_RETRY_S = 5

# Common fallback API paths tried in order if the primary returns 404
_API_FALLBACKS = [
    "/rest/v2/units",
    "/rest/v1/units",
    "/api/v3/units",
    "/api/v2/units",
    "/sitaware/rest/v2/units",
    "/sitaware/rest/v1/units",
]


# ---------------------------------------------------------------------------
# Zenoh
# ---------------------------------------------------------------------------

# SIDC affiliation (char 2) and battle dimension (char 3), per the module
# docstring above.
_AFF_SLUG = {
    "F": "friendly", "A": "friendly",
    "H": "hostile", "S": "hostile", "J": "hostile", "K": "hostile",
    "N": "neutral", "L": "neutral",
    "U": "unknown", "P": "unknown", "O": "unknown",
}
_DIM_CONFIG = {
    "A": ("air", "aircraft", "A"),
    "G": ("land", "unit", "G"),
    "S": ("sea", "vessel", "S"),
    "U": ("sea", "vessel", "U"),
    "P": ("space", "satellite", "P"),
    "F": ("land", "unit", "F"),
}


def entity_type_for_sidc(sidc: str) -> str:
    """SIDC's battle-dimension char, translated to a plain-English entity type
    (aircraft/unit/vessel/satellite) for SAPIENT's target_type/classification
    field — flex335.py's _classification_for() knows nothing about SIDC.
    Both fields are kept on the track: SIDC drives 2525 map symbology,
    target_type drives SAPIENT's own classification, different consumers,
    no guideline yet on picking one over the other so both exist for now."""
    sidc = (sidc or "").upper().replace("*", "-").replace("-", "")
    dim_char = sidc[2] if len(sidc) > 2 else "G"
    return _DIM_CONFIG.get(dim_char, ("land", "unit", "G"))[1]


def sidc_to_topic(sidc: str, source: str | None = None) -> str:
    """Map a 15-char SIDC to the appropriate Zenoh topic.

    The "sitaware" segment is _SOURCE (SITAWARE_SOURCE), not a literal —
    multiple simultaneously-running instances (one per configured target,
    see admin_control.py's SitaWare target reconciler) are each given a
    distinct SITAWARE_SOURCE so their topics don't collide. `source` overrides it per
    call (sitaware_nvg_bridge.py runs many sources in one process)."""
    source = source or _SOURCE
    sidc = (sidc or "").upper().replace("*", "-").replace("-", "")
    if len(sidc) < 3:
        return "{}/land/{}/c2/unknown/unit".format(TOPIC_ROOT, source)

    aff_char = sidc[1] if len(sidc) > 1 else "U"
    dim_char = sidc[2] if len(sidc) > 2 else "G"

    aff  = _AFF_SLUG.get(aff_char, "unknown")
    cfg  = _DIM_CONFIG.get(dim_char, ("land", "unit", "G"))
    domain, entity, _ = cfg

    # Preserve SitaWare's explicit affiliation. Routing these through the generic
    # "mil" slot loses friendly/hostile state because those topics infer it from
    # ICAO addresses, which friendly-force records normally do not carry.
    if domain == "air":
        return "{}/air/{}/c2/{}/aircraft".format(TOPIC_ROOT, source, aff)

    return "{}/{}/{}/rest/{}/{}".format(TOPIC_ROOT, domain, source, aff, entity)


# ---------------------------------------------------------------------------
# HTTP helper (no external deps — uses stdlib urllib)
# ---------------------------------------------------------------------------

def _make_ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=_CA_FILE or None)
    if _CA_FILE:
        ctx.check_hostname = False
    elif not _TLS_VERIFY:
        ctx.check_hostname = False
        ctx.verify_mode    = ssl.CERT_NONE
    return ctx


def _log_url(url: str) -> str:
    """scheme://host only: a SitaWare resource URL can carry a key (the NVG export URL is a password), so a path or query never goes in a log line."""
    parts = urllib.parse.urlsplit(url)
    return "{}://{}/…".format(parts.scheme, parts.hostname or "?") if parts.scheme else "<url>"


_token: dict = {"value": "", "until": 0.0}


def _bearer() -> str:
    """A Keycloak access token for SITAWARE_USER, cached until 30 s before it expires. Never logs the password or the token."""
    if _token["value"] and time.time() < _token["until"]:
        return _token["value"]
    form = urllib.parse.urlencode({"grant_type": "password", "client_id": _OAUTH_CLIENT_ID, "username": _USER, "password": _PASS}).encode()
    req = urllib.request.Request(_OAUTH_TOKEN_URL, data=form, headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, context=_make_ssl_ctx(), timeout=10) as resp:
            body = json.loads(resp.read(1_000_001).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("SitaWare token request refused: HTTP {} (client {!r}: is Direct access grants on, and the user/password right?)".format(
            exc.code, _OAUTH_CLIENT_ID)) from None
    except Exception as exc:
        raise RuntimeError("SitaWare token request failed: {}".format(type(exc).__name__)) from None
    token = body.get("access_token")
    if not token:
        raise RuntimeError("SitaWare token request answered without an access_token")
    _token["value"] = token
    _token["until"] = time.time() + max(30, int(body.get("expires_in", 60)) - 30)
    return token


def _http_get(url: str) -> dict | list | None:
    """GET url with basic auth. Returns parsed JSON or None on error."""
    if url.count("://") > 1:
        raise RuntimeError("{} is not a valid URL: SITAWARE_API_PATH must be a path such as /rest/v2/units, not a full URL "
                           "(the server address comes from SITAWARE_URL)".format(_log_url(url)))
    req = urllib.request.Request(url)
    if _OAUTH_TOKEN_URL and _OAUTH_CLIENT_ID:
        req.add_header("Authorization", "Bearer " + _bearer())
    elif _USER:
        creds = base64.b64encode("{}:{}".format(_USER, _PASS).encode()).decode()
        req.add_header("Authorization", "Basic " + creds)
    req.add_header("Accept", "application/json")
    # SitaWare's CSRF filter answers 403 to a request without this header (its own web client sends it;
    # the header is on the filter's exclusion list in sitaware.xml).
    req.add_header("X-Requested-With", "XMLHttpRequest")
    try:
        with urllib.request.urlopen(req, context=_make_ssl_ctx(), timeout=10) as resp:
            body = resp.read(10_000_001)
            if len(body) > 10_000_000:
                raise ValueError("SitaWare response exceeds 10 MB")
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None          # caller handles 404 as "try next path"
        raise
    except Exception as exc:
        raise RuntimeError("HTTP GET {} failed: {}".format(_log_url(url), str(exc).replace(url, _log_url(url)))) from exc


def _http_get_any(path: str) -> tuple:
    """GET path against each configured base URL, preferring the last-known-good
    one first. Returns (result, base_url_used). A 404 from the preferred base is
    authoritative (path problem, not a connectivity problem) and is returned
    as-is rather than trying the fallback base. Only connection-level failures
    (timeout, refused, DNS) advance to the next base URL."""
    global _active_url_idx
    order = [_active_url_idx] + [i for i in range(len(_BASE_URLS)) if i != _active_url_idx]
    last_exc = None
    for i in order:
        base = _BASE_URLS[i]
        try:
            result = _http_get(base + path)
            _active_url_idx = i
            return result, base
        except Exception as exc:
            last_exc = exc
            continue
    raise last_exc


def _discover_api_path() -> str:
    """Try fallback paths until one returns 200. Returns the working path."""
    reasons = []
    for path in _API_FALLBACKS:
        try:
            result = _http_get(_BASE_URL + path)
            if result is not None:
                print("SitaWare API path: {}".format(path), flush=True)
                return path
            reasons.append("{}: 404".format(path))
        except Exception as exc:
            reasons.append("{}: {}".format(path, _short_reason(exc, _BASE_URL)))
    # The first reason is usually the same for every path (a certificate the bridge does not trust, a refused port, a login redirect), so
    # say it: "could not reach" alone hid a CERTIFICATE_VERIFY_FAILED for days.
    raise RuntimeError("Could not reach SitaWare at {} — {}".format(_BASE_URL, "; ".join(reasons)[:600]))


def _short_reason(exc: Exception, base: str) -> str:
    text = str(exc).replace(base, "<base>")
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return "certificate not trusted (set SITAWARE_CA_FILE to the server's certificate)"
    if isinstance(exc.__cause__, json.JSONDecodeError) or "Expecting value" in text:
        return "answer is not JSON (login redirect?)"
    return text[:120]


# ---------------------------------------------------------------------------
# Response normalisation
# ---------------------------------------------------------------------------

def _extract_units(raw) -> list:
    """Extract the list of unit dicts from any common SitaWare response shape."""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("units", "data", "items", "features", "results"):
            if isinstance(raw.get(key), list):
                return raw[key]
        if "unit" in raw:
            return [raw["unit"]]
    return []


def _get(obj: dict, *paths, default=None):
    """Try multiple dotted key paths; return first non-None match."""
    for path in paths:
        cur = obj
        try:
            for part in path.split("."):
                cur = cur[part]
            if cur is not None:
                return cur
        except (KeyError, TypeError):
            pass
    return default


def normalise_unit(raw: dict) -> dict | None:
    """Map a raw SitaWare unit dict to the common EFDI track format."""
    # Position
    lat = _get(raw, "position.latitude", "position.lat",
               "lat", "latitude", "Latitude")
    lon = _get(raw, "position.longitude", "position.lon",
               "lon", "longitude", "Longitude")
    if lat is None or lon is None:
        return None

    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None

    alt_raw = _get(raw, "position.altitude", "position.alt",
                   "altitude", "alt", "Altitude")
    try:
        alt_m = float(alt_raw) if alt_raw is not None else None
    except (TypeError, ValueError):
        alt_m = None
    if alt_m is not None and not math.isfinite(alt_m):
        alt_m = None

    # Identity
    uid      = str(_get(raw, "uid", "id", "unitId", "UnitId", "uuid", default=""))
    name     = str(_get(raw, "name", "label", "callsign", "Name", "Label", default=""))
    sidc     = str(_get(raw, "sidc", "SIDC", "symbolCode", "SymbolCode", default=""))
    callsign = str(_get(raw, "callsign", "Callsign", "name", "label", default=name))
    uid = uid.strip()
    callsign = callsign.strip()
    if not uid and not callsign:
        return None

    # Kinematics
    speed_raw   = _get(raw, "speed", "Speed", "groundSpeed")
    heading_raw = _get(raw, "course", "heading", "Course", "Heading", "direction")

    track = {
        "_ts":         time.time(),
        "_src":        _SOURCE,
        "uid":         uid,
        "callsign":    callsign,
        "lat_deg":     round(lat, 6),
        "lon_deg":     round(lon, 6),
        "sidc":        sidc,
    }
    if alt_m is not None:
        track["alt_m"] = round(alt_m, 1)
    if speed_raw is not None:
        try:
            speed = float(speed_raw)
            if math.isfinite(speed) and speed >= 0:
                track["speed_ms"] = round(speed, 2)
        except (TypeError, ValueError):
            pass
    if heading_raw is not None:
        try:
            heading = float(heading_raw)
            if math.isfinite(heading):
                track["heading_deg"] = round(heading % 360.0, 1)
        except (TypeError, ValueError):
            pass

    return track


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------

def publish_unit(session: "zenoh.Session", track: dict, verbose: bool, source: str | None = None):
    # publish_dual() publishes SAPIENT (the fabric contract partners actually
    # read — this bridge previously only ever emitted the JSON leg), EFDI's
    # own protobuf (NormalizedTrack — matches by field name: uid/callsign/
    # lat_deg/lon_deg/speed_ms/heading_deg; alt_m and sidc have no matching
    # field there and are silently dropped from that leg only, not from JSON
    # or SAPIENT), and the JSON view (…/{type}/{id}/tracks/v1 — the form both
    # output layers consume; a bare put on the semantic prefix is silently
    # dropped by tak_layer and sitaware_layer, which only forward samples
    # whose key ends in /tracks/v1).
    track.setdefault("target_type", entity_type_for_sidc(track.get("sidc", "")))
    prefix = sidc_to_topic(track.get("sidc", ""), source)
    publish_dual(session, prefix, track, NormalizedTrack)
    if verbose:
        topic = add_version(semantic_topic(prefix, track))
        print("PUB sitaware {} {} sidc={} lat={} lon={}".format(
            track.get("callsign") or track.get("uid") or "?",
            topic.split("/")[2],   # domain
            track.get("sidc", "?")[:6],
            round(track.get("lat_deg", 0), 4),
            round(track.get("lon_deg", 0), 4),
        ), flush=True)


# ---------------------------------------------------------------------------
# Main poll loop
# ---------------------------------------------------------------------------

def run(args):
    if not _BASE_URLS:
        print("ERROR: SITAWARE_URL is not set in .env — exiting.", flush=True)
        return
    insecure_urls = [url for url in _BASE_URLS if not url.lower().startswith("https://")]
    if insecure_urls:
        raise SystemExit(
            "SITAWARE_URL, SITAWARE_URL_FALLBACK, and SITAWARE_URL_TAILSCALE must "
            "use https://; plaintext SitaWare endpoints are not supported"
        )

    api_path = _API_PATH
    if args.discover:
        while True:
            try:
                api_path = _discover_api_path()
                break
            except Exception as exc:
                print("SitaWare API discovery failed: {} — retry in {}s".format(exc, ZENOH_RETRY_S), flush=True)
                time.sleep(ZENOH_RETRY_S)
    elif not api_path:
        print(
            "ERROR: SITAWARE_API_PATH is not set. Configure the documented "
            "deployment-specific resource path or run with --discover for an "
            "explicit best-effort probe.",
            flush=True,
        )
        return

    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("SitaWare Zenoh connect failed: {} — retry in {}s".format(exc, ZENOH_RETRY_S), flush=True)
            time.sleep(ZENOH_RETRY_S)
    print("SitaWare bridge started", flush=True)
    if len(_BASE_URLS) > 1:
        print("  Servers: {} (+{} fallback)".format(_BASE_URLS[0], len(_BASE_URLS) - 1), flush=True)
    else:
        print("  Server : {}{}".format(_BASE_URLS[0], api_path), flush=True)
    print("  Poll   : {}s".format(_POLL_S), flush=True)
    print("  TLS    : {}".format("verify" if _TLS_VERIFY else "skip-verify"), flush=True)
    if not _TLS_VERIFY:
        print("  WARNING: SITAWARE_TLS_VERIFY=0 — certificate verification is OFF. "
              "HTTP Basic Auth credentials for this connection are exposed to anyone "
              "who can MITM the path to the SitaWare server. Only use this for a "
              "known self-signed cert on a trusted network.", flush=True)

    consecutive_errors = 0
    last_used_base = None
    while True:
        try:
            raw, used_base = _http_get_any(api_path)
            if used_base != last_used_base:
                print("SitaWare active base: {}".format(used_base), flush=True)
                last_used_base = used_base
            if raw is None:
                print("WARN: 404 from SitaWare — check SITAWARE_API_PATH", flush=True)
                time.sleep(_POLL_S)
                continue

            units = _extract_units(raw)
            published = 0
            for raw_unit in units:
                track = normalise_unit(raw_unit)
                if track:
                    publish_unit(session, track, args.verbose)
                    record_in("c2-sitaware-pull-" + _SOURCE, len(json.dumps(raw_unit, default=str)))
                    published += 1

            if args.verbose or published:
                print("SitaWare poll: {} units published".format(published), flush=True)
            consecutive_errors = 0

        except KeyboardInterrupt:
            break
        except Exception as exc:
            consecutive_errors += 1
            print("SitaWare error ({}): {}".format(consecutive_errors, exc), flush=True)
            # Back off on repeated failures — max 60s
            time.sleep(min(_POLL_S * consecutive_errors, 60))
            continue

        time.sleep(_POLL_S)

    session.close()


def main_in(argv=None):
    ap = argparse.ArgumentParser(description="SitaWare REST → Zenoh bridge")
    ap.add_argument("--discover", action="store_true",
                    help="Auto-discover API path by trying common endpoints")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args(argv)
    run(args)


_LAST_FETCH: dict[str, float] = {}            # client address -> time of its last GET of the feed
_LATENCY = StageReporter(os.environ.get("SITAWARE_LATENCY_NAME") or "sitaware_layer")     # started in run_out; the console's Latency panel shows it. SitaWare's own fetch interval comes on top.

# ---------------------------------------------------------------------------------------------------------------------------------
# Out: EFDI tracks -> the NVG 2.0.2 feed SitaWare polls (--direction out). How a marker looks is layers/.../sitaware_layer.py; this
# is the HTTP server, the Zenoh subscriptions, the release rules, the twin hold-back and the latency report.
# ---------------------------------------------------------------------------------------------------------------------------------

def basic_authorized(header: str | None, username: str, password: str) -> bool:
    if not header or not username or not password:
        return False
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    expected = "Basic " + token
    return hmac.compare_digest(header, expected)


class NVGFeedServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        cache: NVGFeedCache,
        feed_path: str,
        username: str,
        password: str,
        allow_anonymous: bool,
        verbose: bool,
    ) -> None:
        self.cache = cache
        self.feed_path = feed_path
        self.username = username
        self.password = password
        self.allow_anonymous = allow_anonymous
        self.verbose = verbose
        self.gate = None                # callable -> bool; False = another gateway feeds this SitaWare now (feed_lease.py): answer an empty document
        self._request_lock = threading.Lock()
        self._successful_requests = 0
        self._unauthorized_requests = 0
        self._last_successful_request: float | None = None
        self._last_unauthorized_request: float | None = None
        self._last_access_log = {"successful": 0.0, "unauthorized": 0.0}
        super().__init__(address, NVGFeedHandler)

    @staticmethod
    def _timestamp(value: float | None) -> str | None:
        if value is None:
            return None
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )

    def record_feed_request(self, authorized: bool) -> bool:
        """Record one feed request and return whether it should be logged."""
        now = time.time()
        monotonic_now = time.monotonic()
        outcome = "successful" if authorized else "unauthorized"
        with self._request_lock:
            if authorized:
                self._successful_requests += 1
                self._last_successful_request = now
                count = self._successful_requests
            else:
                self._unauthorized_requests += 1
                self._last_unauthorized_request = now
                count = self._unauthorized_requests
            should_log = (
                count == 1
                or monotonic_now - self._last_access_log[outcome] >= _ACCESS_LOG_INTERVAL_S
            )
            if should_log:
                self._last_access_log[outcome] = monotonic_now
            return should_log

    def request_stats(self) -> dict[str, int | float | str | None]:
        now = time.time()
        with self._request_lock:
            last_success = self._last_successful_request
            return {
                "successful_requests": self._successful_requests,
                "unauthorized_requests": self._unauthorized_requests,
                "last_successful_request": self._timestamp(last_success),
                "last_unauthorized_request": self._timestamp(
                    self._last_unauthorized_request
                ),
                "seconds_since_last_success": (
                    round(max(0.0, now - last_success), 1)
                    if last_success is not None
                    else None
                ),
            }


class NVGFeedHandler(BaseHTTPRequestHandler):
    server: NVGFeedServer
    timeout = 30                                    # a client that says nothing is dropped
    server_version = "EFDI-NVG/1.0"
    sys_version = ""

    def _authorized(self) -> bool:
        return self.server.allow_anonymous or basic_authorized(
            self.headers.get("Authorization"),
            self.server.username,
            self.server.password,
        )

    def _headers(self, status: int, content_type: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def _reject_unauthorized(self) -> None:
        body = b"Authentication required\n"
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="EFDI NVG feed", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _route(self, include_body: bool) -> None:
        path = urllib.parse.urlsplit(self.path).path
        edge_prefix = self.server.feed_path.rstrip("/") + "/edge/"
        raw_name = path[len(edge_prefix):] if path.startswith(edge_prefix) else None
        if raw_name is None and path not in {self.server.feed_path, "/healthz"}:
            body = b"Not found\n"
            self._headers(404, "text/plain; charset=utf-8", len(body))
            if include_body:
                self.wfile.write(body)
            return
        authorized = self._authorized()
        if not authorized:
            if path == self.server.feed_path and self.server.record_feed_request(False):
                print(
                    "NVG feed rejected unauthorized request from {}".format(
                        self.client_address[0]
                    ),
                    flush=True,
                )
            self._reject_unauthorized()
            return

        standing_by = self.server.gate is not None and not self.server.gate()
        if standing_by and path != "/healthz":
            body = NVGFeedCache.empty_document()
            content_type = "application/xml; charset=utf-8"
            self.server.record_feed_request(True)
        elif raw_name is not None:
            body = self.server.cache.raw_document(raw_name) if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", raw_name) else None
            if body is None:                                              # no such edge document, or it has expired
                body = b"Not found\n"
                self._headers(404, "text/plain; charset=utf-8", len(body))
                if include_body:
                    self.wfile.write(body)
                return
            content_type = "application/xml"                              # no charset: the document declares its own encoding and is sent untouched
        elif path == "/healthz":
            _, count = self.server.cache.document()
            body = json.dumps(
                {
                    "status": "ok",
                    "tracks": count,
                    "edge_documents": self.server.cache.raw_names(),
                    "feed_requests": self.server.request_stats(),
                },
                separators=(",", ":"),
            ).encode()
            content_type = "application/json; charset=utf-8"
        else:
            body, count = self.server.cache.document()
            if self.server.record_feed_request(True):
                print(
                    "NVG feed served {} tracks to {}".format(
                        count, self.client_address[0]
                    ),
                    flush=True,
                )
            content_type = "application/xml; charset=utf-8"
        etag = '"' + hashlib.sha256(body).hexdigest() + '"'
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if include_body:
            self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        # How often SitaWare really fetches the feed (its import subscription's own interval): the wait a new track has before SitaWare can see it
        # is up to this long, whatever the gateway's own speed. Measured per client address.
        now = time.monotonic()
        previous = _LAST_FETCH.get(self.client_address[0])
        if previous is not None:
            _LATENCY.observe("fetch-interval", now - previous)
        if len(_LAST_FETCH) < 64 or self.client_address[0] in _LAST_FETCH:
            _LAST_FETCH[self.client_address[0]] = now
        self._route(include_body=True)

    def do_HEAD(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._route(include_body=False)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = b"Method not allowed\n"
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        if self.server.verbose:
            print("NVG HTTP {} - {}".format(self.client_address[0], fmt % args), flush=True)



_marker_memory = MarkerMemory()   # a marker does not flip back to unknown when an undeclared copy arrives
_twins = TwinSuppressions()   # loose copies of ICAO-keyed aircraft that track fusion asked us to hold back



def make_handler(
    sidc,
    cache: NVGFeedCache,
    verbose: bool,
    stale_s: float | None = None,
):
    def handler(sample) -> None:
        try:
            payload = bytes(sample.payload)
            if len(payload) > MAX_ZENOH_PAYLOAD:
                raise ValueError("payload exceeds 1 MB")
            track = json.loads(payload.decode("utf-8"))
            if not isinstance(track, dict):
                raise ValueError("track payload is not an object")
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            if verbose:
                print("NVG feed ignored invalid Zenoh sample: {}".format(exc), flush=True)
            return
        # SitaWare-originated objects remain on Zenoh and are forwarded to TAK,
        # but must not be written straight back into the same SitaWare import
        # subscription. The matching ingress bridge preserves the raw export.
        if track.get("_ingress") == "sitaware_nvg":
            return
        if track.get("_src") in ("nffi", "ffi"):
            return                                  # SitaWare's own force tracks, read back by nffi/ffi-bridge: not exported to it again
        if _is_unfused_sensor_track(track, str(sample.key_expr)):
            return
        if not release_rules.allowed(track, "sitaware"):
            return                                  # the console says this source may not go to SitaWare (release_rules.py)
        track = track_hook.apply("SITAWARE", track)  # the partner's own changes (SITAWARE_OUT_HOOK), None keeps it off SitaWare
        if track is None:
            return
        if track.get("_delete"):
            uid = cache.remove(track)
            if verbose:
                print("NVG feed removed {}".format(uid), flush=True)
            return
        if _left_out_of_nvg(track):
            cache.remove(track)
            return
        if track.get("sensor_type") == "radar" and track.get("sac") is not None:
            track = _radar_markers.update(track)    # beam timing for the feed; online_since and a moving site's speed/course for the marker
            if track.get("msg_type") not in (None, "north_marker"):
                return                              # a sector crossing only re-synchronises the beam
        if _twins.is_civil_copy(track, str(sample.key_expr)):
            return                                  # the same aircraft is military by another feed: one marker, not civil
        if _twins.is_suppressed(track):
            cache.remove(track)                     # the same aircraft is already shown from its ICAO key
            return
        also = _twins.also_reported_by(track)
        if also:
            track["also_reported_by"] = also        # another source reported this target and was merged into it: say so on the marker
            fused = _twins.fused_position(track)
            if fused:
                track.update(fused)                 # drawn at the copies' combined position (weighted by their errors), not the kept copy's own
        item_stale_s = stale_s if stale_s is not None else STALE_S
        try:                                    # a publisher may ask for longer for what it re-sends rarely
            wanted = float(track.get("stale_s"))
            if math.isfinite(wanted) and 1 <= wanted <= 10800:   # up to 3 h, like tak_layer._track_stale_s
                item_stale_s = wanted
        except (TypeError, ValueError):
            pass
        resolved = _resolve_sidc(sidc, track)
        if track.get("uid"):
            resolved = _marker_memory.settle(str(track["uid"]), resolved)
        uid = cache.upsert(track, resolved, stale_s=item_stale_s)
        stamped = track.get("_ts")
        if uid and isinstance(stamped, (int, float)) and 0 <= time.time() - stamped < 3600:
            _LATENCY.observe("feed-ingest", time.time() - stamped)     # what the layer itself added: decoder stamp to the item being in the feed
        if verbose and uid:
            print("NVG feed cached {}".format(uid), flush=True)

    return SapientFallback(handler)


def _validate_args(args, password: str) -> None:
    if not args.path.startswith("/") or "?" in args.path or "#" in args.path:
        raise SystemExit("SITAWARE_HQ_NVG_PATH must be an absolute path without query/fragment")
    if not (1 <= args.port <= 65535):
        raise SystemExit("SITAWARE_HQ_NVG_PORT must be between 1 and 65535")
    if bool(args.tls_cert) != bool(args.tls_key):
        raise SystemExit("Set both SITAWARE_HQ_NVG_TLS_CERT and SITAWARE_HQ_NVG_TLS_KEY")
    if not args.allow_anonymous and (not args.user or not password):
        raise SystemExit(
            "Set SITAWARE_HQ_NVG_USER and SITAWARE_HQ_NVG_PASS, or explicitly "
            "set SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1"
        )
    non_loopback = args.bind not in {"127.0.0.1", "::1", "localhost"}
    if non_loopback and not args.tls_cert and not args.allow_insecure_http:
        raise SystemExit(
            "Refusing a non-loopback plain-HTTP feed. Configure TLS, or explicitly "
            "set SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP=1 for an isolated lab network."
        )


def _make_edge_nvg_handler(root: str, cache: "NVGFeedCache", args):
    """Sample handler: a RawEnvelope from an edge router whose payload is an NVG document -> the feed, after edge_raw's checks."""
    from protocols.vendors.random.proto.raw_envelope_pb2 import RawEnvelope

    bucket = edge_raw.TokenBucket(float(os.environ.get("EDGE_RAW_RATE_PER_S", "200")))

    def on_sample(sample) -> None:
        try:
            data = RawEnvelope.FromString(payload_bytes(sample)).payload
        except Exception:
            return
        if edge_raw.classify(data) != "nvg" or not bucket.allow():
            return
        _take_nvg(root, data, cache, args)

    return on_sample


def _take_nvg(root: str, data: bytes, cache: "NVGFeedCache", args) -> None:
    try:
        checked = edge_raw.check_nvg(data)
        items = edge_raw.parse_nvg(data)
        cache.set_raw(root, checked, args.stale_s)                   # the sender's own document, unchanged
        cache.upsert_raw(root, items, args.stale_s)                  # and its items merged into the one feed
    except edge_raw.EdgeRawError as exc:
        if args.verbose:
            print("refused NVG from {}: {}".format(root, exc), flush=True)


def run_out(args) -> None:
    password = os.environ.get("SITAWARE_HQ_NVG_PASS", "")
    _validate_args(args, password)

    cache = NVGFeedCache(args.stale_s, args.max_tracks)
    cache.observe = _LATENCY.observe
    server = NVGFeedServer(
        (args.bind, args.port),
        cache,
        args.path,
        args.user,
        password,
        args.allow_anonymous,
        args.verbose,
    )
    scheme = "http"
    if args.tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.tls_cert, args.tls_key)
        # The handshake runs in each client's own thread (its first read), under the handler's timeout: here it would run in the accept loop,
        # and one silent client would stop the feed for everyone.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        scheme = "https"

    # No retry here previously — a transient Zenoh hiccup (router restart,
    # brief network blip) raised uncaught and killed the whole process, with
    # nothing to bring it back except the next external health-check sweep.
    # Real outage observed: tak_bridge.py died from exactly this gap during
    # a brief zenoh-admin container bounce while other bridges' own retry
    # loops rode it out.
    session = poll_runner.connect("sitaware_layer")
    from protocols.vendors.random.feed_lease import FeedLease, target_id
    # The feed is pulled, so there is no address of the SitaWare to go by: the feed's own path and port name it, which are the same on every
    # gateway that serves the same feed (or SITAWARE_FEED_ID).
    server.gate = FeedLease(session, TOPIC_ROOT, target_id("sitaware", [(args.path, args.port)]), TOPIC_ROOT.rsplit("/", 1)[-1]).start().holding
    _LATENCY.start(session)
    subscribers = []
    try:
        subscribers.append(subscribe(session, "{}/air/trackfusion/suppress/twin/*".format(TOPIC_ROOT), _twins.on_sample))
        subscribers.append(subscribe(session, "{}/air/trackfusion/suppress/civil/*".format(TOPIC_ROOT), _twins.on_military))
        for suffix, sidc in _TOPIC_SIDC.items():
            key = "{}/{}".format(TOPIC_ROOT, suffix)
            item_stale_s = max(args.stale_s, _TOPIC_STALE_S.get(suffix, args.stale_s))
            subscribers.append(
                subscribe(
                    session,
                    key,
                    make_handler(sidc, cache, args.verbose, stale_s=item_stale_s),
                )
            )
            print(
                "SUB {} -> SIDC {}".format(
                    key, getattr(sidc, "__name__", sidc)
                ),
                flush=True,
            )

        # NVG that an edge router relayed raw goes into the same feed. Only the routers listed in EDGE_RAW_ROOTS, each rate limited.
        for root in edge_raw.parse_roots(os.environ.get("EDGE_RAW_ROOTS", "")):
            subscribers.append(subscribe(session, "{}/raw/udp/ingress".format(root), _make_edge_nvg_handler(root, cache, args)))
            print("SUB {}/raw/udp/ingress -> raw NVG into the feed".format(root), flush=True)

        print(
            "SitaWare HQ NVG feed listening on {}://{}:{}{} (stale={}s, max={})".format(
                scheme, args.bind, args.port, args.path, args.stale_s, args.max_tracks
            ),
            flush=True,
        )
        if scheme == "http" and args.user:
            print(
                "WARNING: Basic Auth is being sent over plain HTTP. Use only on an "
                "isolated lab network and migrate the feed to HTTPS.",
                flush=True,
            )
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        for subscriber in subscribers:
            subscriber.undeclare()
        session.close()


def main_out(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Zenoh tracks -> SitaWare HQ NVG pull feed")
    parser.add_argument("--bind", default=os.environ.get("SITAWARE_HQ_NVG_BIND", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("SITAWARE_HQ_NVG_PORT", "8088"))
    )
    parser.add_argument("--path", default=os.environ.get("SITAWARE_HQ_NVG_PATH", "/nvg"))
    parser.add_argument("--user", default=os.environ.get("SITAWARE_HQ_NVG_USER", ""))
    parser.add_argument(
        "--tls-cert", default=os.environ.get("SITAWARE_HQ_NVG_TLS_CERT", "")
    )
    parser.add_argument("--tls-key", default=os.environ.get("SITAWARE_HQ_NVG_TLS_KEY", ""))
    parser.add_argument(
        "--stale-s",
        type=float,
        default=float(os.environ.get("SITAWARE_HQ_NVG_STALE_S", "120")),
    )
    parser.add_argument(
        "--max-tracks",
        type=int,
        default=int(os.environ.get("SITAWARE_HQ_NVG_MAX_TRACKS", "10000")),
    )
    parser.add_argument(
        "--allow-anonymous",
        action="store_true",
        default=_env_true("SITAWARE_HQ_NVG_ALLOW_ANONYMOUS"),
    )
    parser.add_argument(
        "--allow-insecure-http",
        action="store_true",
        default=_env_true("SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP"),
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    run_out(parser.parse_args(argv))


def main(argv=None) -> None:
    """--direction in (default): SitaWare REST -> Zenoh. --direction out: Zenoh -> the NVG feed SitaWare polls."""
    argv = list(sys.argv[1:] if argv is None else argv)
    direction = "in"
    for i, arg in enumerate(argv):
        if arg == "--direction" and i + 1 < len(argv):
            direction = argv[i + 1]
            del argv[i:i + 2]
            break
        if arg.startswith("--direction="):
            direction = arg.split("=", 1)[1]
            del argv[i]
            break
    if direction == "out":
        main_out(argv)
    elif direction == "in":
        main_in(argv)
    else:
        raise SystemExit("--direction must be in or out")


if __name__ == "__main__":
    main()
