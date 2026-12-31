# Formal proofs: what is proved, how the chain connects, and what is not

This chip has no dedicated UART, SPI, I²C, USB or CAN hardware block. Four
16-opcode CPUs implement protocols in firmware by counting clock cycles. That
only works if **operand data never changes how long an instruction takes**: when
an instruction word issues, register values, `{Z, C}` flags, CRC/line-coder
state, pin inputs and other SRAM words cannot add or remove a clock cycle.

> **Scope boundary on the timing claim.** The core latency theorem below proves
> *per-instruction* cycle invariance when two runs issue the **same 16-bit
> instruction word**. It does **not** say a whole arbitrary program's total run
> time is independent of data: conditional branches (`BZ`, `BNZ`) on flags can
> still choose different instruction paths. Building on that per-instruction
> semantics, **Layer 9** (`formal/lean/Layer9*.lean`) proves end-to-end
> protocol-firmware theorems in Lean 4 on the committed 2-engine 10BASE-T
> differential Manchester transmitter (`eth_10bt_p.hex` / `eth_10bt_n.hex`) and
> passive-listen unknown-bus harmlessness (`uio[7:4]`), while the other 15
> protocol families and post-route delay margins are graded by cocotb and
> 3-corner SDF simulation in
> [`docs/submission/verification.md`](submission/verification.md).

## Summary of checks and measured results

| Check | Artifact checked | Result |
|---|---|---|
| **Lean 4 theorems** | Operational model & Layer 9 firmware proofs (`formal/lean/Layer1..9*.lean`, `formal/SpineProofs.lean`, `13` files) | **167 theorems**, `0 sorry`, `0` custom axioms, no Mathlib (cold compile + `#print axioms`, `144.96 s`) |
| **Direct RTL unbounded checks** | Verilog RTL (`rtl/*.v`, `src/tt_um_2amlogic_protocol_emulator.v`) via Yosys + Z3 | **50 of 50** checks across `7` SMT suites (`36.80 s`) |
| **Routed gate-level equivalence** | 4-engine RTL vs committed 8×4 post-route `reference-asrouted.v` (`sha256:7603db69…`, all 6 SRAMs) via `yosys-abc dsec` | **69 of 69** port bundles / **582** physical output bits (`95.23 s`) |
| **Second-engine SVA / PDR checks** | Core & 16,385-edge serial-load monitors (`verification/formal/*.sv`) via `yosys-abc pdr` + Yosys `sim` | **27 of 27** assertions proved (`75.46 s`; optional `rIC3` not installed on run host, skipped) |
| **Instruction timing, firmware-image & Boot-ROM tables** | Lean runtime export vs `asm.py`, `isa.py`, `56` `.cycles.txt` reports, Boot ROM, RTL and the four Layer 9 firmware images | **all 65,536** 16-bit words + **256 of 256** Boot-ROM words + **four 256-word firmware images** (`0.22 s` for the cycle-table and report check) |
| **Planted bugs (negative controls)** | Synthetic faults across Layers 1–8 RTL/tables, Layer 9 Lean firmware timing/polarity/passive-listen proofs & `.hex` images, and the routed gate-level netlist | **28 of 28** caught (`53.52 s`; `20 of 20` active in `--quick`, `8` Lean-dependent mutants skipped) |

On 30 December the [routed S.6 formal spine run](../verification/records/formal-spine/records/20261230-194445-ab05c50.md)
proved 69 of 69 equivalence checks (`582` physical output bits) across all six
`RM_IHPSG13_1P_1024x16_c2_bm_bist` SRAM interfaces and external outputs on the
official S.6 post-route netlist (`reference-asrouted.v`, `sha256:7603db69…`),
plus both page-select address-bit negative controls (`sram0_A_ADDR[9]`,
`sram5_A_ADDR[9]`) and the `.word` embedded-data cycle-report audit. It also
passed all 50 RTL and 27 PDR assertions, checked 167 Lean theorems and caught
all 28 planted faults (superseding the earlier five-memory routed proof
[S.5](../verification/records/formal-spine/records/20261229-000100-222e0d4.md)). <!-- superseded-ok: the five-memory routed proof, retained for comparison with S.6 -->
The Lean loader and concurrency models cover one 256-word page. RTL benches and
the 16,385-edge replay check page selection, dual-buffer capture and the
response timer.

The stage timings come from a cold `python3 formal/verify_spine.py` run on
`2026-12-26` on the merged firmware tree (`e65377b6e`), with `PDK_ROOT` unset and the SHA-256-pinned standard-cell model
fetched into `$TMPDIR`. The 16-thread Intel Xeon Platinum 8488C worker used
Ubuntu 24.04.5, Python 3.12.3, Lean 4.37.1, Yosys 0.67+post, ABC 1.01 and Z3 4.16.0.
The wall-clock result was **PASS in `200.59 s`**. Independent stages run
concurrently and timings vary with host load.

After merging `main`, which added one `.cycles.txt` report, a cold run on
`8c4d64548` passed with `167` theorems, `54` reports and `28/28` mutants killed
in `624.92 s` on a shared 8-vCPU worker (Lean 4.37.1, Z3 5.5.0). The report
count below is from this run; the stage timings are from the earlier one.

"8 layers" (`109` theorems in Layers 1–8 +
`SpineProofs.lean`) names the silicon-to-host hardware/toolchain chain; Layer 9
(`58` theorems across `Layer9Eth10btImage.lean`, `Layer9FirmwareTiming.lean`,
`Layer9Eth10btComplement.lean`, and `Layer9PassiveListen.lean`) proves
protocol-level properties of shipped firmware on top of Layers 1–8.

Full layer-by-layer theorem names and fault catalog: [`docs/formal-verification.md`](formal-verification.md).

---

## One theorem in full, with a plain-English reading

From [`formal/lean/Layer2LatencyLoad.lean`](../formal/lean/Layer2LatencyLoad.lean) (lines 211–233), verbatim:

```lean
theorem no_data_dependent_latency_relational (s1 s2 : CoreState) (inp1 inp2 : CoreInputs)
    (hrst : inp1.rst_n = inp2.rst_n)
    (hrp  : inp1.run_phase = inp2.run_phase)
    (ht   : timingProj s1 = timingProj s2)
    (hw   : coreExecuting s1 inp1.run_phase = true →
            coreExecWord s1 inp1 = coreExecWord s2 inp2) :
    timingProj (coreStep s1 inp1) = timingProj (coreStep s2 inp2) := by
  rw [timingProj_coreStep_eq s1 inp1, timingProj_coreStep_eq s2 inp2, ← hrst, ← hrp, ← ht]
  unfold coreNextTimingProj
  cases h1 : inp1.rst_n; · rfl
  cases h2 : inp1.run_phase; · rfl
  cases h3 : (timingProj s1).fetch_valid; · rfl
  cases h4 : (timingProj s1).halted
  · cases h5 : (timingProj s1).ctl_stall
    · cases h6 : (timingProj s1).waiting
      · have hexec : coreExecuting s1 inp1.run_phase = true := by
          simp [coreExecuting, h2]
          simp [timingProj] at h3 h4 h5 h6
          exact ⟨⟨⟨h3, h4⟩, h6⟩, h5⟩
        rw [hw hexec]
      · rfl
    · rfl
  · rfl
```

| Lean clause | Plain-English reading |
|---|---|
| `(s1 s2 : CoreState) (inp1 inp2 : CoreInputs)` | Pick any two complete 265-bit CPU states (`R0..R3`, `{Z, C}` flags, `PC`, control registers, P1 CRC and P2 line-coder state) and any two input vectors (pins `ui_in`/`uio_in`, SRAM/ROM data, load CRC). |
| `(hrst : inp1.rst_n = inp2.rst_n)`<br/>`(hrp : inp1.run_phase = inp2.run_phase)` | Both runs see the same reset level and the same load-vs-run phase wire on this clock edge. |
| `(ht : timingProj s1 = timingProj s2)` | Both runs start in the same stall/issue state (`fetch_valid`, `halted`, `waiting`, `wait_cnt`, `ctl_stall`). Every data register, flag, CRC state and input pin may differ arbitrarily. |
| `(hw : coreExecuting s1 inp1.run_phase = true → coreExecWord s1 inp1 = coreExecWord s2 inp2)` | If the CPU is issuing an instruction on this cycle (rather than counting down a `WAIT` or 2-cycle control stall), both runs issue the same 16-bit instruction word. |
| `timingProj (coreStep s1 inp1) = timingProj (coreStep s2 inp2)` | **Conclusion:** after one clock edge, both runs enter the exact same stall/issue state. No operand register, flag, CRC/line bit or pin value can stretch or shorten an instruction's stall countdown. |
| `rw [timingProj_coreStep_eq …]; …; cases …; rfl` | **How the proof closes:** lemma `timingProj_coreStep_eq` shows `timingProj` evolves via `coreNextTimingProj`, a function that takes no register, flag or pin arguments; exhaustive case splits over reset, run phase and stall flags reduce every branch to reflexivity (`rfl`). |

---

## Proving a protocol, not only the processor (Layer 9, `58` theorems)

Cocotb and 3-corner SDF simulations exercise real post-route standard-cell
delays, but can check only a **finite set of concrete frames**. Layer 9 uses the
Lean 4 operational model (cross-checked word for word against the committed
`eth_10bt_p.hex`, `eth_10bt_n.hex`, `supervisor.hex` and `classify_rules.hex`
binaries by Stage 2b and `gen_lean_eth10bt.py --check`) to prove protocol-level properties universally
across **all $2^{8k}$ payload byte sequences** for every valid payload-table
length $0 \le k \le 107$ (`148 + k < 256`). The two-engine `TD+`/`TD-` proof holds the external pin and mailbox inputs at
`0`. The listening-phase pad proof permits arbitrary classifier transitions,
including transitions driven by external pins, mailboxes and writable SRAM.

- **End-to-end `eth_10bt_p` Manchester frame timing (`Layer9FirmwareTiming.lean`, `26` theorems).**
  Chains the 39-cycle prologue (`prologue39`), inductive `payload_loop` over any
  table of non-zero-high-byte words (`w[15:8] ≠ 0`, terminated by `0x0000`), and
  198-cycle live 32-bit IEEE 802.3 FCS loop (`fcs_all32`) into
  `eth10btP_frame_manchester_grid_and_midbit`: throughout the
  `48 * (table.length + 5)`-cycle frame body, every `TD+` transition lands on
  the **3-cycle half-bit grid** (`(t + 1) % 3 = 0`, 50 ns at 60 MHz; 100 ns bit, 10 Mbit/s) and every
  one of the `8 * (table.length + 5)` bits has a **mandatory mid-bit
  transition**. Instantiated on the committed 67-word `eth_10bt_p.hex` table
  (`576` bits = `3,456` frame-body cycles,
  `eth10btP_committed_image_frame_theorem`) and lifted from the 0-wait
  `port_uo_out` model to the physical synchronous-SRAM + fetch-ahead core via
  Layer 3 bisimulation (`eth10btP_syncSram_frame_bridge`). The 60 MHz here is
  the timebase for converting cycle counts to time, not a closed-timing claim:
  `info.yaml` declares a draft `clock_hz` of 50 MHz, and the clock target
  (`spec/target-spec.md` row 4) is carried unmet.
- **Two-engine `TD+` / `TD-` differential opposition (`Layer9Eth10btComplement.lean`, `20` theorems).**
  Models the coupled `SupervisorState` + Engine 0 (`TD+` on `uo_out[0]`) +
  Engine 1 (`TD-` on `uio[0]`, `uio_out[0]` with `uio_oe[0] = 1`) synchronous
  SRAMs, zero-touch `protocol_engine_shim`s, single-port `pm_re ? pm_addr :
  fetch_addr` SRAM mux, and DR 0027/0020 crossbar/pad equations. Proves the
  exact 16-cycle `WCTL ENG_CTRL` start + Engine 1 `+1` priming + `WAIT 4`
  phase-lock (`twoEngine_startup16_phase_lock`), proves `topTdMinus =
  !topTdPlus` and `topTdMinusOe = true` at every frame-body cycle for all
  payloads and table lengths (`eth10bt_two_engine_complementary_all_payloads`),
  and instantiates on committed `(eth_10bt_p.hex, eth_10bt_n.hex)` across all
  `3,456` frame-body cycles (`eth10bt_committed_images_complementary_frame`).
- **Passive-listen unknown-bus harmlessness (`Layer9PassiveListen.lean`, `10` theorems).**
  `classifyRules_slot1_supervisor_configuration` checks the committed
  `supervisor.hex` boot request, pin release and load with arbitrary `UI_IN`
  and `UIO_IN` on every cycle. Every instruction in `0x27..0xA5` preserves the
  target, run mask and output masks, including cycles that write classifier SRAM.
  If execution reaches the successful CRC exit at `0xA6`, the next 13 cycles
  continue with the same pin traces and start Engine 1 with zero UIO output
  ownership. The Engine 0 read mux selects `ENG_CTRL`, `PIN_UO_MASK` or
  `PIN_UIO_MASK` by address. The proof allows arbitrary mailbox and target CRC
  read values.
  `classifyRules_slot1_listening_bus_undriven` applies the DR 0027/0030
  crossbar to `classify_rules.hex`, the Slot-1 image proposed in DR 0033.
  The listening window assumes Engine 0 issues no supervisor control writes
  and keeps its own `UIO_DIR` and `UIO_OD` clear on `uio[7:4]`. The proof
  allows every classifier transition, so its three `PM_DATA_LO` scratch writes
  cannot compromise pad isolation. The real-RTL cold SPI-boot bench exercises
  the image load and a WS2812 burst. Separately, the instruction-level
  `isPassiveUioWord` invariant requires the fetched instructions to remain
  passive. Its two unbounded SRAM runner theorems use immutable code memory.
- **Program-mutation negative controls (`5` `lean_proof` faults in Stage 7).**
  Five mutants change a generated image word to stretch a half-bit, drop a
  mid-bit transition, flip TD− polarity, shift engine phase, or grant the
  classifier W2 output ownership during listening. The verifier requires a
  clean image compile, rebuilds every affected import of the target, and
  scores the expected proof diagnostic. At `0x45`, the timing proof checks
  that one cycle advances to `0x46` while holding the pad level. `WAIT 0`
  passes that check and `WAIT 1` fails it. The regression suite also checks
  equivalent encodings at the two pad writes and the phase-alignment wait.
  A supervisor `WCTL PIN_UIO_MASK,R1` at `0x9B` must fail the loader ownership
  proof, and a read of `PIN_UIO_MASK` at `0xA6` must fail the start configuration
  proof. The tests also replace the register-clearing instruction at release
  and start with reads from each physical pin input and check that the
  corresponding ownership proof rejects them. Missing imports, signals and
  unexpected diagnostics fail verification.
  Stage 2b separately checks the fidelity of the generated tables.

---

## The verification chain: model, RTL and routed netlist

```mermaid
flowchart LR
  Lean["Lean 4 Operational & Firmware Model<br/>formal/lean/Layer1..9*.lean + SpineProofs.lean<br/>167 theorems (0 sorry, 0 custom axioms)"]
  XCheck["Listed Cross-Checks Only<br/>(no machine-checked Verilog-to-Lean proof)<br/>• all 65,536 word latencies + 56 .cycles.txt matched<br/>• 256 Boot-ROM + 4x256 Layer 9 firmware words matched<br/>• 27 RTL, Lean-proof & table mutant kills"]
  RTL["4-Engine Verilog RTL<br/>src/tt_um_2amlogic_protocol_emulator.v + rtl/*.v<br/>50 unbounded Yosys+Z3 SMT checks (7 suites)<br/>+ 27 ABC PDR SVA checks & 16,385-edge load sim"]
  LEC["Unbounded Sequential Equivalence<br/>Yosys (zinit -all) + yosys-abc (dsec)<br/>gl_dsec_wrap: 69/69 port bundles (582 bits)<br/>+ CTS clock collapse + GL bit-flip mutant"]
  GL["Routed 8x4 Gate-Level Netlist<br/>reference-asrouted.v (sha256 7603db69…)<br/>21,801 sg13cmos5l_stdcell cells<br/>+ 6 SRAM macros cut at macro pins"]

  Lean <--> XCheck <--> RTL <--> LEC <--> GL
```

- **Lean model ↔ Verilog RTL (cross-checked, not machine-translated).** The Lean
  theorems prove properties of a hand-written Lean 4 model; the Z3 and ABC PDR
  suites prove properties directly on the Verilog RTL. No verified compiler or
  machine-checked equivalence proof connects Lean to Verilog. Instead, Stages 2,
  2b and 3 execute Lean's `exportSpineData` at runtime and check bit-exact
  agreement on all **256** Boot-ROM words, the four **256-word** Layer 9 firmware
  images, and all **65,536** 16-bit instruction cycle counts against `asm.py`,
  `isa.py`, `56` `.cycles.txt` reports and RTL Z3 check
  `core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`.
- **Two distinct RTL timing-invariance checks.** Stage 4's
  `formal/smt/core_latency_miter.smt2` is an unbounded 2-copy relational Z3 miter
  over `rtl/protocol_core.v` and 256-word program memory (`4` checks), plus a
  4-engine non-interference miter in `multi_engine_dr0027.smt2`. Stage 6's
  SystemVerilog monitor (`verification/formal/no_data_dependent_latency.sv`,
  cited in [`docs/submission/verification.md`](submission/verification.md)) is a
  separate `ABC pdr` check over an 8-word free program/ROM harness with
  `serial_loaded` constant per trace, paired with `serial_load_latency.sv` for
  the 16,385-edge shift-in. Each holds within its own model; their claims are kept
  separate.
- **Verilog RTL ↔ Routed 8×4 gate-level netlist (`Stage 5`).** `verify_spine.py`
  wraps both the 4-engine RTL and the committed post-route netlist
  ([`librelane-gds-signoff-check 20261230-182120-be9d350`](../verification/records/librelane-gds-signoff-check/records/20261230-182120-be9d350.md),
  `reference-asrouted.v`, `sha256:7603db69…`, containing all 6
  `RM_IHPSG13_1P_1024x16_c2_bm_bist` SRAM macros) in `gl_dsec_wrap`, verifies that
  every clocked element and SRAM `A_CLK` collapses to top-level `clk`, cuts the 6
  SRAM macros at their digital pins, and proves unbounded sequential equivalence
  in `yosys-abc dsec` across all **69 of 69** output port bundles (**582**
  physical bits: `uo_out[7:0]`, `uio_out[7:0]`, `uio_oe[7:0]` and `6 × 11` SRAM
  port bundles). The script counts the outputs in both exported models, so a
  port that is too narrow in the wrapper stops the run. As a control it holds the
  top address bit of one program memory, and then of the second shared buffer, at 0 in
  the netlist, which merges two pages. Both faults must be found.

---

## What is NOT proved

- **Analog behaviour and physical wall-clock timing.** Gate and interconnect
  delays, setup/hold margins, signal slews, pull-up RC rise times, crosstalk and
  power-grid IR drop are outside digital formal verification (addressed by
  3-corner OpenSTA, SDF simulation and SPICE pad audits, with no fabricated
  silicon measured until the March 2027 shuttle).
- **I/O pads and board electricals.** Formal checks stop at the digital core
  ports (`ui_in`, `uo_out`, `uio_in`, `uio_out`, `uio_oe`); physical
  `sg13cmos5l_io` pad cells, ESD diodes and external pull-ups are not modelled.
- **The 6 SRAM macros' internals.** Each `RM_IHPSG13_1P_1024x16_c2_bm_bist` hard
  macro is cut at its digital port boundary in Stage 5 and modelled as an
  abstract `256 × 16` array in Lean and RTL SMT; internal bitcell transistors,
  sense amplifiers and macro timing arcs are not formally verified.
- **Equivalence between the Lean model and the RTL beyond the listed checks.**
  Because no machine-checked front-end translates Verilog into Lean 4, any
  divergence between `formal/lean/*.lean` and `rtl/*.v` outside the 65,536-word
  timing table, 256-word Boot ROM, four 256-word Layer 9 firmware tables, 50 RTL Z3
  checks, 27 ABC PDR checks and 28 mutants is not ruled out by the Lean proofs.
- **Whole-program data-independent run time or protocol firmware outside Layer 9.**
  Conditional branches (`BZ`, `BNZ`) can select different instruction paths
  depending on flags. Protocol-firmware theorems in Lean 4 cover the 10BASE-T
  frame body (`eth_10bt_p.hex` / `eth_10bt_n.hex` preamble through 32-bit FCS,
  excluding post-FCS `TP_IDL` and the ~14 ms inter-frame gap) and passive-listen
  `uio` non-drive (the Phase 2 classifier detection firmware itself, `#869`, is
  not yet written, and the other 15 shipped protocol families are verified by
  simulation rather than Lean theorems).

---

## Reproducing on a clean machine

Required tools on `$PATH`: `python3` (`>= 3.9`), `lean` (Lean 4; not needed for
`--quick`), `yosys`, `yosys-abc` and `z3`. `ric3` is optional (Stage 6 prints
whether `rIC3` ran or was skipped). **No local IHP PDK checkout is required:**
when `PDK_ROOT` is unset and no local `sg13cmos5l_stdcell.v` is found,
`formal/verify_spine.py` automatically downloads the single Apache-2.0 cell
library `sg13cmos5l_stdcell.v` from pinned
`IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26` into `$TMPDIR` and
verifies its SHA-256 (`485945f1b167daa68354548f46c95bdbff7d931516fc5b4edd47f2e2cd555735`).

```bash
# Full cold verification: all 167 Lean 4 theorems + RTL Z3 + routed 8x4 gate-level LEC + 28/28 mutants
python3 formal/verify_spine.py

# Quick partial mode: skips the Lean 4 rebuild and reports PARTIAL, running RTL Z3,
# 69/69 routed gate-level LEC, 27 ABC PDR assertions, and 20/20 non-Lean mutants
python3 formal/verify_spine.py --quick
```

The `56` `.cycles.txt` reports include the host supervisor and the boot ROM.
Stage 5 used the committed routed netlist
`verification/records/librelane-gds-signoff-check/artifacts/20261230-182120-be9d350/reference-asrouted.v`.
The earlier `2026-12-25` quick run finished in `180.99 s` with `20/20` active
mutants killed and `8` Lean-dependent mutants skipped.
