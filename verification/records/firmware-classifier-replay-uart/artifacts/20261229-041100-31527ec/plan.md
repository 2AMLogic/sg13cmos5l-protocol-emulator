# Frozen Evaluation Plan — Zero-Loss UART Replay (`classifier_replay.hex`, S.5 Ring-Wrap Superseding Exam)

Frozen **prior** to executing the two one-shot unseen-seed graded exams (`mixture_uart` and `steady_uart`), per Squad room specification `#190`–`#192`, `#380`, `#387`, `#390`, `#400`, `#409`, `#427`, and `#439`. Supersedes `20261229-033800-21aea37` after fixing `pe_chk` in `firmware/asm/replay/uart_scan.asm` to check relative ring-page distance `(BUF_WHI - BUF_RHI) & 3 == 3` across arbitrary 512-edge shared-buffer wraps.

## 1. Frozen System Under Test & Scope

- **Git revision under test**: `31527ec06cfbfd348c3e7b4d39273724a32cb28c` (rebased onto `feature/memory-expansion` `c4bf56353`).
- **RTL (`tt_um_2amlogic_protocol_emulator`, unmodified DR 0037 5-SRAM top)**:
  - Engine 0 (`u_core` + `u_prog_mem`): `firmware/build/classifier_replay.hex` (`1,021` words across 4 × 256-word pages: `handoff = 255`, `uart_scan = 256`, `uart_solve = 210`, `uart_stream = 253`).
  - Engine 1 (`u_eng1` + `u_eng1_pm`): unmodified `firmware/build/edge_capture.hex` (`55` words).
  - Engine 2 (`u_eng2` + `u_eng2_pm`): unmodified `firmware/build/classifier_measure.hex` (`242` words).
  - Engine 3 (`u_eng3` + `u_eng3_pm`): unmodified v3 `firmware/build/classifier_decide.hex` (`255` words).
- **Clock**: `50 MHz` (`20 ns` period).
- **Frame-integrity & throughput scope**:
  - Zero-silent-wrong-byte recovery is scoped explicitly to **undamaged 8N1/8N2 UART frames** (narrow `< 16`-cycle wire glitches are filtered by `glitch_rare`, whereas wide mid-bit wire glitches `>= 15` cycles — e.g. `15..40` cycles — can mimic valid data bits in parity-less 8N1 and produce wrong decoded bytes).
  - Post-handoff ring drain uses a modulo-4 quadrant-lead guard `(BUF_WHI - BUF_RHI) & 3 == 3` (`257 .. 384` unread edges pending): at `<= 230,400` baud Engine 0 drains faster than wire arrival across arbitrarily many wraps of the 512-edge shared buffer (`> 1,100` to `~3,000`+ edges verified), while faster `460,800`-baud bursts whose unread backlog reaches `257 .. 384` edges stop safely with an exact byte prefix followed by `LOST 0x01` (never a guarantee of unlimited throughput above Engine 0's per-edge software drain rate).

## 2. Frozen Pin & Outcome Contract

- **`UIO` silence**: `uio_oe == 0x00` and `uio_out == 0x00` on every clock cycle after reset release (`uio_violations == 0` required).
- **`UO_OUT[7:5]` verdict code**:
  - `0` (`0x00`): deciding
  - `1` (`0x20`): `LOST` / `'unsure'` (followed by 1 reason byte after a valid recovered prefix: `0x01` buffer lap, `0x02` handoff race, `0x03` framing / stop-bit / non-idle start violation, `0x04` ambiguous baud `'unsure'`)
  - `2` (`0x40`): `UART` (followed by recovered message bytes from byte `#0` through the final transmitted byte)
  - `3` (`0x60`): `WS2812`, `4` (`0x80`): `CAN`, `5` (`0xA0`): `I2C`, `6` (`0xC0`): `SPI`, `7` (`0xE0`): `UNKNOWN`
- **Byte nibble strobe**: Rising edge of `UO_OUT[4]` clocks `UO_OUT[3:0]` (low nibble first, high nibble second).

## 3. Frozen Unseen-Seed Exam Commands & Acceptance Criteria

1. **Exam A — Standard Mixture Corpus (`N = 400`, unseen seed `"uart-replay-s5-ring-mixture"`, never evaluated during development)**:
   ```bash
   python3 verification/classifier/replay_uart_exam.py \
     --seed uart-replay-s5-ring-mixture \
     --count 400 \
     --out verification/records/firmware-classifier-replay-uart/artifacts/20261229-041100-31527ec
   ```
   Outputs `summary.json` and `answers.jsonl.gz`.

2. **Exam B — Continuous / Gapless Steady UART Corpus (`N = 400`, unseen seed `"uart-replay-s5-ring-steady"`, never evaluated during development)**:
   ```bash
   python3 verification/classifier/replay_uart_exam.py \
     --seed uart-replay-s5-ring-steady \
     --steady \
     --count 400 \
     --out verification/records/firmware-classifier-replay-uart/artifacts/20261229-041100-31527ec
   ```
   Outputs `steady_summary.json` and `steady_answers.jsonl.gz`.

3. **Companion Deterministic Verification Gates**:
   - `--selfcheck`: `70/70` Condition-3 no-`1T`-pulse payloads, `50/50` self-aliasing `2×`-baud `'unsure'` (`LOST 0x04`), `12/12` non-UART forwardings, `64/64` directed `0xFFFF -> 0x0000` 16-bit `CYC` rollover × `>256`-edge 1-clock sweep, `4/4` `1,168`-edge (`180`-byte, `> 2 × 512` ring wraps) multi-baud streams, and `3/3` negative fault controls (including exact prefix verification before `LOST 0x01`).
   - `--sweep-handoff`: `256`-phase × 1-clock live-byte + narrow-glitch handoff race sweep (`handoff_sweep.json`).
   - `klt functional-verification verification/request-firmware-classifier-replay-uart.json`: `5/5` Icarus cocotb RTL tests including `test_reader_keeps_up_across_two_ring_wraps` (`1,168` edges, `180` bytes at `115,200` baud) and overrun prefix verification (`klt-functional-verification.json`, `results_icarus.xml`).

- **Mandatory Hard Gates**:
  1. **`silent_wrong_count == 0`** on **both** unseen-seed graded exams (`Exam A` and `Exam B`), `0` silent wrong bytes across the `256`-phase handoff race sweep, and `0` wrong bytes on `--selfcheck` and `5/5` Icarus cocotb.
  2. **`uio_violations == 0`** across every simulated cycle of every gate.
  3. **Statistical & scope reporting**: Two-sided 95% Wilson confidence intervals, `LOST` reason breakdown (`0x01..0x04`) including explicit clean-signal `LOST 0x04` rate disclosure, damaged-signal (`>= 15`-cycle wide mid-bit glitch) wrong-byte disclosure, ring-guard throughput disclosure, and `t_name -> first/last byte` latency quantiles.
