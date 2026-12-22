"""What may leave the gateway on one output, and as what. Every output (TAK, SitaWare, NFFI/FFI, a partner's key) has one OutputGate and only draws.

    gate = OutputGate("tak", "TAK")
    subscribers += gate.subscribe(session, TOPIC_ROOT, subscribe)       # the duplicates track fusion announces
    subscribe(session, key, gate.handler(show, remove, echo=came_from_there))

In this order, for every sample: only the JSON view is read; `echo` (the output's own test: did this come from the system it goes to?); the release
rules (release_rules.py); a raw radar track waits for its fused copy; a delete; a duplicate fusion holds back; what was merged into the track; the
partner's own hook (track_hook.py), last, so it cannot change what the rules before it see. An object that was shown and may no longer be is removed.
Outside it, on purpose: CoT and NVG an edge router relays raw goes to the C2 byte for byte (tak_bridge.py, sitaware_bridge.py), and regional air-raid
alerts are text, not tracks (tak_alert_layer.py asks for the release rule only).
"""

from __future__ import annotations

import json
import threading

from protocols.vendors.random import finite, release_rules, track_hook
from protocols.vendors.random.fusion import TwinSuppressions
from protocols.vendors.random.track_views import view_of

SHOW, REMOVE, HOLD = "show", "remove", "hold"
MAX_SHOWN = 50_000
# Fusion publishes these again with a name (EFDI-RAD-<sac/sic/number> becomes EFDI-ICAO-<address>): both would draw one contact twice.
WAITS_FOR_FUSION = ("ASTERIX CAT-48 ", "ASTERIX CAT-20 ")       # with the space: CAT-205 is another category
SIDES = ("friendly", "hostile", "neutral", "unknown")


def waits_for_fusion(track: dict, key: str) -> bool:
    return "/fused/" not in key and str(track.get("_src", "")).startswith(WAITS_FOR_FUSION)


class OutputGate:
    """`release` is the output's name in the release rules, `hook` its name in track_hook. `duplicates=False`: force tracks, where hiding a friendly unit is
    worse than drawing it twice. `merged=False`: the output is not told what was merged into a track (the other source may be held back from it)."""

    def __init__(self, release: str, hook: str, *, duplicates: bool = True, merged: bool = True, max_bytes: int | None = None):
        self.release, self.hook, self.twins = release, hook, TwinSuppressions()
        self._duplicates, self._merged, self._max_bytes = duplicates, merged, max_bytes
        self._shown: dict[str, None] = {}          # keys this output has drawn, oldest first
        self._lock = threading.Lock()

    def subscribe(self, session, root: str, subscribe) -> list:
        return [subscribe(session, "{}/air/trackfusion/suppress/twin/*".format(root), self.twins.on_sample),
                subscribe(session, "{}/air/trackfusion/suppress/civil/*".format(root), self.twins.on_military)]

    def allowed(self, track: dict) -> bool:
        """The release rule alone, for what an output sends again from memory."""
        return release_rules.allowed(track, self.release)

    def handler(self, show, remove, echo=None):
        def on_sample(sample) -> None:
            key = str(sample.key_expr)
            track = self.read(sample)
            if track is None or (echo is not None and echo(track)):
                return
            verdict, track = self.judge(track, key)
            if verdict == SHOW:
                show(track, key)
            elif verdict == REMOVE:
                remove(track)
        return on_sample

    def read(self, sample) -> dict | None:
        """The track of a sample of the JSON view, None for another view and for what is no track."""
        if view_of(str(sample.key_expr)) != "json":
            return None
        payload = bytes(sample.payload)
        if self._max_bytes is not None and len(payload) > self._max_bytes:
            return None
        try:
            track = json.loads(payload)
        except (ValueError, RecursionError):
            return None
        if not isinstance(track, dict) or not (finite.usable(track) or track.get("_delete")):
            return None                              # a NaN or an endless number is taken out; without a real position there is nothing to draw
        track["_side"] = next((part for part in str(sample.key_expr).split("/") if part in SIDES), "")      # for the release rules, over what the data says
        return track

    def judge(self, track: dict, key: str) -> tuple[str, dict]:
        """(SHOW, the track to draw), (REMOVE, track) or (HOLD, track)."""
        if not self.allowed(track):
            return self._off(track, key)
        if waits_for_fusion(track, key):
            return HOLD, track
        if track.get("_delete"):
            self._forget(key)
            return REMOVE, track
        if self._duplicates:
            if self.twins.is_civil_copy(track, key):
                return HOLD, track                      # the same aircraft is military by another feed: one marker, not civil
            if self.twins.is_suppressed(track):
                self._forget(key)
                return REMOVE, track
            also = self.twins.also_reported_by(track) if self._merged else None
            if also:
                track["also_reported_by"] = also
                track.update(self.twins.fused_position(track) or {})
        shown = track_hook.apply(self.hook, track)
        if shown is None:
            return self._off(track, key)
        with self._lock:
            self._shown.pop(key, None)
            self._shown[key] = None
            if len(self._shown) > MAX_SHOWN:
                self._shown.pop(next(iter(self._shown)))
        return SHOW, shown

    def _off(self, track: dict, key: str) -> tuple[str, dict]:
        return (REMOVE if self._forget(key) else HOLD), track

    def _forget(self, key: str) -> bool:
        with self._lock:
            return self._shown.pop(key, self) is None
