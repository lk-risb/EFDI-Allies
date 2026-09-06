# MIP / STANAG 4778 (Metadata Binding) sources

This repo has no MIP or STANAG 4778 decoder — nothing here parses a MIP
exchange or a STANAG 4778 metadata-binding document, and this repo has no
NFFI decoder either (unlike the parent EFDI project). This file exists only
to point at where the actual sourcing lives, since `tak_layer.py`'s
`access`/`caveat` and `sitaware_layer.py`'s `classification` attributes
(mirrored here from the parent project — see `../tak/TAK.md` and
`../sitaware/SITAWARE.md`) read generic `classification`/
`classification_caveat` keys whose meaning comes from this vocabulary.

See the parent EFDI project's `docs/references/mip/MIP.md` for the full
source (NC3A's STANAG 4778 "Metadata Binding" XSD, found among real
INT-CORE deployment mapping data) and the three-field correspondence to
NFFI's `secPolicyName`/`secClassification`/`secCategory` attributes. If
this repo ever gains an NFFI (or any other classification-bearing
protocol) decoder, set the same two generic keys `nffi.py` sets in the
parent project — the egress side here is already wired to consume them.
