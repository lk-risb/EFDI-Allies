"""scripts/run-c2.sh starts each C2 program, and its example settings are ones the programs accept."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent                      # EFDI-Gateway: the repository; EFDI-Allies: c2/
LAUNCHER = next(path for path in (ROOT / "scripts" / "run-c2.sh", ROOT / "run-c2.sh") if path.is_file())
EXAMPLE = ROOT / "c2.env.example"
TEXT = LAUNCHER.read_text(encoding="utf-8")
COMMANDS = re.findall(r"^    ([a-z|-]+)\)\s+script=\"([^\"]+)\"", TEXT, re.M)


def _run(tmp_path, *args, settings=""):
    """The launcher with a python3 that prints what it was asked to run."""
    fake = tmp_path / "python3"
    fake.write_text('#!/bin/sh\necho "RUN $*"\nenv | grep ^SITAWARE_ || true\n')
    fake.chmod(0o755)
    env = tmp_path / "c2.env"
    env.write_text(settings)
    return subprocess.run(["bash", str(LAUNCHER), *args], capture_output=True, text=True, timeout=30,
                          env={"PATH": f"{tmp_path}:{Path(shutil.which('bash')).parent}:/usr/bin:/bin", "EFDI_C2_ENV": str(env)})


@pytest.mark.parametrize("name", [name for name, _ in COMMANDS])
def test_every_command_runs_a_file_that_exists(name, tmp_path):
    done = _run(tmp_path, name)
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.split()[1]).is_file(), done.stdout


def test_radar_tracks_wait_for_fusion_so_the_launcher_can_start_it(tmp_path):
    assert "protocols/vendors/random/fusion.py --verbose" in _run(tmp_path, "fusion", "--verbose").stdout


def test_the_sitaware_import_has_a_command(tmp_path):
    assert "sitaware_nvg_bridge.py" in _run(tmp_path, "sitaware-in").stdout


def test_every_command_is_in_the_help(tmp_path):
    shown = _run(tmp_path, "nonsense")
    assert shown.returncode == 2
    assert [name for name, _ in COMMANDS if name not in shown.stdout] == []


def test_the_example_serves_nothing_that_the_feed_refuses():
    values = dict(re.findall(r"^([A-Z_]+)=(\S*)", EXAMPLE.read_text(encoding="utf-8"), re.M))
    assert values.get("SITAWARE_HQ_NVG_BIND") == "127.0.0.1", "outside loopback the feed needs a certificate first"
    text = EXAMPLE.read_text(encoding="utf-8")
    for name in ("SITAWARE_HQ_NVG_USER", "SITAWARE_HQ_NVG_PASS", "SITAWARE_HQ_NVG_TLS_CERT", "SITAWARE_HQ_NVG_TLS_KEY"):
        assert name in text, name
