# MIP and STANAG 4778

No MIP or STANAG 4778 decoder exists here. The page records where the classification words on a track come from.

## Source

| Source | Version | Licence |
|---|---|---|
| STANAG 4778 Metadata Binding schema, `urn:nato:stanag:4778:bindinginformation:1:0` (NC3A) | 1.0 | not redistributed |

## Mapping

| STANAG 4778 | NFFI attribute | Track key | TAK | NVG |
|---|---|---|---|---|
| `PolicyIdentifier` | `secPolicyName` | `nffi_sec_policy` | no | no |
| `Classification` | `secClassification` | `classification` | `access` | `classification` |
| `Category` | `secCategory` | `classification_caveat` | `access` | no |

A new decoder that carries classification sets the same two generic keys.

Confidence: best effort, from the schema texts. No real binding document or classified feed was tested.
