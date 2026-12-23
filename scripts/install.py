#!/usr/bin/env python3
"""Install or update this checkout on Linux, Windows or macOS: the transformer (a git submodule), the packages in .venv, the protobuf bindings.

Run it again after a `git pull`. Needs git and Python 3.11 or newer.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    transformer, venv = ROOT / "transformer", ROOT / ".venv"
    if transformer.is_dir() and any(transformer.iterdir()) and not (transformer / ".git").exists():
        transformer.rename(ROOT / f"transformer.old-{int(time.time())}")           # the plain folder of an older version
    python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    steps = [["git", "submodule", "update", "--init"],
             [python, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
             [python, transformer / "tools" / "generate_protobuf.py"]]
    if not venv.is_dir():
        steps.insert(1, [sys.executable, "-m", "venv", venv])
    for step in steps:
        subprocess.run(step, cwd=ROOT, check=True)
    print(f"ready. Next: copy c2/c2.env.example to c2/c2.env, edit it, then run {python.relative_to(ROOT)} c2/run_c2.py")


if __name__ == "__main__":
    main()
