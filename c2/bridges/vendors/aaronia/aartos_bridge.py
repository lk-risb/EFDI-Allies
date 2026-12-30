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

import os
import time

from bridges.vendors.random.raw_relay import CountedRelay, RecentFrames, put_once
from namespace_prefix import topic_root
from protocols.vendors.random.gateway import open_session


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


def host_from_key(key: str, root: str) -> str:
    prefix = root.strip("/") + "/raw/aartos/"
    if not key.startswith(prefix):
        raise ValueError("key is outside the configured AARTOS raw root")
    host = key[len(prefix):]
    if not host:
        raise ValueError("AARTOS topic has no host suffix")
    return host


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
    return put_once(local_session, destination, frame, recent)


def run() -> None:
    if not UPSTREAM_ENDPOINT:
        raise SystemExit(
            "AARTOS_ZENOH_UPSTREAM_ENDPOINT is not set "
            "(for the current plaintext test, use tcp/<router-host>:7448)"
        )
    if not UPSTREAM_ROOT or not LOCAL_ROOT:
        raise SystemExit("AARTOS upstream and local topic roots must not be empty")

    local_session = open_session(LOCAL_ENDPOINT)
    upstream_session = open_session(UPSTREAM_ENDPOINT, local=False)
    recent = RecentFrames()
    selector = UPSTREAM_ROOT + "/raw/aartos/**"
    relay = CountedRelay("AARTOS", lambda sample: relay_sample(local_session, sample, recent=recent))

    subscriber = upstream_session.declare_subscriber(selector, relay.on_sample)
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
        relay.say_stopped()


if __name__ == "__main__":
    run()
