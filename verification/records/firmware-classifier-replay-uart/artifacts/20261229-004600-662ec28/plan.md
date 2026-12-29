# Frozen Evaluation Plan — Zero-Loss UART Replay (`classifier_replay.hex`)

Frozen **prior** to executing the one-shot unseen-seed graded exam, per Squad room specification `#190`–`#192` (Condition 4).

## 1. Frozen System Under Test

- **RTL (`tt_um_2amlogic_protocol_emulator`, unmodified DR 0037 5-SRAM top)**:
  - Engine 0 (`u_core` + `u_prog_mem`): `firmware/build/classifier_replay.hex` (`1,022` words across 4 × 256-word pages: `handoff = 256`, `uart_scan = 256`, `uart_solve = 216`, `uart_stream = 254`).
  - Engine 1 (`u_eng1` + `u_eng1_pm`): unmodified `firmware/build/edge_capture.hex` (`55` words).
  - Engine 2 (`u_eng2` + `u_eng2_pm`): unmodified `firmware/build/classifier_measure.hex` (`242` words).
  - Engine 3 (`u_eng3` + `u_eng3_pm`): unmodified `firmware/build/classifier_decide.hex` (`255` words).
- **Clock**: `50 MHz` (`20 ns` period).

## 2. Frozen Pin & Outcome Contract

- **`UIO` silence**: `uio_oe == 0x00` and `uio_out == 0x00` on every clock cycle after reset release (`uio_violations == 0` required).
- **`UO_OUT[7:5]` verdict code**:
  - `0` (`0x00`): deciding
  - `1` (`0x20`): `LOST` / `'unsure'` (followed by 1 reason byte: `0x01` buffer lap, `0x02` handoff race, `0x03` framing / stop-bit / non-idle start violation, `0x04` ambiguous baud `'unsure'`)
  - `2` (`0x40`): `UART` (followed by recovered message bytes from byte `#0` through the final transmitted byte)
  - `3` (`0x60`): `WS2812`, `4` (`0x80`): `CAN`, `5` (`0xA0`): `I2C`, `6` (`0xC0`): `SPI`, `7` (`0xE0`): `UNKNOWN`
- **Byte nibble strobe**: Rising edge of `UO_OUT[4]` clocks `UO_OUT[3:0]` (low nibble first, high nibble second).

## 3. Frozen Unseen-Seed Exam Parameters & Acceptance Criteria

- **Command**:
  ```bash
  python3 verification/classifier/replay_uart_exam.py \
    --seed uart-replay-exam-v1 \
    --count 400 \
    --out verification/records/firmware-classifier-replay-uart/artifacts/20261229-004600-662ec28
  ```
- **Dataset composition (`--count 400`, deterministic PRNG seeded with `"uart-replay-exam-v1"`, never evaluated during firmware development)**:
  - `400` unseen uncut (`cut_p = 0.0`) 8N1/8N2 UART signals: `60%` (`240`) drawn from `generate.TEST` and `40%` (`160`) drawn from `independent_source.traffic("uart", ...)` (`divisor` / `fractional_brg`), with full `channel.finish` test impairments (transmitter baud tolerance, edge jitter, wire routing across `UIO_IN[7:4]`, glitches) and uniformly randomized 256-phase start warmup (`200 .. 455` cycles) and edge start offset (`1 .. 31` cycles).
  - Non-UART forwarding (`CAN -> 4`, `I2C -> 5`, `SPI -> 6`, `WS2812 -> 3`), Condition-3 no-`1T`-pulse payloads (`70` cases across `1,200 .. 460,800` baud), self-aliasing `'unsure'` (`50` cases -> `LOST 0x04`), buffer lap (`LOST 0x01`), framing/non-idle start (`LOST 0x03`), and the `44,544`-run (`256` phases × `87` 1-clock offsets × `2` modes) handoff-race sweep (`handoff_sweep.json`) are evaluated alongside this one-shot unseen-seed exam.
- **Mandatory Acceptance Gates**:
  1. **Zero silent wrong bytes (`silent_wrong_count == 0`, mandatory hard gate)**: Across all `400` unseen UART traces, no trace with `UO_OUT[7:5] == 2` (`UART`) may emit a byte sequence differing from ground truth, and no trace with `UO_OUT[7:5] == 1` (`LOST`) may emit a prefix differing from the ground-truth prefix prior to the final `LOST` reason byte.
  2. **Zero `UIO` drive violations (`uio_violations == 0`, mandatory hard gate)**.
  3. **Statistical reporting**: Report exact counts, 95% two-sided Wilson confidence intervals on full zero-loss recovery and on silent-error rate, `LOST` reason breakdown (`0x01..0x04`), unmodified upstream non-UART classification share, and `t_name`-to-first-byte / `t_name`-to-last-byte latency spread (`min`, `p50`, `p95`, `max` in both `µs` and bit times).
