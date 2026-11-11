"""poll_runner.py — the loop every polling bridge repeats: connect, fetch, publish, retract what disappeared, back off on failure.

A bridge supplies three things and no loop:
  fetch()                    -> {uid: (prefix, track)} for what exists now, or None when the source could not be read
  put(session, prefix, track)  publish one item (usually publish_dual)
  retract(session, uid, prefix, track, now)  publish the tombstone for an item that is gone

The one rule that matters lives here: a failed fetch (None) never counts as "nothing there". The previous items stay published, nothing is
retracted, and the next try waits longer (doubling up to `max_backoff_s`). Only a successful fetch can retract.
"""

from __future__ import annotations

import time
from typing import Callable

from protocols.vendors.random.gateway import open_session


def connect(name: str, sleep: Callable[[float], None] = time.sleep):
    while True:
        try:
            return open_session()
        except Exception as exc:  # noqa: BLE001
            print("{} Zenoh connect failed: {} — retry in 10s".format(name, exc), flush=True)
            sleep(10)


class PollBridge:
    def __init__(self, name: str, session, fetch, put, retract, interval_s: float, max_backoff_s: float = 300.0):
        self.name, self.session, self.fetch, self.put, self.retract = name, session, fetch, put, retract
        self.interval_s, self.max_backoff_s = interval_s, max_backoff_s
        self.published: dict = {}
        self.failures = 0
        self.last_success: float | None = None

    def step(self, now: float | None = None) -> float:
        """One poll. Returns the seconds to wait before the next one."""
        now = time.time() if now is None else now
        try:
            current = self.fetch()
        except Exception as exc:  # noqa: BLE001 — a bridge's fetch must never end the loop
            print("{} fetch failed: {}".format(self.name, type(exc).__name__), flush=True)
            current = None
        if current is None:
            self.failures += 1
            return min(self.interval_s * 2 ** min(self.failures, 10), self.max_backoff_s)
        self.failures, self.last_success = 0, now
        for prefix, track in current.values():
            self.put(self.session, prefix, track)
        for uid in set(self.published) - set(current):
            prefix, track = self.published[uid]
            self.retract(self.session, uid, prefix, track, now)
        self.published = dict(current)
        return self.interval_s

    def run(self) -> None:
        try:
            while True:
                time.sleep(self.step())
        except KeyboardInterrupt:
            pass
        finally:
            self.session.close()
