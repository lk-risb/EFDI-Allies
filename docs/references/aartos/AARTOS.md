# Aaronia AARTOS sources

`../../protocols/vendors/aartos/aartos_json.py` decodes the Aaronia AARTOS
drone-tracking JSON format exposed by RTSA-Suite PRO's HTTP Server block
(Sample -> TrackState -> `trackings[]`/`antennas[]`), landed locally by
`../../bridges/aartos_bridge.py`.

## Source

Aaronia's own vendor-documented REST API (RTSA-Suite PRO's "HTTP Server"
flow-graph block): a `GET /sample` (and `/stream`, `/samples`, `/dronesdb`,
`/healthstatus`) JSON contract, referenced against Aaronia's "RTSA-Suite PRO
JSON Protocol Documentation" and "HTTP Stream Server Endpoints" vendor PDFs.
Not a machine-readable schema like SAPIENT's protobuf — a documented JSON
shape, read directly from the vendor's own material and cross-checked
against real responses (see below).

## Trust: verified against real traffic

Unlike most of `asterix-specs/ASTERIX.md`'s categories, this decoder has
been run against a real, live Aaronia RTSA-Suite PRO deployment (three
IsoLOG multi-antenna units) over an actual field session, not just a
synthetic self-consistency check:

- `data.antennas[]` (surveyed antenna position: `latitude`/`longitude`/
  `elevation`/`antennaID`/`antennaName`) was confirmed against three real
  antennas' real, distinct surveyed coordinates.
- The `/sample` vs `/stream` endpoints were found to behave differently on
  a real deployment than the vendor PDF alone would suggest: `/stream`
  (chunked, RS-delimited) returned HTTP 200 with correct headers but never
  delivered a single byte of body on this real system, while `/sample`
  (single-object poll) worked correctly — `aartos_bridge.py`'s
  `AARTOS_MODE=poll` fallback exists because of this real-world finding,
  not a hypothetical.
- A real RTSA-Suite PRO deployment was also found to expose *multiple*
  independent HTTP Server blocks on different ports simultaneously, only
  one of which was actually wired to live Tracking output — an unwired
  block still answers every endpoint with valid-looking JSON (`null` for
  `/sample`, an empty-but-well-formed object for `/healthstatus`) rather
  than erroring, so port choice cannot be assumed from the vendor docs
  alone; it has to be confirmed against real `/sample` output per
  deployment.

## What hasn't been verified

- `data.trackings[]` (an actual drone detection) has not yet been observed
  in a real sample from this deployment — the antenna/site and stream-
  behavior findings above are real-traffic-verified, but the `trackings[]`
  field mapping in `tracking_to_track()` (lat/lon/velocity/predicted
  position/alertLevel) is implemented from the vendor's documented schema,
  not yet cross-checked against a real tracked-drone payload.
- `_OPERATOR_CATEGORIES` (`wlan`/`remote`/`poa` — intended to route a drone
  *operator's* RF-detected position to a ground-unit marker instead of a
  UAV one) is based on category *names* observed in a real `/dronesdb`
  response from this deployment, but no WiFi/operator-geolocation block has
  been deployed or observed yet, so the actual JSON shape such a tracking
  entry would carry is still unconfirmed — treat this mapping as
  provisional until a real one is seen.
