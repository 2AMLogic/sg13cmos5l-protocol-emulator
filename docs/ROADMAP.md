# Roadmap

A four-engine, cycle-exact protocol-emulation CPU on IHP SG13CMOS5L whose 15
serial protocols run as pure firmware, built for the Jane Street Protocol
Emulator ASIC Competition (submission due **2027-01-18**, March 2027 Tiny
Tapeout `ttihp27a` shuttle).

Status as of **2026-12-12** (**Release `S.3` submission candidate**).

## Where it stands

- **Design (`8×4` `ttihp27a`, [DR 0026](../spec/decision-records/0026-adopt-8x4-allocation.md) & [DR 0027](../spec/decision-records/0027-multi-engine-8x4-architecture.md)).**
  Four byte-identical 16-opcode `protocol_core` engines (`rtl/protocol_core.v`
  unchanged since the DR 0017 ISA freeze), four dedicated `256×16`
  `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM macros, a disjoint pin-ownership
  crossbar + single-cycle inter-engine byte mailbox (`0x1A..0x1F`), DR 0013's
  dual-loader boot ROM, and precheck-clean passive `Metal2`/`Metal3` silicon
  artwork (`tt_2am_owl_emblem`) route cleanly in the `1,724.16 × 710.64 µm`
  `8×4` die (`34.80%` core occupancy, `0` foundry DRC, `0` Netgen/`klt` post-route
  LVS, `0` Antenna, `0` `max_slew`/`max_cap`/`max_fanout`, `+6.706 ns` slow
  setup, `+0.0691 ns` fast hold, `6.95 mV` worst `Metal4` IR drop).
- **Firmware & Hardware Twins.** 15 single-engine protocol families (`20`
  protocol `.asm` programs + `boot_rom.asm` + `demo_roundtrip.asm`) pass
  independent reference models at RTL and 3-corner 4-state SDF GLS, and some
  also at zero-delay GL. Three multi-engine workloads (`UART RX -> SPI + WS2812`
  bridge, UART controller ↔ target loopback, runtime reload of Engine 3) pass at
  RTL and SDF. Across the single- and multi-engine suites that is `192/192`
  runs in all: `144` post-route SDF corner runs and `48` 4-state RTL runs.
  There are also `ngspice-47` PSP103 pad audits, the board-level Digital Twin
  HIL (`scripts/run_digital_twin_hil.py`), and the 50 MHz Lattice ECP5
  (`LFE5U-25F-6BG256C`) Icepi Zero FPGA twin (`fpga/icepi_zero/`).
- **Specification & Governance.** All **14 target-spec rows** and all **23
  active decision records** (`DRs 0001–0005, 0007–0008, 0010, 0012–0018,
  0020–0027`) are **Ratified** via two-key (`RATIFY-KEY`) review across PRs
  #242 (DR 0009), #483 (DR 0026), #826 (DR 0027), and Release `S.3` (DR 0028).
  Only pure-firmware baseline worksheet DR 0011 stays `Proposed`, explicitly
  deferred past `2027-01-18`. All seven judge deliverables (`D1`–`D7` in
  [`docs/submission/README.md`](submission/README.md)) are **Ready**.
- **T1 Sign-Off Checklist (`klt signoff`, `klt 0.10.0`).** **5 of 11 met**
  (items 1, 2, 7, 9, 10) and **1 `not_applicable`** (item 6, hash-bound across
  all 14 ratified rows in `spec/statistical-claims-na.md`). Remaining `unmet`
  items reflect upstream `klt` grading/schema trackers (#365 foundry-macro
  sub-cell DRC exception, #329 post-route LVS contract audit, #350 ERC/PDN
  roll-up) and pre-silicon boundaries (#530 silicon clock/readback after March
  2027 tape-out).

## Between Release `S.3` and `2027-01-18`

- Monitor the competition submission form opening (`docs/submission/README.md`
  risk `R4`) and any late `tt-gds-action@ttihp27a` patch tag.
- Post-shuttle silicon bring-up (`measurements/` bench characterization on the
  fabricated March 2027 Tiny Tapeout dev board, issue #530).

## Not planned

Fixed-function UART, SPI, I²C, USB, or Ethernet peripherals in RTL (`CLAUDE.md`);
10BASE-T transmit and stretch-protocol clock-recovery receive (deferred past
`2027-01-18` by ratified DR 0015); a hardware two-flop `IN` pin synchronizer
(deferred by ratified DR 0021); silicon claims prior to physical tape-out.
