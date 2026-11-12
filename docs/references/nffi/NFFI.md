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

## Added 2026-10-13: layers/vendors/sitaware/nffi_layer.py (TAK users -> SitaWare force tracking) and what a live SitaWare 6.21 writes itself

`nffi_layer.py` is the reverse direction of `nffi.py`: it writes the TAK users that `tak_bridge.py` publishes (`<ORG>/land/tak/**`,
friendly tracks that carry a TAK device or platform) as NFFI XML to a SitaWare NFFI IP1 Client, connecting out to the port the client
form asks for. This repository's `tak_bridge.py` carries no TAK role or team, so every user is sent as infantry, Team echelon
(`SFGPUCI----A---`).

Verified against a live SitaWare Headquarters 6.21, by creating an NFFI IP1 Classic Server in its NFFI and FFI Manager (payload NFFI,
a layer with 9 objects, port 8095) with a contract for the host that was to read from it, and reading its port with one passive TCP
connection from that host (21,300 bytes, 4 messages of 9 tracks, 10 s apart):

- Namespace `urn:nato:fft:protocols:nffi13`: SitaWare 6.21 writes NFFI 1.3, not 1.4 (the version `nffi.py` documents above). A newer
  SitaWare may write 1.4 (not checked); `NFFI_LAYER_VERSION` selects it and defaults to 1.3.
- Each document is behind a 16-byte header: `04 00 00 00`, the time in epoch seconds (4 bytes, big-endian), `00 00 00 00`, `01 00`, and the
  document length in bytes (2 bytes, big-endian). The XML follows with a declaration (double quotes) and ends with a newline. The meaning
  of the first four bytes and of `01 00` is a guess; the layer writes the same values.
- `positionalData` and `identificationData` carry `secPolicyName="0" secClassification="UNCLASSIFIED" secCategory="0"`.
- A connection from a host with no contract is closed at once without data.
- Reading the stream from the IP1 Client side (the layer connecting out to the client's port) with this header and namespace made the
  client's object count rise to 1 (one TAK user with a device); with the earlier attempts (no header, nffi14) it stayed at 0 although the
  client showed Connected.

Not confirmed: whether SitaWare 6.22 or later takes another version, another header or the numeric APP-6D symbol in `unitSymbol` (the
schema pattern `[A-Z0-9-]{15}` allows only the letter code in 1.3 and 1.4); the meaning of the header's fixed bytes. The parent project's
`docs/references/nffi/NFFI.md` has the same section with the XSD sources.

## Verified 2026-10-13: what a live SitaWare 6.21 writes as FFI (APP-11 Edition D), and `ffi_layer.py`

The same NFFI IP1 Classic Server, set to Payload Message "FFI (APP-11 Edition D Version 1)" with Joint Symbology Type APP-6(B), was read
through its port with a contract for the reading host (28,066 bytes, 2 messages of 9 tracks):

- Each message is behind the same 16-byte header as NFFI, with the first byte `0x14` instead of `0x04`.
- The root is `mtf:FriendlyForceInformation` (namespace `urn:nato:mtf:app-11(d):1:ffi`, `mtfid="FFI"`), then `MessageIdentifier` (format FFI,
  `Standard` APP-11(D), `Version` 1, `Originator` the country code, `ReferenceTimeOfPublication/DateTimeIso` from year to second, security policy,
  classification, category), `GeodeticDatum/GeodeticDatum` WGE, and `TrackInformation` elements. SitaWare put all 9 tracks into one message;
  `ffi_layer.py` sends one track per message.
- A `TrackInformation` holds `TrackSource` (`TransponderId`, `System`, `Subsystem`), `TrackSecurityLabel` (also for BlueDot and Details),
  `TrackPositionalData` (`Time` and `Location` as degrees and minutes: `LatitudeMinutes04DecimalPlaces` such as `46.004`, a `Hyphen`, longitude with
  three degree digits) and `TrackIdentificationData` (`UnitSymbol`, `SymbolStandard` `APP-6(B)`, `UnitShortName`).
- With APP-6(B) the `UnitSymbol` is the same 15-character letter code as in NFFI. The other `SymbolStandard` values SitaWare accepts (APP-6(D)
  among them) and the 20-digit symbol in `UnitSymbol` are unverified.

`ffi_layer.py` writes this structure for the TAK users, as a layer separate from `nffi_layer.py`. Tested live in the parent project the same day
against a SitaWare 6.21 IP1 Client (which has no payload setting): it took the FFI messages and, with `SymbolStandard` APP-6(B), drew the same
infantry symbol as from NFFI; with APP-6(D) and the 20-digit dismounted individual it accepted the messages but drew a plain unit frame, no icon. So
the person icon is not reachable on 6.21 through NFFI, FFI or NVG. The other `SymbolStandard` values SitaWare parses were not checked.

## The way back, 2026-10-13: nffi_bridge.py / ffi_bridge.py, ffi.py and the decoders against the real captures

Mirrored from the parent project. The two captures of a SitaWare 6.21 IP1 Classic Server (read through a contract for the reading host) were fed to this
repository's code offline: `nffi_bridge.Ip1Reader` cut the NFFI capture into 4 documents and the FFI capture into 2 by the 16-byte header (first byte
0x04 NFFI, 0x14 FFI); `nffi.parse_nffi` (elements now matched by local name, so NFFI 1.3 and 1.4 both decode) read 32 tracks and `ffi.parse_ffi` 16, at the
same positions in both formats. The server answers only a host with a contract; the format and header are in the parent project's NFFI.md.

- `tak_layer.py` reads `unit_type` of a friendly ground unit: the function letters of a letter SIDC, or the entity of a numeric APP-6(D) SIDC (set 10 land
  unit and set 27 dismounted individual, entities checked in the APP-6D tables of the milstd package) give the CoT type of that arm; any other symbol stays the
  plain unit. Air, sea and space tracks keep their dimension-only CoT types.
- Own tracks coming back are dropped by `nffi.is_own_force_track`: the source system is `EFDI-` plus `PARTNER_NAMESPACE` (cut to 30 characters), subsystem
  `TAK`. The parent project also matches by the ids its own bridge published (an `EchoFilter`); this repository has no such filter, so a track sent
  before the tag existed (system `EFDI`) is not dropped here.
- Not decoded because no capture showed them: FFI speed, course and altitude. Not tried live: the bridge dialing a server end to end into TAK.
