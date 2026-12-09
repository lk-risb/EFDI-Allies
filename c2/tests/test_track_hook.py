"""A partner's own changes before a C2: protocols/vendors/random/track_hook.py (imports only protocols.* and the standard library)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose")) if (pathlib.Path(__file__).resolve().parents[1] / "compose").is_dir() else sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from protocols.vendors.random import track_hook  # noqa: E402


def _use(monkeypatch, tmp_path, source, **env):
    (tmp_path / "my_changes.py").write_text(source)
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("my_changes", None)
    track_hook._loaded.clear()
    track_hook._reported.clear()
    for key in ("TAK_OUT_HOOK", "SITAWARE_OUT_HOOK", "C2_OUT_HOOK"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_no_hook_leaves_the_track_alone(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, "")
    track = {"uid": "a"}
    assert track_hook.apply("TAK", track) is track


def test_a_hook_changes_a_copy_and_none_keeps_the_track_off(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, "def tak(t):\n    t['callsign'] = 'X'\n    return t\n\ndef sw(t):\n    return None\n",
         TAK_OUT_HOOK="my_changes:tak", SITAWARE_OUT_HOOK="my_changes:sw")
    original = {"uid": "a", "callsign": "A"}
    assert track_hook.apply("TAK", original) == {"uid": "a", "callsign": "X"} and original["callsign"] == "A"
    assert track_hook.apply("SITAWARE", original) is None


def test_the_shared_hook_is_used_when_the_c2_has_none(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, "def any_c2(t):\n    t['x'] = 1\n    return t\n", C2_OUT_HOOK="my_changes:any_c2")
    assert track_hook.apply("TAK", {"uid": "a"}) == {"uid": "a", "x": 1}


def test_a_delete_always_goes_and_a_broken_hook_fails_closed(monkeypatch, tmp_path, capsys):
    _use(monkeypatch, tmp_path, "def boom(t):\n    raise ValueError('redaction broke')\n", TAK_OUT_HOOK="my_changes:boom")
    assert track_hook.apply("TAK", {"uid": "a", "_delete": True}) == {"uid": "a", "_delete": True}
    assert track_hook.apply("TAK", {"uid": "a"}) is None and track_hook.apply("TAK", {"uid": "b"}) is None
    assert capsys.readouterr().out.count("redaction broke") == 1          # said once, not per track


def test_a_hook_that_cannot_be_loaded_keeps_everything_off(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, "", TAK_OUT_HOOK="no_such_module:f")
    assert track_hook.apply("TAK", {"uid": "a"}) is None


def test_both_output_bridges_call_the_hook():
    root = pathlib.Path(__file__).resolve().parents[1]
    base = root / "compose" if (root / "compose").is_dir() else root
    for path, c2 in (("bridges/vendors/tak/tak_bridge.py", "TAK"), ("bridges/vendors/sitaware/sitaware_bridge.py", "SITAWARE")):
        assert f'track_hook.apply("{c2}", track)' in (base / path).read_text(encoding="utf-8"), path
