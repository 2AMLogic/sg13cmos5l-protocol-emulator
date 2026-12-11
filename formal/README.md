# S.1 7-Layer Silicon-to-Host Formal Verification Spine

Machine-checked formal verification directory for `sg13cmos5l-protocol-emulator` (`tt_um_2amlogic_protocol_emulator`), spanning the **Lean 4 operational specification and proof spine** (`formal/SpineProofs.lean`, `formal/lean/*.lean`), **direct RTL unbounded SMT-LIB2 proofs** (`formal/smt/*.smt2` via Yosys + Z3), **post-route gate-level sequential equivalence** (`yosys` + `yosys-abc scorr; pdr -a`), **independent second-engine IC3/PDR verification** (`rIC3` + `ABC pdr` under `verification/formal/`), and a **17-mutant negative-control kill matrix** (`formal/verify_spine.py`).

For the complete technical architecture, theorem inventory, SMT proof obligations, and reproduction instructions, see [`docs/formal-verification.md`](../docs/formal-verification.md).

## Directory Layout

| Path | Role |
|---|---|
| `formal/SpineProofs.lean` | Top-level Lean 4 entry point composing all 7 layers (`5` cross-layer theorems `S.1..S.5`) plus `exportSpineData` runtime table exporter (`256` Boot-ROM words + `65,536` `isaWordCycles` entries). |
| `formal/lean/Layer1Isa.lean` | **Layer 1**: Exact 16-opcode ISA semantics (`NOP..HALT`), `4x8` register file, `{Z, C}` flags (`SUB` borrow polarity, `AND/OR/XOR` preserve `C`, `SHF` preserves `Z`), `IN`/`OUT`, `WCTL`/`RCTL` (`0x00..0x19` + unassigned 1-cycle no-op/`0x00`), `HALT` absorbing state (`16` public theorems). |
| `formal/lean/Layer2LatencyLoad.lean` | **Layer 2**: Unbounded relational `no_data_dependent_latency` over full `Mem256 := Fin 256 -> BitVec 16` and arbitrary pin/register traces, plus `4,097`-edge (`1 + 256*16`) serial-load shift-in determinism, mid-word discard, 256-word saturation, and `run_phase` monotonicity (`17` public theorems). |
| `formal/lean/Layer3FetchAhead.lean` | **Layer 3**: DR 0005 `+1` cycle `run_phase` priming (`fetch_valid: false -> true`, `pc = 0`), zero branch bubble on `JMP`/`BZ`/`BNZ`, unbounded bisimulation with ideal 0-wait DR 0001 async-read machine shifted by 1 cycle, and `fetch_rom` monotonicity (`12` public theorems). |
| `formal/lean/Layer4Primitives.lean` | **Layer 4**: DR 0015 `P1` Galois CRC/LFSR algebra (`W`-bit mask invariance, `CRC_BYTE` == 8 `CRC_BIT` steps in MSB-first & reflected LSB-first, GF(2) linearity, all 6 shipped CRC check/residue theorems including `crc16Words (msg ++ [sig]) = 0 <-> sig = crc16Words msg`) and `P2` NRZI bijection, run-length bound, and unbounded bitstream left-inverse `p2UnstuffStream(nrziDecodeStream(p2EncodeStream(bits))) = bits` (`17` public theorems). |
| `formal/lean/Layer5BootRom.lean` | **Layer 5**: Embeds all 232 words of `rtl/protocol_boot_rom.v` (`0x00..0xE7`, `HALT` `0xF000` for `0xE8..0xFF`), proving unique `WCTL RUN` at `0xA7`, `pm_fetch == false` before `WCTL RUN` stall, DR 0013 F8 complement check `(comp ^ count) + 1 == 0 <-> comp == ~count`, and `word255 != 0x0000` + `PM_CRC == 0x0000` guards across `warm_start`, `spi_boot` (`spi_fail -> HALT`), and `run_image` (`10` public theorems). |
| `formal/lean/Layer6CycleTable.lean` | **Layer 6**: Total per-word latency `isaWordCycles : BitVec 16 -> Nat`, tight bounds `1 <= isaWordCycles w <= 256`, `rd`-field invariance, exact `1`/`2`/`9`/`WAIT` characterization, and `.cyclesec` additivity (`6` public theorems). |
| `formal/lean/Layer7OpenDrain.lean` | **Layer 7**: DR 0012 / DR 0020 `UIO_OD` open-drain pad equations, `uio_od[i] = 1 -> uio_out[i] = 0`, `(uio_out & uio_oe & uio_od) == 0`, glitch freedom under arbitrary independent net delays `(d_out, d_oe)`, pre-DR-0020 skew glitch counterexample, reset high-Z safety, and load-CRC `uo_out` mux isolation (`9` public theorems). |
| `formal/smt/core_isa_semantics.smt2` | Direct RTL 1-step equivalence & 65,536-word latency proofs on `rtl/protocol_core.v` (`13` unbounded Z3 checks). |
| `formal/smt/core_latency_miter.smt2` | Relational 2-copy self-composition miter on `rtl/protocol_core.v` proving unbounded `no_data_dependent_latency` over arbitrary 256-word programs (`4` unbounded Z3 checks). |
| `formal/smt/program_memory_load.smt2` | Unbounded k-induction on `rtl/protocol_program_memory.v` proving load/run mutual exclusion, `run_phase` monotonicity, commit-on-16th-bit, mid-word discard, 256-word saturation, and `CRC-16/XMODEM` step identity (`7` unbounded Z3 checks). |
| `formal/smt/p1_p2_primitives.smt2` | Direct RTL proofs on `rtl/protocol_core.v` P1 (`crc_mask`, `CRC_BIT`, `CRC_BYTE` 8-stall step) and P2 (`LINE_PUT` run-length bound, `LINE_STUF`, NRZI + differential `LINE_OUT`) (`6` unbounded Z3 checks). |
| `formal/smt/boot_rom_safety.smt2` | Direct RTL proofs on `rtl/protocol_boot_rom.v` + `rtl/protocol_core.v` proving unique `WCTL RUN` at `0xA7`, `fetch_rom -> pm_fetch == (ctl_stall && stall_run)`, and F8/F1/CRC guard encodings (`5` unbounded Z3 checks). |
| `formal/smt/top_uio_open_drain.smt2` | Direct RTL proofs on `src/tt_um_2amlogic_protocol_emulator.v` proving unconditional open-drain low-only drive, arbitrary 2-state skew glitch freedom, reset high-Z safety, and `uo_out` load-CRC mux isolation (`5` unbounded Z3 checks). |
| `formal/verify_spine.py` | Single-command cold verifier auditing Lean proofs (`#print axioms`, zero `sorry`, zero custom axioms, zero Mathlib), 3-way Boot-ROM match, 4-way 65,536-word cycle-table + 33 `.cycles.txt` match, 40 RTL Z3 checks, 14 post-route gate-level sequential equivalence assertions, `#529` second-engine IC3/PDR + 4,097-edge serial-load checks, and 17/17 synthetic mutant kills. |

## Quick Reproduction

```bash
# Full 7-Layer Formal Spine + Gate-Level LEC + Second-Engine IC3 + 17/17 Mutant Sweep
python3 formal/verify_spine.py

# Point gate-level sequential equivalence at the committed 8x4 buffered-A_DOUT post-route netlist
python3 formal/verify_spine.py --gl-netlist verification/records/post-layout-sdf-regression/artifacts/20261211-204000-8902fe6/tt_um_2amlogic_protocol_emulator.v

# List all 17 negative-control synthetic faults
python3 formal/verify_spine.py --list-faults

# Inject a single synthetic fault (exits non-zero rc=2 when killed by the formal spine)
python3 formal/verify_spine.py --inject-fault wait_early_out_on_ui_in

# Run verifier self-tests
python3 scripts/test_verify_spine.py -v
```
