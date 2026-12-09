#!/usr/bin/env bash
# Start one C2 bridge with the settings in a file (default ./c2.env, see c2.env.example).
#   scripts/run-c2.sh tak-out        Zenoh tracks  -> TAK Server (CoT)          tak_bridge.py --direction out
#   scripts/run-c2.sh tak-in         TAK Server    -> Zenoh                     tak_bridge.py --direction in
#   scripts/run-c2.sh sitaware-out   Zenoh tracks  -> SitaWare NVG feed         sitaware_bridge.py --direction out
#   scripts/run-c2.sh sitaware-in    SitaWare REST -> Zenoh                     sitaware_bridge.py --direction in
#   scripts/run-c2.sh translator     every protocol route (decoders)  -> Zenoh        translator/main.py (extra arguments pick routes, e.g. cat48@zenoh)
#   scripts/run-c2.sh nffi-layer | ffi-layer | nffi-bridge | ffi-bridge         the NFFI/FFI force-tracking pair
# EFDI_C2_ENV=path/to/file.env picks another settings file. Extra arguments go to the script (e.g. --verbose).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
base="$here"; [[ -d "$here/compose/bridges" ]] && base="$here/compose"   # EFDI-Gateway keeps the code under compose/, EFDI-Allies at the top
what="${1:-}"; shift || true
case "$what" in
    tak-out)       script="bridges/vendors/tak/tak_bridge.py";         args=(--direction out) ;;
    tak-in)        script="bridges/vendors/tak/tak_bridge.py";         args=(--direction in) ;;
    sitaware-out)  script="bridges/vendors/sitaware/sitaware_bridge.py"; args=(--direction out) ;;
    sitaware-in)   script="bridges/vendors/sitaware/sitaware_bridge.py"; args=(--direction in) ;;
    translator)    script="translator/main.py";                       args=() ;;
    nffi-layer)    script="layers/vendors/sitaware/nffi_layer.py";     args=() ;;
    ffi-layer)     script="layers/vendors/sitaware/ffi_layer.py";      args=() ;;
    nffi-bridge)   script="bridges/vendors/nffi/nffi_bridge.py";       args=() ;;
    ffi-bridge)    script="bridges/vendors/nffi/ffi_bridge.py";        args=() ;;
    *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
envfile="${EFDI_C2_ENV:-$here/c2.env}"
# shellcheck source=/dev/null
if [[ -f "$envfile" ]]; then . "$here/scripts/_env.sh"; efdi_load_env "$envfile"; else echo "no settings file $envfile (copy c2.env.example): using the environment as it is" >&2; fi
# translator/ and translator/generated: EFDI-Allies keeps protocols/ inside translator/ (2026-11-19); paths that do not exist are ignored.
export PYTHONPATH="$base:$base/translator:$base/control:$base/translator/control:$base/generated:$base/translator/generated${PYTHONPATH:+:$PYTHONPATH}"
cd "$base"
exec python3 "$script" "${args[@]}" "$@"
