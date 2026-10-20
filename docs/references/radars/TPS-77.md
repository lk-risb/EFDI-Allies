# AN/TPS-77 (Lockheed Martin) — what is public, and how it would reach EFDI

Researched 2026-10-20 from public sources only. Nothing here comes from an interface control document (ICD) or a manual: none was found
publicly, and the data format is the one thing that must be confirmed with the integrating authority before any code is written.

## What the radar is

| Item | Value | Source |
| --- | --- | --- |
| Role | Medium to long range 3-D air surveillance radar, ground based, transportable (truck, rail, helicopter, C-130, C-17) | [Lockheed Martin product page](https://www.lockheedmartin.com/en-us/products/ground-based-air-surveillance-radars/tps-77.html) |
| Antenna | Active electronic elevation-scanning array, solid-state transmitters, 34 active rows, dual scan rate 5/10 or 6/12 RPM | [Lockheed Martin spec sheet](https://sustainability.lockheedmartin.com/content/dam/lockheed-martin/rms/documents/ground-based-air-surveillance-radars/TPS-77_SPEC_sheet.pdf) (table is an image in the PDF; read with `pdftotext`) |
| Band | L band (D/L), 1215-1400 MHz, 4 agility modes, 100 centre frequencies | same sheet |
| Coverage | 10-470 km, 360 deg, height 0-30.5 km, elevation -6 to +20 deg (track to +60 deg) | same sheet |
| Accuracy (air-breathing targets) | range < 50 m; azimuth 0.25 deg at 250 km; height 915 m at 250 km | same sheet |
| Detection | 300 km for a typical fighter at 80 % probability of detection | same sheet |
| Reliability | availability 99.5 %, MTBF > 2000 h, MTTR < 45 min | same sheet |
| Variant | TPS-77 MRR (multi-role): single-scan multi-role, deployable in about 30 minutes; shares the open interface | product page |
| Users | "more than 30 nations on 6 continents"; Lithuania has an FMS order for three TPS-77 MRR (2023, about 52 million USD, reported by [Army Recognition](https://www.armyrecognition.com/archives/archives-land-defense/land-defense-2023/us-air-force-awards-lockheed-martin-52-mn-radar-deal-for-lithuania) and [Inside Defense](https://insidedefense.com/daily-news/dod-looking-bolster-baltic-air-and-missile-defense-new-radars-lithuania)); Latvia has the earlier TPS-77 | those articles |

## What is known about its data interface

- Lockheed Martin states the radar offers "easy integration into C2 via ASTERIX-based open interface" and a non-proprietary interface for NATO and
  existing C2 systems (product page). That is the only first-party statement; no category numbers, transport or ports are published.
- An integrator's slide deck ([Ultra, ADSI capability brief, 2022](https://www.namconsortium.org/sites/default/files/applicants_capabilities_pdfs/ultra-c2i.pdf))
  lists the TPS-77 under "Westinghouse or ASOC ASTERIX format": the radar can be read in a legacy Westinghouse format or in an ASTERIX format, and the
  same slide lists ASTERIX categories 008, 021, 034, 048 and 240 for that system generally (not for the TPS-77 specifically).
- So for the TPS-77 the likely feed is ASTERIX monoradar **CAT 048** (target reports) with **CAT 034** (service messages: north marker, sector
  crossing), possibly CAT 001/002 on older builds. This is an inference, not a statement from the vendor.
- Not published: transport (UDP unicast or multicast, TCP, serial RS-422 through a terminal server), ports, whether plots or tracks are sent, and
  whether CAT 240 (video) is available.

## What EFDI already has

- `protocols/vendors/asterix/cat.py` decodes CAT 001-065, 150, 205, 240 and 247. **CAT 034 and CAT 048 are the two checked against real sensor
  traffic** (see `asterix-specs/ASTERIX.md`); the others come from the public spec only.
- The edge router's UDP dump port labels incoming datagrams `asterix` and publishes them on `raw/udp/ingress`; the gateway's ASTERIX protocol
  decodes them and fusion merges tracks (`feedback: merging lives in fusion`).
- The gateway map shows the stream per edge router (`<root>/_meta/streams`), so a live feed is visible as "receiving" in the UI.

## Integration plan (edge Zenoh router, as expected)

1. **Network.** The radar's ASTERIX output goes to the edge router's LAN (the router already listens on the dump port, 50000 by default). If the
   radar sends over serial (RS-422), put a serial-to-Ethernet server in front; do not put the radar on the router's WAN. The radar network is
   classified and separate: the edge router is the only bridge to the mesh, over the mTLS Zenoh link, and nothing is routed in the other direction.
2. **Capture first.** Ask for the ICD or a short PCAP from the integrating authority (the Lithuanian Air Force or Lockheed Martin through the FMS
   channel). Record 10 minutes with the edge's UDP dump, then run it through `cat.py` offline, before anything is wired live.
3. **Decode.** CAT 034 and 048 should work as they are. Check the edition (the decoder follows CAT 048 edition 1.32 and CAT 034 edition 1.29), the
   SAC/SIC of the radar, and how a monoradar report becomes a track (CAT 048 plots from a 3-D radar carry range, azimuth and height; the gateway
   already turns these into positions).
4. **Fuse and publish.** Tracks go through fusion like the other air sources; the TAK and SitaWare layers publish them. Decide the track
   classification and the symbology (APP-6 first, see the symbology reference) with the user before it reaches a C2 system.
5. **Control is a different question.** The radar's management (scan rate, sectors, frequency) is vendor software and stays out of EFDI. Only the
   read-only data feed is in scope unless the authority asks otherwise.

## Open questions for whoever owns the radar

- Which output: ASTERIX CAT 048/034 (plots or tracks), CAT 240 video, or the older Westinghouse format? Which editions?
- Transport and addressing: UDP multicast or unicast, ports, one stream or several, serial or Ethernet?
- SAC/SIC, update rate, expected track count, and whether the feed is already filtered or classified.
- Is time stamped in the message (CAT 048 time of day) and from which clock (GPS)? Needed for fusion.
- Who may connect and under what accreditation: the feed is on a defence network, so the data path and the mesh link need their approval.
