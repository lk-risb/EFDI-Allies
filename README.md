<div align="center">

# EFDI-Allies

**Joint partner reference — the EFDI transformer (ASTERIX, SAPIENT, STANAG, CoT, NVG and more), the TAK/SitaWare C2 layer, and the Ansible to deploy them, self-contained and deployment-agnostic.**

[![Zenoh](https://img.shields.io/badge/Zenoh-1.9.0-blue)](https://zenoh.io/)
[![Python](https://img.shields.io/badge/Python-3.12-blue?logo=python&logoColor=white)](https://www.python.org/)
[![ATAK](https://img.shields.io/badge/ATAK-CoT-4c9a4c)](https://tak.gov/)
[![SitaWare](https://img.shields.io/badge/SitaWare-NVG%202.0.2-6c5ce7)](https://systematic.com/)
[![ASTERIX](https://img.shields.io/badge/ASTERIX-27%20categories-0a7ea4)](https://www.eurocontrol.int/asterix)
[![SAPIENT](https://img.shields.io/badge/SAPIENT-BSI%20Flex%20335-8a2be2)](https://www.gov.uk/government/publications/sapient-autonomy-and-sensor-integration)
[![Secrets](https://img.shields.io/badge/secrets-gitleaks-blue)](SECURITY.md)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](https://www.apache.org/licenses/LICENSE-2.0)

[![compile-check](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml/badge.svg)](https://github.com/lk-risb/EFDI-Allies/actions/workflows/compile-check.yml)

</div>

The parts of EFDI's data fabric that are safe and useful to share outside the parent project. Nothing here depends on EFDI's own deployment
(namespace prefixes, credential files, process supervision, telemetry). Each top-level folder is one part you can take on its own:

| Folder | What it is |
|---|---|
| [`transformer/`](transformer/README.md) | The data translation program: one pure module per protocol, the engine that does all the I/O, direct mode to TAK and SitaWare, and its tests. The same folder, byte for byte, as in EFDI-Gateway: what the gateway runs is what you get. |
| [`c2/`](c2/README.md) | The C2 layer over Zenoh: the TAK, SitaWare and NFFI/FFI bridges, track fusion, and `run-c2.sh`, which starts one bridge or the transformer with your settings. It draws markers with the transformer's layers. |
| [`ansible/`](ansible/README.md) | Playbook and roles that install the code on a Debian host and run the chosen services as systemd units. |
| [`docs/`](docs/README.md) | Adapting it to your network, connecting your C2 systems, protocol references and the JSON schemas of plain-JSON topics. |
| `scripts/` | `setup.sh` (packages and protobuf bindings, once per machine) and `sync-cloudinit.sh`. |

Adapting it to your own network: [docs/adapting.md](docs/adapting.md). Connecting your TAK and SitaWare: [docs/c2-bridges.md](docs/c2-bridges.md).
A new machine from bare hardware (Debian install, cloud-init seed, PXE) is its own project, cloudinit.

## Quick start

```
scripts/setup.sh                    # once: packages into .venv, protobuf bindings into transformer/generated/
. .venv/bin/activate
cp c2/c2.env.example c2/c2.env      # your router, your namespace, your C2
c2/run-c2.sh translator             # every protocol route on one Zenoh session
c2/run-c2.sh tak-out                # Zenoh tracks -> TAK Server (see c2/README.md for the others)
```

Everything talks to a Zenoh router of your own: `ZENOH_LOCAL_ENDPOINT` (default `tcp/127.0.0.1:7448`). The data root is
`<DATA_NAMESPACE_PREFIX>/<PARTNER_NAMESPACE>`; `POD_STATE_DIR` is where state is kept (without it, `/tmp`). For a TLS router give your own
`ZENOH_TLS_CA`, `ZENOH_TLS_CERT`, `ZENOH_TLS_KEY`. Tests: `python3 -m pytest transformer/tests` and `python3 -m pytest c2/tests`
(`pip install -r requirements-test.txt`; the first run builds the protobuf bindings).

## The transformer

A protocol module is pure: `decode(data, origin)` returns `[(record, hints)]`, the encoder is in the same file, and there is no Zenoh, socket,
key, environment variable or state path in it. Its route (input key, output key, checks, message class) is a `<protocol>.route.json` beside it,
and the engine finds routes by scanning `transformer/protocols/`, so a protocol is added by adding its folder. `cat<N>` is the route of one
ASTERIX category (`cat.route.json` lists all 27 with their options, such as `CAT34_RADAR_LAT`/`CAT34_RADAR_LON`); `route@source` picks the
source: `@zenoh` (the raw key), `@udp_listen`, `@tcp_listen`, for example `CAT48_PORT=50048 c2/run-c2.sh translator cat48@udp_listen`.

**What you accept is your choice.** Out of the box the transformer hides nothing: a hidden real target is worse than a duplicate marker. Switch
duplicate handling on yourself with `TRANSLATOR_CHECKS`, for example `TRANSLATOR_CHECKS=twin,ghost`: `twin` drops a record without an ICAO address
whose callsign matches an ICAO-keyed record seen within 180 s and 50 km; `ghost` drops an address that differs by at most 2 bits from one already seen
with the same callsign or registration (600 s window). `echo` (a copy of your own sensors' tracks) needs your pod's own track memory, which this
program does not have, so naming it is refused at start; an unknown name is refused too. `CAP_ACTIVE_ONLY=0` publishes CAP alerts that are no longer
active. Stale markers are not a transformer matter: each C2 layer expires its own markers, and a record's lifetime is set there.

## Radar site privacy

A monoradar ASTERIX report (CAT-48) is measured from the radar, so georeferencing it needs the radar's own position (CAT-34 I034/120, or `CAT48_RADAR_LAT/LON`). That position, and the range and azimuth kept next to the resulting latitude and longitude, would let anyone who receives a track compute where the radar is. The translators therefore withhold the site by default:

- the CAT-34 translator writes each radar's position to `${POD_STATE_DIR}/integrations/radar/sites.json` (mode 600) and the CAT-48 translator reads it there; no Zenoh topic carries it;
- published status and tracks lose the position, coverage, and the `range_nm`/`azimuth_deg`/`cart_x_nm`/`cart_y_nm` fields, the raw ASTERIX record is not published, and the hidden status goes out as JSON only; `tak_layer` draws no radar marker, ring or beam without a position;
- a radar is published in full only when `${POD_STATE_DIR}/integrations/radar/visibility.json` lists it, e.g. `{"sensors": {"112-64": true}}` (SAC-SIC). A missing or unreadable file hides every radar. The parent EFDI project writes this file from its admin console; here you edit it.

`transformer/protocols/vendors/random/radar_privacy.py` holds the rules, applied by the transformer's `radar_site` and `radar_privacy` transforms (`transformer/checks.py`), not by the decoder. They apply to every monoradar category georeferenced from a site (CAT-001, 007, 010, 011, 015, 018, 048); the CAT-34 beam is only published together with the marker. AARTOS sensor sites are published with their positions on purpose. The tracks of a radar still show its coverage area on a map: this hides the exact site, not the region.

## References

Wondering where a protocol translator's wire-format knowledge came from and how trustworthy it is? See **[docs/references/](docs/references/README.md)**:
per-protocol source URLs, verification method, and (for ASTERIX) a copy of the actual spec text used.

## License

Apache-2.0. See [`LICENSE`](LICENSE). This repository vendors two third-party components under their own licenses (Apache-2.0 and
BSD-3-Clause respectively); see [`NOTICE`](NOTICE) for attribution.
