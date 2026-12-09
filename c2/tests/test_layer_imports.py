"""Every layer must import under run-c2.sh's PYTHONPATH (../transformer, its control/ and generated/, then c2/).

sitaware_layer imported `compose.layers...`, which only resolves with the repo root
on sys.path; the launcher does not put it there, so both died at start-up and their log filled with
ModuleNotFoundError while the rest of the suite (which adds extra paths) stayed green.
"""

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TRANSFORMER = ROOT.parent / "transformer"
LAUNCHER_PATH = os.pathsep.join(str(p) for p in (TRANSFORMER, TRANSFORMER / "control", TRANSFORMER / "generated", ROOT))      # as run-c2.sh sets it


@pytest.mark.parametrize("module", [
    "layers.vendors.sitaware.sitaware_layer",
    "layers.vendors.tak.tak_layer",
])
def test_layer_imports_with_the_launcher_pythonpath(module):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": LAUNCHER_PATH, "POD_STATE_DIR": "/tmp"}
    out = subprocess.run([sys.executable, "-c", "import " + module], capture_output=True, text=True, env=env, cwd="/")
    assert out.returncode == 0, out.stderr[-600:]
