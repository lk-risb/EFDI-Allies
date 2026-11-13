#!/bin/sh
# Generic installer: pick THE internal disk and hand it to the Debian installer (runs in partman/early_command, busybox sh).
# It refuses (exit 1, nothing is erased) unless exactly one disk is neither USB-attached nor removable. The boot stick is therefore never picked,
# and a machine with two internal disks stops instead of guessing: use a per-device installer (--disk) for it.
LIST="${EFDI_LIST_DEVICES:-list-devices disk}"; SYS="${EFDI_SYSFS:-/sys/block}"; SET="${EFDI_DEBCONF_SET:-debconf-set}"
n=0; pick=""; seen=""
for d in $($LIST); do
    b="${d#/dev/}"
    [ -e "$SYS/$b" ] || continue
    seen="$seen $d"
    case "$(readlink -f "$SYS/$b")" in */usb[0-9]*) continue ;; esac
    [ "$(cat "$SYS/$b/removable" 2>/dev/null)" = 0 ] || continue
    n=$((n + 1)); pick="$d"
done
if [ "$n" != 1 ]; then
    echo "EFDI generic install: $n internal disks among:$seen. Refusing to erase anything; use an installer made with --disk." >&2
    exit 1
fi
$SET partman-auto/disk "$pick"
$SET grub-installer/bootdev "$pick"
