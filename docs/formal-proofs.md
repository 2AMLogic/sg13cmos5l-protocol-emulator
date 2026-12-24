# Formal proofs: what is proved, how the chain connects, and what is not

This chip has no dedicated UART, SPI, I²C, USB or CAN hardware block. Four
16-opcode CPUs implement protocols in firmware by counting clock cycles. That
only works if **operand data never changes how long an instruction takes**: when
an instruction word issues, register values, `{Z, C}` flags, CRC/line-coder
state, pin inputs and other SRAM words cannot add or remove a clock cycle.

> **Scope boundary on the timing claim.** The theorem below proves
> *per-instruction* cycle invariance when two runs issue the **same 16-bit
> instruction word**. It does **not** say a whole program's total run time is
> independent of data: conditional branches (`BZ`, `BNZ`) on flags can still
> choose different instruction paths. End-to-end protocol waveforms are graded
> separately by the cocotb and 3-corner SDF benches in
> [`docs/submission/verification.md`](submission/verification.md).

## Summary of checks (fresh cold run, 2026-12-24)

| Check | Artifact checked | Result |
|---|---|---|
| **Lean 4 theorems** | Operational model (`formal/lean/Layer1..9*.lean`, `formal/SpineProofs.lean`) | **116 theorems**, `0 sorry`, `0` custom axioms, no Mathlib (cold compile + `#print axioms`) |
| **Direct RTL unbounded checks** | Verilog RTL (`rtl/*.v`, `src/tt_um_2amlogic_protocol_emulator.v`) via Yosys + Z3 | **50 of 50** checks across `7` SMT suites (`4.64 s`) |
| **Routed gate-level equivalence** | 4-engine RTL vs committed 8×4 post-route `reference-asrouted.v` (`sha256:49f333b3…`, all 4 SRAMs) via `yosys-abc dsec` | **47 of 47** port bundles / **380** physical output bits (`23.62 s`) |
| **Second-engine SVA / PDR checks** | Core & 4,097-edge serial-load monitors (`verification/formal/*.sv`) via `yosys-abc pdr` + Yosys `sim` | **27 of 27** assertions proved (`12.61 s`; optional `rIC3` not installed on run host, skipped) |
| **Instruction timing & Boot-ROM tables** | Lean runtime export vs `asm.py`, `isa.py`, `33` `.cycles.txt` reports, `boot_rom.hex` and RTL | **all 65,536** 16-bit words + **256 of 256** Boot-ROM words (`0.05 s`) |
| **Planted bugs (negative controls)** | Synthetic faults across all 8 layers, the Layer 9 image tables, and the routed gate-level netlist | **23 of 23** caught (`20 of 20` active in `--quick`) |

**Which run these figures come from.** The counts (116 theorems, 23 of 23
mutants) were observed in one full `python3 formal/verify_spine.py` run on the
Layer 9 branch (PR #955) on 2026-12-24: shared 8-vCPU Linux worker,
`Lean 4.36.0`, `Z3 5.5.0`, `Yosys 0.67+post`, `rIC3` not installed (skipped),
`RESULT: PASS` in `279.93 s`. The per-stage timings in the table above, and the
"Measured run" below, are from an earlier macOS run that predates Layer 9 (109
theorems, 21 mutants). "8 layers" means the silicon-to-host chain; the partial
Layer 9 firmware theorems sit outside it.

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

## The verification chain: model, RTL and routed netlist

```mermaid
flowchart LR
  Lean["Lean 4 Operational Model<br/>formal/lean/Layer1..9*.lean + SpineProofs.lean<br/>116 theorems (0 sorry, 0 custom axioms)"]
  XCheck["Listed Cross-Checks Only<br/>(no machine-checked Verilog-to-Lean proof)<br/>• all 65,536 word latencies exported & matched<br/>• all 256 Boot-ROM words exported & matched<br/>• 22 RTL & table mutant kills"]
  RTL["4-Engine Verilog RTL<br/>src/tt_um_2amlogic_protocol_emulator.v + rtl/*.v<br/>50 unbounded Yosys+Z3 SMT checks (7 suites)<br/>+ 27 ABC PDR SVA checks & 4,097-edge load sim"]
  LEC["Unbounded Sequential Equivalence<br/>Yosys (zinit -all) + yosys-abc (dsec)<br/>gl_dsec_wrap: 47/47 port bundles (380 bits)<br/>+ CTS clock collapse + GL bit-flip mutant"]
  GL["Routed 8x4 Gate-Level Netlist<br/>reference-asrouted.v (sha256 49f333b3…)<br/>16,892 sg13cmos5l_stdcell cells<br/>+ 4 SRAM macros cut at macro pins"]

  Lean <--> XCheck <--> RTL <--> LEC <--> GL
```

- **Lean model ↔ Verilog RTL (cross-checked, not machine-translated).** The Lean
  theorems prove properties of a hand-written Lean 4 model; the Z3 and ABC PDR
  suites prove properties directly on the Verilog RTL. No verified compiler or
  machine-checked equivalence proof connects Lean to Verilog. Instead, Stages 2
  and 3 execute Lean's `exportSpineData` at runtime and check bit-exact agreement
  on all **256** Boot-ROM words and all **65,536** 16-bit instruction cycle
  counts against `asm.py`, `isa.py`, `33` `.cycles.txt` reports and RTL Z3 check
  `core_all_65536_words_rtl_stall_matches_lean_isaWordCycles`.
- **Two distinct RTL timing-invariance checks.** Stage 4's
  `formal/smt/core_latency_miter.smt2` is an unbounded 2-copy relational Z3 miter
  over `rtl/protocol_core.v` and 256-word program memory (`4` checks), plus a
  4-engine non-interference miter in `multi_engine_dr0027.smt2`. Stage 6's
  SystemVerilog monitor (`verification/formal/no_data_dependent_latency.sv`,
  cited in [`docs/submission/verification.md`](submission/verification.md)) is a
  separate `ABC pdr` check over an 8-word free program/ROM harness with
  `serial_loaded` constant per trace, paired with `serial_load_latency.sv` for
  the 4,097-edge shift-in. Each holds within its own model; their claims are kept
  separate.
- **Verilog RTL ↔ Routed 8×4 gate-level netlist (`Stage 5`).** `verify_spine.py`
  wraps both the 4-engine RTL and the committed post-route netlist
  ([`librelane-gds-signoff-check 20261212-021600-420f513`](../verification/records/librelane-gds-signoff-check/records/20261212-021600-420f513.md),
  `reference-asrouted.v`, `sha256:49f333b3…`, containing all 4
  `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM macros) in `gl_dsec_wrap`, verifies that
  every clocked element and SRAM `A_CLK` collapses to top-level `clk`, cuts the 4
  SRAM macros at their digital pins, and proves unbounded sequential equivalence
  in `yosys-abc dsec` across all **47 of 47** output port bundles (**380**
  physical bits: `uo_out[7:0]`, `uio_out[7:0]`, `uio_oe[7:0]` and `4 × 11` SRAM
  port bundles).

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
- **The 4 SRAM macros' internals.** Each `RM_IHPSG13_1P_256x16_c2_bm_bist` hard
  macro is cut at its digital port boundary in Stage 5 and modelled as an
  abstract `256 × 16` array in Lean and RTL SMT; internal bitcell transistors,
  sense amplifiers and macro timing arcs are not formally verified.
- **Equivalence between the Lean model and the RTL beyond the listed checks.**
  Because no machine-checked front-end translates Verilog into Lean 4, any
  divergence between `formal/lean/*.lean` and `rtl/*.v` outside the 65,536-word
  timing table, 256-word Boot ROM, 50 RTL Z3 checks, 27 ABC PDR checks and 21
  mutants is not ruled out by the Lean proofs.
- **Whole-program data-independent run time or protocol-firmware correctness.**
  Conditional branches (`BZ`, `BNZ`) can select different instruction paths
  depending on flags, and formal proofs here cover the CPU, serial loader, Boot
  ROM, P1/P2 primitives and 4-engine crossbar rather than protocol compliance of
  individual firmware programs.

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
# Full cold verification: all 116 Lean 4 theorems + RTL Z3 + routed 8x4 gate-level LEC + 23/23 mutants
python3 formal/verify_spine.py

# Quick partial mode (<60 s): skips the Lean 4 rebuild and reports PARTIAL, running RTL Z3,
# 47/47 routed gate-level LEC, 27 ABC PDR assertions, and 20/20 non-Lean mutants
python3 formal/verify_spine.py --quick
```

**Measured run (`2026-12-24`, before Layer 9, clean environment with `PDK_ROOT` unset):**
18-core Apple M5 Max (48 GB RAM, macOS), `Python 3.15.3`, `Lean 4.37.1`,
`Yosys 0.72+post`, `ABC 1.01`, `Z3 5.5.0` (`rIC3` not installed, skipped).
Full cold run: **`28.97 s`** (`PASS`, Stage 5 directly against
`verification/records/librelane-gds-signoff-check/artifacts/20261212-021600-420f513/reference-asrouted.v`).
Quick partial run (`--quick`): **`28.21 s`** (`RESULT: PARTIAL (Lean rebuild skipped)`).
*(On a 4-core Linux worker where cold Lean compilation takes ~292 s of a ~298 s
run, `--quick` avoids the 5-minute Lean rebuild while keeping every RTL and
routed-netlist check under a minute.)*
