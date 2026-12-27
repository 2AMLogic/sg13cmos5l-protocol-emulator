# 2AMPE4 product literature

`2AMPE4` is the part number for this design: 2AM Logic, protocol emulator, four engines.

| Document | For |
|---|---|
| [Product brief](product-brief.pdf) | One page: what the chip is and why you would want it |
| [Datasheet](datasheet.pdf) | Pins, timing, electrical values, boot modes and limits |
| [Programming guide](programming-guide.pdf) | Writing, checking and loading a program |

There is no silicon yet. Each document says so once, in a disclaimer box at the end. Values nobody has established are marked TBD.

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
| 11 and Figure 7 | A proposal. The SMT size is a target, not a design |
| 12 and Figure 6 | [`module_contacts.csv`](module_contacts.csv), copied from [workbench-io at `e511ea9`](https://github.com/2AMLogic/workbench-io/blob/e511ea938dc1e29d7f9261d2feec76d22661f6f1/hardware/daughterboard/contacts.csv). That repo owns the contact list: change it there first |
| 13 to 16 | A plan. Tray outline: [JEDEC](https://en.wikichip.org/wiki/jedec_tray). Tape width, pitch and reel: as [Espressif uses for modules of similar size](https://docs.espressif.com/projects/esp-packaging/en/latest/esp32/03-tape-and-reel/index_module.html). Quantities are estimates |
| 9 | Common engineering practice. Not simulated or measured |
| 8 | `firmware/build/*.cycles.txt` for words; [`info.md`](../info.md) and the root README for rates |
