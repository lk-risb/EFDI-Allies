# MIP / STANAG 4778 (Metadata Binding) sources

This repo has no MIP or STANAG 4778 decoder — nothing here parses a MIP
exchange or a STANAG 4778 metadata-binding document itself. (2026-09-06:
this repo *does* now have an NFFI decoder — `protocols/vendors/nffi/nffi.py`,
a straight port of the parent project's — see `../nffi/NFFI.md`. This file's
scope stays MIP/4778 specifically, since NFFI only flattens that vocabulary,
it doesn't implement the binding mechanism itself.) This file exists to
point at where the actual sourcing lives, since `tak_layer.py`'s
`access`/`caveat` and `sitaware_layer.py`'s `classification` attributes
read generic `classification`/`classification_caveat` keys whose meaning
comes from this vocabulary.

See the parent EFDI project's `docs/references/mip/MIP.md` for the full
source (NC3A's STANAG 4778 "Metadata Binding" XSD, found among real
deployment mapping data of a NATO integration platform) and the three-field correspondence to
NFFI's `secPolicyName`/`secClassification`/`secCategory` attributes.
