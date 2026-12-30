"""run_c2.py starts each C2 program on Linux, Windows and macOS, and its example settings are ones the programs accept."""
import os
import re
import runpy
import signal
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent                      # EFDI-Gateway: the repository; EFDI-Allies: c2/
LAUNCHER = next(path for path in (ROOT / "scripts" / "run_c2.py", ROOT / "run_c2.py") if path.is_file())
EXAMPLE = ROOT / "c2.env.example"
CODE = ROOT / "compose" if (ROOT / "compose").is_dir() else ROOT
C2 = runpy.run_path(str(LAUNCHER))
PLAIN = {**os.environ, "EFDI_LOG_STAMP": "0"}                      # no time before each line, also when compose/ is on PYTHONPATH


def _run(tmp_path, *args, settings="", program=None, **more):
    """The launcher in its own process, with nothing of this environment but the path; `program` stands in for the C2 program."""
    file = tmp_path / "c2.env"
    file.write_text(settings, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP")} | {"EFDI_C2_ENV": str(file)} | more
    command = [sys.executable, str(LAUNCHER), *args]
    if program is not None:
        stand_in = tmp_path / "stand_in.py"
        stand_in.write_text(program, encoding="utf-8")
        code = f"import runpy, sys; m = runpy.run_path({str(LAUNCHER)!r}); m['start']({str(stand_in)!r}, sys.argv[1:])"
        command = [sys.executable, "-c", code, *args]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)


def test_the_decoders_start_and_know_their_routes(tmp_path):
    assert "KeyError: 'no-such-route'" in _run(tmp_path, "translator", "no-such-route@tcp_listen").stderr


@pytest.mark.parametrize("name", sorted({"aartos-raw", "asterix-raw"} & set(C2["PROGRAMS"])))
def test_a_raw_feed_starts_and_says_which_setting_it_misses(name, tmp_path):
    done = _run(tmp_path, name)
    assert done.returncode != 0 and re.search(r"is not set|^Set [A-Z_]+ ", done.stderr.splitlines()[-1]), done.stderr


@pytest.mark.parametrize("name", sorted(set(C2["PROGRAMS"]) - {"translator", "aartos-raw", "asterix-raw"}))
def test_every_command_starts_a_program_that_exists_and_loads(name, tmp_path):
    """--help: the program is imported with everything it needs, on this system, and says how it is used."""
    done = _run(tmp_path, name, "--help")
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout.lower(), done.stdout


def test_radar_tracks_wait_for_fusion_so_the_launcher_can_start_it():
    assert C2["PROGRAMS"]["fusion"][0].endswith("protocols/vendors/random/fusion.py")


def test_every_command_is_in_the_help(tmp_path):
    shown = _run(tmp_path, "nonsense")
    assert shown.returncode == 2
    assert [name for name in C2["PROGRAMS"] if name not in shown.stdout] == []


def test_a_value_in_the_settings_file_is_data_and_never_a_command(tmp_path):
    settings = "# note\n\nA=$(touch hacked)\nB=\"a b\"\nC='x'\r\nD=1=2\nBAD-NAME=1\nnonsense\nE=\n"
    done = _run(tmp_path, settings=settings, program="import os\nprint([os.environ.get(k) for k in ('A', 'B', 'C', 'D', 'BAD-NAME', 'E')])")
    assert done.stdout.strip() == "['$(touch hacked)', 'a b', 'x', '1=2', None, '']", done.stderr
    assert not (tmp_path / "hacked").exists()


def test_the_program_gets_its_arguments_and_its_own_folder(tmp_path):
    (tmp_path / "beside.py").write_text("X = 1\n")
    done = _run(tmp_path, "--verbose", "x y", program="import os, sys, beside\nprint(sys.argv[1:], os.getcwd(), __name__)")
    assert done.stdout.strip() == f"['--verbose', 'x y'] {CODE} __main__", done.stderr


def test_a_program_keeps_running_when_the_terminal_cannot_show_a_character(tmp_path):
    """Windows writes a log in cp1252, which has no arrow: the program must not end there."""
    done = _run(tmp_path, program="print('SUB a \u2192 b')\nprint('still here')", PYTHONIOENCODING="cp1252")
    assert done.stdout.splitlines() == ["SUB a \\u2192 b", "still here"], done.stderr


def test_a_program_without_a_settings_file_says_so(tmp_path):
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP")} | {"EFDI_C2_ENV": str(tmp_path / "none.env")}
    done = subprocess.run([sys.executable, str(LAUNCHER), "fusion", "--help"], capture_output=True, text=True, timeout=60, env=env)
    assert done.returncode == 0 and "none.env" in done.stderr


def test_the_programs_use_no_call_that_windows_does_not_have():
    """signal.SIGHUP, os.fchmod (Python 3.12 and older) and the folder /tmp do not exist there."""
    found = []
    for name, *_ in C2["PROGRAMS"].values():
        text = (CODE / name).read_text(encoding="utf-8")
        found += [f"{name}: {call}" for call in ("signal.SIGHUP", "os.fchmod(", '"/tmp"') if call in text]
    for name in ("release_rules.py", "region_geometry.py"):
        if '"/tmp"' in (CODE / "protocols/vendors/random" / name).read_text(encoding="utf-8"):
            found.append(f"{name}: /tmp")
    assert found == []


def test_the_nvg_feed_does_not_look_up_its_own_name():
    """http.server asks the name server for the host's name when it starts: about 30 s on macOS without an answer."""
    code = "import socket\nsocket.getfqdn = lambda *a: 1 / 0\nfrom bridges.vendors.sitaware import sitaware_bridge as s\n" \
           "s.NVGFeedServer(('127.0.0.1', 0), None, '/nvg', 'u', 'p', False, False).server_close()\nprint('ok')"
    done = subprocess.run([sys.executable, "-c", f"import runpy; m = runpy.run_path({str(LAUNCHER)!r}); m['prepare']()\n{code}"],
                          capture_output=True, text=True, timeout=60, env=PLAIN)
    assert done.stdout.strip() == "ok", done.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM to send")
def test_stopping_the_launcher_stops_the_program(tmp_path):
    """One process: a service manager's stop reaches the program itself."""
    stand_in = tmp_path / "p.py"
    stand_in.write_text("import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(7))\nprint('up', flush=True)\ntime.sleep(30)")
    child = subprocess.Popen([sys.executable, "-c", f"import runpy; runpy.run_path({str(LAUNCHER)!r})['start']({str(stand_in)!r}, [])"], stdout=subprocess.PIPE,
                             env=PLAIN)
    assert child.stdout.readline().strip() == b"up"
    child.send_signal(signal.SIGTERM)
    assert child.wait(timeout=10) == 7


def test_the_example_serves_nothing_that_the_feed_refuses():
    values = dict(re.findall(r"^([A-Z_]+)=(\S*)", EXAMPLE.read_text(encoding="utf-8"), re.M))
    assert values.get("SITAWARE_HQ_NVG_BIND") == "127.0.0.1", "outside loopback the feed needs a certificate first"
    text = EXAMPLE.read_text(encoding="utf-8")
    for name in ("SITAWARE_HQ_NVG_USER", "SITAWARE_HQ_NVG_PASS", "SITAWARE_HQ_NVG_TLS_CERT", "SITAWARE_HQ_NVG_TLS_KEY"):
        assert name in text, name


def test_no_value_in_the_example_has_a_comment_behind_it():
    """A value is data up to the end of its line: the comment would become a part of it when somebody removes the # in front."""
    options = re.findall(r"^(?:# ?)?([A-Z][A-Z0-9_]*=.*)$", EXAMPLE.read_text(encoding="utf-8"), re.M)
    assert options and [line for line in options if " #" in line] == []
