# Cycle-Verified Structured Protocol DSL (`firmware/tools/proto_dsl.py`)

`firmware/tools/proto_dsl.py` is a Python 3 (standard-library-only) structured
protocol DSL and static cycle-budget compiler that emits human-readable,
commented assembly for the frozen 16-opcode protocol-emulator ISA
([`DR 0017`](../spec/decision-records/0017-submission-isa-freeze.md),
[`docs/submission/architecture.md`](submission/architecture.md)).

It layers above [`firmware/tools/asm.py`](../firmware/tools/asm.py) with **zero
changes** to `rtl/`, `src/`, `firmware/tools/asm.py`, or
[`verification/reference_models/isa.py`](../verification/reference_models/isa.py):
the emitted `.asm` text is assembled by `asm.py` unchanged and verified
cycle-for-cycle against `isa.py` and the independent protocol reference models
(`uart.py`, `spi.py`, `i2c.py`, `dali.py`).

## Quickstart

No third-party packages, simulator, or PDK are required — only `python3`:

```bash
# List built-in parameterized protocol examples (word counts & exact cycle totals):
python3 firmware/tools/proto_dsl.py --list-examples

# Emit human-readable, commented DR 0017 .asm source to stdout (or -o FILE):
python3 firmware/tools/proto_dsl.py --emit uart_tx_dr0030_w1_434c

# Compile and assemble an example through firmware/tools/asm.py (.asm, .hex, .cycles.txt):
python3 firmware/tools/proto_dsl.py --assemble i2c_fast_dr0030_bus --out-dir /tmp/dsl-out

# Verify all built-in examples assemble with 0 warnings and check committed examples for drift:
python3 firmware/tools/proto_dsl.py --verify

# Run the full unit-test, ISS cycle-lockstep, and protocol-oracle suite:
python3 firmware/tools/test_proto_dsl.py
```

Worked example `.asm` and `.hex` outputs live under
[`firmware/examples/dsl/`](../firmware/examples/dsl/). Committed production
evidence images remain in `firmware/asm/` and `firmware/build/` per
[`DR 0003`](../spec/decision-records/0003-firmware-toolchain.md).

---

## Architecture & Compile-Time Guarantees

The compiler builds a typed hierarchical IR (`ProgramBuilder`) before lowering to
linear DR 0017 assembly:

```
Python DSL (ProgramBuilder)
   ├─ 1. Scoped R0..R3 register allocator        ──► RegisterConflictError
   ├─ 2. Cycle-balanced conditionals             ──► BranchImbalanceError / ISAConstraintError
   ├─ 3. Exact-period timed_slot & repeat solver ──► CycleBudgetExceededError
   ├─ 4. CFG DR 0012 pin-preload dominance check ──► PinSafetyError
   ▼
Commented .asm + SlotPrediction metadata
   ▼
firmware/tools/asm.py  ──► .hex + .cycles.txt (0 data-dependent-latency warnings)
```

### 1. Symbolic Register Bindings (`R0..R3`)

The frozen DR 0001 datapath provides four 8-bit general-purpose registers
(`R0..R3`) and no data RAM or stack. `ProgramBuilder` allocates physical slots
deterministically (lowest free index, or pinned via `reg="R2"`) and supports
both lexical `with prog.reg(...)` scopes and explicit `alloc` / `free`:

- **`> 4` overlapping live bindings** raise `RegisterConflictError` naming all
  four live symbolic registers (`R0=..., R1=..., R2=..., R3=...`).
- **Use-after-free** (passing a freed `Reg` handle to any instruction) and
  **double-free** raise `RegisterConflictError`.
- **Raw register clobbers** (passing `"R0"` as a string while a symbolic `Reg`
  owns `R0`) raise `RegisterConflictError`.

### 2. Cycle-Balanced Conditionals (`if_zero`, `if_not_zero`, `if_bit_set`, `if_bit_clear`)

Both taken and untaken `BZ`/`BNZ` retire in `1` clock cycle (`DR 0001`), **but**
an `if / else` diamond has a natural `+1`-cycle asymmetry because the
fall-through (`then_`) arm must execute an unconditional `JMP _end` (`1` cycle)
to skip over `_else`, whereas the branched-to (`else_`) arm falls directly into
`_end`:

- `then_` path latency = `1 (BZ/BNZ untaken) + then_body + then_pad + 1 (JMP _end) = then_body + 2 + then_pad`
- `else_` path latency = `1 (BZ/BNZ taken)   + else_body + else_pad               = else_body + 1 + else_pad`

Even when `then_` and `else_` contain identical instruction counts (for example,
one `LDI` each), the fall-through arm takes `3` cycles while the `else_` arm
takes `2` cycles. `proto_dsl.py` accounts for this exact `+1` join cost:

- Inside a `timed_slot` (or `repeat(..., iter_cycles=...)`), `pad` defaults to
  `True` and automatically pads the shorter arm with minimal `NOP`/`WAIT`
  instructions so both execution paths have identical cycle latency.
- When `pad=False` and the two paths differ, compilation fails with
  `BranchImbalanceError`, reporting both exact path counts (`then_cycles` vs.
  `else_cycles`).
- Both callback style (`then_=lambda: ..., else_=lambda: ...`) and
  context-manager style (`with prog.if_zero() as br: with br.then_(): ...`) are
  supported.
- `if_bit_set(reg, mask, ...)` and `if_bit_clear(reg, mask, ...)` test any bit
  mask non-destructively in `2` cycles (`LDI scratch, mask; AND scratch, reg`)
  without clobbering `reg`.
- **Frozen-ISA `C`-flag rule (`DR 0001` / `DR 0016`)**: no opcode in the frozen
  16-opcode ISA reads the carry/borrow flag `C` (`BZ` and `BNZ` read `Z` only).
  Calling `prog.if_carry(...)` or `prog.if_not_carry(...)` raises
  `ISAConstraintError` directing authors to `if_bit_set` / `if_bit_clear`.

### 3. Exact-Period `timed_slot(cycles=N)` & Multi-`WAIT` Solver

`with prog.timed_slot(cycles=N, name="..."):` sums the exact latencies of all
enclosed instructions and structured sub-blocks from the `DR 0001` / `DR 0012` /
`DR 0015` / `DR 0027` latency table:

| Instruction class | Exact cycles |
|---|---:|
| Base ALU / port I/O / `JMP` / `BZ` / `BNZ` / `NOP` / `HALT` | `1` |
| `WAIT imm8` (`0 <= imm8 <= 255`) | `imm8 + 1` (`1..256`) |
| `WCTL PM_DATA_LO`, `WCTL RUN`, `RCTL PM_DATA_HI` (`DR 0012`) | `2` |
| `WCTL CRC_BYTE` (`DR 0015` P1 byte step) | `9` |
| All other assigned `WCTL` / `RCTL` registers (`DR 0012` / `0015` / `0027`) | `1` |

Given residual `rem = N - body_cycles`:

- `body_cycles > N` (or unstructured labels/jumps inside the slot) raises
  `CycleBudgetExceededError` with a per-statement cycle breakdown.
- `rem == 0`: emits zero padding words.
- `rem == 1`: emits `NOP` (`1` word, `1` cycle).
- `2 <= rem <= 256`: emits `WAIT (rem - 1)` (`1` word, `rem` cycles).
- `rem > 256`: chains `q = rem // 256` copies of `WAIT 255` (`256` cycles each)
  followed by the exact `r = rem % 256` remainder (`NOP` for `r == 1`,
  `WAIT (r - 1)` for `r >= 2`).

Outermost timed slots emit `.cyclesec <name> ... .endcyclesec` directives; nested
inner `timed_slot`s enforce their sub-budgets while suppressing nested
`.cyclesec` directives (which `asm.py` forbids). Note that `asm.py`'s
`.cycles.txt` sums all static words between `.cyclesec` and `.endcyclesec`, while
`CompiledProgram.slot_predictions` records the exact runtime execution latency
proven across balanced branches and `repeat` loops.

### 4. Constant-Trip-Count `repeat(trips=K)` Loops

`with prog.repeat(trips=K, counter=..., one=..., iter_cycles=...):` emits a
deterministic countdown loop (`1 <= K <= 256`; `K == 256` loads `0x00` so the
first 8-bit `SUB 1` wraps to `0xFF` and exits on the 256th pass). Because `BNZ`
takes `1` cycle whether taken (`1..K-1`) or untaken (`K`), every iteration takes
`body_cycles + pad_cycles + 2` cycles, yielding closed-form total latency
`setup_cycles + K * (body_cycles + pad_cycles + 2)` that composes directly
inside `timed_slot`.

### 5. DR 0012 Pin-Direction Safety Check (`PinSafetyError`)

At reset, `uio_out`, `UIO_DIR`, and `UIO_OD` all clear to `0x00` (`DR 0012`).
Enabling push-pull (`WCTL UIO_DIR`) or open-drain (`WCTL UIO_OD`) drivers before
`OUT UIO_OUT` loads the idle bus image drives `0x00` onto the pads for at least
one clock cycle (asserting active-low SPI `CS` or pulling open-drain I²C
`SCL`/`SDA` low in a spurious START glitch).

`ProgramBuilder.compile()` performs a forward control-flow-graph **must-preload**
dataflow analysis from `PC = 0`: every reachable `WCTL UIO_DIR` and
`WCTL UIO_OD` must be dominated on **all** incoming CFG paths by `OUT UIO_OUT`
(if only one arm of a branch preloads `UIO_OUT`, compilation fails with
`PinSafetyError`). Programs that repurpose `UIO_DIR` purely as scratch while
`PIN_UIO_MASK == 0x00` isolates the engine from physical pads (`DR 0027`) can
either execute `WCTL PIN_UIO_MASK` with a known-zero register first or pass
`ProgramBuilder(..., scratch_uio_mask_zero=True)`.

---

## Worked Side-by-Side Example: DSL to DR 0017 Assembly

Below is a single 434-cycle (~115,200-baud at 50 MHz) 8N1 UART start-bit slot
targeting DR 0030's lower-row bus wire `W1 = uio[5]` (`0x20`), showing automatic
DR 0012 preload checking, `+1`-cycle branch balancing, and `> 256`-cycle
multi-`WAIT` residual decomposition:

```python
from proto_dsl import ProgramBuilder

prog = ProgramBuilder("uart_w1_demo")
with prog.reg("payload", init=0x5A) as r_pay, prog.reg("pin", init=0x20) as r_pin:
    prog.out("UIO_OUT", r_pin, comment="TX idles HIGH before UIO_DIR")
    prog.wctl("UIO_DIR", r_pin, comment="DR 0012 push-pull on W1 = uio[5]")

    with prog.timed_slot(cycles=434, name="uart_start_bit"):
        prog.ldi(r_pin, 0x00, comment="START bit low")
        prog.out("UIO_OUT", r_pin, comment="drive START bit")
        prog.if_bit_set(
            r_pay,
            0x01,
            scratch=r_pin,
            then_=lambda: prog.ldi(r_pin, 0x20, comment="D0 = 1"),
            else_=lambda: prog.ldi(r_pin, 0x00, comment="D0 = 0"),
        )
prog.halt()
print(prog.compile().asm_text)
```

Emitted assembly (`18` words, `439` exact run-phase cycles, `0` assembler
warnings):

```asm
; uart_w1_demo.asm — generated by firmware/tools/proto_dsl.py (frozen DR 0017 ISA)
; Static verification: 18 words, 439 exact run-phase execution cycles
        LDI   R0, 0x5A            ; payload (R0) := 0x5a
        LDI   R1, 0x20            ; pin (R1) := 0x20
        OUT   UIO_OUT, R1         ; TX idles HIGH before UIO_DIR
        WCTL  UIO_DIR, R1         ; DR 0012 push-pull on W1 = uio[5]
.cyclesec uart_start_bit ; exact runtime budget = 434 cycle(s)
        LDI   R1, 0x00            ; START bit low
        OUT   UIO_OUT, R1         ; drive START bit
        LDI   R1, 0x01            ; bit-test mask 0x01
        AND   R1, R0              ; test (R0 & 0x01)
        ; --- if_bit_set (balanced 3 cyc) ---
        BZ    _if_bit_set_else_0  ; branch to else arm
        LDI   R1, 0x20            ; D0 = 1
        JMP   _if_bit_set_end_1   ; join after balanced if
_if_bit_set_else_0:
        LDI   R1, 0x00            ; D0 = 0
        NOP                       ; auto-pad else-arm (+1 cyc)
_if_bit_set_end_1:
        WAIT  255                 ; 256 cycles (1/1 of 427-cycle delay) — pad uart_start_bit (7 + 427 = 434 cyc)
        WAIT  170                 ; 171 cycles (completes 427-cycle delay) — pad uart_start_bit (7 + 427 = 434 cyc)
.endcyclesec
        HALT
```

Cycle check inside `uart_start_bit`: `LDI (1) + OUT (1) + LDI (1) + AND (1) +
balanced_if (3) + WAIT 255 (256) + WAIT 170 (171) = 434` cycles on **both**
`D0 = 1` and `D0 = 0`.

---

## Parameterized Protocol Generators & Independent Verification

`proto_dsl.py` ships four parameterized protocol generators supporting both the
single-engine [`DR 0010`](../spec/decision-records/0010-protocol-pin-roles.md)
pin plan and the identify-then-join emulator's lower-row
[`DR 0030`](../spec/decision-records/0030-emulator-pin-map-and-flash-layout.md)
bus pins (`W0..W3 = uio[4..7]`):

| Generator | Protocol & timing schedules verified | Pin targets | Independent oracle in `test_proto_dsl.py` |
|---|---|---|---|
| `build_uart_tx` | Back-to-back 8N1 UART TX (`50`, `300`, `434` cycles/bit) | `dr0010` (`uo_out[0]`), `dr0030` (`W1 = uio[5]`) | `isa.py` + `UioPads` + `reference_models/uart.py` (`UartDecoder(back_to_back=True)`: `0.000%` bit & pitch drift) |
| `build_spi_controller` | Full-duplex SPI controller across Modes `0, 1, 2, 3` (`CPOL`/`CPHA`) with data-edge MOSI launch and `UO_OUT` RX echo | `dr0010` (`uio[0..3]`), `dr0030` (`W0..W3 = uio[4..7]`) | `isa.py` + `spi_board` (`assert_spi_push_pull`) + `reference_models/spi.py` (`check_burst`) + `spi_mosi_timing.py` (`grade_mosi_timing`) |
| `build_i2c_write` | Open-drain I²C controller write in Fast-mode (`400 kHz`, `125` cyc) and Standard-mode (`100 kHz`, `500` cyc, `t_LOW = 258 > 256`) | `dr0010` (`uio[2..3]`), `dr0030` (`W2..W3 = uio[6..7]`) | `isa.py` + `i2c_board` (`assert_i2c_open_drain`) + `reference_models/i2c.py` (`check_transfer`) |
| `build_dali_manchester_tx` | 16-bit IEC 62386-101 DALI Manchester forward frame with balanced data branches inside `timed_slot` (`TE = 40` and `TE = 20,833` cyc) | `dr0010` (`uio[0]`), `dr0030` (`W1 = uio[5]`) | `isa.py` payload-invariance proof across `0x0000`, `0xFFFF`, `0xFE80`, `0xA55A` + `reference_models/dali.py` (`forward_run`, `decode_forward`) |
