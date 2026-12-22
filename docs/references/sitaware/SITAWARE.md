# SitaWare and NVG

NVG (NATO Vector Graphics) is the XML overlay format of NATO ACT. The bridge serves an NVG 2.0.2 feed that SitaWare Headquarters pulls,
and `nvg.py` reads NVG exports from SitaWare. For force tracks use [NFFI or FFI](../nffi/NFFI.md).

## Sources

| Source | Version | Licence |
|---|---|---|
| NVG namespace `https://tide.act.nato.int/schemas/2012/10/nvg` | 2.0.2 | NATO; schema registry needs access |
| NVG XSD (not in this repository) | 1.5 and 2.0 | not redistributable |
| [spatialillusions/nvg](https://github.com/spatialillusions/nvg): sample document | current | see project |
| [Luciad NVG 2.0 API reference](https://dev.luciad.com): element and attribute names | online | vendor documentation |

## Confidence

| Part | Confidence |
|---|---|
| element and attribute names | best effort. `c2/tests/test_sitaware_hq_nvg_feed.py` (`tests/` in EFDI-Gateway) validates against the 2.0 schema when `NVG_XSD` names your copy |
| feed pull, login, polling | real traffic (HQ 6.22) |
| how HQ draws each symbol | not all checked |

## Facts about the format and the server

- `point`: `x` is longitude, `y` is latitude (WGS-84). `speed` is in knots, `course` in degrees from north, `z` in metres.
- The `symbol` attribute is `scheme:code`, for example `app6a:...`.
- The root element can carry `classification`. There is no caveat attribute.
- SitaWare pulls the feed; open the feed port to it. Each sender needs its own subscription.
- An NVG export URL is the only protection of that export. Treat it as a password.
- An export of the layer your feed writes into gives your own objects back. Bind the export to the layer your users draw on.
- HQ 6.21 and 6.22 draw the numeric APP-6(D) person symbol as `?`.
