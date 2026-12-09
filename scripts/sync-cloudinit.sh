#!/usr/bin/env bash
# cloudinit/ is a copy of the unattended-install kit (USB installer, PXE, cloud-init seed) whose working copy is the separate `cloudinit`
# project next to this repo. Shows what differs; --apply copies the kit over cloudinit/ (provision/, docs/, tests/, README.md).
# The kit carries no site values (no built-in NetBird server or time zone, documentation addresses only); keep it that way.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"; src="${EFDI_CLOUDINIT_SRC:-$here/../cloudinit}"
[ -d "$src/provision" ] || { echo "no kit at $src (EFDI_CLOUDINIT_SRC)" >&2; exit 2; }
items=(provision docs/provisioning.md tests/test_provision.py README.md)
if [ "${1:-}" = --apply ]; then
    for i in "${items[@]}"; do rsync -a --delete --exclude __pycache__ "$src/$i" "$here/cloudinit/$(dirname "$i")/"; done
    echo "copied the kit into cloudinit/"
fi
rc=0
for i in "${items[@]}"; do diff -rq -x __pycache__ "$src/$i" "$here/cloudinit/$i" || rc=1; done
[ "$rc" = 0 ] && echo "cloudinit/ is the same as $src"
exit "$rc"
