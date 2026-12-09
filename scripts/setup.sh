#!/usr/bin/env bash
# One-time setup on a clean machine: Python packages (a virtualenv in ./.venv) and the protobuf bindings (transformer/generated/, not committed).
# Needs python3 with venv. Optional MGRS grid: .venv/bin/pip install -r requirements-mgrs.txt (needs a C compiler).
# Afterwards: cp c2/c2.env.example c2/c2.env, edit it, then c2/run-c2.sh translator (or tak-out, sitaware-out, ...).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"; cd "$here"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt grpcio-tools==1.82.1
# The transformer's protobuf bindings (transformer/generated/, not committed), the same way its tests build them.
.venv/bin/python -c 'import importlib.util as u; s = u.spec_from_file_location("c", "transformer/tests/conftest.py"); m = u.module_from_spec(s); s.loader.exec_module(m); m._generate()'
echo "ready: transformer/generated/ built, packages in .venv. Put .venv/bin first on PATH (or: source .venv/bin/activate) before c2/run-c2.sh."
