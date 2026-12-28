# Silicon-to-Host Formal Verification Spine (S.1 7-Layer Core + S.2 DR 0027 4-Engine Concurrency)

Machine-checked formal verification directory for `sg13cmos5l-protocol-emulator` (`tt_um_2amlogic_protocol_emulator`), spanning the **Lean 4 operational specification and protocol-firmware proof spine** (`formal/SpineProofs.lean`, `formal/lean/Layer1..9*.lean` — `167` public theorems across `13` files), **direct RTL unbounded SMT-LIB2 proofs** (`formal/smt/*.smt2` via Yosys + Z3 — `50` checks across `7` suites), **5-SRAM gate-level sequential equivalence** (`yosys` + `yosys-abc dsec` — `58` port bundles / `489` output bits), **independent second-engine IC3/PDR verification** (`rIC3` + `ABC pdr` under `verification/formal/`), and a **28-mutant negative-control kill matrix** (`formal/verify_spine.py`).

For a one-page judge-facing overview (plain-English theorem reading, proof-chain diagram, and explicit scope limits), see [`docs/formal-proofs.md`](../docs/formal-proofs.md). For the complete layer-by-layer technical inventory and SMT proof obligations, see [`docs/formal-verification.md`](../docs/formal-verification.md).

## Directory Layout

| Path | Role |
|---|---|
| `formal/SpineProofs.lean` | Top-level Lean 4 entry point importing all 12 `Layer1..9*` modules (`6` cross-layer hardware theorems `S.1..S.6`) plus `exportSpineData` runtime table exporter (`256` Boot-ROM words + `65,536` `isaWordCycles` entries + four 256-word Ethernet, classifier and supervisor images). |
| `formal/lean/Layer1Isa.lean` | **Layer 1**: Exact 16-opcode ISA semantics (`NOP..HALT`), `4x8` register file, `{Z, C}` flags (`SUB` borrow polarity, `AND/OR/XOR` preserve `C`, `SHF` preserves `Z`), `IN`/`OUT`, `WCTL`/`RCTL` (`0x00..0x19` + unassigned 1-cycle no-op/`0x00`), `HALT` absorbing state (`16` public theorems). |
| `formal/lean/Layer2LatencyLoad.lean` | **Layer 2**: Unbounded relational `no_data_dependent_latency` over full `Mem256 := Fin 256 -> BitVec 16` and arbitrary pin/register traces, plus `4,097`-edge (`1 + 256*16`) serial-load shift-in determinism, mid-word discard, 256-word saturation, and `run_phase` monotonicity (`17` public theorems). |
| `formal/lean/Layer3FetchAhead.lean` | **Layer 3**: DR 0005 `+1` cycle `run_phase` priming (`fetch_valid: false -> true`, `pc = 0`), zero branch bubble on `JMP`/`BZ`/`BNZ`, unbounded bisimulation with ideal 0-wait DR 0001 async-read machine shifted by 1 cycle, and `fetch_rom` monotonicity (`12` public theorems). |
| `formal/lean/Layer4Primitives.lean` | **Layer 4**: DR 0015 `P1` Galois CRC/LFSR algebra (`W`-bit mask invariance, `CRC_BYTE` == 8 `CRC_BIT` steps in MSB-first & reflected LSB-first, GF(2) linearity, all 6 shipped CRC check/residue theorems including `crc16Words (msg ++ [sig]) = 0 <-> sig = crc16Words msg`) and `P2` NRZI bijection, run-length bound, and unbounded bitstream left-inverse `p2UnstuffStream(nrziDecodeStream(p2EncodeStream(bits))) = bits` (`17` public theorems). |
| `formal/lean/Layer5BootRom.lean` | **Layer 5**: Embeds all 232 words of `rtl/protocol_boot_rom.v` (`0x00..0xE7`, `HALT` `0xF000` for `0xE8..0xFF`), proving unique `WCTL RUN` at `0xA7`, `pm_fetch == false` before `WCTL RUN` stall, DR 0013 F8 complement check `(comp ^ count) + 1 == 0 <-> comp == ~count`, and `word255 != 0x0000` + `PM_CRC == 0x0000` guards across `warm_start`, `spi_boot` (`spi_fail -> HALT`), and `run_image` (`10` public theorems). |
| `formal/lean/Layer6CycleTable.lean` | **Layer 6**: Total per-word latency `isaWordCycles : BitVec 16 -> Nat`, tight bounds `1 <= isaWordCycles w <= 256`, `rd`-field invariance, exact `1`/`2`/`9`/`WAIT` characterization, and `.cyclesec` additivity (`6` public theorems). |
| `formal/lean/Layer7OpenDrain.lean` | **Layer 7**: DR 0012 / DR 0020 `UIO_OD` open-drain pad equations, `uio_od[i] = 1 -> uio_out[i] = 0`, `(uio_out & uio_oe & uio_od) == 0`, glitch freedom under arbitrary independent net delays `(d_out, d_oe)`, pre-DR-0020 skew glitch counterexample, reset high-Z safety, and load-CRC `uo_out` mux isolation (`9` public theorems). |
| `formal/lean/Layer8MultiEngine.lean` | **Layer 8 (DR 0027 S.2)**: Zero-touch `protocol_engine_shim.v` inductive lockstep & `PM_DATA_HI` data immunity (`0x921D`), 1-cycle `OP_LDI` substitution for `RCTL Rd, 0x1A..0x1F`, unbounded 4-engine timing & PC non-interference, inductive disjoint pin-ownership crossbar (`PIN_UO_MASK`/`PIN_UIO_MASK`), 4-engine DR 0020 open-drain skew glitch freedom, supervisor privilege isolation, simultaneous mailbox pop+write atomicity, and banked serial-load isolation (`16` public theorems). |
| `formal/lean/Layer9Eth10btImage.lean` | **Layer 9 (Epic #880 Phase 1)**: Committed Ethernet, classifier and supervisor images as padded 256-word Lean tables, generated deterministically by `formal/tools/gen_lean_eth10bt.py` and verified by `gen_lean_eth10bt.py --check` (`npm run lint` + Stage 2b) and runtime `exportSpineData` word-for-word comparison (`2` public theorems). |
| `formal/lean/Layer9FirmwareTiming.lean` | **Layer 9 (Epic #880 Phase 1)**: Complete end-to-end `eth_10bt_p` Manchester frame timing proofs — 39-cycle prologue (`prologue39`), inductive `payload_loop` over all payload tables (`148 + k < 256`, `w[15:8] ≠ 0`, `0x0000` terminator), 198-cycle 32-bit IEEE 802.3 FCS loop (`fcs_all32`), quantified 3-cycle half-bit grid & mandatory mid-bit transition theorem (`eth10btP_frame_manchester_grid_and_midbit`), concrete 67-word `eth_10bt_p.hex` instantiation (`576` bits = `3,456` cycles, `eth10btP_committed_image_frame_theorem`), and Layer 3 synchronous-SRAM + fetch-ahead bridge (`eth10btP_syncSram_frame_bridge`) (`26` public theorems). |
| `formal/lean/Layer9Eth10btComplement.lean` | **Layer 9 (Epic #880 Phase 1)**: Complete `eth_10bt_n` waveform proofs (`n_payload_loop`, `n_fcs_all32` with `CRC_CFG = 0x7F` inversion) + coupled 2-engine `SupervisorState` + synchronous-SRAM + `protocol_engine_shim` + DR 0027 crossbar + DR 0020 pad execution, proving the 16-cycle `WCTL ENG_CTRL` + Engine 1 `+1` priming + `WAIT 4` phase lock (`twoEngine_startup16_phase_lock`) and strict `TD- = !TD+` (`uio_out[0] = !uo_out[0]`, `uio_oe[0] = true`) opposition across all frame-body cycles for all payloads (`eth10bt_two_engine_complementary_all_payloads`) and on committed `(eth_10bt_p.hex, eth_10bt_n.hex)` (`eth10bt_committed_images_complementary_frame`) (`20` public theorems). |
| `formal/lean/Layer9PassiveListen.lean` | **Layer 9 (Epic #880 Phase 1)**: Proves `uio[7:4]` stays high-Z for the committed Slot-1 `classify_rules.hex` image during the supervisor listening window, including arbitrary classifier SRAM writes. The proof follows `supervisor.hex` from pin release through the loader and into the successful post-CRC start. Separate instruction-level invariants assume immutable SRAM code (`10` public theorems). |
| `formal/tools/gen_lean_eth10bt.py` | Deterministic generator (`--write`) and freshness checker (`--check`) translating `eth_10bt_{p,n}.hex`, `classify_rules.hex` and `supervisor.hex` from `firmware/build/` into `formal/lean/Layer9Eth10btImage.lean`. |
| `formal/smt/core_isa_semantics.smt2` | Direct RTL 1-step equivalence & 65,536-word latency proofs on `rtl/protocol_core.v` (`13` unbounded Z3 checks). |
| `formal/smt/core_latency_miter.smt2` | Relational 2-copy self-composition miter on `rtl/protocol_core.v` proving unbounded `no_data_dependent_latency` over arbitrary 256-word programs (`4` unbounded Z3 checks). |
| `formal/smt/program_memory_load.smt2` | Unbounded k-induction on `rtl/protocol_program_memory.v` proving load/run mutual exclusion, `run_phase` monotonicity, commit-on-16th-bit, mid-word discard, 1,024-word saturation, banked `load_en` isolation, and `CRC-16/XMODEM` step identity (`8` unbounded Z3 checks). |
| `formal/smt/p1_p2_primitives.smt2` | Direct RTL proofs on `rtl/protocol_core.v` P1 (`crc_mask`, `CRC_BIT`, `CRC_BYTE` 8-stall step) and P2 (`LINE_PUT` run-length bound, `LINE_STUF`, NRZI + differential `LINE_OUT`) (`6` unbounded Z3 checks). |
| `formal/smt/boot_rom_safety.smt2` | Direct RTL proofs on `rtl/protocol_boot_rom.v` + `rtl/protocol_core.v` proving unique `WCTL RUN` at `0xA7`, `fetch_rom -> pm_fetch == (ctl_stall && stall_run)`, and F8/F1/CRC guard encodings (`5` unbounded Z3 checks). |
| `formal/smt/top_uio_open_drain.smt2` | Direct RTL proofs on `src/tt_um_2amlogic_protocol_emulator.v` proving unconditional open-drain low-only drive, arbitrary 2-state skew glitch freedom, reset high-Z safety, and `uo_out` load-CRC mux isolation (`5` unbounded Z3 checks). |
| `formal/smt/multi_engine_dr0027.smt2` | Direct RTL proofs on the 4-engine `tt_um_2amlogic_protocol_emulator` + `protocol_engine_shim`: 4-shim inductive lockstep, `0x921D` `PM_DATA_HI` read safety, `OP_LDI` `0x1A..0x1F` equivalence, disjoint pin-mask induction, single-core reset equivalence, 4-engine crossbar skew safety, non-supervisor isolation, simultaneous mailbox pop+write atomicity, and 2-copy 4-engine relational timing non-interference miter (`9` unbounded Z3 checks). |
| `formal/verify_spine.py` | Single-command cold verifier auditing all 13 Lean modules (`167` theorems, `#print axioms`, zero `sorry`, zero custom axioms, zero Mathlib), 3-way Boot-ROM match, Stage 2b Layer 9 image and generator freshness check, 4-way 65,536-word cycle-table + 56 `.cycles.txt` match, 50 RTL Z3 checks, 58 5-SRAM gate-level sequential equivalence assertions against the committed 8×4 post-route `reference-asrouted.v` (auto-fetching SHA-256-verified `sg13cmos5l_stdcell.v` at pinned `IHP-Open-PDK e73adb404573…` when no local PDK is installed), `#529` second-engine `ABC pdr` (+ optional `rIC3`) & 16,385-edge serial-load checks, 28/28 synthetic mutant kills (including 5 `lean_proof` Layer 9 timing/polarity/passive-listen mutants killed at their expected Lean proof obligations after rebuilding affected imports), and `--quick` (partial mode skipping the Lean rebuild). |

## Quick Reproduction

```bash
# Full Formal Spine (167 Lean theorems) + 5-SRAM Routed Gate-Level LEC + PDR + 28/28 Mutant Sweep
# (fetches & SHA-256-verifies pinned sg13cmos5l_stdcell.v into $TMPDIR if no local PDK is installed)
python3 formal/verify_spine.py

# PARTIAL check (~3 min on a 16-thread Linux worker): skip the Lean 4 kernel rebuild, run all RTL/GL/PDR & 20 non-Lean mutant checks
python3 formal/verify_spine.py --quick

# Point gate-level sequential equivalence directly at a specific post-route 4-engine netlist
python3 formal/verify_spine.py --gl-netlist path/to/reference-asrouted.v

# List all 28 negative-control synthetic faults
python3 formal/verify_spine.py --list-faults

# Inject a single synthetic fault (exits non-zero rc=2 when killed by the formal spine)
python3 formal/verify_spine.py --inject-fault crossbar_skip_steal_clear
python3 formal/verify_spine.py --inject-fault eth_10bt_p_halfbit_off_by_one
python3 formal/verify_spine.py --inject-fault eth_10bt_align_wait_off_by_one

# Run verifier self-tests
python3 scripts/test_verify_spine.py -v
```
