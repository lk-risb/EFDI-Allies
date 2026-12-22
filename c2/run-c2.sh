#!/usr/bin/env bash
# Start one C2 bridge with the settings in a file (default c2.env beside this script, see c2.env.example).
#   run-c2.sh tak-out        Zenoh tracks  -> TAK Server (CoT)          tak_bridge.py --direction out
#   run-c2.sh tak-in         TAK Server    -> Zenoh                     tak_bridge.py --direction in
#   run-c2.sh sitaware-out   Zenoh tracks  -> SitaWare NVG feed         sitaware_bridge.py --direction out
#   run-c2.sh sitaware-in    SitaWare NVG exports -> Zenoh              sitaware_nvg_bridge.py
#   run-c2.sh fusion         raw radar tracks -> fused tracks           fusion.py (without it no output shows a raw radar track)
#   run-c2.sh translator     every protocol route (decoders)  -> Zenoh        transformer/main.py (extra arguments pick routes, e.g. cat48@zenoh)
#   run-c2.sh nffi-layer | ffi-layer | nffi-bridge | ffi-bridge         the NFFI/FFI force-tracking pair
# EFDI_C2_ENV=path/to/file.env picks another settings file. Extra arguments go to the script (e.g. --verbose).
set -euo pipefail
own="$(cd "$(dirname "$0")" && pwd)"                    # EFDI-Allies: c2/, EFDI-Gateway: scripts/
here="$(cd "$own/.." && pwd -P)"                           # the repository root; transformer/ (the shared program) lies here
base="$here/c2"; [[ -d "$here/compose/bridges" ]] && base="$here/compose"   # the C2 code: EFDI-Allies c2/, EFDI-Gateway compose/
what="${1:-}"; shift || true
case "$what" in
    tak-out)       script="$base/bridges/vendors/tak/tak_bridge.py";         args=(--direction out) ;;
    tak-in)        script="$base/bridges/vendors/tak/tak_bridge.py";         args=(--direction in) ;;
    sitaware-out)  script="$base/bridges/vendors/sitaware/sitaware_bridge.py"; args=(--direction out) ;;
    sitaware-in)   script="$base/bridges/vendors/sitaware/sitaware_nvg_bridge.py"; args=() ;;
    fusion)        script="$base/protocols/vendors/random/fusion.py";      args=() ;;
    translator)    script="$here/transformer/main.py";                     args=() ;;
    nffi-layer)    script="$base/layers/vendors/sitaware/nffi_layer.py";     args=() ;;
    ffi-layer)     script="$base/layers/vendors/sitaware/ffi_layer.py";      args=() ;;
    nffi-bridge)   script="$base/bridges/vendors/nffi/nffi_bridge.py";       args=() ;;
    ffi-bridge)    script="$base/bridges/vendors/nffi/ffi_bridge.py";        args=() ;;
    *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
envfile="${EFDI_C2_ENV:-$own/c2.env}"
# shellcheck source=/dev/null
if [[ -f "$envfile" ]]; then . "$own/_env.sh"; efdi_load_env "$envfile"; else echo "no settings file $envfile (copy c2.env.example): using the environment as it is" >&2; fi
# The transformer, its two Zenoh helpers and its bindings, then the C2 code (and EFDI-Gateway's compose/control and compose/generated);
# paths that do not exist are ignored.
export PYTHONPATH="$here/transformer:$here/transformer/control:$here/transformer/generated:$base:$base/control:$base/generated:$base/generated/protocols${PYTHONPATH:+:$PYTHONPATH}"
[[ "$base" != "$here/compose" ]] || export TRANSLATOR_CHECKS_MODULE="${TRANSLATOR_CHECKS_MODULE:-protocols.vendors.random.fusion_checks}"   # EFDI-Gateway: its fusion checks
cd "$base"
exec python3 "$script" "${args[@]}" "$@"
