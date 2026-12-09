# Adapting EFDI-Allies to your own network

This is a living document: it describes the code as it is now and is edited together with the code. It keeps no change log (the git history does).

EFDI-Allies is the part of EFDI that a partner can run on their own. You point your sensors and Zenoh data at it, change what you need, and send the result to your own TAK Server or SitaWare. Nothing here needs EFDI's gateway, its admin console or its certificates. This page says where to change things and which rules to keep. How the C2 bridges connect is in [c2-bridges.md](c2-bridges.md).

## What you need

A Zenoh router of your own (`zenohd`, any 1.x), Python 3 with venv (`scripts/setup.sh` installs `requirements.txt` and builds the protobuf bindings; `requirements-mgrs.txt` is the optional MGRS grid and needs a C compiler; tests: `requirements-test.txt`), and the C2 system you send to (TAK Server, SitaWare), if any. Everything else is configuration: the router address (`ZENOH_LOCAL_ENDPOINT`), your data namespace (`DATA_NAMESPACE_PREFIX`, `PARTNER_NAMESPACE`), your C2 address and certificates, a state directory (`POD_STATE_DIR`; without it state goes to `/tmp` and is lost on reboot). The same files run in EFDI-Gateway and EFDI-Edge; only the settings differ, and `translator/fabric.py` is the one file that is not byte for byte the same.

## The pieces

| Piece | Where | What it does | Change it when |
|---|---|---|---|
| Protocols | `transformer/protocols/vendors/<vendor>/<protocol>.py` | Pure decoders (and encoders) for one wire format: bytes in, tracks out. No Zenoh, sockets, keys or paths. | you have a format that is not here, or yours differs |
| Routes | `transformer/protocols/vendors/<vendor>/<protocol>.route.json` | Data, not code: which key or socket to read, which protocol decodes it, where the result goes, which checks run. | you want another input, output key or check |
| Transformer | `transformer/` | The one program that runs routes (`engine.py`, `main.py`, `checks.py`). | rarely; see below |
| Fusion | `c2/protocols/vendors/random/fusion.py` | Joins reports of the same target, drops your own tracks coming back, holds back duplicates. | you have a different merge policy |
| Layers | `transformer/layers/vendors/tak`, `transformer/layers/vendors/sitaware` | How a track looks in a C2: icons, colours, shapes, remarks. Pure functions. | you want your own symbology or remarks |
| Bridges | `c2/bridges/vendors/tak`, `sitaware`, `nffi` | Every connection to the C2, both ways. | your C2 connects differently |

## Run it

```
scripts/setup.sh                  # once: packages into .venv, protobuf bindings into transformer/generated/
. .venv/bin/activate
cp c2/c2.env.example c2/c2.env         # edit it: your router, your namespace, your C2
c2/run-c2.sh translator      # every route under transformer/protocols/ on one Zenoh session
c2/run-c2.sh translator cat48@zenoh   # one route, from one source
c2/run-c2.sh tak-out         # Zenoh tracks -> your TAK Server
```

The code needs `transformer/`, `transformer/control` and `transformer/generated` on `PYTHONPATH` (`c2/run-c2.sh` sets it). Tests: `python3 -m pytest transformer/tests c2/tests -q`.

## Settings you must make yourself

Nothing in the code assumes a country, a host name or a time zone. Set these in `c2/c2.env`:

| Setting | Meaning |
|---|---|
| `ZENOH_LOCAL_ENDPOINT` | your Zenoh router (default `tcp/127.0.0.1:7448`) |
| `ZENOH_TLS_CA`, `ZENOH_TLS_CERT`, `ZENOH_TLS_KEY` | your own CA and client certificate when you dial `tls/…` |
| `DATA_NAMESPACE_PREFIX`, `PARTNER_NAMESPACE` | the data root is `<prefix>/<namespace>`; every key you publish and read sits under it |
| `TAK_*`, `SITAWARE_*` | your C2 connections (see c2-bridges.md) |
| `LOCAL_TIME_ZONE` | an IANA name such as `Europe/Vilnius`; shows local time next to UTC on TAK stat cards. Empty means UTC only |
| `NFFI_COUNTRY` | three-letter country code in the NFFI `trackSource`. Without it the value is `XXX` |

## Add a protocol

A protocol is a folder under `transformer/protocols/vendors/`. Nothing in the engine (`transformer/engine.py`) is edited.

1. Write `transformer/protocols/vendors/<vendor>/<name>.py` with `decode(data: bytes, origin: str) -> list[(record, hints)]`. The `hints` say what the record says about itself (domain, affiliation, entity). A stream protocol also has `split_frames(buffer)`, and may keep per-stream state in `new_decoder(options)`. Put the encoder (`encode(...)`) in the same file. Keep the file free of Zenoh, sockets, keys, environment variables and state paths: if you need one, it belongs in the route file or the engine.
2. Write `<name>.route.json` beside it. Copy a short one, for example `transformer/protocols/vendors/nffi/ffi.route.json`: `input` (a key or a `tcp_connect` / `tcp_listen` / `udp_listen` source), `protocol` (the module), `output` (key template), `stages` (checks) and the protobuf `message` when there is one. One file may hold many alike routes: `{"defaults": …, "routes": […]}`, with `<N>` filled from each route's `vars` (this is how the ASTERIX categories work).
3. Add a `sniff(data, key, route)` function if the format can arrive on a key you do not control: it lets a relay recognise your bytes.
4. Write a test in `transformer/tests/` that decodes a sample and checks the record. A decoder that has never seen a real capture says so in its docstring.
5. `c2/run-c2.sh translator <name>` runs it.

A protocol emits only what its source sends. What a C2 shows on top (beams, keepalives, marker lifetime) belongs in the layer.

## Change how a C2 looks

Edit the layer, not the bridge: `transformer/layers/vendors/tak/tak_layer.py` (CoT) or `transformer/layers/vendors/sitaware/sitaware_layer.py` (NVG). They are pure, so a test can call them with a dict. If you only need to change or hide some tracks, do not edit them: use a hook.

## Change or hold back tracks without editing code

- **Hook:** `TAK_OUT_HOOK=my_module:my_function` (or `SITAWARE_OUT_HOOK`, or `C2_OUT_HOOK` for both). The function gets a copy of the track and returns it changed, or `None` to keep it off the C2. A delete never goes through it. A hook that raises keeps the track off. See `transformer/protocols/vendors/random/track_hook.py`.
- **Release rules:** `${POD_STATE_DIR}/integrations/release/rules.json` lists which source (`_src` prefix) may go to which C2. No rule means everywhere; an empty list holds it back.

## Things named after EFDI's own feeds

`fusion.py` can corroborate radar tracks with the Lithuanian NEPTUN feed (`<root>/air/neptun/hostile/**`, published by EFDI's dangausakis bridge). It does nothing when no such topic carries data, so you can ignore it. The `EFDI-` prefix of marker ids and `urn:efdi:` in SitaWare NVG are the echo guards that keep your own output from coming back in; if you rename them, rename them in the bridge that reads them back too.

## Rules to keep when you adapt

These protect other people's data and your own. Weakening them makes your network less safe, not easier to run.

- **Radar sites stay out of what is published.** CAT-34 and CAT-48 output is stripped of the site, coverage, `range_nm` and `azimuth_deg` unless you list that radar as visible. Do not add those fields to a C2 output.
- **SAPIENT identity comes only from trusted nodes.** The `efdi_*` fields are restored only for nodes in `SAPIENT_NODE_ID` / `SAPIENT_TRUSTED_NODES`. Do not widen it: anyone could then impersonate a source.
- **Never send a peer's raw CoT or NVG on to a C2.** Decode it first so it is tagged with its source. Raw, it can replace your own marker id and no release rule sees it.
- **Merging is conservative on purpose.** Two reports are merged only when different sources agree on position, speed, heading and affiliation, and nothing else is near. A hidden real target is worse than a duplicate marker. If you loosen a gate, read the merge log (`--verbose`) on live traffic first.
- **A failed read never means "empty".** Bridges that poll a feed must not retract markers when the fetch failed.
- **Two bridges feeding one C2 need a priority.** Set `C2_FEED_PRIORITY` so only one draws at a time (see c2-bridges.md).

## Keep in step with EFDI-Gateway

The files listed in `tools/shared-files.txt` of EFDI-Gateway are byte for byte the same in both repositories. If you only run Allies, treat them as yours and change them freely. If you want updates from EFDI-Gateway later, keep your changes in your own module (a hook, a route file, a layer of your own) rather than in a shared file, so a new version can be copied over without a merge.

## What is not here

The EFDI admin console, the gateway's certificate and fleet management, the history database and the Lithuanian air-raid alert layer (`tak_alert_layer.py`) are not part of this repository.
