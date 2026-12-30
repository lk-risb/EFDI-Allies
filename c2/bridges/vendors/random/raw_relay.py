"""What the bridges that take raw data from another Zenoh router share (asterix_bridge.py, aartos_bridge.py): the exact bytes go to the own
router once, and what passed or was refused is counted and said."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict

import zenoh

_RECENT_TTL_S = 1.0
_RECENT_LIMIT = 4096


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


def put_once(session, destination: str, frame: bytes, recent: RecentFrames) -> str | None:
    """The bytes as they came, on the own router. -> the key, or None for a reflection."""
    if recent.seen(destination, frame):
        return None
    session.put(destination, frame, encoding=zenoh.Encoding.APPLICATION_OCTET_STREAM)
    return destination


class CountedRelay:
    """Calls `relay` for each sample (-> the key, None for a reflection, or ValueError for what it refuses), and says how much passed."""

    def __init__(self, name: str, relay) -> None:
        self.name = name
        self.relay = relay
        self.relayed = 0
        self.rejected = 0
        self._lock = threading.Lock()

    def on_sample(self, sample, *where) -> None:
        try:
            destination = self.relay(sample, *where)
        except (TypeError, ValueError) as exc:
            with self._lock:
                self.rejected += 1
            print("{} upstream frame rejected on {}: {}".format(self.name, sample.key_expr, exc), flush=True)
            return
        if destination is None:
            return
        with self._lock:
            self.relayed += 1
            count = self.relayed
        if count == 1 or count % 1000 == 0:
            print("{} upstream relay: {} frame(s), latest {}".format(self.name, count, destination), flush=True)

    def say_stopped(self) -> None:
        print("{} Zenoh ingress stopped: {} relayed, {} rejected".format(self.name, self.relayed, self.rejected), flush=True)
