#!/usr/bin/env python3
"""Relay raw ASTERIX topics from an upstream Zenoh router to this pod.

The radar-side publisher owns UDP framing and publishes complete ASTERIX data
blocks on ``<root>/raw/asterix/catN``. This bridge subscribes to every category
at the upstream router, validates the ASTERIX header, and republishes the exact
bytes to the equivalent local topic. Category-specific ``cat.py`` processes do
the decoding after the frame has entered the local router.
"""

from __future__ import annotations

import hashlib
import os
import struct
import threading
import time
from collections import OrderedDict
from namespace_prefix import topic_root

import zenoh
from protocols.vendors.random.gateway import open_session, subscribe

UPSTREAM_ENDPOINT = os.environ.get(
    "ASTERIX_ZENOH_UPSTREAM_ENDPOINT", ""
).strip()
# Every edge router on the Config page's list is read (edge_roots.py); this names more topic roots, comma-separated.
UPSTREAM_ROOTS = [
    root.strip().strip("/")
    for root in os.environ.get("ASTERIX_ZENOH_UPSTREAM_ROOT", topic_root()).split(",")
    if root.strip().strip("/")
]
# Edges that translate ASTERIX themselves (EDGE_TRANSLATE=1 there) are not decoded here again:
# their raw frames stay on the router for archive and replay, their finished tracks are adopted by translated_ingest_bridge.py.
TRANSLATED_ROOTS = {r.strip().strip("/") for r in os.environ.get("EDGE_TRANSLATES_ROOTS", "").split(",") if r.strip().strip("/")}
UPSTREAM_ROOTS = [root for root in UPSTREAM_ROOTS if root not in TRANSLATED_ROOTS]
UPSTREAM_ROOT = UPSTREAM_ROOTS[0] if UPSTREAM_ROOTS else ""
LOCAL_ENDPOINT = os.environ.get(
    "ZENOH_LOCAL_ENDPOINT", "tcp/127.0.0.1:7448"
).strip()
LOCAL_ROOT = topic_root().strip("/")

_RECENT_TTL_S = 1.0
_RECENT_LIMIT = 4096


def category_from_key(key: str, root: str) -> int:
    prefix = root.strip("/") + "/raw/asterix/cat"
    if not key.startswith(prefix):
        raise ValueError("key is outside the configured ASTERIX raw root")
    suffix = key[len(prefix):]
    if not suffix.isdigit():
        raise ValueError("ASTERIX topic category is not numeric")
    category = int(suffix)
    if not 0 <= category <= 255:
        raise ValueError("ASTERIX topic category is outside 0..255")
    return category


def validate_frame(frame: bytes, expected_category: int) -> None:
    if len(frame) < 3:
        raise ValueError("ASTERIX frame is shorter than its header")
    category, declared_length = struct.unpack(">BH", frame[:3])
    if category != expected_category:
        raise ValueError(
            "topic CAT-{} contains CAT-{}".format(expected_category, category)
        )
    if declared_length != len(frame):
        raise ValueError(
            "ASTERIX length {} does not match {} received bytes".format(
                declared_length, len(frame)
            )
        )


class RecentFrames:
    """Bounded short-lived fingerprint cache used to stop router reflections."""

    def __init__(
        self,
        ttl_s: float = _RECENT_TTL_S,
        limit: int = _RECENT_LIMIT,
    ) -> None:
        self.ttl_s = ttl_s
        self.limit = limit
        self._items: OrderedDict[bytes, float] = OrderedDict()
        self._lock = threading.Lock()

    def seen(self, key: str, frame: bytes, now: float | None = None) -> bool:
        timestamp = time.monotonic() if now is None else now
        fingerprint = hashlib.blake2s(
            key.encode("utf-8") + b"\0" + frame,
            digest_size=16,
        ).digest()
        with self._lock:
            cutoff = timestamp - self.ttl_s
            while self._items:
                _, oldest = next(iter(self._items.items()))
                if oldest >= cutoff:
                    break
                self._items.popitem(last=False)
            if fingerprint in self._items:
                self._items.move_to_end(fingerprint)
                self._items[fingerprint] = timestamp
                return True
            self._items[fingerprint] = timestamp
            while len(self._items) > self.limit:
                self._items.popitem(last=False)
        return False


def relay_sample(
    local_session,
    sample,
    *,
    upstream_root: str = UPSTREAM_ROOT,
    local_root: str = LOCAL_ROOT,
    recent: RecentFrames,
) -> str | None:
    source_key = str(sample.key_expr)
    category = category_from_key(source_key, upstream_root)
    frame = bytes(sample.payload)
    validate_frame(frame, category)
    destination = "{}/raw/asterix/cat{}".format(local_root.strip("/"), category)
    if recent.seen(destination, frame):
        return None
    local_session.put(
        destination,
        frame,
        encoding=zenoh.Encoding.APPLICATION_OCTET_STREAM,
    )
    return destination


def run() -> None:
    if not UPSTREAM_ENDPOINT:
        raise SystemExit(
            "ASTERIX_ZENOH_UPSTREAM_ENDPOINT is not set "
            "(for the current plaintext test, use tcp/<router-host>:7448)"
        )
    if not LOCAL_ROOT:
        raise SystemExit("the gateway's own topic root must not be empty")

    while True:
        try:
            local_session = open_session()
            break
        except Exception as exc:
            print("ASTERIX bridge local Zenoh connect failed: {} — retry in 10s".format(exc), flush=True)
            time.sleep(10)
    while True:
        try:
            upstream_session = open_session(UPSTREAM_ENDPOINT, local=False)
            break
        except Exception as exc:
            print("ASTERIX bridge upstream Zenoh connect failed: {} — retry in 10s".format(exc), flush=True)
            time.sleep(10)
    recent = RecentFrames()
    relayed = 0
    rejected = 0
    counter_lock = threading.Lock()

    from protocols.vendors.random.feed_lease import WARM_S, Leases
    leases = Leases(local_session, LOCAL_ROOT, warm_s=WARM_S)

    def on_sample(sample, upstream_root: str) -> None:
        nonlocal relayed, rejected
        if upstream_root != LOCAL_ROOT and not leases.holding(upstream_root):
            return                      # another gateway of this prefix decodes this edge now (feed_lease.Leases); this one stays subscribed
        try:
            destination = relay_sample(
                local_session,
                sample,
                upstream_root=upstream_root,
                recent=recent,
            )
        except (TypeError, ValueError) as exc:
            with counter_lock:
                rejected += 1
            print(
                "ASTERIX upstream frame rejected on {}: {}".format(
                    sample.key_expr, exc
                ),
                flush=True,
            )
            return
        if destination is None:
            return
        with counter_lock:
            relayed += 1
            count = relayed
        if count == 1 or count % 1000 == 0:
            print(
                "ASTERIX upstream relay: {} frame(s), latest {}".format(
                    count, destination
                ),
                flush=True,
            )

    from protocols.vendors.random import edge_roots
    edges = edge_roots.Follower(lambda root: subscribe(upstream_session, root + "/raw/asterix/*", lambda sample: on_sample(sample, root)),
                                always=UPSTREAM_ROOTS,
                                never=TRANSLATED_ROOTS | ({LOCAL_ROOT} if UPSTREAM_ENDPOINT == LOCAL_ENDPOINT else set()))    # on our own router: not our own frames
    print(
        "ASTERIX Zenoh ingress {} {} -> {} {}/raw/asterix/catN".format(
            UPSTREAM_ENDPOINT,
            ", ".join(root + "/raw/asterix/*" for root in edges.roots),
            LOCAL_ENDPOINT,
            LOCAL_ROOT,
        ),
        flush=True,
    )
    try:
        edges.run()
    except KeyboardInterrupt:
        pass
    finally:
        edges.undeclare()
        upstream_session.close()
        local_session.close()
        print(
            "ASTERIX Zenoh ingress stopped: {} relayed, {} rejected".format(
                relayed, rejected
            ),
            flush=True,
        )


if __name__ == "__main__":
    run()
