#!/usr/bin/env python3
"""Relay raw AARTOS drone-tracking topics from an upstream Zenoh router to this pod.

EFDI's own aartos_bridge.py polls the Aaronia AARTOS HTTP stream directly and
publishes raw samples on ``<root>/raw/aartos/<host>``. An ally pod has no
network path to that laptop — it only sees EFDI's own Zenoh router — so this
bridge instead subscribes to that same raw topic at the upstream router and
republishes the exact bytes to the equivalent local topic.
``protocols/vendors/aartos/aartos_json.py`` does the decoding after the sample
has entered the local router, same split as the ASTERIX relay
(bridges/vendors/asterix/asterix_bridge.py) alongside protocols/vendors/asterix/cat.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict

import zenoh

from namespace_prefix import topic_root
from zenoh_auth import apply_zenoh_auth


UPSTREAM_ENDPOINT = os.environ.get(
    "AARTOS_ZENOH_UPSTREAM_ENDPOINT", ""
).strip()
UPSTREAM_ROOT = os.environ.get(
    "AARTOS_ZENOH_UPSTREAM_ROOT", topic_root()
).strip().strip("/")
LOCAL_ENDPOINT = os.environ.get(
    "ZENOH_LOCAL_ENDPOINT", "tcp/127.0.0.1:7448"
).strip()
LOCAL_ROOT = topic_root().strip("/")

_RECENT_TTL_S = 1.0
_RECENT_LIMIT = 4096


def host_from_key(key: str, root: str) -> str:
    prefix = root.strip("/") + "/raw/aartos/"
    if not key.startswith(prefix):
        raise ValueError("key is outside the configured AARTOS raw root")
    host = key[len(prefix):]
    if not host:
        raise ValueError("AARTOS topic has no host suffix")
    return host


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


def make_config(endpoint: str, *, local: bool) -> "zenoh.Config":
    config = zenoh.Config()
    config.insert_json5("mode", '"client"')
    config.insert_json5("connect/endpoints", json.dumps([endpoint]))
    if local:
        apply_zenoh_auth(config)
    return config


def relay_sample(
    local_session,
    sample,
    *,
    upstream_root: str = UPSTREAM_ROOT,
    local_root: str = LOCAL_ROOT,
    recent: RecentFrames,
) -> str | None:
    source_key = str(sample.key_expr)
    host = host_from_key(source_key, upstream_root)
    frame = bytes(sample.payload)
    destination = "{}/raw/aartos/{}".format(local_root.strip("/"), host)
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
            "AARTOS_ZENOH_UPSTREAM_ENDPOINT is not set "
            "(for the current plaintext test, use tcp/<router-host>:7448)"
        )
    if not UPSTREAM_ROOT or not LOCAL_ROOT:
        raise SystemExit("AARTOS upstream and local topic roots must not be empty")

    local_session = zenoh.open(make_config(LOCAL_ENDPOINT, local=True))
    upstream_session = zenoh.open(
        make_config(UPSTREAM_ENDPOINT, local=False)
    )
    recent = RecentFrames()
    selector = UPSTREAM_ROOT + "/raw/aartos/**"
    relayed = 0
    rejected = 0
    counter_lock = threading.Lock()

    def on_sample(sample) -> None:
        nonlocal relayed, rejected
        try:
            destination = relay_sample(
                local_session,
                sample,
                recent=recent,
            )
        except (TypeError, ValueError) as exc:
            with counter_lock:
                rejected += 1
            print(
                "AARTOS upstream frame rejected on {}: {}".format(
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
                "AARTOS upstream relay: {} frame(s), latest {}".format(
                    count, destination
                ),
                flush=True,
            )

    subscriber = upstream_session.declare_subscriber(selector, on_sample)
    print(
        "AARTOS Zenoh ingress {} {} -> {} {}/raw/aartos/<host>".format(
            UPSTREAM_ENDPOINT,
            selector,
            LOCAL_ENDPOINT,
            LOCAL_ROOT,
        ),
        flush=True,
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        subscriber.undeclare()
        upstream_session.close()
        local_session.close()
        print(
            "AARTOS Zenoh ingress stopped: {} relayed, {} rejected".format(
                relayed, rejected
            ),
            flush=True,
        )


if __name__ == "__main__":
    run()
