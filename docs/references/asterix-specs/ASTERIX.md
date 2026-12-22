# ASTERIX

EUROCONTROL's binary format for surveillance data. A data block is: category (1 byte), length (2 bytes, includes the header), records.
A record starts with a presence bitmap (FSPEC); the category's UAP gives the item order.

## Sources

| Source | Version | Licence |
|---|---|---|
| [zoranbosnjak/asterix-specs](https://github.com/zoranbosnjak/asterix-specs): the `.ast` files copied here | editions below | BSD-3-Clause, [`LICENSE`](LICENSE) |
| [pyModeS](https://github.com/junzis/pyModeS): Comm-B registers BDS 1,0, 1,7, 4,0, 5,0, 6,0 and the NACp accuracy table | `main` | GPL-3.0 |
| [The 1090MHz Riddle](https://mode-s.org/1090mhz/): prose cross-reference for Comm-B | online book | see site |
| [EUROCONTROL category list](https://www.eurocontrol.int/publication/list-asterix-categories-and-their-statuses) | 2025-10-22 | see site |

The `.ast` files are a third-party re-encoding of the EUROCONTROL documents, not the documents themselves.

## Confidence

All categories: specification file. Only CAT-034 and CAT-048 are checked against real traffic. Treat every other category as untested on a live feed,
and check that your sensor uses the same edition.

| CAT | Edition | Specification | Notes and gaps |
|---|---|---|---|
| 001 | 1.4 | [`cat-1.4.ast`](cat001/cat-1.4.ast) | No track without the radar position. No independent vector. |
| 002 | 1.2 | [`cat-1.2.ast`](cat002/cat-1.2.ast) |  |
| 004 | 1.13 | [`cat-1.13.ast`](cat004/cat-1.13.ast) | Some status and mode octets stay raw. Independent vector for the alive message only. |
| 007 | 1.12 | [`cat-1.12.ast`](cat007/cat-1.12.ast) | I007/415 RIM control bits stay a raw 4-byte block. No track without the radar position. No independent vector. |
| 008 | 1.3 | [`cat-1.3.ast`](cat008/cat-1.3.ast) | Coordinates stay raw: their scale depends on a format field. |
| 009 | 2.1 | [`cat-2.1.ast`](cat009/cat-2.1.ast) | Coordinates stay raw: their scale depends on a format field. |
| 010 | 1.1 | [`cat-1.1.ast`](cat010/cat-1.1.ast) |  |
| 011 | 1.3 | [`cat-1.3.ast`](cat011/cat-1.3.ast) | Some flight-plan codes stay raw integers. |
| 015 | 1.2 | [`cat-1.2.ast`](cat015/cat-1.2.ast) | No independent vector. |
| 016 | 1.0 | [`cat-1.0.ast`](cat016/cat-1.0.ast) |  |
| 017 | 1.3 | [`cat-1.3.ast`](cat017/cat-1.3.ast) | I017/045 uses a scale that differs from the specification file (see below). |
| 018 | 1.8 | [`cat-1.8.ast`](cat018/cat-1.8.ast) | I018/019 Mode S packet stays raw hex. |
| 019 | 1.3 | [`cat-1.3.ast`](cat019/cat-1.3.ast) |  |
| 020 | 1.11 | [`cat-1.11.ast`](cat020/cat-1.11.ast) |  |
| 021 | 2.7 | [`cat-2.7.ast`](cat021/cat-2.7.ast) |  |
| 023 | 1.3 | [`cat-1.3.ast`](cat023/cat-1.3.ast) |  |
| 025 | 1.6 | [`cat-1.6.ast`](cat025/cat-1.6.ast) |  |
| 032 | 1.2 | [`cat-1.2.ast`](cat032/cat-1.2.ast) |  |
| 034 | 1.29 | [`cat-1.29.ast`](cat034/cat-1.29.ast) | Real traffic. Gives the radar position and rotation. |
| 048 | 1.32 | [`cat-1.32.ast`](cat048/cat-1.32.ast) | Real traffic. Needs the radar position for latitude and longitude. |
| 062 | 1.21 | [`cat-1.21.ast`](cat062/cat-1.21.ast) |  |
| 063 | 1.7 | [`cat-1.7.ast`](cat063/cat-1.7.ast) |  |
| 065 | 1.6 | [`cat-1.6.ast`](cat065/cat-1.6.ast) |  |
| 129 | 1.2 | [EUROCONTROL-SPEC-0149-29](https://www.eurocontrol.int/publication/cat129-eurocontrol-specification-surveillance-data-exchange-asterix-part-29-category) | Drone identification. No `.ast` file exists; written from the document. I129/120 is one octet, as in the UAP; the special purpose field is skipped. |
| 150 | 3.0 | [`cat-3.0.ast`](cat150/cat-3.0.ast) | I150/151 is not in the UAP of this edition, so it is not read. |
| 205 | 1.0 | [`cat-1.0.ast`](cat205/cat-1.0.ast) |  |
| 240 | 1.3 | [`cat-1.3.ast`](cat240/cat-1.3.ast) | Video cells stay raw hex: ASTERIX does not define their content. |
| 247 | 1.3 | [`cat-1.3.ast`](cat247/cat-1.3.ast) |  |

## Facts the code does not make obvious

- CAT-017 I017/045: the specification file states LSB 180/2^25 and a range of +-90/+-180 degrees. Both cannot hold in 24 bits. The code uses 180/2^23.
  Check this against the EUROCONTROL text or a real feed before you rely on CAT-017 positions.
- CAT-048 reports are polar, measured from the radar. CAT-034 item I034/120 carries the radar position.
- A spec update is a new `.ast` file under `specs/catNNN/` in the upstream repository. `tools/asterix-spec-vectors.py` in EFDI-Gateway builds test vectors from these files.
