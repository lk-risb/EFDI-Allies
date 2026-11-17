<div align="center">

# EFDI-Allies

**Joint partner reference — ASTERIX, SAPIENT, and STANAG protocol translators, track fusion, and TAK/SitaWare output layers, self-contained and deployment-agnostic.**

[![Zenoh](https://img.shields.io/badge/Zenoh-1.9.0-blue)](https://zenoh.io/)
[![Python](https://img.shields.io/badge/Python-3.12-blue?logo=python&logoColor=white)](https://www.python.org/)
[![ATAK](https://img.shields.io/badge/ATAK-CoT-4c9a4c)](https://tak.gov/)
[![SitaWare](https://img.shields.io/badge/SitaWare-NVG%202.0.2-6c5ce7)](https://systematic.com/)
[![ASTERIX](https://img.shields.io/badge/ASTERIX-CAT%2034%2F48%2F62-0a7ea4)](https://www.eurocontrol.int/asterix)
[![SAPIENT](https://img.shields.io/badge/SAPIENT-BSI%20Flex%20335-8a2be2)](https://www.gov.uk/government/publications/sapient-autonomy-and-sensor-integration)
[![Secrets](https://img.shields.io/badge/secrets-gitleaks-blue)](SECURITY.md)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](https://www.apache.org/licenses/LICENSE-2.0)

[![compile-check](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml/badge.svg)](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml)

</div>

Joint partner repository for the parts of EFDI's data fabric that are safe and
useful to share outside the parent project: the ASTERIX, SAPIENT, and STANAG
protocol translators, track fusion, TAK/SitaWare output layers, and the
protobuf schemas behind them. Nothing here depends on EFDI's own deployment
(namespace prefixes, credential files, process supervision, telemetry) —
each `.py` file is self-contained.

Adapting it to your own network: [docs/adapting.md](docs/adapting.md). Connecting your TAK and SitaWare: [docs/c2-bridges.md](docs/c2-bridges.md). New machine from bare hardware (Debian install, cloud-init seed, PXE) is its own project, cloudinit; Ansible: see `ansible/`.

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
    stanag/stanag.py       STANAG 4586/4607/4609/5516, one file, one route each
    random/
      proto/                EFDI-authored .proto schemas not tied to one
                             vendor — cat.proto, aartos_json.proto,
                             flex335.proto, stanag.proto, nffi.proto,
                             normalized_track.proto, raw_envelope.proto.
                             Not under asterix/aartos/sapient/stanag's own
                             directories because these contracts are shared
                             cross-protocol infrastructure (normalized_track
                             especially), not owned by one translator.
      json/                  EFDI's own outbound JSON Schema definitions for
                             topics that carry plain JSON rather than
                             protobuf (no .proto exists for these —
                             mavlink_command, mavlink_ack, sitaware_track,
                             meteolt_forecast,
                             radar_sensor_site, aartos_tombstone,
                             dronuradaras_device_status).
    "random" is the one directory name here that isn't a real vendor —
    it holds schemas not tied to one named source, always nested under
    vendors/ rather than at the top level. Mirrors EFDI's own
    compose/protocols/vendors/random/ and compose/schemas/vendors/random/.
protocols/vendors/tak/cot.py        CoT XML → normalized tracks (pure decoder with `sniff`, route `cot.route.json`; same file as EFDI-Gateway)
protocols/vendors/sitaware/nvg.py   NVG 2.0 XML → normalized tracks and overlay shapes (pure decoder with `sniff`, route `nvg.route.json`; same file as EFDI-Gateway)
layers/vendors/      How things LOOK in a C2 system (pure: no sockets, no Zenoh; same files as EFDI-Gateway)
  tak/tak_layer.py             Zenoh track → CoT XML (icons, shapes, remarks)
  tak/radar_marker.py          Radar beam angle and marker lifetime
  sitaware/sitaware_layer.py   Zenoh track → SitaWare NVG 2.0.2 items
  sitaware/nffi_layer.py       TAK users → NFFI feed for SitaWare force tracking
  sitaware/ffi_layer.py        The same feed as APP-11(D) FFI messages, the newer format
  sitaware/sitaware_profile.py SITAWARE_VERSION (6.21 or 6.22): the defaults of the SitaWare settings that differ between versions
bridges/             Every CONNECTION, both ways (see docs/c2-bridges.md; same files as EFDI-Gateway)
  vendors/
    asterix/asterix_bridge.py    Relays a remote ASTERIX Zenoh feed onto a local one
    aaronia/aartos_bridge.py     Relays a remote AARTOS raw-sample Zenoh feed onto a local one
    tak/tak_bridge.py            Zenoh tracks → TAK Server (`--direction out`) and TAK Server → Zenoh (`--direction in`)
    sitaware/sitaware_bridge.py  Zenoh tracks → the NVG feed SitaWare polls (`--direction out`) and SitaWare REST → Zenoh (`--direction in`)
    sitaware/sitaware_nvg_bridge.py  A SitaWare's NVG export → Zenoh (overlays and tracks)
    nffi/nffi_bridge.py          SitaWare NFFI server (IP1 Classic) → Zenoh raw (SitaWare tracks into TAK)
    nffi/ffi_bridge.py           The same for a server set to the FFI payload (APP-11 Ed D)
```

Each bridge gets its own vendor directory under `bridges/vendors/`, same
convention as `protocols/vendors/` — no `random/` bucket needed here yet,
every bridge in this repo is tied to a named source.

All EFDI-authored, not-vendor-specific `.proto` schemas live under
`protocols/vendors/random/proto/` — one location, regardless of which
translator owns the message. The vendored `sapient_msg/` tree is kept
separate on purpose: it's an unmodified copy of the official third-party
schema (own `LICENCE.txt`), not something EFDI wrote, so folding it in
would blur that distinction.

Every vendor gets its own top-level directory under `protocols/vendors/`,
split internally by type (`proto/`, and `json/`/`sapient/` where relevant) —
the same split whether that vendor has real decoder code here (asterix,
aartos, sapient, stanag). `random/` is the
one directory that isn't a real vendor name: it holds schemas/scripts not
tied to one named source, same convention EFDI's own repo uses.

## Building

`scripts/setup.sh` does all of this for you (packages into `.venv`, bindings into `generated/`); see [docs/adapting.md](docs/adapting.md). The manual commands follow.

Nothing is checked in pre-generated. Compile the `.proto` files with your own
`protoc`/`grpc_tools` setup. The sapient_msg files resolve their own internal
`import "sapient_msg/..."` statements against `protocols/vendors/sapient` as
an include root, so compile them separately from the rest:

```
protoc -I . \
  --python_out=<out> \
  protocols/vendors/random/proto/cat.proto \
  protocols/vendors/random/proto/aartos_json.proto \
  protocols/vendors/random/proto/stanag.proto \
  protocols/vendors/random/proto/normalized_track.proto \
  protocols/vendors/random/proto/raw_envelope.proto

protoc -I . -I protocols/vendors/sapient \
  --python_out=<out> \
  protocols/vendors/random/proto/flex335.proto

protoc -I protocols/vendors/sapient \
  --python_out=<out> \
  protocols/vendors/sapient/sapient_msg/bsi_flex_335_v2_0/*.proto \
  protocols/vendors/sapient/sapient_msg/proto_options.proto
```

`cat.py`, `aartos_json.py`, `stanag.py`, and `fusion.py` import the generated
bindings as `protocols.vendors.random.proto.cat_pb2` /
`protocols.vendors.random.proto.aartos_json_pb2` /
`protocols.vendors.random.proto.stanag_pb2` /
`protocols.vendors.random.proto.normalized_track_pb2`, and `flex335.py` also imports
`sapient_msg.bsi_flex_335_v2_0.*_pb2` as a top-level package — put your
output directory's root *and* `protocols/vendors/sapient` on `PYTHONPATH`
alongside this repo's root.

## Running

```
scripts/setup.sh                 # once: packages into .venv, protobuf bindings into generated/
. .venv/bin/activate
cp c2.env.example c2.env         # your router, your namespace, your C2
scripts/run-c2.sh translator     # every protocol route on one Zenoh session
```

Everything talks to a Zenoh router of your own: `ZENOH_LOCAL_ENDPOINT` (default `tcp/127.0.0.1:7448`). The data root is
`<DATA_NAMESPACE_PREFIX>/<PARTNER_NAMESPACE>`; `POD_STATE_DIR` is where state is kept (without it, `/tmp`). For a TLS router give your own
`ZENOH_TLS_CA`, `ZENOH_TLS_CERT`, `ZENOH_TLS_KEY`. The C2 bridges are started the same way (`scripts/run-c2.sh tak-out`,
`sitaware-out`, ...); see [docs/c2-bridges.md](docs/c2-bridges.md), and [docs/adapting.md](docs/adapting.md) for what to change.

## The translator

`translator/` is the one program that moves data between Zenoh and the protocol modules; it is the same `engine.py` and `main.py` as in EFDI-Gateway and
EFDI-Edge. A protocol module is pure: `decode(data, origin)` returns `[(record, hints)]`, the encoder is in the same file, and there is no Zenoh, socket,
key, environment variable or state path in it. Its route (input key, output key, checks, message class) is a `<protocol>.route.json` beside it, and
`translator/` finds routes by scanning `protocols/`, so a protocol is added by adding its folder; `translator/` is not edited.

Routes shipped: `aartos`, `nffi`, `ffi`, `sapient`, `stanag4586`, `stanag4607`, `stanag4609`, `stanag5516`, `generic_json`, `geojson`, `camera_sites`, `mqtt`, `cap`, `mission-route`, `sensor-health`.

```
export PYTHONPATH=.:control:generated       # the repo root, the control helpers, your generated protobuf bindings
python3 -m translator.main                 # every route found under protocols/
python3 -m translator.main nffi cap        # only these
```

`translator/fabric.py` is the one file that differs between repos: it holds this repo's Zenoh helpers (`ZENOH_LOCAL_ENDPOINT`, `DATA_NAMESPACE_PREFIX`,
mTLS through `EFDI_CERT_DIR`) and the checks a route may name (`own_force`, `cap_inactive`, `twin`, `ghost`). Sources other than a Zenoh key (`tcp_connect`, `tcp_listen`) are chosen from the route's environment, e.g. `SAPIENT_HOST`
or `SAPIENT_LISTEN_PORT`. Tests: `python3 -m pytest tests` (`pip install -r requirements-test.txt`; `tests/conftest.py` builds the protobuf bindings into `generated/`). The tests are the same files as in EFDI-Gateway and EFDI-Edge.

**What you accept is your choice.** Out of the box the translator hides nothing: a hidden real target is worse than a duplicate marker. Switch
duplicate handling on yourself with `TRANSLATOR_CHECKS`, for example `TRANSLATOR_CHECKS=twin,ghost`: `twin` drops a record without an ICAO address
whose callsign matches an ICAO-keyed record seen within 180 s and 50 km; `ghost` drops an address that differs by at most 2 bits from one already seen
with the same callsign or registration (600 s window). `echo` (a copy of your own sensors' tracks) needs your pod's own track memory, which this
program does not have, so naming it is refused at start; an unknown name is refused too. `CAP_ACTIVE_ONLY=0` publishes CAP alerts that are no longer
active. Stale markers are not a translator matter: each C2 layer expires its own markers (see `layers/`), and a record's lifetime is set there. `fusion.py` still carries its own I/O.

```
CAT48_PORT=50048 python3 -m translator.main cat48@udp_listen      # or cat48@zenoh: the raw key <root>/raw/asterix/cat48
python3 -m translator.main aartos
python3 bridges/vendors/aaronia/aartos_bridge.py
SAPIENT_HOST=<sensor-ip> SAPIENT_PORT=7001 python3 -m translator.main sapient
python3 -m translator.main stanag4607
python3 protocols/vendors/random/fusion.py --verbose
# C2 systems: see docs/c2-bridges.md (settings in c2.env, TAK credentials from scripts/tak-credentials.sh)
scripts/run-c2.sh tak-out          # Zenoh tracks -> TAK Server
scripts/run-c2.sh sitaware-out     # Zenoh tracks -> the NVG feed SitaWare polls
scripts/run-c2.sh tak-in           # TAK Server -> Zenoh
scripts/run-c2.sh nffi-layer       # NFFI_LAYER_CONNECT=<sitaware-host>:<port>
```

`cat<N>` is the route of one ASTERIX category (`cat.route.json` lists all 27 with their options, such as `CAT34_RADAR_LAT`/`CAT34_RADAR_LON`);
`route@source` picks the source: `@zenoh` (the raw key), `@udp_listen`, `@tcp_listen`. `cat.py` itself is a pure codec.

A radar's status (CAT-34) is one record per rotation, with the radar's own rotation period: the decoder adds no beam angle and repeats nothing.
The moving beam and a marker that outlives a silent radar are drawn by the layers (`layers/vendors/tak/radar_marker.py`): `tak_layer` pushes the beam
(`TAK_RADAR_BEAM_HZ`, default 5), `sitaware_layer` draws it at the moment SitaWare fetches the feed.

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
python3 bridges/vendors/aaronia/aartos_bridge.py

python3 -m translator.main aartos
```

If your own deployment's upstream router uses a different topic root than
this pod (`DATA_NAMESPACE_PREFIX`, default `EFDI`), set
`AARTOS_ZENOH_UPSTREAM_ROOT` explicitly rather than relying on the
default — it otherwise assumes the upstream pod shares this one's own
root. `aartos_json.py` needs no host/port config of its own at all: it
only ever talks to `ZENOH_LOCAL_ENDPOINT`, so once the bridge has landed
samples locally, the translator works identically regardless of how the
vendor system itself is reached upstream (direct HTTP poll, a different
relay chain, TLS vs plaintext — none of that is visible to this file).
Fusion's cross-source merge (two sources reporting one target become one marker) is on by default; set `FUSION_CROSS_SOURCE=0` if you want every
source's copy shown. A wrong merge hides a real target, so read the merge log (`--verbose`) before you rely on it.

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

### TAK users in SitaWare force tracking

A TAK client's position reaches SitaWare Headquarters by one of two routes, chosen by a setting, so a SitaWare upgrade needs no new code.
`nffi_layer.py` sends the TAK users as NFFI force tracks to an NFFI IP1 Client created in SitaWare's NFFI and FFI Manager; it connects
out to that client's port (`NFFI_LAYER_CONNECT=host:port`). It is the route confirmed on SitaWare 6.21, which draws a user from the
15-character letter SIDC only (friendly ground unit, Team echelon, infantry). `sitaware_layer.py` can draw the same users in the NVG feed,
where the APP-6D dismounted individual is possible for a SitaWare that draws it (6.22 or later perhaps; not checked here).
`SITAWARE_TAK_USERS_NVG=true|false` chooses whether the NVG feed draws the TAK users; unset, it draws them unless the NFFI feed is
configured, so a user is never drawn twice. `NFFI_LAYER_VERSION` (1.3 by default, the version 6.21 writes; 1.4) and `NFFI_LAYER_FRAMING`
(`ip1` by default, SitaWare's own 16-byte header in front of each document) are there for a version that differs. `tak_bridge.py` repeats
a client's last position every `TAK_INGEST_REPUBLISH_S` seconds (30) until its stale time, because TAK sends one only every few minutes.
`ffi_layer.py` is the same feed as APP-11(D) FFI messages (tried on SitaWare 6.21: the IP1 Client takes them and draws the letter symbol; the numeric
APP-6(D) individual it accepts but draws as a plain frame) (`FFI_LAYER_CONNECT`, `FFI_LAYER_SYMBOL_STANDARD=APP-6(B)|APP-6(D)`), a separate layer so the
NFFI route stays as it is; its UnitSymbol comes with a SymbolStandard and may carry the numeric APP-6(D) individual. Run one of the two against a
client. The way back is `bridges/vendors/nffi/nffi_bridge.py` and `ffi_bridge.py`, which dial an IP1 Classic Server of SitaWare's NFFI and FFI Manager (it answers only a
host that has a contract), and `protocols/vendors/nffi/nffi.py` and `ffi.py`, which decode what they publish; `tak_layer.py` draws a SitaWare infantry, armour,
artillery, reconnaissance, engineer, air-defence, medical or signal unit with the icon of that arm. Tracks this pod itself sent to SitaWare come back and are
dropped by their source system (`EFDI-<namespace>`, subsystem `TAK`); SitaWare's own tracks are not exported to its NVG feed again. How the formats were found out is in [docs/references/nffi/NFFI.md](docs/references/nffi/NFFI.md).

## Radar site privacy

A monoradar ASTERIX report (CAT-48) is measured from the radar, so georeferencing it needs the radar's own position (CAT-34 I034/120, or `CAT48_RADAR_LAT/LON`). That position, and the range and azimuth kept next to the resulting latitude and longitude, would let anyone who receives a track compute where the radar is. The translators therefore withhold the site by default:

- the CAT-34 translator writes each radar's position to `${POD_STATE_DIR}/integrations/radar/sites.json` (mode 600) and the CAT-48 translator reads it there; no Zenoh topic carries it;
- published status and tracks lose the position, coverage, and the `range_nm`/`azimuth_deg`/`cart_x_nm`/`cart_y_nm` fields, the raw ASTERIX record is not published, and the hidden status goes out as JSON only; `tak_layer` draws no radar marker, ring or beam without a position;
- a radar is published in full only when `${POD_STATE_DIR}/integrations/radar/visibility.json` lists it, e.g. `{"sensors": {"112-64": true}}` (SAC-SIC). A missing or unreadable file hides every radar. The parent EFDI project writes this file from its admin console; here you edit it.

`protocols/vendors/random/radar_privacy.py` holds the rules, applied by the translator's `radar_site` and `radar_privacy` transforms (`translator/checks.py`), not by the decoder. They apply to every monoradar category georeferenced from a site (CAT-001, 007, 010, 011, 015, 018, 048); the CAT-34 beam is only published together with the marker. AARTOS sensor sites are published with their positions on purpose. The tracks of a radar still show its coverage area on a map: this hides the exact site, not the region.

## References

Wondering where a protocol translator's wire-format knowledge came from and
how trustworthy it is? See **[docs/references/](docs/references/README.md)** — per-
protocol source URLs, verification method, and (for ASTERIX) a copy of the
actual spec text used.

## License

Apache-2.0. See [`LICENSE`](LICENSE). This repository vendors two
third-party components under their own licenses (Apache-2.0 and
BSD-3-Clause respectively) — see [`NOTICE`](NOTICE) for attribution.
