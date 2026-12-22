# c2

C2 connections and track fusion. Marker appearance is in `../transformer/layers/`. Setup: [TAK and SitaWare](../docs/c2-bridges.md).

| File | Function |
|---|---|
| `run-c2.sh`, `c2.env.example`, `_env.sh` | launcher and settings |
| `tak-credentials.sh` | `.p12` files to `cert.pem`, `key.pem`, `ca.pem` |
| `bridges/vendors/tak/tak_bridge.py` | tracks to TAK and from TAK |
| `bridges/vendors/sitaware/sitaware_bridge.py` | NVG feed that SitaWare pulls |
| `bridges/vendors/sitaware/sitaware_nvg_bridge.py` | SitaWare NVG exports to Zenoh |
| `bridges/vendors/nffi/` | NFFI and FFI from a server to Zenoh |
| `bridges/vendors/asterix/`, `aaronia/` | relays of raw samples from another router |
| `layers/vendors/sitaware/` | TAK users to SitaWare as NFFI or FFI |
| `protocols/vendors/random/` | fusion, output gate, release rules, hook, feed lease |

## Run

| Command | Does |
|---|---|
| `c2/run-c2.sh translator [route@source]` | protocol routes |
| `c2/run-c2.sh tak-out`, `tak-in` | TAK |
| `c2/run-c2.sh sitaware-out`, `sitaware-in` | NVG feed; SitaWare NVG exports |
| `c2/run-c2.sh fusion` | track fusion. TAK and SitaWare show a raw CAT-48 or CAT-20 track only through it |
| `c2/run-c2.sh nffi-layer`, `ffi-layer` | set `NFFI_LAYER_CONNECT` / `FFI_LAYER_CONNECT` = `host:port` |
| `c2/run-c2.sh nffi-bridge`, `ffi-bridge` | set `NFFI_HOST`, `NFFI_PORT` / `FFI_HOST`, `FFI_PORT` |

A route can listen for UDP or TCP. It drops senders that are not in its `ALLOW` list:

```
CAT48_PORT=50048 CAT48_ALLOW=192.0.2.10 c2/run-c2.sh translator cat48@udp_listen
```

The other programs have no `run-c2.sh` command. Load the settings first, then run them from `c2/`:

```
. c2/_env.sh; efdi_load_env c2/c2.env
export PYTHONPATH="$PWD/transformer:$PWD/transformer/control:$PWD/transformer/generated:$PWD/c2"
cd c2
```

## Fusion

```
c2/run-c2.sh fusion --verbose
```

- A radar track gets an aircraft's name only by identity: the same ICAO address, or the same discrete squawk and altitude.
- Two radars are merged by position and motion, under strict rules ([`track_merge.py`](../transformer/fusion/track_merge.py)).
- A merged copy is held back on TAK and SitaWare. `FUSION_CROSS_SOURCE=0` turns cross-source merging off.

A wrong merge hides a real target. Read the `--verbose` log on your own data first.

## SitaWare NVG export

`c2/run-c2.sh sitaware-in` (`--once`, `--dry-run`). Targets are in
`${POD_STATE_DIR}/zenoh/sitaware-nvg-import.json`; the file format is in the module docstring. Use mode 600: the export URL is a password.

## Relays

| Program | Settings |
|---|---|
| `bridges/vendors/aaronia/aartos_bridge.py` | `AARTOS_ZENOH_UPSTREAM_ENDPOINT`, `AARTOS_ZENOH_UPSTREAM_ROOT` (default: your root) |
| `bridges/vendors/asterix/asterix_bridge.py` | `ASTERIX_ZENOH_UPSTREAM_ENDPOINT`, `ASTERIX_ZENOH_UPSTREAM_ROOT` (comma-separated) |

Start the relay, then the matching `translator` route (`aartos`, `cat48`).

## Force tracking

TAK users reach SitaWare only as NFFI or FFI, not in the NVG feed. Run one of the two layers against a SitaWare IP1 Client.

| Setting | Default |
|---|---|
| `NFFI_LAYER_VERSION` | `1.3` (or `1.4`) |
| `NFFI_LAYER_FRAMING` | `ip1` (16-byte header) |
| `NFFI_COUNTRY` | `XXX` |
| `FFI_LAYER_SYMBOL_STANDARD` | `APP-6(B)` |
| `TAK_INGEST_REPUBLISH_S` | `30`, repeat of a user's last position |

Server setup and wire format: [NFFI](../transformer/docs/references/nffi/NFFI.md).
