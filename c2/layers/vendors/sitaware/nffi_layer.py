#!/usr/bin/env python3
"""nffi_layer.py - TAK users as an NFFI (STANAG 5527) force-tracking feed for a C2 system that reads NFFI.

The feed is written for whatever receives it: this layer connects out to a client that waits on a port (NFFI_LAYER_CONNECT=host:port, and
keeps reconnecting) or serves a listening port a receiver dials in to (NFFI_LAYER_PORT). Whoever is connected gets the current tracks at
once and then every update, as NFFI XML documents (NFFI_LAYER_VERSION: 1.3 by default; namespace urn:nato:fft:protocols:nffi13 or
nffi14, one NFFIMessage with one track each, each behind a 16-byte IP1 header); the table is re-sent every NFFI_LAYER_REFRESH_S.
A user that stands still (no speed) is sent when something in its message other than the time changes, and otherwise every
NFFI_LAYER_KEEPALIVE_S; a receiver that connects gets the whole table at once.
What a particular C2 system needs (SitaWare's IP1 Client form, the tested version) is in that system's bridge
(bridges/vendors/sitaware/sitaware_bridge.py), not here.

What is sent: the friendly unit tracks of TAK clients, which tak_bridge.py publishes under <ORG>/land/tak/**/friendly/<eud|hq|vehicle>/** (only a
track that reports its TAK device, platform, team or role, so a marker a user placed is not a force track; how the position was
made, GPS or typed in by hand, does not matter, only a position of exactly 0,0 is dropped). The messages are written by the
transformer (layers/vendors/sitaware/force_tracks.py, the writer direct mode uses too); this layer keeps the connections, the table,
the timing, the framing and the release rules. The NFFI fields follow the NC3A schema:
  trackSource   system EFDI-<this pod's namespace>, subsystem TAK, country NFFI_COUNTRY, transponderId the TAK uid
  dateTime      the time of the position report, UTC, 14 digits
  coordinates   latitude, longitude, altitude (m)
  bearing/speed heading, speed in km/h
  unitSymbol    a 15-character APP-6 SIDC (letters, no wildcards): friendly ground unit, Team/Crew echelon, the function of the role
  unitShortName the callsign;  operStatusData/remarks  "<team> <role>"
The feed carries live positions of the TAK users and has no login or encryption. Connecting out opens no port here; a listening port
should be bound to the VPN address only, with the receiver in NFFI_LAYER_ALLOW.
The framing (header byte 0x04, time, length) is the one NFFI IP1 servers write (transformer/docs/references/nffi/NFFI.md). Another receiver may want
another version or framing: NFFI_LAYER_VERSION=1.4 and NFFI_LAYER_FRAMING.

Env (at least one of NFFI_LAYER_CONNECT and NFFI_LAYER_PORT is required; the layer does not start without one):
  NFFI_LAYER_CONNECT     host:port of the NFFI client to connect out to (comma-separated for several)
  NFFI_LAYER_RECONNECT_S seconds between connection attempts (default 10)
  NFFI_LAYER_PORT        TCP port to listen on, if the receiver dials in instead
  NFFI_LAYER_BIND        address to listen on (default 127.0.0.1: set the one address the receiver reaches, e.g. the VPN address)
  NFFI_LAYER_ALLOW       comma-separated source addresses that may connect (default: any that can reach the port)
  NFFI_COUNTRY           3-letter country code in trackSource (default XXX: set it)
  NFFI_LAYER_VERSION     NFFI version of the documents: 1.3 or 1.4 (default 1.3)
  NFFI_LAYER_FRAMING     how each document is written on the socket: ip1 (default: SitaWare's 16-byte header in front), xml (XML
                         declaration, newline after), nodecl (no declaration), length (4-byte big-endian length in front) or nul
                         (a 0 byte after)
  NFFI_LAYER_C2          name of the C2 system that receives this feed, for the console's push counters (default sitaware)
  NFFI_LAYER_STALE_S     drop a track this long after its last report (default 600)
  NFFI_LAYER_REFRESH_S   re-send the moving tracks this often (default 30)
  NFFI_LAYER_KEEPALIVE_S re-send a standing track that did not change this often (default 60; 0 = like a moving one). FFI_LAYER_KEEPALIVE_S
                         for ffi_layer
"""

import argparse
import os
import re
import signal
import socket
import sys
import threading
import time

from layers.vendors.sitaware import force_tracks
from layers.vendors.sitaware.force_tracks import unit_symbol                # also this layer's name for it (tests)
from namespace_prefix import topic_root
from protocols.vendors.random import finite, fusion
from protocols.vendors.random.output_gate import SHOW, OutputGate
from protocols.vendors.random.data_stats import record_out
from protocols.vendors.random.tak_transport import _enable_keepalive
from protocols.vendors.random.gateway import open_session, subscribe

TOPIC_ROOT = topic_root()
NFFI_VERSION = "1.4" if os.environ.get("NFFI_LAYER_VERSION", "").strip() == "1.4" else "1.3"
C2_NAME = (os.environ.get("NFFI_LAYER_C2", "sitaware").strip().lower() or "sitaware")   # which C2 card counts this feed (api/downstream.py)
NFFI_NS = "urn:nato:fft:protocols:nffi" + ("14" if NFFI_VERSION == "1.4" else "13")
COUNTRY = (os.environ.get("NFFI_COUNTRY") or "XXX").strip().upper()[:3]
FRAMING = os.environ.get("NFFI_LAYER_FRAMING", "ip1").strip().lower()


def _header_number(name: str, limit: int) -> int:
    """An optional header number from the environment; 0 (what SitaWare 6.21 accepts) when unset or out of range."""
    try:
        value = int(os.environ.get(name, "0") or 0)
    except ValueError:
        return 0
    return value if 0 <= value < limit else 0


HEADER_SYSTEM = _header_number("NFFI_LAYER_HEADER_SYSTEM", 256)        # header byte 8
HEADER_SUBSYSTEM = _header_number("NFFI_LAYER_HEADER_SUBSYSTEM", 256)  # header byte 9
HEADER_COUNTRY = _header_number("NFFI_LAYER_HEADER_COUNTRY", 1024)     # header bytes 10-11, ISO 3166 numeric
STALE_S = float(os.environ.get("NFFI_LAYER_STALE_S", "600"))
REFRESH_S = float(os.environ.get("NFFI_LAYER_REFRESH_S", "30"))
KEEPALIVE_S = 60.0                        # what stands still and does not change is sent again this often (NFFI_LAYER_KEEPALIVE_S)
SYSTEM = fusion.own_force_track_system()       # "EFDI-" and this pod's namespace: fusion drops our own tracks that come back by it
TOPICS = tuple("{}/{}/tak/**".format(TOPIC_ROOT, domain) for domain in ("land", "air", "sea"))      # a pilot or a boat crew is a TAK user too


def track_message(track: dict, now: float | None = None) -> bytes | None:
    """One NFFIMessage with one track for a TAK client's friendly unit track, framed by NFFI_LAYER_FRAMING; None when it has no usable
    position or is not a TAK client."""
    sender = force_tracks.Sender(system=SYSTEM, country=COUNTRY if re.fullmatch("[A-Z]{3}", COUNTRY) else None, version=NFFI_VERSION,
                                 clean_role_first=True)
    found = force_tracks.nffi_document(track, sender, now)
    if found is None:
        return None
    body, when = found
    return frame((b"" if FRAMING == "nodecl" else force_tracks.XML_DECLARATION) + body + b"\n", now=when)


def ip1_header(message_type: int, length: int, now: float | None = None) -> bytes:
    """The 16-byte header SitaWare 6.21 writes in front of each NFFI (type 0x04) or FFI (type 0x14, ffi_layer.py) document."""
    return force_tracks.ip1_header(message_type, length, now or time.time(), HEADER_SYSTEM, HEADER_SUBSYSTEM, HEADER_COUNTRY)


def frame(document: bytes, now: float | None = None) -> bytes:
    """One document as it is written on the socket, by NFFI_LAYER_FRAMING."""
    if FRAMING == "ip1":
        return ip1_header(0x04, len(document), now) + document
    if FRAMING == "length":
        return len(document).to_bytes(4, "big") + document
    if FRAMING == "nul":
        return document + b"\x00"
    return document


class NffiFeed:
    """The table of tracks and the clients connected to the listening socket."""

    def __init__(self, builder=None, stale_s: float | None = None, keepalive_s: float = KEEPALIVE_S):
        self._build = builder or track_message          # ffi_layer.py passes its own message builder
        self._stale_s = STALE_S if stale_s is None else stale_s
        self._keepalive_s = keepalive_s                 # 0: what stands still is sent like everything else
        self._tracks: dict = {}                 # uid -> (time last reported, message, track, what stands still or None, time sent or None)
        self._clients: list = []
        self._lock = threading.Lock()
        self._wire = threading.Lock()           # one message at a time on a connection: a new one gets the table while updates go on
        self.policy = OutputGate("sitaware", "SITAWARE", duplicates=False)      # what may go to SitaWare, and as what
        self.gate = None                        # callable -> bool; False = another gateway feeds this SitaWare now (feed_lease.py)

    def update(self, track: dict, now: float | None = None, key: str = "") -> None:
        now = time.time() if now is None else now
        uid = str(track.get("uid") or "")
        verdict, shown = self.policy.judge(track, key or uid)
        message = self._build(shown, now) if verdict == SHOW else None
        with self._lock:
            if verdict != SHOW:
                self._tracks.pop(uid, None)
                return
            if message is None:
                return
            still = None
            if self._keepalive_s and not finite.number(shown.get("speed_ms")):       # no speed, or a speed of 0
                still = self._build(dict(shown, cot_time_epoch_s=1.0, _ts=1.0), 1.0)    # the message without its times
            old = self._tracks.get(uid)
            sent = old[4] if old and still and old[3] == still else None
            due = sent is None or now - sent >= self._keepalive_s
            self._tracks[uid] = (now, message, track, still, now if due else sent)
        if due and not self._send(message):
            self._unsent(uid)

    def _unsent(self, uid: str) -> None:
        with self._lock:
            if uid in self._tracks:
                self._tracks[uid] = (*self._tracks[uid][:4], None)

    def messages(self, now: float | None = None) -> list:
        now = time.time() if now is None else now
        with self._lock:
            for uid in [u for u, row in self._tracks.items() if now - row[0] > self._stale_s or not self.policy.allowed(row[2])]:
                self._tracks.pop(uid)
            return [row[1] for row in self._tracks.values()]

    def _feeds(self) -> bool:
        return self.gate is None or self.gate()

    def _send(self, data: bytes) -> bool:
        if not self._feeds():
            return False                        # the table is kept; refresh() sends it all once this gateway becomes the feeder
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                with self._wire:
                    client.sendall(data)
                record_out("egress-c2-{}-push-{}".format(C2_NAME, os.path.basename(sys.argv[0]).removesuffix(".py")), len(data))
            except OSError:
                self._drop(client)
        return True

    def _drop(self, client) -> None:
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)
        try:
            client.close()
        except OSError:
            pass

    def add_client(self, client) -> None:
        with self._lock:
            self._clients.append(client)
        if not self._feeds():
            return
        for message in self.messages():
            try:
                with self._wire:
                    client.sendall(message)
            except OSError:
                self._drop(client)
                return

    def refresh(self) -> None:
        """Send the table again, but what stands still only when its keep-alive is due."""
        now = time.time()
        self.messages(now)                      # drops the silent and what may no longer go
        if not self._feeds():                   # another gateway feeds the receiver now: all of it again when this one takes over
            for uid in list(self._tracks):
                self._unsent(uid)
            return
        with self._lock:
            table = list(self._tracks.items())
        for uid, (_, message, _, still, sent) in table:
            if still and sent is not None and now - sent < self._keepalive_s:
                continue
            if not self._send(message):
                self._unsent(uid)
                continue
            with self._lock:
                if uid in self._tracks:
                    self._tracks[uid] = (*self._tracks[uid][:4], now)

    def connect_out(self, host: str, port: int, stop: threading.Event, retry_s: float = 10.0):
        """Keep a connection to host:port (an NFFI client): send the table when it is made and then every update. Only while this gateway
        is the feeder: SitaWare takes one connection on this port, a second one closes the first."""
        def loop():
            while not stop.is_set():
                if not self._feeds():
                    stop.wait(1.0)
                    continue
                try:
                    client = socket.create_connection((host, port), timeout=10)
                    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)       # no 40 ms wait for more data
                    _enable_keepalive(client)             # with no TAK user online nothing is sent: only this finds a dead receiver
                except OSError as exc:
                    print("NFFI connect to {}:{} failed: {} - retry in {:.0f}s".format(host, port, exc, retry_s), flush=True)
                    stop.wait(retry_s)
                    continue
                print("NFFI connected to {}:{}".format(host, port), flush=True)
                self.add_client(client)
                while not stop.is_set() and self._feeds():     # until the peer closes: a read that returns nothing
                    try:
                        client.settimeout(1.0)
                        if client.recv(4096) == b"":
                            break
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                self._drop(client)
                print("NFFI connection to {}:{} closed{}".format(host, port, " - reconnecting" if self._feeds() else ": another gateway feeds it"), flush=True)
                stop.wait(retry_s)
        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        return thread

    def serve(self, host: str, port: int, stop: threading.Event, allow=None):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        server.listen(8)
        server.settimeout(1.0)

        def accept():
            while not stop.is_set():
                try:
                    client, address = server.accept()
                    client.settimeout(10)                 # for each send: a receiver that does not read must not hold up the others
                    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if allow and address[0] not in allow:
                    print("NFFI connection from {} refused (not in the allowed sources)".format(address[0]), flush=True)
                    client.close()
                    continue
                print("NFFI client connected: {}:{}".format(*address[:2]), flush=True)
                self.add_client(client)
            server.close()
        threading.Thread(target=accept, daemon=True).start()
        return server


def sample_handler(feed: NffiFeed):
    def on_sample(sample) -> None:
        key = str(sample.key_expr)
        track = feed.policy.read(sample)
        if track is not None and "/friendly/" in key:
            feed.update(track, key=key)
    return on_sample


def run(prefix: str = "NFFI_LAYER", builder=None, label: str = "NFFI", description: str = "TAK users -> NFFI force-tracking feed") -> None:
    """The layer's main loop; ffi_layer.py calls it with its own env prefix, message builder and label."""
    env = lambda name, default="": os.environ.get("{}_{}".format(prefix, name), default)
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--connect", action="append", default=[h for h in env("CONNECT").replace(" ", "").split(",") if h],
                        help="host:port of the client to connect out to (repeatable)")
    parser.add_argument("--port", type=int, default=int(env("PORT") or 0))
    parser.add_argument("--bind", default=env("BIND", "127.0.0.1"))
    args = parser.parse_args()
    if not args.port and not args.connect:
        raise SystemExit("{0}_CONNECT (host:port) or {0}_PORT is required".format(prefix))
    allow = {a.strip() for a in env("ALLOW").split(",") if a.strip()}
    feed, stop = NffiFeed(builder, float(env("STALE_S", "600")), float(env("KEEPALIVE_S") or KEEPALIVE_S)), threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:
            print("{} layer Zenoh connect failed: {} - retry in 10s".format(label, exc), flush=True)
            time.sleep(10)

    from protocols.vendors.random.feed_lease import WARM_S, FeedLease, target_id
    _targets = [(t.rpartition(":")[0], t.rpartition(":")[2]) for t in args.connect] or [("listen", args.port)]
    feed.gate = FeedLease(session, TOPIC_ROOT, target_id(label.lower(), _targets), TOPIC_ROOT.rsplit("/", 1)[-1], warm_s=WARM_S).start().holding
    for topic in TOPICS:
        subscribe(session, topic, sample_handler(feed))
    retry_s = float(env("RECONNECT_S", "10"))
    for target in args.connect:
        host, _, port = target.rpartition(":")
        if host and port.isdigit():
            feed.connect_out(host, int(port), stop, retry_s)
            print("{} feed connects out to {}:{} (TAK users from {})".format(label, host, port, ", ".join(TOPICS)), flush=True)
        else:
            print("{}_CONNECT entry {!r} is not host:port, ignored".format(prefix, target), flush=True)
    if args.port:
        feed.serve(args.bind, args.port, stop, allow)
        print("{} feed listening on {}:{} (TAK users from {}); allowed sources: {}".format(
            label, args.bind, args.port, ", ".join(TOPICS), ", ".join(sorted(allow)) or "any that reach the port"), flush=True)
    try:
        while not stop.wait(float(env("REFRESH_S", "30"))):
            feed.refresh()
    finally:
        session.close()


def main() -> None:
    run()


if __name__ == "__main__":
    main()
