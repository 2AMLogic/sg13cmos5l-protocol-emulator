# Roadmap

A four-engine, cycle-exact protocol-emulation CPU on IHP SG13CMOS5L whose 16
serial protocols run as pure firmware, built for the Jane Street Protocol
Emulator ASIC Competition (submission due **2027-01-18**, March 2027 Tiny
Tapeout `ttihp27a` shuttle).

## S.7 targets 80 MHz

**Close post-route timing at 80 MHz (12.5 ns).** Keep all four engines and
six SRAMs in the existing 8×4 tile allocation. Preserve the S.6 instruction
set and [cycle counts](submission/architecture.md#timing-model). Use 75 MHz
as an intermediate checkpoint.

The [S.6 baseline](submission/verification.md#physical-implementation) remains
50 MHz by default with post-route timing closure at 60 MHz in LibreLane.
The [ratified clock requirement](../spec/target-spec.md#rows) stays unchanged.
The [S.7 timing study](s7-clock-study.md) compares 60, 75, 80 and 100 MHz
on the same S.6 layout. It describes [seven experiments](s7-clock-study.md#experiments-in-priority-order)
for reaching 80 MHz and assesses [100 MHz as a stretch goal](s7-clock-study.md#what-would-100-mhz-take).

- [ ] Shorten the path from each engine's program memory to the next fetch
  address and memory controls. Compare routed variants at 75 and 80 MHz.
- [ ] Check cycle equivalence against S.6, including branches, stalls, boot
  handoff and simultaneous output changes across engines.
- [ ] Demonstrate positive setup and hold margins at 12.5 ns in the Tiny
  Tapeout LibreLane flow at all three corners. Retain the S.6 derates, clock
  uncertainty and 20% I/O delay budgets.
- [ ] Run post-route simulations with extracted delays and firmware timed
  for 80 MHz. Verify an SPI burst at four cycles per bit and the two-engine
  10BASE-T transmitter. Recheck the original programs at their original clocks.

## Earlier releases

The plan below records the **2026-12-12 S.3 submission candidate** and
later S.5 audit results.

### Where it stands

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
- **Firmware & Hardware Twins.** In the later S.5 audit, 52 single-engine firmware images across 16 protocol families pass
  independent reference models at RTL and 3-corner 4-state SDF GLS, and some
  also at zero-delay GL. Four multi-engine workloads pass at RTL and SDF, covering the
  `UART RX -> SPI + WS2812` bridge, UART loopback, runtime reload of Engine 3,
  and the two-image 60 MHz 10BASE-T transmitter. Cumulatively on S.5,
  `224/224` Track 1 runs passed (`168` post-route SDF corner runs and `56` 4-state RTL runs).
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
- **T1 Sign-Off Checklist (`klt signoff`, `klt 0.10.14`).** **6 of 11 met**
  (items 1, 2, 5, 7, 9, 10) and **1 `not_applicable`** (item 6, hash-bound across
  all 14 ratified rows in `spec/statistical-claims-na.md`). Remaining `unmet`
  items reflect upstream `klt` grading/schema trackers (#365 foundry-macro
  sub-cell DRC exception, #329 post-route LVS contract audit, #350 ERC/PDN
  roll-up) and pre-silicon boundaries (#530 silicon clock/readback after March
  2027 tape-out).

### Between Release `S.3` and `2027-01-18`

- Monitor the competition submission form opening (`docs/submission/README.md`
  risk `R4`) and any late `tt-gds-action@ttihp27a` patch tag.
- Post-shuttle silicon bring-up (`measurements/` bench characterization on the
  fabricated March 2027 Tiny Tapeout dev board, issue #530).

### Not planned

Fixed-function UART, SPI, I²C, USB, or Ethernet peripherals in RTL (`CLAUDE.md`);
10BASE-T transmit and stretch-protocol clock-recovery receive (deferred past
`2027-01-18` by ratified DR 0015); a hardware two-flop `IN` pin synchronizer
(deferred by ratified DR 0021); silicon claims prior to physical tape-out.
