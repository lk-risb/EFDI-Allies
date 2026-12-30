# Adapting the code

## Add a protocol

The protocols are in the [transformer](https://github.com/lk-risb/transformer) repository. Its [README](../transformer/README.md) says how to add one.
To try it here first, write it in `transformer/protocols/vendors/<vendor>/` and run `python c2/run_c2.py translator <name>`.

## Change the look or the data

| Goal | Edit |
|---|---|
| Icons, colours, remarks | `transformer/layers/vendors/tak/tak_layer.py`, `transformer/layers/vendors/sitaware/sitaware_layer.py` |
| Change or hide tracks | a [hook or release rule](c2-bridges.md), no code edit here |
| Duplicate checks in the transformer | `TRANSLATOR_CHECKS=twin,ghost` |

The transformer checks are off by default:

- `twin` drops a record without an ICAO address when its callsign matches an ICAO record within 180 s and 50 km.
- `ghost` drops an ICAO address that differs by at most 2 bits from one seen with the same callsign or registration (600 s).

`echo` and unknown names are refused at start. `CAP_ACTIVE_ONLY=0` also publishes CAP alerts that are no longer active.

## Radar site privacy

A CAT-48 report is measured from the radar. Position plus range and azimuth reveals the radar site. By default:

- CAT-34 positions go only to `${POD_STATE_DIR}/integrations/radar/sites.json`.
- Published radar data has no site, coverage, range or azimuth, and no raw record.
- A radar is shown in full only when `${POD_STATE_DIR}/integrations/radar/visibility.json` lists it: `{"sensors": {"112-64": true}}` (SAC-SIC).

This applies to CAT-001, 007, 010, 011, 015, 018 and 048. AARTOS sensor sites are published. Tracks still show the covered area.

## Rules to keep

- Do not add radar site fields to a C2 output.
- Do not widen `SAPIENT_NODE_ID` / `SAPIENT_TRUSTED_NODES`. Those nodes can set a track's source and affiliation.
- Do not send a peer's raw CoT or NVG to a C2. Decode it, so that release rules see its source. The one exception is an edge router of your own that you name in `EDGE_RAW_ROOTS`.
- Keep merging strict. A hidden real target is worse than a duplicate marker.
- A failed read of a feed is not an empty feed. Do not delete markers.
- If you rename the `EFDI-` marker ids or `urn:efdi:` uris, change the reader too. They stop your output coming back.

## Files shared with EFDI-Gateway

Some files are byte for byte the same as in EFDI-Gateway (listed in its `tools/shared-files.txt`). `transformer/` is a git submodule, used by both.
To take updates later, keep your changes in your own hook, route or module.
