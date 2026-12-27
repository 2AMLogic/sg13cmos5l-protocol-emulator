# 2AMPE4 product literature

`2AMPE4` is the part number for this design: 2AM Logic, protocol emulator, four engines.

| Document | For |
|---|---|
| [Product brief](product-brief.pdf) | One page: what the chip is and why you would want it |
| [Datasheet](datasheet.pdf) | Pins, timing, electrical values, boot modes and limits |
| [Programming guide](programming-guide.pdf) | Writing, checking and loading a program |

There is no silicon yet. The documents say so, and mark values nobody has established as TBD.

## Building

`python3 docs/product/build.py` needs XeLaTeX. Edit the `.tex` files, then commit the PDFs with them.

The instruction, register and program tables are generated into `gen/` from
[`architecture.md`](../submission/architecture.md) and the firmware build reports.
`scripts/test_product_docs.py` fails if they are out of date. It also runs the guide's
[example programs](examples/) on the instruction-level model.

## Where the datasheet numbers come from

| Table | Source |
|---|---|
| 2, 3 and 10 | [Silicon assurance audit, section 4](../silicon-assurance-audit.md) (pad simulation) |
| 4 | [Architecture](../submission/architecture.md) and [boot and load sections of `info.md`](../info.md) |
| 5 | [Post-route timing record](../../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md) (LibreLane flow) |
| 11 and 12 | [`cm40_contacts.json`](cm40_contacts.json), a proposal; other boards can read this file |
| 9 | Common engineering practice. Not simulated or measured, and the datasheet says so |
| 8 | `firmware/build/*.cycles.txt` for words; [`info.md`](../info.md) and the root README for rates |
