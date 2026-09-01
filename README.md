<div align="center">

# EFDI-Allies

**Joint partner reference — ASTERIX, SAPIENT, and STANAG protocol translators, track fusion, and TAK/SitaWare output layers, self-contained and deployment-agnostic.**

[![Zenoh](https://img.shields.io/badge/Zenoh-1.9.0-blue)](https://zenoh.io/)
[![Python](https://img.shields.io/badge/Python-3.12-blue?logo=python&logoColor=white)](https://www.python.org/)
[![ATAK](https://img.shields.io/badge/ATAK-CoT-4c9a4c)](https://tak.gov/)
[![SitaWare](https://img.shields.io/badge/SitaWare-NVG%202.0.2-6c5ce7)](https://systematic.com/)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](https://www.apache.org/licenses/LICENSE-2.0)

[![compile-check](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml/badge.svg)](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml)

</div>

Joint partner repository for the parts of EFDI's data fabric that are safe and
useful to share outside the parent project: the ASTERIX, SAPIENT, and STANAG
protocol translators, track fusion, TAK/SitaWare output layers, and the
protobuf schemas behind them. Nothing here depends on EFDI's own deployment
(namespace prefixes, credential files, process supervision, telemetry) —
each `.py` file is self-contained.

## Layout

```
protocols/
  fusion.py                Multi-source (radar + ADS-B) track correlation
  vendors/
    asterix/cat.py         EUROCONTROL ASTERIX CAT-001/002/004/007/008/009/010/011/015/016/017/018/019/020/021/023/025/032/034/048/062/063/065/150/205/240/247
    aartos/aartos_json.py  Aaronia AARTOS drone-tracking JSON decoder
    sapient/flex335.py     SAPIENT / BSI Flex 335 v2 decoder + encoder
    sapient/sapient_msg/   Vendored, unmodified UK Crown/Dstl BSI Flex 335
                           v2.0 schema (Apache-2.0, see LICENCE.txt) — the
                           official SAPIENT protobuf definitions.
    stanag/stanag.py       STANAG 4586/4607/4609/5516, one file (--proto N)
    proto/
      cat.proto               ASTERIX protobuf schema
      aartos_json.proto       AARTOS protobuf schema
      flex335.proto           EFDI's own SAPIENT wrapper schema
      stanag.proto            STANAG protobuf schema
      normalized_track.proto  Shared cross-protocol track message
      raw_envelope.proto      Shared "original wire bytes" wrapper message
layers/
  tak_layer.py             Zenoh tracks → TAK Server / ATAK CoT (egress)
  sitaware_layer.py        Zenoh tracks → SitaWare NVG 2.0.2 feed (egress)
bridges/
  asterix_bridge.py        Relays a remote ASTERIX Zenoh feed onto a local one
  aartos_bridge.py         Relays a remote AARTOS raw-sample Zenoh feed onto a local one
  tak_bridge.py            TAK Server CoT ingress → Zenoh
  sitaware_bridge.py       SitaWare HQ REST ingress → Zenoh
```

All EFDI-authored `.proto` schemas live under `protocols/vendors/proto/` — one
location, regardless of which translator owns the message. The vendored
`sapient_msg/` tree is kept separate on purpose: it's an unmodified copy of
the official third-party schema (own `LICENCE.txt`), not something EFDI
wrote, so folding it into `protocols/vendors/proto/` would blur that distinction.

## Building

Nothing is checked in pre-generated. Compile the `.proto` files with your own
`protoc`/`grpc_tools` setup. The sapient_msg files resolve their own internal
`import "sapient_msg/..."` statements against `protocols/vendors/sapient` as
an include root, so compile them separately from the rest:

```
protoc -I . \
  --python_out=<out> \
  protocols/vendors/proto/cat.proto \
  protocols/vendors/proto/aartos_json.proto \
  protocols/vendors/proto/stanag.proto \
  protocols/vendors/proto/normalized_track.proto \
  protocols/vendors/proto/raw_envelope.proto

protoc -I . -I protocols/vendors/sapient \
  --python_out=<out> \
  protocols/vendors/proto/flex335.proto

protoc -I protocols/vendors/sapient \
  --python_out=<out> \
  protocols/vendors/sapient/sapient_msg/bsi_flex_335_v2_0/*.proto \
  protocols/vendors/sapient/sapient_msg/proto_options.proto
```

`cat.py`, `aartos_json.py`, `stanag.py`, and `fusion.py` import the generated
bindings as `protocols.vendors.proto.cat_pb2` /
`protocols.vendors.proto.aartos_json_pb2` /
`protocols.vendors.proto.stanag_pb2` /
`protocols.vendors.proto.normalized_track_pb2`, and `flex335.py` also imports
`sapient_msg.bsi_flex_335_v2_0.*_pb2` as a top-level package — put your
output directory's root *and* `protocols/vendors/sapient` on `PYTHONPATH`
alongside this repo's root.

## Running

Every translator publishes to Zenoh over a session opened by
`open_session()` (each file's own thin wrapper over `zenoh.open()`) — set
`ZENOH_LOCAL_ENDPOINT` (default `tcp/127.0.0.1:7448`) and, if your fabric
requires it, wire your own credentials into `apply_zenoh_auth()` (a no-op stub
in every file — this is the one place you're expected to fill in your own
deployment's Zenoh auth). The topic namespace prefix defaults to `EFDI`;
override with `PARTNER_NAMESPACE_PREFIX`. Every category/decoder in a file
calls the same `open_session()`/`publish_dual()` or `publish_collection()`/
`subscribe()` functions defined once near the top of that file — no
per-category zenoh duplication, but still zero dependency on a second file
or module. `fusion.py` follows the same rule: it duplicates its own
`open_session()`/`publish_collection()` rather than importing them from
`cat.py`.

```
python3 protocols/vendors/asterix/cat.py --category 48 --port 50048
python3 protocols/vendors/aartos/aartos_json.py
python3 bridges/aartos_bridge.py
python3 protocols/vendors/sapient/flex335.py --host <sensor-ip> --port 7001
python3 protocols/vendors/stanag/stanag.py --proto 4607 --zenoh-raw
python3 protocols/fusion.py --verbose
python3 layers/tak_layer.py --host <tak-server-ip> --port 8089 --tls --cert cert.pem --key key.pem --ca ca.pem
python3 layers/sitaware_layer.py --port 8088
python3 bridges/tak_bridge.py --host <tak-server-ip> --port 8089 --tls --ca ca.pem
python3 bridges/sitaware_bridge.py --discover
```

`cat.py --category N` runs one ASTERIX category translator; see the module
docstring for the full category list and each category's own `--help`.

`aartos_bridge.py` + `aartos_json.py` split the same way `asterix_bridge.py`
splits from `cat.py`: the bridge relays raw Aaronia AARTOS samples from an
upstream Zenoh router onto this pod's own router (an ally pod has no
network path to the vendor laptop itself — only to whichever router
already receives its feed), and the translator decodes whatever lands on
that local raw topic. Nothing about either file assumes a specific
partner's network layout:

```
AARTOS_ZENOH_UPSTREAM_ENDPOINT=tcp/<upstream-router-host>:7448
AARTOS_ZENOH_UPSTREAM_ROOT=<upstream pod's own topic root>   # optional, see below
ZENOH_LOCAL_ENDPOINT=tcp/127.0.0.1:7448                      # this pod's own router
python3 bridges/aartos_bridge.py

python3 protocols/vendors/aartos/aartos_json.py
```

If your own deployment's upstream router uses a different topic root than
this pod (`PARTNER_NAMESPACE_PREFIX`, default `EFDI`), set
`AARTOS_ZENOH_UPSTREAM_ROOT` explicitly rather than relying on the
default — it otherwise assumes the upstream pod shares this one's own
root. `aartos_json.py` needs no host/port config of its own at all: it
only ever talks to `ZENOH_LOCAL_ENDPOINT`, so once the bridge has landed
samples locally, the translator works identically regardless of how the
vendor system itself is reached upstream (direct HTTP poll, a different
relay chain, TLS vs plaintext — none of that is visible to this file).
`fusion.py` correlates ASTERIX CAT-48/radar tracks with ADS-B/CAT-021 tracks
by ICAO24, squawk+altitude, or spatial proximity, and republishes an enriched
track that `tak_layer.py` picks up with full identity; see the module
docstring for the full strategy and cross-radar handoff behavior.
`tak_layer.py`/`sitaware_layer.py` (Zenoh → C2) and `tak_bridge.py`/
`sitaware_bridge.py` (C2 → Zenoh) are the four C2 files, mirroring EFDI's own
naming convention: `_bridge` brings a C2 system's data into the fabric, `_layer`
writes the fabric out to a C2 system. Both TAK ingress and SitaWare REST
ingress need real deployment credentials (`TAK_HOST`/`TAK_CA`/…,
`SITAWARE_URL`/`SITAWARE_API_PATH`/…) supplied via environment variables at
runtime — nothing deployment-specific is hardcoded in either file.

## References

Wondering where a protocol translator's wire-format knowledge came from and
how trustworthy it is? See **[docs/references/](docs/references/README.md)** — per-
protocol source URLs, verification method, and (for ASTERIX) a copy of the
actual spec text used.

## License

Apache-2.0. See [`LICENSE`](LICENSE). This repository vendors two
third-party components under their own licenses (Apache-2.0 and
BSD-3-Clause respectively) — see [`NOTICE`](NOTICE) for attribution.
