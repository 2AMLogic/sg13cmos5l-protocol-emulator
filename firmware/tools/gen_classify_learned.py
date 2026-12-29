#!/usr/bin/env python3
"""Generator for `firmware/asm/classify_learned.asm` (issue #868, epic #862
phase 2: learned protocol classifier small enough for one engine).

Reads the committed quantised ternary score table (`score_table_firmware`) from
`verification/classifier/learned.json` and emits the 243-word passive unknown-bus
classifier firmware for Engine 1 on DR 0030's pin map:

    python3 firmware/tools/gen_classify_learned.py            # (re)write .asm
    python3 firmware/tools/gen_classify_learned.py --check    # exit 1 on drift

`generate(spec=None)` also accepts an explicit `score_table_firmware` dict so
unit tests and the RTL cocotb bench can build perturbed-weight negative
controls in memory without touching `firmware/`.

Architecture (243 program words + 13 in-SRAM capture slots = 256 words):
  * Words `0..27`: `JMP init` (word 0), 6 initial class scores `64 + bias[c]`
    at `PM[1..6]` ordered `(uart, ws2812, can, i2c, spi, unknown)` so
    post-read `PM_ADDR` (`2..7`) aligns directly with DR 0030's flash slot
    verdict bytes (`uart=0x02`, `can=0x04`, `i2c=0x05`, `spi=0x06`, plus `3 ->
    0x80` for `ws2812` and `7 -> 0xC0` for `unknown`), and 21 packed ternary
    column words at `PM[7..27]`, one `LDI Rd, imm8` instruction per column
    holding all five named-class weights `u_c = w_c + 1 in {0, 1, 2}`
    (`unknown` weights and bias are pinned to 0 during training).
  * `init` + `poll_loop` + `on_wrap` + `on_change`: targets Engine 0's mailbox
    (`WCTL MBOX_STATUS, 0`), samples `UIO_IN` masked with `0xF0` (`W0..W3`,
    `uio[7:4]`, never touching `UIO_DIR`, `UIO_OD`, or `UIO_OUT`), polls quiet
    intervals at 7 cycles/poll (140 ns at 50 MHz) with a ~4.6 ms pre-first-edge
    budget and a 573.4 us post-edge end-of-burst timeout, and captures up to 13
    consecutive `(new_pins[7:4] | hi_code[3:0], poll_lo[7:0])` words into
    `PM[243..255]` with 14 cycles between consecutive `IN` samples (280 ns,
    following NRZ bit streams down to 14 cycles/bit).
  * `ev_loop` + `col_loop` + `cls_loop` + `lead_loop`: decodes each captured
    change into 3 active columns (14 half-octave/octave width buckets `0..13`,
    4 cumulative active-wire counts `14..17`, and 3 bucket-delta classes
    `18..20`), updates `PM[1..5]`, and from `min_events = 4` onward commits as
    soon as a named protocol leads the runner-up (including `unknown = 64`) by
    `margin`, posting the canonical non-zero verdict byte via `WCTL MBOX_DATA`,
    mirroring it on `OUT UO_OUT`, and executing `HALT`.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEIGHTS_JSON = ROOT / "verification" / "classifier" / "learned.json"
OUT_ASM = ROOT / "firmware" / "asm" / "classify_learned.asm"

# Order of classes in `learned.json` (`models.CLASSES`):
#   0: uart, 1: can, 2: i2c, 3: spi, 4: ws2812, 5: unknown
# Order in `PM[1..6]` so post-read `PM_ADDR` equals DR 0030 slot byte (except 3 -> 0x80):
FW_KNOWN_ORDER = (0, 4, 1, 2, 3)
UNKNOWN_INDEX = 5
SCORE_BIAS = 64
PM_SCORES = 1
PM_SCORES_KNOWN_END = 6
PM_SCORES_ALL_END = 7
TABLE_BASE = 7
N_WB = 14
N_ACTIVE = 4
N_DELTA = 3
N_COLS = N_WB + N_ACTIVE + N_DELTA
PRE_WRAPS = 120


def pack_column_word(weights, col: int) -> tuple[int, int]:
    """Pack 5 ternary weights `{-1, 0, +1}` for `col` into `(rd, imm8)` of a
    valid `LDI Rd, imm8` instruction (`u_c = w_c + 1 in {0, 1, 2}`)."""
    us = []
    for cls_idx in FW_KNOWN_ORDER:
        w = int(weights[cls_idx][col])
        if w not in (-1, 0, 1):
            raise ValueError(f"weight[{cls_idx}][{col}] = {w} outside ternary {{-1, 0, +1}}")
        us.append(w + 1)
    if int(weights[UNKNOWN_INDEX][col]) != 0:
        raise ValueError(f"unknown weight[{col}] must be 0, got {weights[UNKNOWN_INDEX][col]}")
    imm8 = us[0] | (us[1] << 2) | (us[2] << 4) | (us[3] << 6)
    return us[4], imm8


def generate(spec: dict | None = None) -> str:
    """Render `classify_learned.asm` deterministically from `spec` (defaulting
    to `score_table_firmware` in `verification/classifier/learned.json`)."""
    if spec is None:
        doc = json.loads(WEIGHTS_JSON.read_text(encoding="utf-8"))
        spec = doc["score_table_firmware"]

    if spec["shape"] != "firmware" or spec["columns"] != N_COLS:
        raise ValueError(f"unexpected firmware spec shape/columns: {spec['shape']}/{spec['columns']}")
    weights = spec["weights"]
    bias = spec["bias"]
    if int(bias[UNKNOWN_INDEX]) != 0:
        raise ValueError(f"unknown bias must be 0, got {bias[UNKNOWN_INDEX]}")

    cap_base = int(spec["cap_base"])
    min_events = int(spec["min_events"])
    margin = int(spec["margin"])
    scale = spec["scale"]
    act_start = (0x80 | N_WB) - 1
    del_base = N_WB + N_ACTIVE

    lines = [
        "; classify_learned.asm -- Engine 1 learned protocol classifier (issue #868,",
        "; epic #862 phase 2; DR 0027 / DR 0030 passive unknown-bus listener).",
        ";",
        "; GENERATED FILE -- DO NOT EDIT BY HAND.",
        "; Re-generate from `verification/classifier/learned.json` via:",
        ";   python3 firmware/tools/gen_classify_learned.py",
        "; Verified in CI by `python3 firmware/tools/check_firmware.py`.",
        f"; Quantised model: `score-table-firmware` (scale={scale}, margin={margin},",
        f"; min_events={min_events}, max_events={256 - cap_base}, cap_base={cap_base}).",
        ";",
        "; Pin & mailbox contract (DR 0030, shared with `supervisor.asm` #866 & #867):",
        ";   * Passively samples `UIO_IN` masked with `0xF0` (`uio[7:4]` = W0..W3).",
        ";   * Never writes `UIO_DIR`, `UIO_OD`, or `UIO_OUT` (`uio_oe[7:4] == 0`).",
        ";   * Sets `WCTL MBOX_STATUS, 0` at startup so `WCTL MBOX_DATA` targets",
        ";     Engine 0 (DR 0027 resets Engine 1's mailbox destination to Engine 2).",
        ";   * Posts non-zero verdict byte (`uart=0x02`, `can=0x04`, `i2c=0x05`,",
        ";     `spi=0x06`, `ws2812=0x80`, `unknown=0xC0`) to `MBOX_DATA`, mirrors it",
        ";     to `UO_OUT` (gated to 0 on Engine 1 when `PIN_UO_MASK = 0x00`), and HALTs.",
        "",
        "        JMP   init",
    ]
    for cls_idx in FW_KNOWN_ORDER:
        b = int(bias[cls_idx])
        if abs(b) > 1:
            raise ValueError(f"bias[{cls_idx}] = {b} outside {{-1, 0, +1}}")
        lines.append(f"        LDI   R0, {SCORE_BIAS + b}")
    lines.append(f"        LDI   R0, {SCORE_BIAS}")

    for col in range(N_COLS):
        rd, imm8 = pack_column_word(weights, col)
        lines.append(f"        LDI   R{rd}, 0x{imm8:02X}")

    lines += [
        "init:",
        "        LDI   R0, 0x1F",
        "        WCTL  CRC_CFG, R0",
        f"        LDI   R0, {cap_base}",
        "        WCTL  PM_ADDR, R0",
        "        WCTL  CRC_POLY, R0",
        "        LDI   R0, 0x00",
        "        WCTL  MBOX_STATUS, R0",
        f"        LDI   R2, {PRE_WRAPS}",
        "        WCTL  LINE_CFG, R2",
        "        LDI   R2, 1",
        "        LDI   R3, 0xF0",
        "        IN    R1, UIO_IN",
        "        AND   R1, R3",
        "        WCTL  CRC_POLY, R1",
        "        WCTL  CRC_POLY, R0",
        "        LDI   R0, 30",
        "        WCTL  CRC_POLY, R0",
        "poll_loop:",
        "        IN    R0, UIO_IN",
        "        XOR   R0, R1",
        "        AND   R0, R3",
        "        BNZ   on_change",
        "        LDI   R0, 1",
        "        ADD   R2, R0",
        "        BNZ   poll_loop",
        "on_wrap:",
        "        LDI   R0, 0x0F",
        "        AND   R0, R1",
        "        LDI   R2, 15",
        "        SUB   R0, R2",
        "        BZ    at_15",
        "        LDI   R0, 1",
        "        ADD   R1, R0",
        "wrap_cont:",
        "        LDI   R2, 1",
        "        JMP   poll_loop",
        "at_15:",
        "        RCTL  R0, PM_ADDR",
        f"        LDI   R2, {cap_base}",
        "        SUB   R0, R2",
        "        BNZ   score_part",
        "        RCTL  R0, LINE_CFG",
        "        LDI   R2, 1",
        "        SUB   R0, R2",
        "        BZ    emit_unknown",
        "        WCTL  LINE_CFG, R0",
        "        JMP   wrap_cont",
        "on_change:",
        "        XOR   R1, R0",
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R2",
        "        AND   R1, R3",
        "        RCTL  R0, PM_ADDR",
        "        OR    R0, R0",
        "        BZ    ev_loop",
        "        LDI   R2, 2",
        "        JMP   poll_loop",
        "score_part:",
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R1",
        "ev_loop:",
        "        LDI   R0, 0x1F",
        "        WCTL  CRC_CFG, R0",
        "        RCTL  R0, CRC_POLY",
        "        OR    R0, R0",
        "        BZ    emit_unknown",
        "        WCTL  PM_ADDR, R0",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R2, PM_DATA_LO",
        "        RCTL  R3, CRC_POLY",
        "        WCTL  LINE_CFG, R1",
        "        LDI   R0, 0xF0",
        "        AND   R1, R0",
        "        XOR   R3, R1",
        "        BZ    emit_unknown",
        "        RCTL  R0, CRC_POLY",
        "        OR    R3, R0",
        "        RCTL  R0, CRC_POLY",
        "        WCTL  CRC_STATE, R0",
        "        WCTL  CRC_POLY, R1",
        "        WCTL  CRC_POLY, R3",
        "        WCTL  CRC_STATE, R2",
        "        RCTL  R0, PM_ADDR",
        "        WCTL  CRC_POLY, R0",
        f"        LDI   R1, 0x{act_start:02X}",
        "        LDI   R0, 1",
        "act_lp:",
        "        ADD   R1, R0",
        "        MOV   R2, R3",
        "        SUB   R2, R0",
        "        AND   R3, R2",
        "        BNZ   act_lp",
        "        RCTL  R0, CRC_STATE",
        "        WCTL  CRC_STATE, R1",
        "        RCTL  R2, CRC_STATE",
        "        RCTL  R1, CRC_STATE",
        "        RCTL  R0, LINE_CFG",
        "        LDI   R3, 0x0F",
        "        AND   R0, R3",
        "        LDI   R3, 0",
        "        BZ    wb_sh2",
        "        MOV   R2, R0",
        "        LDI   R3, 11",
        "wb_sh2:",
        "        SHF   R2, RIGHT",
        "        SHF   R2, RIGHT",
        "        LDI   R0, 2",
        "        ADD   R2, R0",
        "fp_lp:",
        "        LDI   R0, 0xFC",
        "        AND   R0, R2",
        "        BZ    fp_done",
        "        SHF   R2, RIGHT",
        "        LDI   R0, 2",
        "        ADD   R3, R0",
        "        JMP   fp_lp",
        "fp_done:",
        "        ADD   R3, R2",
        "        LDI   R0, 2",
        "        SUB   R3, R0",
        "        SUB   R1, R3",
        f"        LDI   R2, {del_base}",
        "        BZ    got_del",
        "        LDI   R0, 1",
        "        ADD   R1, R0",
        f"        LDI   R2, {del_base + 1}",
        "        BZ    got_del",
        "        SUB   R1, R0",
        "        SUB   R1, R0",
        "        BZ    got_del",
        f"        LDI   R2, {del_base + 2}",
        "got_del:",
        "        LDI   R0, 0x1F",
        "        WCTL  CRC_CFG, R0",
        "        WCTL  CRC_STATE, R3",
        "        WCTL  CRC_STATE, R2",
        "        RCTL  R0, CRC_STATE",
        "        WCTL  CRC_POLY, R3",
        "        LDI   R0, 0x10",
        "        WCTL  PM_DATA_HI, R0",
        "col_loop:",
        "        RCTL  R0, CRC_STATE",
        "        WCTL  LINE_CFG, R0",
        "        RCTL  R0, LINE_CFG",
        f"        LDI   R1, {TABLE_BASE}",
        "        ADD   R0, R1",
        "        WCTL  PM_ADDR, R0",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R2, PM_DATA_LO",
        "        SHF   R1, LEFT",
        "        SHF   R1, LEFT",
        "        SHF   R1, LEFT",
        "        SHF   R1, LEFT",
        f"        LDI   R3, {PM_SCORES}",
        "cls_loop:",
        "        MOV   R0, R2",
        "        SHF   R2, RIGHT",
        "        SHF   R2, RIGHT",
        "        OR    R2, R1",
        "        LDI   R1, 3",
        "        AND   R0, R1",
        "        WCTL  PM_ADDR, R3",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R1, PM_DATA_LO",
        "        ADD   R1, R0",
        "        LDI   R0, 1",
        "        SUB   R1, R0",
        "        WCTL  PM_ADDR, R3",
        "        WCTL  PM_DATA_LO, R1",
        "        RCTL  R3, PM_ADDR",
        "        LDI   R1, 0",
        f"        LDI   R0, {PM_SCORES_KNOWN_END}",
        "        SUB   R0, R3",
        "        BNZ   cls_loop",
        "        RCTL  R0, LINE_OUT",
        "        LDI   R1, 1",
        "        AND   R0, R1",
        "        BZ    col_loop",
        "        RCTL  R0, CRC_POLY",
        "        RCTL  R2, CRC_POLY",
        f"        LDI   R0, {cap_base + min_events}",
        "        SUB   R2, R0",
        "        LDI   R0, 0x80",
        "        AND   R0, R2",
        "        BNZ   ev_loop",
        "        LDI   R1, 0",
        "        LDI   R2, 0",
        f"        LDI   R0, {PM_SCORES}",
        "        WCTL  PM_ADDR, R0",
        "lead_loop:",
        "        RCTL  R0, PM_DATA_HI",
        "        RCTL  R3, PM_DATA_LO",
        "        SUB   R3, R2",
        "        LDI   R0, 0x80",
        "        AND   R0, R3",
        "        BNZ   lead_next",
        "        ADD   R3, R2",
        "        MOV   R2, R3",
        "        SUB   R3, R1",
        "        BZ    lead_next",
        "        LDI   R0, 0x80",
        "        AND   R0, R3",
        "        BNZ   lead_next",
        "        MOV   R2, R1",
        "        ADD   R1, R3",
        "        RCTL  R0, PM_ADDR",
        "        WCTL  LINE_CFG, R0",
        "lead_next:",
        "        RCTL  R0, PM_ADDR",
        f"        LDI   R3, {PM_SCORES_ALL_END}",
        "        SUB   R0, R3",
        "        BNZ   lead_loop",
        "        RCTL  R0, LINE_CFG",
        f"        LDI   R3, {PM_SCORES_ALL_END}",
        "        SUB   R3, R0",
        "        BZ    ev_loop",
        "        SUB   R1, R2",
        f"        LDI   R3, {margin}",
        "        SUB   R1, R3",
        "        LDI   R3, 0x80",
        "        AND   R3, R1",
        "        BNZ   ev_loop",
        "        LDI   R1, 3",
        "        SUB   R1, R0",
        "        BNZ   emit_r0",
        "        LDI   R0, 0x80",
        "        JMP   emit_r0",
        "emit_unknown:",
        "        LDI   R0, 0xC0",
        "emit_r0:",
        "        WCTL  MBOX_DATA, R0",
        "        OUT   UO_OUT, R0",
        "        HALT",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="verify firmware/asm/classify_learned.asm matches learned.json")
    ap.add_argument("--out", type=Path, default=OUT_ASM,
                    help="output .asm path (default: firmware/asm/classify_learned.asm)")
    args = ap.parse_args(argv)
    expected = generate()
    if args.check:
        if not args.out.is_file():
            print(f"gen_classify_learned: missing {args.out}", file=sys.stderr)
            return 1
        actual = args.out.read_text(encoding="utf-8")
        if actual != expected:
            print(f"gen_classify_learned: {args.out} differs from {WEIGHTS_JSON}; "
                  "re-run firmware/tools/gen_classify_learned.py", file=sys.stderr)
            return 1
        return 0
    args.out.write_text(expected, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
