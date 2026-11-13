#!/usr/bin/env bash
# One-time setup on a clean machine: Python packages (a virtualenv in ./.venv) and the protobuf bindings (generated/, not committed).
# Needs python3 with venv. Optional MGRS grid: .venv/bin/pip install -r requirements-mgrs.txt (needs a C compiler).
# Afterwards: cp c2.env.example c2.env, edit it, then scripts/run-c2.sh translator (or tak-out, sitaware-out, ...).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"; cd "$here"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt grpcio-tools==1.82.1
rm -rf generated && mkdir generated
mine=$(find protocols -name '*.proto' -not -path '*/sapient_msg/*' | sort)
.venv/bin/python -m grpc_tools.protoc -I . --python_out=generated $mine
v=protocols/vendors/sapient
mapfile -t flex < <(cd "$v" && find sapient_msg -name '*.proto' | sort)
( cd "$v" && "$here/.venv/bin/python" -m grpc_tools.protoc -I . --python_out="$here/generated" "${flex[@]}" )
echo "ready: generated/ built, packages in .venv. Put .venv/bin first on PATH (or: source .venv/bin/activate) before scripts/run-c2.sh."
