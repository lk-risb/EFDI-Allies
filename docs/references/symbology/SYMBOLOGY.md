# Symbology

SitaWare gets 15-character letter codes (APP-6(B), MIL-STD-2525B/C family). ATAK and WinTAK get CoT types (`a-<affiliation>-<dimension>-...`),
which follow the same function tree. Where APP-6 and 2525 differ, APP-6 comes first.

Letter code, positions from 0: 0 scheme, 1 affiliation, 2 dimension, 3 status, 4-9 function, 10-11 modifiers (11 is the echelon), 12-13 country, 14 order of battle.

## Sources

| Source | Used for | Licence |
|---|---|---|
| [milsymbol](https://github.com/spatialillusions/milsymbol) SIDC documentation | code layout, echelon letters | MIT |
| [symbol.army 2525C list](https://www.symbol.army/doc/en/more/list-of-mil-std-2525c-symbols/) | function codes | see site |
| [`milstd` package](https://cdn.jsdelivr.net/npm/milstd@0.1.6/) APP-6D tables | numeric entities | see project |

## Confidence

Best effort: third-party renderings of the standards. The APP-6 text itself was not read.

| Code | Meaning |
|---|---|
| position 11: `F` `G` `H` `I` `J` `K` | battalion, regiment, brigade, division, corps, army |
| `UCI` `UCIZ` `UCIA` `UCA` `UCF` `UCR` `UCE` `UCD` | infantry, mechanised, airborne, armour, artillery, reconnaissance, engineer, air defence |
| `UH` `USM` `UUS` | special headquarters component, medical, signal |
| `OxVPE` (`x` = F, H, N, U) | explosion, used for strike markers |
| APP-6D set 10: `121100` `121102` `120500` `130300` `121300` `140700` `130100` `161300` `111000` | infantry, mechanised infantry, armour, field artillery, reconnaissance, engineer, air defence, medical, signal |
| APP-6D set 27: `110101` to `110104` | infantry, medical, reconnaissance, signal (dismounted individual) |

## Not covered

- The pairing of an APP-6D entity with a letter function is this code's choice. Neither standard defines it.
- The aircraft-type to air-role lists are this code's own mapping.
- ATAK and WinTAK have no icon for air role subtypes, and show an unknown deeper function as a letter in the frame.
- The CoT type `a-?-G-I-E` for strikes is not checked against TAK's type list.
- Not every ground-unit icon is checked on screen.
