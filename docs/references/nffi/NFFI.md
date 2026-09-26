# NFFI / STANAG 5527 — source and trust assessment

**Trust: straight port of the parent EFDI project's decoder, not an
independent re-verification.**

`protocols/vendors/nffi/nffi.py` (added 2026-09-06) is a self-contained port
of the parent EFDI project's `protocols/random/nffi.py`, at the state that
file was in after its own schema rewrite, echelon decode, and domain-routing
fixes — same "inlined runtime helpers" convention as
`protocols/vendors/aartos/aartos_json.py` in this repo (own copy of
`protocols/gateway.py`/`protocols/track_views.py`'s relevant pieces, so this
file has no dependency beyond the generated `nffi_pb2` bindings — compile
`protocols/vendors/random/proto/nffi.proto` with your own protoc/grpc_tools setup
to produce them, same as every other vendor file here).

See the parent project's `docs/references/nffi/NFFI.md` for the full
sourcing this decode logic rests on:

- The real STANAG 5527 / NFFI 1.4 XSD (namespace
  `urn:nato:fft:protocols:nffi14`), fetched from a public NATO-DDS-vendor
  mirror — not this repo's own fetch, inherited from the port.
- The classification metadata decode (`secPolicyName`/`secClassification`/
  `secCategory` -> `nffi_sec_*` plus the generic `classification`/
  `classification_caveat` keys) and its STANAG 4778 cross-check — see
  `../mip/MIP.md`.
- The `unitSymbol` SIDC domain-routing fix (`OUTPUT_TOPICS`,
  `_output_topic()`) and echelon decode (`_echelon()`), including the
  single-vendor-source caution on the echelon code table (Carmenta Engine's
  MIL-STD-2525B Appendix B docs, not independently cross-checked against
  the DoD's own PDF text).

## What changed in the port versus a literal copy

Only the mechanical adaptation this repo's self-contained style requires:

- Runtime helpers (`topic_root`, `open_session`, `publish_dual`, etc.)
  inlined instead of imported from `protocols.gateway`/`protocols.track_views`
  — identical to `aartos_json.py`'s own copy of this block.
- `argparse` CLI (`--input-topic`/`--verbose`) dropped in favor of the
  env-var-only convention every other vendor file here uses
  (`NFFI_INPUT_TOPIC`, matching `AARTOS_INPUT_TOPIC`'s pattern).
- `NffiTrack` protobuf message (`protocols/vendors/random/proto/nffi.proto`) is a
  flat, self-contained schema — no `NormalizedTrack` wrapper import, unlike
  the parent project's `nffi.proto` — matching `aartos_json.proto`'s own
  flat style in this repo. Field names match the decoded track dict 1:1
  (including `nffi_echelon`, which the parent project's own `.proto` does
  not yet carry — the parent's protobuf view silently drops it via the
  same generic field-assignment behavior documented for the old
  `nffi_affil`/`nffi_affiliation` typo bug; this repo's schema was written
  fresh, so it includes the field from the start).

## Verification performed for this port

Compiled `nffi.proto` with `grpc_tools.protoc` (the parent project's own
venv has a matching `protobuf` runtime version — the system `protoc` binary
on this machine produced gencode newer than that runtime and failed to
load) and ran the ported module's `parse_nffi()`/`make_handler()` against a
synthetic NFFI 1.4 document end-to-end: XML parse, SIDC domain routing
(a non-`G` battle dimension correctly picked a non-`land` topic), echelon
decode, classification decode, and both the JSON and protobuf publish legs
all confirmed working. `python3 -m py_compile` clean. No test suite exists
in this repo to add a permanent regression test to (see `../aartos/AARTOS.md`
for the same caveat on `aartos_json.py`) — this was a one-time functional
check, not committed as an automated test.

`tak_layer.py`'s `_TOPIC_COT` and `sitaware_layer.py`'s `_TOPIC_SIDC` gained
the same `air`/`sea`/`space` × `friendly/unit` entries as the parent
project (see `../tak/TAK.md` and `../sitaware/SITAWARE.md`) — without them,
a non-`land` NFFI track ported here would route correctly on the wire but
be invisible to both C2 layers, the same gap found and fixed in the parent
project the same day.
