# TAK and Cursor on Target (CoT)

XML events (`uid`, `type`, `how`, `time`/`start`/`stale`, `point`, `detail`) for TAK Server, ATAK, WinTAK and iTAK.

## Sources

| Source | Used for | Licence |
|---|---|---|
| [MITRE, Cursor on Target](https://www.mitre.org/sites/default/files/pdf/09_4937.pdf) | event schema | public release |
| [snstac/pytak](https://github.com/snstac/pytak) | check of event and point attributes | Apache-2.0 |
| [dB-SPL/cot-types](https://github.com/dB-SPL/cot-types) | type codes | see project |

## Confidence

| Part | Confidence |
|---|---|
| event and point structure | open implementation |
| type codes and symbology | best effort ([symbology](../symbology/SYMBOLOGY.md)) |
| radar marker, coverage circle, beam | real client (iTAK) |
| other markers and shapes | not all checked on each client |

## Client behaviour

- Type codes: only Ground has unit types (`a-f-G-U-C`). Air, sea and space units use `a-f-A`, `a-f-S`, `a-f-P`.
- WinTAK 5.8 can crash when a `uid` holds an apostrophe. Percent-encode unsafe characters, also in delete events.
- WinTAK and ATAK fill a polygon only for a drawing-tool event (`u-d-f`). WinTAK can draw an open `u-d-f` line as dashes.
- WinTAK can keep a shape after its `stale` time. Remove it with a delete event (`t-x-d-d`).
- If WinTAK shows old or wrong shapes (outline only, old names), use "Clear content" before you change the sender.
- TAK Server rewrites `time` of a late event to the arrival time. Use `start` for the real time.
- CoT has no `caveat` attribute. Classification and caveat both go into `access`.
