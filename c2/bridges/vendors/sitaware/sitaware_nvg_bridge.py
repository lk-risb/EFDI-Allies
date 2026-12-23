#!/usr/bin/env python3
"""SitaWare NVG 2.0 export -> Zenoh bridge (several SitaWares, one process).

A SitaWare Headquarters can publish chosen layers as an NVG 2.0 export at a long unguessable URL
(.../track-server/rest/v1/nvg/export2.0/<id>). This bridge polls any number of such URLs and puts every
point (a unit or marker with an APP-6 symbol) on the fabric as a track, and tak_layer and
sitaware_layer carry it on. Polygons and lines (areas, boundaries, routes) are
imported only on a target that has `"shapes": true`: each becomes a track with geometry and the partner's own stroke and fill
colour (`shape_style: "overlay"`, which tak_layer.py draws as a drawing-tool shape); otherwise they are counted, not published.

Config is a mode-0600 JSON file written by the admin API (zenoh-admin/api/sitaware_nvg_import.py), re-read every
cycle so rows added or switched off in the WebUI take effect without a restart:

    {"targets": [{"id": "...", "name": "sw-partner", "url": "https://.../export2.0/<id>",
                  "enabled": true, "tls_verify": true, "ca_file": "/path/to/ca.pem", "shapes": false}]}

`ca_file` (optional) is a PEM bundle that signed that SitaWare's certificate: the proper answer when its CA is not
in the system store. `tls_verify: false` skips verification and is a last resort for an isolated lab.

The URL is the only protection of the feed, so it is treated as a password: it lives only in that file, is never
printed (logs carry the target name and host only), and a failed request reports the reason, not the address.
The same file's neighbour `<config>.status.json` receives one line of status per target for the WebUI.

Two guards stop loops. Every published track carries `_ingress: "sitaware_nvg"`, which sitaware_layer.py (the NVG feed
SitaWare polls) refuses to send out again, so a partner's units imported here never return to a SitaWare as copies.
The marker id is namespaced with the target name (`<name>:<id in that SitaWare>`), so two SitaWares that number
their markers alike cannot overwrite each other in TAK, which keys markers by uid alone.
And objects whose uri starts with `urn:efdi:` are dropped (SITAWARE_NVG_SKIP_URI_PREFIXES, comma-separated): they
are what EFDI itself pushed to that SitaWare, and taking them back would loop them forever.

  EFDI_SITAWARE_NVG_IMPORT_PATH      config file (default $POD_STATE_DIR/zenoh/sitaware-nvg-import.json)
  SITAWARE_NVG_POLL_S                seconds between polls of each target (default 10, minimum 2)
  SITAWARE_NVG_REPUBLISH_S           an unchanged object is re-sent after this many seconds (default 60)
  SITAWARE_NVG_ALLOW_INSECURE_HTTP   1 to accept http:// URLs (an isolated lab only; default https only)

NVG's speed attribute is in knots (nvg.data.xsd, as sitaware_layer.py already relies on); course is degrees.
A 20-digit symbol code is APP-6(D): affiliation is digit 4, symbol set digits 5-6 (the same reading
sitaware_layer.py and ffi.py use). It is kept unchanged on the track; only the topic is derived from it.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import stat
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from namespace_prefix import topic_root
from protocols.vendors.sitaware import nvg as _nvg
# INGRESS_TAG is the echo guard sitaware_layer.py honours: a track tagged like it is never written back into a SitaWare's NVG import
# subscription (it still goes to TAK). Together with the urn:efdi: filter, nothing loops.
from protocols.vendors.sitaware.nvg import INGRESS_TAG, KNOTS_TO_MS, SOURCE_PREFIX, _finite  # noqa: F401

MAX_BODY = 20_000_000
HTTP_TIMEOUT_S = 30

_ROOT = Path(__file__).resolve().parents[3]
_STATE_DIR = Path(os.environ.get("POD_STATE_DIR", str(_ROOT / "state")))
CONFIG_PATH = Path(os.environ.get(
    "EFDI_SITAWARE_NVG_IMPORT_PATH", str(_STATE_DIR / "zenoh" / "sitaware-nvg-import.json")))
STATUS_PATH = CONFIG_PATH.with_name(CONFIG_PATH.name + ".status.json")
PUBLISHED_PATH = CONFIG_PATH.with_name("sitaware-nvg-published.json")

POLL_S = max(2.0, float(os.environ.get("SITAWARE_NVG_POLL_S", "10")))
REPUBLISH_S = max(5.0, float(os.environ.get("SITAWARE_NVG_REPUBLISH_S", "60")))
ALLOW_HTTP = os.environ.get("SITAWARE_NVG_ALLOW_INSECURE_HTTP", "") == "1"
SKIP_URI_PREFIXES = tuple(
    p.strip() for p in os.environ.get("SITAWARE_NVG_SKIP_URI_PREFIXES", "urn:efdi:").split(",") if p.strip())
ZENOH_RETRY_S = 5



def parse_nvg(body: bytes, source: str, now: float | None = None,
              skip_prefixes: tuple = SKIP_URI_PREFIXES, shapes: bool = False) -> tuple[list[dict], dict]:
    """Tracks from an NVG document and counts of what was seen and left out (the pure parser is protocols/vendors/sitaware/nvg.py; this binds the
    operator's own echo-guard prefixes)."""
    return _nvg.parse_nvg(body, source, now, skip_prefixes, shapes)


def _host(url: str) -> str:
    return urlsplit(url).hostname or "?"


def _valid_url(url: str) -> bool:
    return url.startswith("https://") or (ALLOW_HTTP and url.startswith("http://"))


def fetch(url: str, tls_verify: bool, ca_file: str | None = None) -> bytes:
    """GET the export. Errors name the reason, never the address."""
    request = urllib.request.Request(url, headers={"Accept": "application/xml, text/xml"})
    try:
        context = ssl.create_default_context(cafile=ca_file or None)
    except (OSError, ssl.SSLError):
        raise RuntimeError("the CA file could not be read") from None
    if not tls_verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(request, context=context, timeout=HTTP_TIMEOUT_S) as response:
            body = response.read(MAX_BODY + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError("HTTP {}".format(exc.code)) from None
    except urllib.error.URLError as exc:
        raise RuntimeError("connection failed: {}".format(type(exc.reason).__name__)) from None
    except (OSError, ValueError) as exc:
        raise RuntimeError("request failed: {}".format(type(exc).__name__)) from None
    if len(body) > MAX_BODY:
        raise RuntimeError("export larger than 20 MB")
    return body


def load_targets(path: Path = CONFIG_PATH) -> list[dict]:
    return _read_targets(path)[0]


def _read_targets(path: Path) -> tuple[list[dict], bool]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], False
    if not isinstance(data, dict) or not isinstance(data.get("targets"), list):
        return [], False
    targets = data["targets"]
    out = []
    for item in targets:
        if (not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key]
                                                  for key in ("id", "name", "url"))
                or not isinstance(item.get("enabled", True), bool)):
            return [], False
        if item.get("enabled", True):
            out.append(item)
    return out, True


def _load_published(path: Path = PUBLISHED_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, list):
        return {}
    return {(item["target"], item["uid"]): (None, 0.0, item["topic"])
            for item in data if isinstance(item, dict)
            and all(isinstance(item.get(key), str) and item[key] for key in ("target", "uid", "topic"))}


def _save_published(sent: dict, path: Path = PUBLISHED_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".nvg-import-published.", dir=str(path.parent), text=True)
    try:      # mkstemp made it readable for its owner only
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump([{"target": target, "uid": uid, "topic": topic}
                       for (target, uid), (_, _, topic) in sent.items()], handle, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def write_status(status: dict, path: Path = STATUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".nvg-import-status.", dir=str(path.parent), text=True)
    try:
        os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(status, handle, sort_keys=True, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _fingerprint(track: dict) -> tuple:
    geometry = track.get("geometry")
    return (track["lat_deg"], track["lon_deg"], track["sidc"], track["callsign"],
            track.get("heading_deg"), track.get("speed_ms"),
            json.dumps(geometry, sort_keys=True) if geometry else None, track.get("shape_stroke"), track.get("shape_fill"))


def key_for(track: dict, source: str) -> str:
    """The object key of an imported item. `source` is one per import target, so two targets never share a key."""
    hints = _nvg.hints_for(track)
    return "/".join((topic_root(), hints["domain"], source, "c2" if hints["domain"] == "air" else "rest", hints["affiliation"], hints["entity"]))


def publish(session, track: dict, source: str, verbose: bool) -> str:
    from protocols.vendors.random.gateway import publish_dual
    from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack

    track.setdefault("target_type", _nvg.hints_for(track)["entity"])
    prefix = key_for(track, source)
    from protocols.vendors.random.track_views import add_version, semantic_topic
    topic = add_version(semantic_topic(prefix, track))
    publish_dual(session, prefix, track, NormalizedTrack)
    if verbose:
        print("PUB {} {} lat={} lon={}".format(source, track["callsign"][:24], track["lat_deg"], track["lon_deg"]), flush=True)
    return topic


def retract(session, target_id: str, uid: str, topic: str, now: float) -> None:
    session.put(topic, json.dumps({"uid": uid, "_delete": True, "_ts": now,
                                  "_src": SOURCE_PREFIX + target_id}).encode())


def poll_target(target: dict, session, sent: dict, verbose: bool, dry_run: bool = False) -> dict:
    """One poll of one target; returns its status entry. `sent` holds what was last published per object."""
    source = SOURCE_PREFIX + target["name"]
    started = time.time()
    entry = {"name": target["name"], "host": _host(target["url"]), "at": started, "ok": False, "error": None}
    try:
        if not _valid_url(target["url"]):
            raise RuntimeError("the URL must use https://")
        body = fetch(target["url"], target.get("tls_verify", True) is not False, target.get("ca_file"))
        tracks, counts = parse_nvg(body, source, started, shapes=target.get("shapes") is True)
        published = 0
        present = set()
        for track in tracks:
            key = (target["id"], track["uid"])
            present.add(key)
            fp = _fingerprint(track)
            previous = sent.get(key)
            if previous is None or previous[0] != fp or started - previous[1] >= REPUBLISH_S:
                from protocols.vendors.random.track_views import add_version, semantic_topic
                topic = add_version(semantic_topic(key_for(track, source), track))
                if previous is not None and previous[2] != topic and not dry_run:
                    retract(session, target["id"], track["uid"], previous[2], started)
                if not dry_run:
                    publish(session, track, source, verbose)
                sent[key] = (fp, started, topic)
                published += 1
        if not dry_run:
            for key in [key for key in sent if key[0] == target["id"] and key not in present]:
                _, _, topic = sent.pop(key)
                retract(session, key[0], key[1], topic, started)
        if not dry_run:
            from protocols.vendors.random.data_stats import record_in
            record_in("c2-sitaware-nvg-pull-" + target["name"], len(body))
        entry.update(ok=True, published=published, bytes=len(body), **counts)
    except Exception as exc:  # one broken target must not stop the others
        entry["error"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    return entry


def run(args) -> None:
    session = None
    if not args.dry_run:
        from protocols.vendors.random.gateway import open_session
        while session is None:
            try:
                session = open_session()
            except Exception as exc:
                print("SitaWare NVG Zenoh connect failed: {} - retry in {}s".format(type(exc).__name__, ZENOH_RETRY_S), flush=True)
                time.sleep(ZENOH_RETRY_S)
    print("SitaWare NVG bridge started (poll {}s, config {})".format(POLL_S, CONFIG_PATH), flush=True)
    sent: dict = _load_published()
    warned: set = set()
    while True:
        targets, config_valid = _read_targets(CONFIG_PATH)
        status = {}
        for target in targets:
            if target.get("tls_verify", True) is False and target["id"] not in warned:
                warned.add(target["id"])
                print("WARNING: TLS verification is OFF for target {} ({})".format(target["name"], _host(target["url"])), flush=True)
            entry = poll_target(target, session, sent, args.verbose, args.dry_run)
            status[target["id"]] = entry
            if entry["ok"]:
                if args.verbose or entry.get("published"):
                    print("{}: {} points, {} shapes, {} published, {} echo skipped".format(
                        entry["name"], entry["points"], entry["shapes"], entry["published"], entry["echo"]), flush=True)
            else:
                print("{}: {}".format(entry["name"], entry["error"]), flush=True)
        if config_valid:
            live = {t["id"] for t in targets}
            for key in [key for key in sent if key[0] not in live]:
                _, _, topic = sent.pop(key)
                if not args.dry_run:
                    retract(session, key[0], key[1], topic, time.time())
        if not args.dry_run:
            try:
                _save_published(sent)
            except OSError as exc:
                print("could not save NVG publication state: {}".format(type(exc).__name__), flush=True)
        try:
            write_status(status)
        except OSError as exc:
            print("could not write status: {}".format(type(exc).__name__), flush=True)
        if args.once:
            return
        time.sleep(POLL_S)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="SitaWare NVG 2.0 export -> Zenoh bridge")
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--once", action="store_true", help="poll every target once and exit")
    ap.add_argument("--dry-run", action="store_true", help="fetch and parse, publish nothing, no Zenoh session")
    run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
