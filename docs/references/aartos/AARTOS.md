# Aaronia AARTOS

JSON that the HTTP Server block of RTSA-Suite PRO serves: detections (`data.trackings[]`) and antennas (`data.antennas[]`).
The decoder reads the samples from the raw key `raw/aartos/<host>`.

## Sources

| Source | Version | Licence |
|---|---|---|
| [RTSA HTTP Stream Server Endpoints](https://v6-forum.aaronia.de/wp-content/uploads/asgarosforum/358/RTSA-http-Stream-Server-Endpoints-9.pdf) (Aaronia support forum) | 9 | none stated; not redistributed |

No public document for the data shape was found.

## Confidence

| Part | Confidence |
|---|---|
| `antennas[]`, endpoint behaviour | real traffic |
| `trackings[]` | real detections seen; not every field meaning checked |
| operator categories (`wlan`, `remote`, `poa`) | names from the `/dronesdb` list; no real operator entry seen |
| meaning of each `alertLevel` | not confirmed |

## Facts about the source

- Every HTTP Server block has the same endpoints: `/sample`, `/samples`, `/stream`, `/inputs`, `/control`, `/remoteconfig`, `/info`, `/healthstatus`, `/user`.
  What the data contains depends on what is wired to the block in the RTSA flow graph, not on the URL.
- One system can run several HTTP Server blocks on different ports.
- A block with nothing wired to it still answers: `/sample` gives `null` and `/healthstatus` has an empty `items` list. Check `/sample` output to choose the port.
- `/stream` (chunked, record-separator delimited) can answer 200 and send no body. Poll `/sample` then.
- In `/healthstatus`, `state` 5 is operating and 7 is warning.
- `/dronesdb` is a static category list. It is the same on every block.
- Raw spectrum data does not appear in this JSON.
- A `trackID` can change between samples for one drone, and one sample can miss a drone that is still there.
