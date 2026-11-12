#!/usr/bin/env bash
# Turn a TAK client certificate (.p12, from a TAK data package or the TAK Server's certificate tool) and the server's truststore (.p12) into the three PEM
# files tak_bridge.py takes: cert.pem, key.pem, ca.pem (TAK_CERT, TAK_KEY, TAK_CA).
#
#   scripts/tak-credentials.sh --client client.p12 --trust truststore-root.p12 --out ./tak-certs
#
# The .p12 passwords are never taken on the command line: they are read from a hidden prompt, or from a file (--client-password-file,
# --trust-password-file; a TAK data package's default is in its config.pref). The output directory is created 0700 and the key 0600.
set -euo pipefail

client="" trust="" out="./tak-certs" cpf="" tpf=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --client) client="$2"; shift 2 ;;
        --trust) trust="$2"; shift 2 ;;
        --out) out="$2"; shift 2 ;;
        --client-password-file) cpf="$2"; shift 2 ;;
        --trust-password-file) tpf="$2"; shift 2 ;;
        -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option $1 (see --help)" >&2; exit 2 ;;
    esac
done
[[ -f "$client" && -f "$trust" ]] || { echo "need --client <client.p12> and --trust <truststore.p12>" >&2; exit 2; }
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 2; }

password() {      # $1 prompt, $2 password file or empty; prints the password (read from a file or a hidden prompt, never from an argument)
    if [[ -n "$2" ]]; then
        [[ -f "$2" ]] || { echo "no such password file $2" >&2; exit 2; }
        head -n1 "$2"
    else
        [[ -t 0 ]] || { echo "no terminal for the $1: use a password file" >&2; exit 2; }
        read -r -s -p "$1: " value </dev/tty; echo >&2; printf '%s' "$value"
    fi
}

# OpenSSL 3 refuses the old ciphers TAK's .p12 files use unless -legacy is given: try plain first, then legacy.
p12() {            # $1 file, $2 password, rest: openssl pkcs12 options
    local file="$1" pass="$2"; shift 2
    PW="$pass" openssl pkcs12 -in "$file" -passin env:PW "$@" 2>/dev/null || PW="$pass" openssl pkcs12 -legacy -in "$file" -passin env:PW "$@"
}

umask 077
mkdir -p "$out"; chmod 700 "$out"
cp_="$(password "client .p12 password" "$cpf")"
tp_="$(password "truststore .p12 password" "$tpf")"
p12 "$client" "$cp_" -clcerts -nokeys > "$out/cert.pem"
p12 "$client" "$cp_" -nocerts -nodes > "$out/key.pem"
p12 "$trust" "$tp_" -cacerts -nokeys > "$out/ca.pem"
chmod 600 "$out/key.pem" "$out/cert.pem" "$out/ca.pem"
for f in cert key ca; do grep -q "BEGIN" "$out/$f.pem" || { echo "$out/$f.pem came out empty: wrong password or file?" >&2; exit 1; }; done
echo "wrote $out/cert.pem $out/key.pem $out/ca.pem"
echo "TAK_TLS=1 TAK_CERT=$out/cert.pem TAK_KEY=$out/key.pem TAK_CA=$out/ca.pem"
