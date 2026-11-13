#!/bin/sh
# Generic installer/seed: name the machine after its first physical network card: <mac without colons, lower case><suffix>.
#   sh generic-hostname.sh SUFFIX [TARGET]     TARGET defaults to /target (the Debian installer); give "" for a running system (cloud-init).
suffix="$1"; target="${2-/target}"; sys="${EFDI_SYSNET:-/sys/class/net}"
for dir in "$sys"/*; do
    n="${dir##*/}"
    [ -e "$sys/$n/device" ] || continue
    mac="$(tr -d ':' < "$sys/$n/address" | tr 'A-F' 'a-f')"
    case "$mac" in ????????????) ;; *) continue ;; esac
    [ "$mac" != 000000000000 ] || continue
    name="$mac$suffix"
    echo "$name" > "$target/etc/hostname"
    if grep -q '^127\.0\.1\.1' "$target/etc/hosts" 2>/dev/null; then sed -i "s/^127\.0\.1\.1.*/127.0.1.1 $name/" "$target/etc/hosts"; else echo "127.0.1.1 $name" >> "$target/etc/hosts"; fi
    [ -n "$target" ] || hostname "$name"
    exit 0
done
echo "EFDI generic install: no physical network card found to name the machine after" >&2
exit 1
