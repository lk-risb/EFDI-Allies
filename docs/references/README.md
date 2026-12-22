# Protocol references

One page per protocol: what it is, what the code was written from, how far to trust it, and what the code cannot tell you.

| Confidence | Meaning |
|---|---|
| real traffic | decoded output compared with data from a real device or server |
| specification file | written from a machine-readable specification or schema |
| open implementation | compared with an independent open-source implementation |
| best effort | written from secondary or general public descriptions |

| Page | Code | Confidence |
|---|---|---|
| [ASTERIX](asterix-specs/ASTERIX.md) | `asterix/cat.py`, `asterix/cat<N>.py` | specification file; CAT-034 and CAT-048 also real traffic |
| [AARTOS](aartos/AARTOS.md) | `aartos/aartos_json.py` | real traffic; not every field checked |
| [SAPIENT](sapient/SAPIENT.md) | `sapient/flex335.py` | specification file |
| [STANAG](stanag/STANAG.md) | `stanag/stanag.py` | 4607, 4609: open implementation; 4586, 5516: best effort |
| [NFFI and FFI](nffi/NFFI.md) | `nffi/nffi.py`, `nffi/ffi.py` | specification file (NFFI); real traffic (NFFI 1.3, FFI) |
| [TAK and CoT](tak/TAK.md) | `tak/cot.py`, TAK layer | open implementation; some real clients |
| [SitaWare and NVG](sitaware/SITAWARE.md) | `sitaware/nvg.py`, SitaWare layer | specification file; real server for transport |
| [Symbology](symbology/SYMBOLOGY.md) | TAK and SitaWare layers | best effort |
| [MIP, STANAG 4778](mip/MIP.md) | none (classification words only) | best effort |

Code paths are under [`transformer/protocols/vendors/`](../../transformer/protocols/vendors/) and `transformer/layers/vendors/`.
Test vectors and their origin: [`SOURCES.md`](../../transformer/tests/vectors/SOURCES.md).
