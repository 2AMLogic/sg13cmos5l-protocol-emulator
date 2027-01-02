# 2AMPE4 product literature

`2AMPE4` is the part number for this design: 2AM Logic, protocol emulator, four engines.

| Document | For |
|---|---|
| [Product brief](product-brief.pdf) | One page: what the chip is and why you would want it |
| [Datasheet](datasheet.pdf) | Pins, timing, electrical values, boot modes and limits |
| [Programming guide](programming-guide.pdf) | Writing, checking and loading a program |

The [project site](https://2amlogic.github.io/sg13cmos5l-protocol-emulator/) carries the same three PDFs. The [submission guide](../submission/README.md) lists everything the competition asks for.

S.6 adds a second 1,024-word shared buffer, dual pin-change recorders and a shared reply timer across six `1024x16` SRAM macros. The routed die image, post-route chip timing (Table 6) and FPGA evaluation results (Table 19) all describe the S.6 design.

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
| 2 | Core: transistor gate limit in the [IHP SG13G2 process specification](https://github.com/IHP-GmbH/IHP-Open-PDK/blob/main/ihp-sg13g2/libs.doc/doc/SG13G2_os_process_spec.pdf), rev. 1.2, sections 2.1 and 2.2 (the same transistors, assumed for SG13CMOS5L). I/O: the highest supply the SG13CMOS5L pad library is characterized at. The 0.3 V margins are the usual convention, not a measured limit |
| 3, 4, 12 | [Silicon assurance audit, section 4](../silicon-assurance-audit.md) (pad simulation) |
| 5 | [Architecture](../submission/architecture.md). Input and output limits: the 4 ns input and output delays of the [50 MHz timing run](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md) |
| 7 | [`info.md`](../info.md) and [`spi-flash-boot.md`](../spi-flash-boot.md). UART time is calculated: 517 bytes x 10 bits x 434 cycles. The 10-cycle reset is what the test benches use |
| 6 | LibreLane post-route timing at [50 MHz default](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md) and [60 MHz](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md) on layout `3df15dc0b` |
| 10 | `firmware/build/*.cycles.txt` for words; [`info.md`](../info.md) and the root README for rates |
| 11 | Common engineering practice. Not simulated or measured |
| 13 | A proposal. The SMT size is a target, not a design |
| 14 | [`module_contacts.csv`](module_contacts.csv), copied from [workbench-io at `e511ea9`](https://github.com/2AMLogic/workbench-io/blob/e511ea938dc1e29d7f9261d2feec76d22661f6f1/hardware/daughterboard/contacts.csv). That repo owns the contact list: change it there first |
| 15, 16, 17, 18 | A plan. Tray outline: [JEDEC](https://en.wikichip.org/wiki/jedec_tray). Tape width, pitch and reel: as [Espressif uses for modules of similar size](https://docs.espressif.com/projects/esp-packaging/en/latest/esp32/03-tape-and-reel/index_module.html). Quantities are estimates |
| 19 | S.6 on Icepi Zero at 50 MHz. [Firmware traces](../../verification/records/fpga-16-protocol-saleae/records/20261231-161727-b93efb21e.md), [I²C and SWD](../../verification/records/fpga-twoboard-host-txn/records/20270101-225947-869bd81.md), [dual recorders](../../verification/records/fpga-s6-recorders/records/20261230-182504-eaca8b6.md), [CAN acknowledgments](../../verification/records/fpga-can-handshake/records/20261231-030530-373e658.md) and [random switches and replies](../../verification/records/fpga-follow-demo/records/20270101-225947-869bd81.md) |
