"""Latency stages a service measures about itself, published for the console's Latency panel (api/latency.py).

    reporter = StageReporter("tak_layer")
    reporter.start(session)                      # once, after the Zenoh session is open
    reporter.observe("handle", seconds)          # on every measurement; cheap, thread safe

Every few seconds the reporter publishes one small JSON message to `<root>/_meta/latency/<service>`:
{"<stage>": {"n", "p50_ms", "p95_ms", "p99_ms", "max_ms", "min_ms"}} over the last window. The gateway's Live traffic observer hands it to the console
and does not count it as traffic. Nothing is stored. A reporter without a session just measures and publishes nothing.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque

try:
    from protocols.vendors.random.gateway import TOPIC_ROOT
except Exception:  # noqa: BLE001 - imported in a tool or a test without the gateway environment
    TOPIC_ROOT = ""

WINDOW_S = 30
SAMPLES_MAX = 1000


def _pct(ordered: list[float], q: float) -> float:
    return ordered[min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))] if ordered else 0.0


class StageReporter:
    def __init__(self, service: str, root: str | None = None, every_s: float = 5.0) -> None:
        self.service = service
        self.root = (TOPIC_ROOT if root is None else root).strip("/")
        self.every_s = every_s
        self._lock = threading.Lock()
        self._stages: dict[str, deque] = {}
        self._thread: threading.Thread | None = None

    def observe(self, stage: str, seconds: float, now: float | None = None) -> None:
        if seconds != seconds:
            return
        now = time.time() if now is None else now
        with self._lock:
            ring = self._stages.get(stage)
            if ring is None:
                if len(self._stages) >= 20:
                    return
                ring = self._stages[stage] = deque(maxlen=SAMPLES_MAX)
            ring.append((now, seconds))

    def report(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        out = {}
        with self._lock:
            for stage, ring in self._stages.items():
                values = sorted(v for t, v in ring if now - t <= WINDOW_S)
                if values:
                    out[stage] = {"n": len(values), "p50_ms": round(_pct(values, 0.50) * 1000, 1), "p95_ms": round(_pct(values, 0.95) * 1000, 1),
                                  "p99_ms": round(_pct(values, 0.99) * 1000, 1), "max_ms": round(values[-1] * 1000, 1), "min_ms": round(values[0] * 1000, 1)}
        return out

    def start(self, session) -> None:
        if self._thread is not None or not self.root:
            return
        key = "{}/_meta/latency/{}".format(self.root, self.service)

        def loop() -> None:
            while True:
                time.sleep(self.every_s)
                report = self.report()
                if report:
                    try:
                        session.put(key, json.dumps(report).encode("utf-8"))
                    except Exception:  # noqa: BLE001 - measuring must never stop the service
                        pass

        self._thread = threading.Thread(target=loop, name="latency-report", daemon=True)
        self._thread.start()


def sample_age_s(sample, now: float | None = None) -> float | None:
    """Seconds between the router stamping a sample and now (the sample's Zenoh timestamp), or None when it carries none."""
    stamp = getattr(sample, "timestamp", None)
    if stamp is None:
        return None
    try:
        return (time.time() if now is None else now) - stamp.get_time().timestamp()
    except Exception:  # noqa: BLE001
        return None
