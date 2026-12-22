# NFFI and FFI

Friendly force tracking in XML. NFFI is STANAG 5527 (ADatP-36). FFI is the APP-11(D) message `FriendlyForceInformation`.
`nffi.py` and `ffi.py` decode and encode them; the bridges and layers carry them over TCP.

## Sources

| Source | Version | Licence |
|---|---|---|
| [STANAG 5527 NFFI XSD](https://community.rti.com/sites/default/files/STANAG5527_NFFI14_original.xsd) (NC3A, public copy) | 1.4 | none stated; not redistributed |
| [milsymbol SIDC documentation](https://github.com/spatialillusions/milsymbol) | current | MIT |
| Carmenta Engine documentation, MIL-STD-2525B appendix B | online | vendor documentation |

## Confidence

| Part | Confidence |
|---|---|
| NFFI 1.4 structure | specification file (no XSD validation runs in the tests) |
| NFFI 1.3 and FFI as SitaWare Headquarters 6.21 writes them | real traffic |
| Echelon codes (SIDC positions 11-12) | best effort: one vendor source |
| NFFI 1.4 from a real server; FFI speed, course and altitude | not seen, not decoded |

## Facts about the format

- Namespaces: `urn:nato:fft:protocols:nffi14` or `nffi13`. The element names are the same. FFI: `urn:nato:mtf:app-11(d):1:ffi`.
- Speed is km/h, altitude is metres above mean sea level. There is no affiliation field: every track is friendly.
- Field limits in the XSD: `system` up to 30 characters, `[A-Z0-9-]`; `transponderId` 1-60; `unitSymbol` exactly 15 of `[A-Z0-9-]` (no `*`);
  `unitShortName` 21; `remarks` 60; `dateTime` 14 digits.
- `secPolicyName`, `secClassification` and `secCategory` can differ between sections of one track ([MIP](../mip/MIP.md)).
- FFI gives position as degrees and decimal minutes with a hemisphere letter. One message can hold many tracks.

## SitaWare Headquarters "NFFI and FFI Manager"

- IP1 framing: a 16-byte header before each document.

| Bytes | Content |
|---|---|
| 0 | type: `0x04` NFFI, `0x14` FFI |
| 1-3 | zero |
| 4-7 | time, epoch seconds, big-endian |
| 8-11 | zero |
| 12-13 | `01 00` observed (probably the contract priority) |
| 14-15 | document length, big-endian |

- IP1 Classic Server: it asks for a port. Each reader host needs a contract (host name and intervals). A host without one is disconnected at once.
- IP1 Client: it asks for a name, a destination layer and one port. The sender connects to that port and uses the same header.
- 6.21 writes NFFI 1.3. It draws the letter symbol (APP-6(B)). It draws a numeric APP-6(D) symbol as a plain frame.
- A layer that holds tracks you sent gives them back to you. Filter your own source system and transponder ids.
