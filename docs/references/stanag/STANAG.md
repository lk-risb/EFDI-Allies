# STANAG 4586, 4607, 4609, 5516

Four unrelated standards in one module.

| Standard | What it is | Confidence |
|---|---|---|
| 4586 | UAV control segment to vehicle module interface | best effort: one historical layout |
| 4607 | GMTI (ground moving target) radar reports | open implementation; no real traffic |
| 4609 | motion imagery metadata: MISB ST 0601 KLV | open implementation; no real traffic |
| 5516 | Link 16 J-series messages over JREAP-C | best effort; no real traffic |

## Sources

| Source | Used for | Version | Licence |
|---|---|---|---|
| Wireshark [`packet-stanag4607.c`](https://github.com/wireshark/wireshark/blob/master/epan/dissectors/packet-stanag4607.c) | 4607 byte layout, existence mask bits, scale factors | `master` | GPL-2.0-or-later |
| MISB ST 0601 (US NGA, `gwg.nga.mil`) | 4609: written from general knowledge of its KLV structure | edition not recorded | public |
| [paretech/klvdata](https://github.com/paretech/klvdata) | 4609 check of tags 2, 5, 13, 14, 15, 18, 19, 23, 24, 25 | `master` | see project |

The origin of the 5516 bit positions is not recorded. No copy of the STANAG 4586 interface documents or MIL-STD-6016 is included.

## Not covered

- 4586: not a general decoder. Off unless you set `STANAG4586_PROFILE=legacy_ed3_approx`. Check it against your vehicle module's interface document.
- 4607: only the Dwell segment is read. Other segments are skipped by their size.
- 4607: delta latitude and longitude have no known scale and stay raw integers. A position needs the absolute fields.
- 4607: a target report has no identity across dwells, so tracks are not joined over time.
- 5516: only J2.2, J2.3, J2.5, J3.2, J3.3 and J3.5. UDP only.
- 5516: the 4-byte JREAP-C header the code expects is not taken from MIL-STD-3011. Check it against your equipment.

## Facts the code does not make obvious

- 4607 and 4609 define messages, not the carrier. A bridge must deliver complete packets.
- SRT, where used for 4609 video metadata, is a deployment choice, not part of the standard.
