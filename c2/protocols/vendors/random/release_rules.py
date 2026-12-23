"""Where a source's tracks may be sent on: one rule per source, chosen in the admin console.

Data a partner or a feed gives this gateway is not automatically ours to pass to every C2 system. `rules.json` (written by the
admin console, `api/release_rules.py`) says, for a source (the `_src` of the track, matched as a prefix, the longest wins), which
C2 systems may get it: any of "tak", "sitaware". A source with no rule goes everywhere, exactly as before; a rule with an
empty list holds the source's tracks back from every C2 system. An optional `affiliation` (friendly, hostile, neutral, unknown) makes a rule apply to that affiliation only, and it is tried before the
rule for the whole source. The three output layers call `allowed()` before they draw or send.

The side is the one the track states and the one its key states (`_side`, set by output_gate.py): a rule for one side holds when either says it. A file
that cannot be read keeps the last good rules; when there never were any, nothing is released: a permission fault must not open every held-back source.

Only new samples are checked: a marker a C2 system already holds expires by its own stale time after a rule is added.
The file is `${POD_STATE_DIR}/integrations/release/rules.json`.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time

RULES_FILE = "rules.json"
C2_SYSTEMS = ("tak", "sitaware", "partner")      # "partner" = the relay-bridge out leg (a partner router)

_CACHE_S = 5.0
HOLD_ALL = [("", "", set())]              # one rule that every source matches and no C2 is in
_lock = threading.Lock()
_cache: tuple[float, float, list] = (0.0, 0.0, [])      # read at, mtime, rules (longest source first)


def release_dir() -> str:
    return os.path.join(os.environ.get("POD_STATE_DIR") or tempfile.gettempdir(), "integrations", "release")


def _rules() -> list:
    global _cache
    path = os.path.join(release_dir(), RULES_FILE)
    now = time.time()
    with _lock:
        if now - _cache[0] < _CACHE_S:
            return _cache[2]
        try:
            mtime = os.stat(path).st_mtime
            if mtime == _cache[1]:
                _cache = (now, mtime, _cache[2])
                return _cache[2]
            with open(path, encoding="utf-8") as handle:
                raw = json.load(handle).get("rules", [])
            rules = [(str(r["source"]), str(r.get("affiliation") or "").lower(), set(r.get("to") or []))
                     for r in raw if isinstance(r, dict) and r.get("source")]
            rules.sort(key=lambda r: (-len(r[0]), not r[1]))        # longest source first; with an affiliation before without
        except FileNotFoundError:
            mtime, rules = 0.0, []
        except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
            mtime, rules = 0.0, _cache[2] or HOLD_ALL
            print("release rules: cannot read {} ({}): {}".format(path, type(exc).__name__, "nothing is released" if rules is HOLD_ALL else "the last good rules hold"), flush=True)
        _cache = (now, mtime, rules)
        return rules


def allowed(track: dict, c2: str) -> bool:
    """True when this track may go to the C2 system `c2` ("tak", "sitaware" or "partner")."""
    src = str(track.get("_src") or "")
    sides = {str(track.get(field) or "").lower() for field in ("affiliation", "_side")}
    matching = [rule for rule in _rules() if src.startswith(rule[0]) and (not rule[1] or rule[1] in sides)]
    # The longest source decides, its rules for one side before the one for all. The data and the key can name two sides: then both rules must agree.
    return all(c2 in to for source, side, to in matching if (source, bool(side)) == (matching[0][0], bool(matching[0][1])))
