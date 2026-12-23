"""The edge routers of this gateway, for the bridges that take their data: the list "Edge routers" of the Config page is the only one.

The console writes it to ${POD_STATE_DIR}/zenoh/edge-roots, one topic root a line, when a config is applied and at its start (api/router_apply.py). A bridge
follows the file while it runs, so an edge that is approved, or cut off, needs no restart. A file that cannot be read changes nothing.
"""

from __future__ import annotations

import os
import time

CHECK_S = float(os.environ.get("EDGE_ROOTS_CHECK_S") or 5)


def listed() -> set[str] | None:
    """The roots on the list; None when it cannot be read."""
    try:
        with open(os.path.join(os.environ.get("POD_STATE_DIR", ""), "zenoh", "edge-roots"), encoding="utf-8") as handle:
            return {line.strip().strip("/") for line in handle if line.strip().strip("/")}
    except (OSError, ValueError):
        return None


_latest: tuple[float, set[str]] = (float("-inf"), set())


def latest() -> set[str]:
    """The roots on the list, for a bridge that asks for each message: the file is read at most once a second."""
    global _latest
    now = time.monotonic()
    if now - _latest[0] >= 1:
        roots = listed()
        _latest = now, _latest[1] if roots is None else roots
    return _latest[1]


class Follower:
    """Keeps one subscription for each edge: `subscribe(root)` gives something with undeclare(). `always`: roots from the bridge's own setting;
    `never`: roots it must leave alone."""

    def __init__(self, subscribe, always=(), never=()) -> None:
        self._subscribe, self._always, self._never = subscribe, set(always), set(never)
        self._subscribers: dict[str, object] = {}
        self._list: set[str] = set()
        self.update()

    @property
    def roots(self) -> list[str]:
        return sorted(self._subscribers)

    def update(self) -> None:
        now = listed()
        self._list = self._list if now is None else now
        wanted = (self._always | self._list) - self._never
        for root in self._subscribers.keys() - wanted:
            self._subscribers.pop(root).undeclare()
        for root in wanted - self._subscribers.keys():
            self._subscribers[root] = self._subscribe(root)

    def run(self) -> None:
        """For the life of the bridge."""
        while True:
            time.sleep(CHECK_S)
            before = self.roots
            self.update()
            if self.roots != before:
                print("edge routers: {}".format(", ".join(self.roots) or "none"), flush=True)

    def undeclare(self) -> None:
        for subscriber in self._subscribers.values():
            subscriber.undeclare()
