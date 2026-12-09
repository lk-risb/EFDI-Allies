# c2: the C2 layer over Zenoh

Every connection to a C2 system, both ways, and the track fusion in front of it. How a marker looks is not here: the TAK and SitaWare layers
(`tak_layer.py`, `radar_marker.py`, `sitaware_layer.py`, `sitaware_profile.py`) are part of the transformer (`../transformer/layers/`), and
this part imports them from there. The files are the same as in EFDI-Gateway (`compose/`).

```text
run-c2.sh                 starts one bridge, or the transformer, with the settings in c2.env (copy c2.env.example)
c2.env.example            every setting, read from the environment (a service manager can set them instead)
tak-credentials.sh        TAK client .p12 + truststore .p12 -> cert.pem, key.pem, ca.pem
bridges/vendors/
  tak/tak_bridge.py            Zenoh tracks -> TAK Server (--direction out) and TAK Server -> Zenoh (--direction in)
  sitaware/sitaware_bridge.py  Zenoh tracks -> the NVG feed SitaWare polls (--direction out) and SitaWare REST -> Zenoh (--direction in)
  sitaware/sitaware_nvg_bridge.py  a SitaWare's NVG export -> Zenoh (overlays and tracks)
  nffi/nffi_bridge.py          SitaWare NFFI server (IP1 Classic) -> Zenoh raw (SitaWare tracks into TAK)
  nffi/ffi_bridge.py           the same for a server set to the FFI payload (APP-11 Ed D)
  asterix/asterix_bridge.py    relays a remote ASTERIX Zenoh feed onto a local one
  aaronia/aartos_bridge.py     relays a remote AARTOS raw-sample Zenoh feed onto a local one
layers/vendors/sitaware/
  nffi_layer.py                TAK users -> NFFI feed for SitaWare force tracking
  ffi_layer.py                 the same feed as APP-11(D) FFI messages
protocols/vendors/random/      fusion.py and correlate.py (multi-source track correlation), feed_lease.py (one feeder per C2 system),
                               release_rules.py, sapient_fallback.py, latency_report.py, track_hook.py, poll_runner.py, region_geometry.py
tests/                         this part's tests (they put ../transformer on the path, see tests/conftest.py)
```

## Running

```
c2/run-c2.sh tak-out          # Zenoh tracks -> TAK Server
c2/run-c2.sh tak-in           # TAK Server -> Zenoh
c2/run-c2.sh sitaware-out     # Zenoh tracks -> the NVG feed SitaWare polls
c2/run-c2.sh sitaware-in      # SitaWare REST -> Zenoh
c2/run-c2.sh nffi-layer       # NFFI_LAYER_CONNECT=<sitaware-host>:<port>
c2/run-c2.sh translator       # the transformer: every protocol route (extra arguments pick routes, e.g. cat48@zenoh)
python3 protocols/vendors/random/fusion.py --verbose       # from c2/, with run-c2.sh's PYTHONPATH
```

`EFDI_C2_ENV=path/to/file.env` picks another settings file. Both TAK ingress and SitaWare REST ingress need real deployment credentials
(`TAK_HOST`/`TAK_CA`/..., `SITAWARE_URL`/`SITAWARE_API_PATH`/...) supplied through the settings file or the environment at runtime: nothing
deployment-specific is in any file. See [../docs/c2-bridges.md](../docs/c2-bridges.md).

A radar's status (CAT-34) is one record per rotation, with the radar's own rotation period: the decoder adds no beam angle and repeats nothing.
The moving beam and a marker that outlives a silent radar are drawn by the layers (`radar_marker.py`): the TAK output pushes the beam
(`TAK_RADAR_BEAM_HZ`, default 5), the SitaWare feed draws it at the moment SitaWare fetches it.

## Fusion

`fusion.py` correlates ASTERIX CAT-48/radar tracks with ADS-B/CAT-021 tracks by ICAO24, squawk+altitude, or spatial proximity, and republishes
an enriched track that the TAK layer picks up with full identity; see the module docstring for the strategy and cross-radar handoff. The
cross-source merge (two sources reporting one target become one marker) is on by default; set `FUSION_CROSS_SOURCE=0` if you want every
source's copy shown. A wrong merge hides a real target, so read the merge log (`--verbose`) before you rely on it.

## Relays

`aartos_bridge.py` and `asterix_bridge.py` relay raw samples from an upstream Zenoh router onto this pod's own router (an ally pod has no
network path to the vendor laptop or the radar itself, only to whichever router already receives its feed); the transformer decodes whatever
lands on that local raw topic:

```
AARTOS_ZENOH_UPSTREAM_ENDPOINT=tcp/<upstream-router-host>:7448
AARTOS_ZENOH_UPSTREAM_ROOT=<upstream pod's own topic root>   # optional, see below
ZENOH_LOCAL_ENDPOINT=tcp/127.0.0.1:7448                      # this pod's own router
python3 bridges/vendors/aaronia/aartos_bridge.py             # from c2/, with run-c2.sh's PYTHONPATH
c2/run-c2.sh translator aartos
```

If the upstream router uses a different topic root than this pod (`DATA_NAMESPACE_PREFIX`, default `EFDI`), set `AARTOS_ZENOH_UPSTREAM_ROOT`
explicitly; it otherwise assumes the upstream pod shares this one's root. The decoder needs no host or port of its own: it only talks to
`ZENOH_LOCAL_ENDPOINT`, so how the vendor system is reached upstream is invisible to it.

## TAK users in SitaWare force tracking

A TAK client's position reaches SitaWare Headquarters by one of two routes, chosen by a setting, so a SitaWare upgrade needs no new code.
`nffi_layer.py` sends the TAK users as NFFI force tracks to an NFFI IP1 Client created in SitaWare's NFFI and FFI Manager; it connects
out to that client's port (`NFFI_LAYER_CONNECT=host:port`). It is the route confirmed on SitaWare 6.21, which draws a user from the
15-character letter SIDC only (friendly ground unit, Team echelon, infantry). The SitaWare layer can draw the same users in the NVG feed,
where the APP-6D dismounted individual is possible for a SitaWare that draws it (6.22 or later perhaps; not checked here).
`SITAWARE_TAK_USERS_NVG=true|false` chooses whether the NVG feed draws the TAK users; unset, it draws them unless the NFFI feed is
configured, so a user is never drawn twice. `NFFI_LAYER_VERSION` (1.3 by default, the version 6.21 writes; 1.4) and `NFFI_LAYER_FRAMING`
(`ip1` by default, SitaWare's own 16-byte header in front of each document) are there for a version that differs. `tak_bridge.py` repeats
a client's last position every `TAK_INGEST_REPUBLISH_S` seconds (30) until its stale time, because TAK sends one only every few minutes.
`ffi_layer.py` is the same feed as APP-11(D) FFI messages (tried on SitaWare 6.21: the IP1 Client takes them and draws the letter symbol; the numeric
APP-6(D) individual it accepts but draws as a plain frame) (`FFI_LAYER_CONNECT`, `FFI_LAYER_SYMBOL_STANDARD=APP-6(B)|APP-6(D)`), a separate layer so the
NFFI route stays as it is; its UnitSymbol comes with a SymbolStandard and may carry the numeric APP-6(D) individual. Run one of the two against a
client. The way back is `bridges/vendors/nffi/nffi_bridge.py` and `ffi_bridge.py`, which dial an IP1 Classic Server of SitaWare's NFFI and FFI
Manager (it answers only a host that has a contract), and the transformer's `nffi` and `ffi` routes, which decode what they publish; the TAK
layer draws a SitaWare infantry, armour, artillery, reconnaissance, engineer, air-defence, medical or signal unit with the icon of that arm.
Tracks this pod itself sent to SitaWare come back and are dropped by their source system (`EFDI-<namespace>`, subsystem `TAK`); SitaWare's own
tracks are not exported to its NVG feed again. How the formats were found out is in [../docs/references/nffi/NFFI.md](../docs/references/nffi/NFFI.md).
