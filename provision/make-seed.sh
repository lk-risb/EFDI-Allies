#!/usr/bin/env bash
# Build the first-boot seed for a new EFDI-Allies host: an ISO labelled CIDATA that cloud-init reads (NoCloud) on the first boot of a Debian cloud/generic image.
#   provision/make-seed.sh --hostname ALLIES-01 --ssh-key ~/.ssh/id_ed25519.pub [--netbird-key-file FILE] [--console-password-hash-file FILE] [--netbird-url https://netbird.example.org] [--timezone Europe/Berlin]  (default Etc/UTC)
#                          [--ip 10.0.0.50/24 --gateway 10.0.0.1 [--dns 10.0.0.1]] [--out seed.iso]
# Without --ip the machine asks DHCP.
# --generic (instead of --hostname): ONE seed for many machines. The first boot names the machine after its first network card's MAC address. Use a reusable
# NetBird setup key with an expiry and a use count; the key is baked in when the seed is written, so a new key means a new seed.
# The NetBird setup key is read from a file (never an argument), is written into the seed only so that the first boot can use it, and is removed by the first boot.
# Use a ONE-TIME (or short-lived) NetBird setup key per host. Treat seed.iso with a key in it as a secret: delete it after use.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
host=""; pub=""; nbkey=""; nburl=""; tz="Etc/UTC"; out="seed.iso"; generic=0; ip=""; gw=""; dns=""; pwhash=""
while [ $# -gt 0 ]; do
    case "$1" in
        --hostname) host="$2"; shift 2 ;;
        --ssh-key) pub="$2"; shift 2 ;;
        --netbird-key-file) nbkey="$2"; shift 2 ;;
        --netbird-url) nburl="$2"; shift 2 ;;
        --timezone) tz="$2"; shift 2 ;;
        --ip) ip="$2"; shift 2 ;;
        --gateway) gw="$2"; shift 2 ;;
        --dns) dns="$2"; shift 2 ;;
        --console-password-hash-file) pwhash="$2"; shift 2 ;;
        --out) out="$2"; shift 2 ;;
        --generic) generic=1; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done
if [ "$generic" = 1 ]; then
    [ -z "$host" ] || { echo "--generic names the machine itself: do not give --hostname" >&2; exit 2; }
    host="generic"
else
    [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,62}$ ]] || { echo "--hostname (or --generic) is required: letters, digits and hyphens only" >&2; exit 2; }
fi
[ -f "$pub" ] || { echo "--ssh-key: public key file not found" >&2; exit 2; }
key="$(head -n 1 "$pub")"
[[ "$key" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-[a-z0-9]+)\ [A-Za-z0-9+/=]+(\ .*)?$ ]] || { echo "--ssh-key: not a public key (give the .pub file)" >&2; exit 2; }
[ -z "$nbkey" ] || [ -n "$nburl" ] || { echo "--netbird-url is required with --netbird-key-file (your NetBird management URL)" >&2; exit 2; }
[ -z "$nburl" ] || [[ "$nburl" =~ ^https://[A-Za-z0-9.:/-]+$ ]] || { echo "--netbird-url must be https://..." >&2; exit 2; }
[[ "$tz" =~ ^[A-Za-z0-9_/+-]+$ ]] || { echo "--timezone: invalid" >&2; exit 2; }
if [ -n "$ip" ]; then
    if ! [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ && "$gw" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then echo "--ip needs a.b.c.d/nn and --gateway a.b.c.d" >&2; exit 2; fi
    dns="${dns:-$gw}"; [[ "$dns" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || { echo "--dns must be an address" >&2; exit 2; }
fi
command -v xorriso >/dev/null 2>&1 || command -v genisoimage >/dev/null 2>&1 || { echo "xorriso or genisoimage is required" >&2; exit 2; }
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
python3 - "$here/user-data.tmpl" "$tmp/user-data" "$host" "$key" "$tz" "$nburl" "$nbkey" "$here/join-mesh.sh" "$pwhash" "$generic" "$here/generic-hostname.sh" <<'PY'
import pathlib, re, sys
tmpl, dest, host, key, tz, url, nbkey, join, pwhash, generic, gen_script = sys.argv[1:12]
s = pathlib.Path(tmpl).read_text()
login = "    lock_passwd: true\n"
if pwhash:
    crypted = pathlib.Path(pwhash).read_text().strip()
    if not re.fullmatch(r"\$(y|6|5)\$[A-Za-z0-9./$,=-]{8,200}", crypted):
        sys.exit("--console-password-hash-file: not a crypted hash (expected $y$..., $6$... or $5$...; make one with mkpasswd -m yescrypt)")
    login = "    lock_passwd: false\n    passwd: " + crypted + "\n"
extra = ""
if nbkey:
    secret = pathlib.Path(nbkey).read_text().strip()
    if not secret or any(c in secret for c in "\n\r'\"\\"):
        sys.exit("--netbird-key-file: empty or unusable key")
    extra = "  - path: /root/.netbird-setup-key\n    permissions: \"0600\"\n    content: \"" + secret + "\"\n"
indent = lambda text: "".join("      " + line if line.strip() else line for line in text.splitlines(True))
join_text = pathlib.Path(join).read_text()
if generic == "1":
    # the machine is named after its network card at first boot, before the NetBird join; cloud-init must leave the name and /etc/hosts alone
    join_text = join_text.replace("@HOSTNAME@", "$(hostname)")
    s = s.replace("hostname: @HOSTNAME@\nmanage_etc_hosts: true\n", "preserve_hostname: true\nmanage_etc_hosts: false\n")
    s = s.replace("runcmd:\n", "runcmd:\n  - [sh, /usr/local/sbin/efdi-generic-hostname.sh, \"\", \"\"]\n")
    extra += "  - path: /usr/local/sbin/efdi-generic-hostname.sh\n    permissions: \"0755\"\n    content: |\n" + indent(pathlib.Path(gen_script).read_text())
script = indent(join_text)
for a, b in (("    lock_passwd: true\n", login), ("@JOIN_SCRIPT@\n", script), ("@NETBIRD_KEY_FILE@\n", extra), ("@HOSTNAME@", host), ("@SSH_PUBKEY@", key), ("@TIMEZONE@", tz), ("@NETBIRD_URL@", url)):
    s = s.replace(a, b)
pathlib.Path(dest).write_text(s)
PY
chmod 600 "$tmp/user-data"
printf 'instance-id: efdi-%s\nlocal-hostname: %s\n' "$host" "$host" > "$tmp/meta-data"
files=("$tmp/user-data" "$tmp/meta-data")
if [ -n "$ip" ]; then
    printf 'version: 2\nethernets:\n  all:\n    match: {name: "e*"}\n    addresses: [%s]\n    routes: [{to: default, via: %s}]\n    nameservers: {addresses: [%s]}\n' "$ip" "$gw" "$dns" > "$tmp/network-config"
    files+=("$tmp/network-config")
fi
rm -f "$out"
if command -v xorriso >/dev/null 2>&1; then
    xorriso -as mkisofs -quiet -output "$out" -volid CIDATA -joliet -rock "${files[@]}"
else
    genisoimage -quiet -output "$out" -volid CIDATA -joliet -rock "${files[@]}"
fi
chmod 600 "$out"
if [ "$generic" = 1 ]; then what="generic: named after its MAC"; else what="hostname $host"; fi
echo "seed written: $out ($what${nbkey:+, with a NetBird setup key: treat as a secret})"
