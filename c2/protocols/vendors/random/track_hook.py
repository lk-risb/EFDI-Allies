"""A partner's own changes to a track on its way to a C2 system.

The TAK and SitaWare output bridges call `apply("TAK", track)` / `apply("SITAWARE", track)` after the release rules and before drawing. A hook is a
function `hook(track: dict) -> dict | None` in a module the partner supplies on PYTHONPATH, named by environment variable:

    TAK_OUT_HOOK=my_changes:for_tak          SITAWARE_OUT_HOOK=my_changes:for_sitaware          C2_OUT_HOOK=my_changes:for_any_c2   (used when the C2's own one is not set)

It may change the track (rename a callsign, set an affiliation, drop fields) and returns it, or returns None to keep the track off that C2. Deletes
(`_delete`) never go through it: a marker already drawn must be able to leave. A hook that raises drops the track and prints the error once per kind of
failure: a redaction that broke must not let the original through. The hook gets a copy; changing it never changes what other consumers see.
"""

from __future__ import annotations

import copy
import importlib
import os

_loaded: dict[str, object] = {}
_reported: set[str] = set()


def _load(c2: str):
    spec = (os.environ.get(f"{c2}_OUT_HOOK") or os.environ.get("C2_OUT_HOOK") or "").strip()
    if not spec:
        return None
    if spec not in _loaded:
        module, _, name = spec.partition(":")
        _loaded[spec] = getattr(importlib.import_module(module), name or "hook")
    return _loaded[spec]


def apply(c2: str, track: dict) -> dict | None:
    """The track after the partner's hook for `c2` ("TAK", "SITAWARE"), the track itself when there is no hook, None when it is to be kept off."""
    try:
        hook = _load(c2)
    except Exception as exc:                          # a hook that cannot be loaded keeps every track off, loudly, rather than sending unchanged
        _once(c2, "cannot load the {} hook: {}".format(c2, exc))
        return None
    if hook is None or track.get("_delete"):
        return track
    try:
        result = hook(copy.deepcopy(track))
    except Exception as exc:
        _once(c2, "{} hook failed: {}: {}".format(c2, type(exc).__name__, exc))
        return None
    return result if isinstance(result, dict) else None


def _once(c2: str, message: str) -> None:
    if message not in _reported:
        _reported.add(message)
        print("track_hook: " + message, flush=True)
