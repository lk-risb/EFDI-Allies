#!/usr/bin/env python3
"""Relay raw ASTERIX topics from an upstream Zenoh router to this pod.

The radar-side publisher owns UDP framing and publishes complete ASTERIX data
blocks on ``<root>/raw/asterix/catN``. This bridge subscribes to every category
at the upstream router, validates the ASTERIX header, and republishes the exact
bytes to the equivalent local topic. Category-specific ``cat.py`` processes do
the decoding after the frame has entered the local router.
"""

from __future__ import annotations

import os
import struct
import time
from namespace_prefix import topic_root

from bridges.vendors.random.raw_relay import CountedRelay, RecentFrames, put_once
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
    return put_once(local_session, destination, frame, recent)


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
    relay = CountedRelay("ASTERIX", lambda sample, root: relay_sample(local_session, sample, upstream_root=root, recent=recent))

    from protocols.vendors.random.feed_lease import WARM_S, Leases
    leases = Leases(local_session, LOCAL_ROOT, warm_s=WARM_S)

    def on_sample(sample, upstream_root: str) -> None:
        if upstream_root != LOCAL_ROOT and not leases.holding(upstream_root):
            return                      # another gateway of this prefix decodes this edge now (feed_lease.Leases); this one stays subscribed
        relay.on_sample(sample, upstream_root)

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
        relay.say_stopped()


if __name__ == "__main__":
    run()
