# SitaWare / NVG sources

`../../../layers/vendors/sitaware/sitaware_layer.py` (Zenoh → NVG 2.0.2 XML → SitaWare HQ) is
an egress translator, not a decoder of an inbound wire format the way
`cat.py`/`flex335.py`/`stanag.py` are — the risk profile here is "does the
*symbology and schema* match what the standard actually defines," not "did
we read a bit layout correctly."

## Trust: best-effort from mixed/secondary sources

Unlike the ASTERIX work (a machine-readable spec repo, see
`../asterix-specs/ASTERIX.md`) or SAPIENT (an official vendored `.proto`
schema, see `../sapient/SAPIENT.md`), the NVG 2.0.2 schema in
`sitaware_layer.py` was implemented from general, prior public-standard
knowledge — not a specification fetched and read during the parent
project. Treat it as **best-effort against a widely-documented public
standard**, the same trust tier `../stanag/STANAG.md` gives STANAG 4609's
KLV structure, not the higher "verified against machine-readable spec"
tier.

### NVG 2.0.2

`sitaware_layer.py`'s NVG XML namespace,
`NVG_NS = "https://tide.act.nato.int/schemas/2012/10/nvg"`, is the real
namespace URI published by NATO Allied Command Transformation's TIDE
(The Interoperability Data Environment) — the NATO body that maintains the
NVG (NATO Vector Graphics) friendly-force-tracking schema SitaWare's Import
Subscription mechanism consumes. The URI itself was not re-fetched as a
document during the parent project (TIDE's schema registry requires
NATO-affiliated access for the full XSD); the `<point>`/`<polygon>`/
`<polyline>`/`TimeSpan`/`ExtendedData` element structure and the version
string `2.0.2` were implemented from established knowledge of the format,
the same way the CoT side (`../tak/TAK.md`) was.

**What has real verification:** operational field debugging against a real
SitaWare HQ 6.22 Import Subscription — the health-endpoint counters
(`successful_requests`/`unauthorized_requests`) and the "Latest
replication" timestamp behavior were observed against an actual SitaWare
instance, not inferred from the spec. That confirms the transport/auth/
polling contract works end to end; it is weaker evidence for whether every
NVG element this file emits renders exactly as SitaWare's symbology engine
intends for every SIDC/domain combination.

### Classification marking: root `classification` attribute (2026-09-06)

`track_to_nvg_item()` sets the NVG document's root `classification`
attribute from a track's generic `classification` key, when present —
confirmed against a real vendored NVG 1.5 XSD (`nvgType`'s own
documentation: *"recommended... at least one of the words unclassified,
restricted, confidential or secret"*) in the parent EFDI project — see its
`docs/references/sitaware/SITAWARE.md` for that source. NVG has no
equivalent to CoT's `caveat`, so a track's `classification_caveat` key has
nothing to map onto here. Mirrored from the parent project's
`sitaware_layer.py`, where `classification` is set from NFFI's
`secClassification` — see `../nffi/NFFI.md` and `../mip/MIP.md`. This
repo's own NFFI decoder (`protocols/vendors/nffi/nffi.py`, added
2026-09-06 — see `../nffi/NFFI.md`) now produces this key directly.

### `_TOPIC_SIDC`'s Air/Sea/Space `friendly/unit` entries (2026-09-06)

`land/**/friendly/unit/**` maps to `SFGPU-----*****` — function ID `U`
(Unit) + 5 dashes. Air/Sea/Space have no Unit/Equipment/Installation split
in MIL-STD-2525 the way Ground does (confirmed against a real CoT type
catalog while fixing the TAK-side equivalent — see `../tak/TAK.md`), so
there's no `U`-equivalent letter to use for them. Used a fully unspecified
(all-dash) function ID instead — `SFAP------*****` (air), `SFSP------*****`
(sea, also covers subsurface), `SFPP------*****` (space) — matching this
file's own existing `space/**/*/satellite/**` entries' "no function ID"
pattern. Mirrored from the parent project — see its own `SITAWARE.md` for
the full rationale.

## Why this file looks different from `../asterix-specs/ASTERIX.md`

ASTERIX and SAPIENT both have an authoritative structured source that was
actually fetched and checked against — a `.ast` DSL repo, an official
`.proto` schema. NVG does not have an equivalent freely-fetchable
machine-readable source pulled into this project; it's a long-established
NATO standard implemented from prior knowledge and validated the only way
available for this kind of output-facing code — real server behavior —
rather than a spec diff. Rather than borrow the ASTERIX table's
higher-confidence language, this file says plainly that the schema mapping
itself is best-effort, while the transport/polling path that has actually
been observed against a real SitaWare instance is called out specifically.
See `../tak/TAK.md` for the equivalent assessment of the TAK/CoT egress
path.

## Added 2026-10-13: TAK users in force tracking, NFFI or NVG

SitaWare 6.21 did not draw the numeric APP-6D dismounted individual sent in the NVG feed (it drew a `?`), and a TAK user in the NVG feed is
a plain unit frame there. The NFFI route (`../../../layers/vendors/sitaware/nffi_layer.py`, see `../nffi/NFFI.md`) makes SitaWare draw the user in its force
tracking instead. `sitaware_layer.py` keeps the NVG route for a newer SitaWare: `SITAWARE_TAK_USERS_NVG` says whether it draws the TAK
users (unset: yes, unless the NFFI feed is configured). Whether 6.22 draws the numeric individual is not checked.
