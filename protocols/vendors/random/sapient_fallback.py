"""Let an output layer draw an object that reached the fabric only as SAPIENT.

Every EFDI publisher sends an object in several views (JSON on the bare key, SAPIENT, protobuf), and the layers build
their output from the JSON one because it carries EFDI-only fields (full SIDC, shape styles, stale time). A source that
publishes the SAPIENT view alone (a partner, an edge translator) would be invisible to them. This wrapper sits in front
of a layer's JSON handler: JSON samples pass straight through; a SAPIENT sample is decoded and handed to the same
handler as a synthetic JSON sample, but only when no JSON sample for that object has been seen, so an object that
arrives in both forms is drawn once and from the richer form. Protobuf and raw views are dropped here.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

GRACE_S = 2.0           # SAPIENT is published just before its JSON twin: wait this long for the twin before drawing from SAPIENT
JSON_TTL_S = 60.0       # a JSON sample this recent means the object has a JSON source
_MAX_SEEN = 20000

_VIEWS = ("sapient", "proto", "raw", "asterix")


def split_key(key: str) -> tuple[str, str]:
    """(object key, view) of a track key: …/{id}/sapient/tracks/v1 -> (…/{id}, "sapient"); a bare …/{id}/tracks/v1 is the JSON view."""
    parts = key.split("/")
    if len(parts) >= 2 and parts[-2] == "tracks" and parts[-1][:1] == "v" and parts[-1][1:].isdigit():
        parts = parts[:-2]
    view = "json"
    if parts and parts[-1] in _VIEWS:
        view = parts.pop()
    return "/".join(parts), view


class SapientFallback:
    def __init__(self, handler, grace_s: float = GRACE_S, clock=time.monotonic):
        self._handler = handler
        self._grace_s = grace_s
        self._clock = clock
        self._lock = threading.Lock()
        self._json_seen: dict[str, float] = {}
        self._pending: dict[str, tuple[float, bytes]] = {}
        self._decoder = None

    def __call__(self, sample) -> None:
        base, view = split_key(str(sample.key_expr))
        if view == "json":
            with self._lock:
                self._json_seen[base] = self._clock()
                if len(self._json_seen) > _MAX_SEEN:
                    oldest = sorted(self._json_seen, key=self._json_seen.get)[: _MAX_SEEN // 4]
                    for key in oldest:
                        del self._json_seen[key]
            self._handler(sample)
        elif view == "sapient":
            self._offer(base, bytes(sample.payload))

    def _offer(self, base: str, payload: bytes) -> None:
        now = self._clock()
        with self._lock:
            if now - self._json_seen.get(base, -JSON_TTL_S) < JSON_TTL_S:
                return                                   # this object has a JSON source
            first = base not in self._pending
            self._pending[base] = (now, payload)         # a newer SAPIENT update replaces an unsent one
        if first:
            timer = threading.Timer(self._grace_s, self._flush, (base,))
            timer.daemon = True
            timer.start()

    def _flush(self, base: str) -> None:
        with self._lock:
            offered_at, payload = self._pending.pop(base, (0.0, b""))
            if not payload or self._json_seen.get(base, -1.0) >= offered_at:
                return                                   # the JSON twin arrived during the wait
            track = self._decode(payload)
        if track is not None:
            track["derived"] = "sapient"         # translated from a feed that is already a common format; the JSON original never arrived
            self._handler(SimpleNamespace(key_expr=base + "/tracks/v1", payload=json.dumps(track).encode()))

    def _decode(self, payload: bytes) -> dict | None:
        from protocols.vendors.sapient.flex335 import SapientDecoder
        if self._decoder is None:
            self._decoder = SapientDecoder()
        try:
            event = self._decoder.decode(payload)
        except Exception as exc:  # noqa: BLE001 — a bad frame must not stop the subscriber
            print("SAPIENT view ignored: {}".format(exc), flush=True)
            return None
        return event.track if event.kind in ("detection_report", "alert") else None
