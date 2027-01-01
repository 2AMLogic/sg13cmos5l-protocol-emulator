# Frozen Evaluation Plan — Zero-Loss UART Replay (`classifier_replay.hex`, S.5 Superseding Exam)

Frozen **prior** to executing the two one-shot unseen-seed graded exams (`mixture_uart` and `steady_uart`), per Squad room specification `#190`–`#192`, `#380`, `#387`, `#390`, `#400`, and `#409`. Supersedes `20261229-004600-662ec28` against the final board-validated v3 `classifier_decide.hex` and gapless/`>256`-edge/`2^24`-cycle `classifier_replay.hex`.

## 1. Frozen System Under Test & Scope

- **Git revision under test**: `21aea37fabb48b4f6286c5c5c98f0a5faba2083c` (rebased onto `feature/memory-expansion` `c4bf56353`).
- **RTL (`tt_um_2amlogic_protocol_emulator`, unmodified DR 0037 5-SRAM top)**:
  - Engine 0 (`u_core` + `u_prog_mem`): `firmware/build/classifier_replay.hex` (`1,021` words across 4 × 256-word pages: `handoff = 255`, `uart_scan = 256`, `uart_solve = 210`, `uart_stream = 253`).
  - Engine 1 (`u_eng1` + `u_eng1_pm`): unmodified `firmware/build/edge_capture.hex` (`55` words).
  - Engine 2 (`u_eng2` + `u_eng2_pm`): unmodified `firmware/build/classifier_measure.hex` (`242` words).
  - Engine 3 (`u_eng3` + `u_eng3_pm`): unmodified v3 `firmware/build/classifier_decide.hex` (`255` words).
- **Clock**: `50 MHz` (`20 ns` period).
- **Frame-integrity scope**: Scoped explicitly to **undamaged 8N1/8N2 UART frames** (subject to standard `generate.TEST` channel impairments: transmitter baud offset, edge timing jitter, wire permutation/padding across `UIO_IN[7:4]`, and narrow `< 16`-cycle wire glitches; wide mid-bit wire glitches `>= 15` cycles can mimic valid data bits in parity-less 8N1 and are outside parity-less frame-integrity scope).

## 2. Frozen Pin & Outcome Contract

- **`UIO` silence**: `uio_oe == 0x00` and `uio_out == 0x00` on every clock cycle after reset release (`uio_violations == 0` required).
- **`UO_OUT[7:5]` verdict code**:
  - `0` (`0x00`): deciding
  - `1` (`0x20`): `LOST` / `'unsure'` (followed by 1 reason byte after a valid recovered prefix: `0x01` buffer lap, `0x02` handoff race, `0x03` framing / stop-bit / non-idle start violation, `0x04` ambiguous baud `'unsure'`)
  - `2` (`0x40`): `UART` (followed by recovered message bytes from byte `#0` through the final transmitted byte)
  - `3` (`0x60`): `WS2812`, `4` (`0x80`): `CAN`, `5` (`0xA0`): `I2C`, `6` (`0xC0`): `SPI`, `7` (`0xE0`): `UNKNOWN`
- **Byte nibble strobe**: Rising edge of `UO_OUT[4]` clocks `UO_OUT[3:0]` (low nibble first, high nibble second).

## 3. Frozen Unseen-Seed Exam Commands & Acceptance Criteria

1. **Exam A — Standard Mixture Corpus (`N = 400`, unseen seed `"uart-replay-s5-mixture-final"`, never evaluated during development)**:
   ```bash
   python3 verification/classifier/replay_uart_exam.py \
     --seed uart-replay-s5-mixture-final \
     --count 400 \
     --out verification/records/firmware-classifier-replay-uart/artifacts/20261229-033800-21aea37
   ```
   Draws `400` uncut (`cut_p = 0.0`) 8N1/8N2 UART signals (`60%` `generate.TEST` + `40%` `independent_source.traffic("uart", ...)`) with `channel.finish` test impairments and uniformly randomized 256-phase start warmup (`200 .. 455` cycles) and start offset (`1 .. 31` cycles). Outputs `summary.json` and `answers.jsonl.gz`.

2. **Exam B — Continuous / Gapless Steady UART Corpus (`N = 400`, unseen seed `"uart-replay-s5-steady-final"`, never evaluated during development)**:
   ```bash
   python3 verification/classifier/replay_uart_exam.py \
     --seed uart-replay-s5-steady-final \
     --steady \
     --count 400 \
     --out verification/records/firmware-classifier-replay-uart/artifacts/20261229-033800-21aea37
   ```
   Draws `400` uncut (`cut_p = 0.0`) 4-to-60-byte continuous/gapless (`0 .. 3` bit pauses or newline-delimited lines across `1,200 .. 460,800` baud, including `>256`-edge bursts and `>2^24`-cycle durations) 8N1/8N2 UART signals from `steady_uart.steady(rng)` with `channel.finish` test impairments and randomized 256-phase warmup/offset. Outputs `steady_summary.json` and `steady_answers.jsonl.gz`.

3. **Companion Deterministic Verification Gates**:
   - `--selfcheck`: `70/70` Condition-3 no-`1T`-pulse payloads, `50/50` self-aliasing `2×`-baud `'unsure'` (`LOST 0x04`), `12/12` non-UART forwardings, `64/64` directed `0xFFFF -> 0x0000` 16-bit `CYC` rollover × `>256`-edge 1-clock sweep, and `3/3` negative fault controls (`0x01`, `0x03`, non-idle start).
   - `--sweep-handoff`: `256`-phase × 1-clock live-byte + narrow-glitch handoff race sweep (`handoff_sweep.json`).
   - `klt functional-verification verification/request-firmware-classifier-replay-uart.json`: `4/4` Icarus cocotb RTL tests (`klt-functional-verification.json`, `results_icarus.xml`).

- **Mandatory Hard Gates**:
  1. **`silent_wrong_count == 0`** on **both** unseen-seed graded exams (`Exam A` and `Exam B`), `0` silent wrong bytes across the `256`-phase handoff race sweep, and `0` wrong bytes on `--selfcheck`.
  2. **`uio_violations == 0`** across every simulated cycle of every gate.
  3. **Statistical reporting**: Two-sided 95% Wilson confidence intervals on full zero-loss recovery and on silent-wrong-byte rate for both exams, `LOST` reason breakdown (`0x01..0x04`), unmodified upstream Engine 3 non-UART share, and `t_name -> first byte` / `t_name -> last byte` latency quantiles (`min`, `median`, `p90`, `max` in `µs` and bit times).
