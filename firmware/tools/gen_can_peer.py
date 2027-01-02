#!/usr/bin/env python3
"""Generator for `firmware/asm/can_peer.asm` and `firmware/asm/can_sender.asm`
(issue #885, epic #862 phase 1): classic CAN 2.0A (11-bit standard identifier)
conversation pair on DR 0030's bus-row pins (`CAN_TXD = uio[5]` = W1,
`CAN_RXD = uio[6]` = W2), running on the frozen DR 0017 ISA with zero RTL or
ISA changes.

    python3 firmware/tools/gen_can_peer.py            # (re)write both .asm files
    python3 firmware/tools/gen_can_peer.py --check    # exit 1 on drift

`generate_peer(...)` and `generate_sender(...)` also expose keyword parameters
(`crc_poly`, `reply_delta`, `bit_cycles`) used in memory by
`firmware/tools/test_gen_can_peer.py` and `verification/test_firmware_can_peer.py`
to construct negative-control mutants without hand-editing assembly.

The passive=True peer for classifier loads (#891) keeps W1 released until
a matching request passes the header, stuff, CRC and delimiter checks.
The default output retains the original #885 idle-drive timing.

Conversation contract (DR 0030 section 3, `on: "can"`):
  - Pins: `CAN_TXD = uio[5]` (W1, mask `0x20`, push-pull `UIO_DIR = 0x20`,
    `UIO_OD = 0x00`; recessive HIGH `0x20` written to `UIO_OUT` BEFORE
    `WCTL UIO_DIR, 0x20`), `CAN_RXD = uio[6]` (W2, mask `0x40`, input).
    `UIO_DIR` is never used as scratch; runtime scratch lives in `PM_ADDR`,
    `PM_DATA_HI`, and high program-memory words `0xF9..0xFF` (DR 0012).
  - Bit rate: `BIT = 400` core cycles per bit (`125 kbit/s` arithmetic at the
    target 50 MHz clock), sample point at offset `SP = 300` cycles (`75%`).
  - Request (`can_sender` -> `can_peer`): CAN 2.0A standard data frame,
    `REQ_ID = 0x321`, `RTR = 0`, `IDE = 0`, `r0 = 0`, `DLC = 1`, payload `[v]`,
    CRC-15 (`0x4599`, seed `0`, DR 0015 P1) + `N = 5` equal-bit stuffing
    (DR 0015 P2 `LINE_CFG = 0xD8`).
  - Reply (`can_peer` -> `can_sender`): CAN 2.0A standard data frame,
    `REP_ID = 0x322`, `RTR = 0`, `IDE = 0`, `r0 = 0`, `DLC = 1`,
    payload `[(v + 1) & 0xFF]`.
  - Idle-bus gating & recovery: `can_peer` never transmits first; at startup
    and after any stuff, CRC-15, CRC-delimiter, arbitration, or missing-ACK
    fault, it requires `12` consecutive recessive bit times (`4,800` cycles >=
    `11` bit times, sampled `20` times per bit) before arming SOF detection.
    `can_sender` bounds its reply-SOF wait to `5,000` cycles (`12.5` bit times),
    pulses `uo_out[1]` (`0x02`) on each verified exchange (advancing
    `v <- (v + 1) & 0xFF`), and pulses `uo_out[0]` (`0x01`) on any failed
    exchange (retrying the same `v` after the idle window).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_PEER = ROOT / "firmware" / "asm" / "can_peer.asm"
OUT_SENDER = ROOT / "firmware" / "asm" / "can_sender.asm"

# ---------------------------------------------------------------- constants
BIT = 400
SP = 300

REQ_ID = 0x321
REP_ID = 0x322
DLC = 1
FIRST_VALUE = 0xFE  # exercises 0xFE->0xFF, 0xFF->0x00 wrap, 0x00->0x01, 2..4 stuff bits/frame

CRC_CFG_WORD = 0x0E   # width-1 = 14 (CRC-15), normal MSB-first, no output inversion
CRC_POLY = 0x4599     # ISO 11898-1 classic CAN CRC-15 polynomial
LINE_CFG_WORD = 0xD8  # level=1 (recessive), N=5, equal-bits rule, NRZ mode

# High SRAM scratch map (0xFA..0xFF; code stays <= 0xFA = 250 words):
#   0xFA: TX chunk 1 { H1, 8 }   -- [ID3..ID0, RTR=0, IDE=0, r0=0, DLC3=0]
#   0xFB: TX chunk 2 { H2, 3 }   -- [DLC2..DLC0 = 0b001] in bits [7:5]
#   0xFC: TX chunk 3 { data, 8 } -- dynamic payload byte
#   0xFD: sentinel PM_ADDR after chunk 3 -> latch P1 CRC_NEXT
#   0xFE: { rx_byte, _ } during RX; TX chunk 5 { crc_lo, 8 } during TX CRC
#   0xFF: sentinel PM_ADDR after chunk 5 -> send the CRC delimiter; { v, _ } in can_sender
# PM_ADDR = 0x00 marks that the CRC delimiter has been sent (no memory access).
#
# The CRC sequence may end in five equal bits, so a stuff bit can precede the
# CRC delimiter (issue #1074). Both directions handle it by putting the
# delimiter through the P2 stuffer like a data bit: TX sends it as a one-bit
# sixth chunk, RX counts it as one more bit of the receive loop.
SCRATCH_BASE = 0xFA
ADDR_CH1 = 0xFA
ADDR_DATA = 0xFC
ADDR_CRC_SENTINEL = 0xFD
ADDR_CRC_LO = 0xFE
ADDR_RX_BYTE = 0xFE
ADDR_TX_END = 0xFF
ADDR_SENDER_VAL = 0xFF

# destuffed bits after SOF: 41 up to the end of the CRC, then the CRC delimiter
RX_POST_SOF_BITS = 18 + 8 * DLC + 15 + 1


def header_chunks(can_id: int) -> tuple[int, int, int]:
    """Pack SOF + 11-bit ID + RTR(0) + IDE(0) + r0(0) + DLC(1) into MSB-aligned
    bytes `(H0, H1, H2)` with bit counts `(8, 8, 3)`."""
    assert 0 <= can_id <= 0x7FF
    h0 = (can_id >> 4) & 0x7F           # bit 7 = SOF (0), bits [6:0] = ID[10:4]
    h1 = (can_id & 0x0F) << 4           # bits [7:4] = ID[3:0], bits [3:0] = 0000
    h2 = (DLC & 0x07) << 5              # bits [7:5] = DLC[2:0] = 001 -> 0x20
    return h0, h1, h2


def derive_waits(bit_cycles: int) -> dict[str, int]:
    """Derive every WAIT duration algebraically from `bit_cycles` so every TX
    and RX path hits `bit_cycles` per bit and samples at `75%`."""
    assert bit_cycles % 2 == 0
    sp = (bit_cycles * 3) // 4
    tail_budget = bit_cycles - 15 - (sp + 2)
    wr = bit_cycles - 30
    wrs = (bit_cycles + sp - 14) - wr
    half_eif = (bit_cycles // 2) - 2
    w = {
        "wa": sp - 1,
        "wc": sp + 1,
        "wd": tail_budget - 4,
        "wb": tail_budget - 17,
        "we": tail_budget - 29,
        "wf": tail_budget - 40,
        "wg": tail_budget - 24,
        "wdel": bit_cycles - 25,
        "wafin": bit_cycles - sp - 2,
        "wheif": half_eif,
        "wr": wr,
        "wrs": wrs,
        "wrs2": 13,
        "wack_start": (bit_cycles - sp) - 36,
        "wack_hold": bit_cycles - 2,
    }
    assert all(v >= 1 for v in w.values()), w
    return w


class Emitter:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.labels: set[str] = set()

    def raw(self, text: str = "") -> None:
        self.lines.append(text)

    def label(self, name: str) -> None:
        assert name not in self.labels, f"duplicate label {name}"
        self.labels.add(name)
        self.raw(f"{name}:")

    def op(self, text: str) -> None:
        self.lines.append("        " + text)

    def wait(self, name: str, comment: str = "") -> None:
        suffix = f"            ; {comment}" if comment else ""
        self.lines.append(f"        WAIT  <{name}>{suffix}")

    def sec(self, name: str) -> None:
        self.raw(f"        .cyclesec {name}")

    def endsec(self) -> None:
        self.raw("        .endcyclesec")

    def render(self, waits: dict[str, int]) -> str:
        out: list[str] = []
        for ln in self.lines:
            if "WAIT  <" in ln:
                name = ln.split("WAIT  <", 1)[1].split(">", 1)[0]
                comment = ln.split(";", 1)[1].strip() if ";" in ln else ""
                cycles = waits[name]
                first = True
                while cycles > 0:
                    imm = min(255, cycles - 1)
                    c = f"            ; {comment}" if (comment and first) else ""
                    out.append(f"        WAIT  {imm:<3}{c}")
                    cycles -= imm + 1
                    first = False
            else:
                out.append(ln)
        return "\n".join(out) + "\n"


def _emit_setup(e: Emitter, tx_id: int, crc_poly: int, *,
                init_sender_val: int | None = None, passive: bool = False) -> None:
    _h0, h1, h2 = header_chunks(tx_id)
    e.label("setup")
    e.op("LDI   R1, 0x40          ; permanent CAN_RXD mask on uio[6] (W2)")
    e.op("LDI   R2, 0x20          ; recessive HIGH on CAN_TXD uio[5] (W1)")
    e.op("OUT   UIO_OUT, R2       ; drive recessive BEFORE enabling UIO_DIR")
    if not passive:
        e.op("WCTL  UIO_DIR, R2       ; DR 0030 can pin_modes: UIO_DIR=0x20, UIO_OD=0x00")
    e.op(f"LDI   R2, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R2")
    e.op(f"LDI   R2, 0x{crc_poly & 0xFF:02X}")
    e.op("WCTL  CRC_POLY, R2")
    e.op(f"LDI   R2, 0x{(crc_poly >> 8) & 0xFF:02X}")
    e.op("WCTL  CRC_POLY, R2")
    e.op(f"LDI   R2, 0x{ADDR_CH1:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("LDI   R3, 8")
    e.op(f"LDI   R2, 0x{h1:02X}")
    e.op("WCTL  PM_DATA_HI, R2")
    e.op("WCTL  PM_DATA_LO, R3    ; PM[0xFA] = {H1, 8}")
    e.op(f"LDI   R2, 0x{h2:02X}")
    e.op("WCTL  PM_DATA_HI, R2")
    e.op("LDI   R3, 3")
    e.op("WCTL  PM_DATA_LO, R3    ; PM[0xFB] = {H2, 3}")
    if init_sender_val is not None:
        e.op(f"LDI   R2, 0x{ADDR_SENDER_VAL:02X}")
        e.op("WCTL  PM_ADDR, R2")
        e.op(f"LDI   R0, 0x{init_sender_val & 0xFF:02X}")
        e.op("WCTL  PM_DATA_HI, R0")
        e.op("WCTL  PM_DATA_LO, R0    ; PM[0xFF] = {FIRST_VALUE, _}")


def _emit_idle_window(e: Emitter, *, include_restart_label: bool = True, passive: bool = False) -> None:
    e.raw("")
    e.raw("; ---- 12 consecutive recessive bit times (240 polls x 20 cycles = 4,800 cycles")
    e.raw("; ---- >= 11 bits, 20 samples/bit; any dominant sample restarts the window)")
    if include_restart_label:
        e.label("idle_restart")
        if passive:
            e.op("LDI   R2, 0")
            e.op("WCTL  UIO_DIR, R2       ; release on every error")
        e.op("LDI   R2, 0x20")
        e.op("OUT   UIO_OUT, R2       ; ensure CAN_TXD is recessive")
    e.label("idle_win")
    e.op("LDI   R0, 240")
    e.op("LDI   R3, 1")
    e.label("idle_loop")
    e.op("IN    R2, UIO_IN")
    e.op("AND   R2, R1")
    e.op("BZ    idle_win          ; dominant sample -> restart 4,800-cycle window")
    e.op("WAIT  14")
    e.op("SUB   R0, R3")
    e.op("BNZ   idle_loop")


def _emit_tx_engine(
    e: Emitter,
    sec_name: str,
    *,
    err_target: str,
    after_tx_target: str,
) -> None:
    e.raw("")
    e.raw("; ---- unified MSB-first 6-chunk transmit engine (header, payload, CRC-15)")
    e.sec(sec_name)
    e.label("tx_bit")
    e.op("MOV   R3, R0")
    for _ in range(7):
        e.op("SHF   R3, RIGHT")
    e.op("WCTL  LINE_PUT, R3")
    e.op("RCTL  R3, LINE_OUT      ; 0x01 recessive, 0x02 dominant")
    e.op("SHF   R3, RIGHT         ; 0x00 recessive, 0x01 dominant")
    e.op("OR    R3, R3")
    e.op("BNZ   tx_dom_drive")
    e.op("LDI   R3, 0x20")
    e.op("OUT   UIO_OUT, R3       ; === BIT WINDOW ANCHOR (recessive) ===")
    e.wait("wa", "to 75% arbitration sample point")
    e.op("IN    R3, UIO_IN")
    e.op("AND   R3, R1")
    e.op(f"BZ    {err_target}      ; arbitration lost / bit error")
    e.label("tx_join")
    e.op("RCTL  R3, LINE_STUF")
    e.op("OR    R3, R3")
    e.op("BNZ   tx_stuff")
    e.op("MOV   R3, R0")
    for _ in range(7):
        e.op("SHF   R3, RIGHT")
    e.op("WCTL  CRC_BIT, R3")
    e.op("SHF   R0, LEFT")
    e.op("LDI   R3, 1")
    e.op("SUB   R2, R3")
    e.op("BZ    tx_bnd")
    e.wait("wb", "rest of mid-chunk bit window")
    e.op("JMP   tx_bit")
    e.endsec()

    e.label("tx_dom_drive")
    e.op("LDI   R3, 0x00")
    e.op("OUT   UIO_OUT, R3       ; === BIT WINDOW ANCHOR (dominant) ===")
    e.wait("wc", "dominant bit pad to tx_join")
    e.op("JMP   tx_join")

    e.label("tx_stuff")
    e.wait("wd", "stuff-bit slot pad")
    e.op("JMP   tx_bit")

    e.label("tx_bnd")
    e.op("RCTL  R3, PM_ADDR")
    e.op(f"LDI   R2, 0x{ADDR_TX_END:02X}")
    e.op("SUB   R2, R3")
    e.op("BZ    tx_last           ; CRC sent")
    e.op("OR    R3, R3")
    e.op("BZ    tx_delim          ; CRC delimiter sent")
    e.op(f"LDI   R2, 0x{ADDR_CRC_SENTINEL:02X}")
    e.op("SUB   R2, R3")
    e.op("BZ    tx_load_crc")
    e.op("RCTL  R0, PM_DATA_HI")
    e.op("RCTL  R2, PM_DATA_LO")
    e.wait("we", "chunk-reload pad")
    e.op("JMP   tx_bit")

    e.label("tx_load_crc")
    e.op(f"LDI   R3, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R3")
    e.op("RCTL  R0, CRC_NEXT      ; CRC[7:0]")
    e.op(f"LDI   R3, 0x{ADDR_CRC_LO:02X}")
    e.op("WCTL  PM_ADDR, R3")
    e.op("WCTL  PM_DATA_HI, R0")
    e.op("LDI   R3, 8")
    e.op("WCTL  PM_DATA_LO, R3    ; PM[0xFE] = {CRC[7:0], 8}")
    e.op(f"LDI   R3, 0x{ADDR_CRC_LO:02X}")
    e.op("WCTL  PM_ADDR, R3")
    e.op("RCTL  R0, CRC_NEXT      ; CRC[14:8]")
    e.op("SHF   R0, LEFT          ; align CRC[14] to bit 7")
    e.op("LDI   R2, 7")
    e.wait("wf", "CRC-latch pad")
    e.op("JMP   tx_bit")

    e.label("tx_last")
    e.op("WCTL  PM_ADDR, R2       ; R2 == 0: mark the delimiter chunk")
    e.op("LDI   R0, 0x80          ; CRC delimiter (1), after any pending stuff bit")
    e.op("LDI   R2, 1")
    e.wait("wg", "delimiter-load pad")
    e.op("JMP   tx_bit")

    e.label("tx_delim")
    e.wait("wdel", "rest of CRC delimiter + 75% into ACK slot")
    e.op("IN    R3, UIO_IN")
    e.op("AND   R3, R1")
    e.op(f"BNZ   {err_target}      ; no dominant ACK seen")
    e.wait("wafin", "rest of ACK slot")
    e.op("LDI   R0, 20            ; 20 half-bits = 10 bit times (ACK delim + 7 EOF + 2 IFS)")
    e.op("LDI   R3, 1")
    e.label("tx_eif")
    e.wait("wheif", "half bit")
    e.op("SUB   R0, R3")
    e.op("BNZ   tx_eif")
    e.op(f"JMP   {after_tx_target}")


def _emit_rx_engine(
    e: Emitter,
    sec_name: str,
    *,
    timeout_polls: int | None,
    timeout_target: str | None,
    err_target: str,
    passive: bool = False,
) -> None:
    e.raw("")
    e.raw("; ---- receive engine: SOF sync, de-stuff, CRC-15 + delimiter check, ACK")
    e.label("rx_arm")
    if passive:
        e.op("LDI   R2, 0")
        e.op("WCTL  UIO_DIR, R2       ; release after the reply")
    e.op(f"LDI   R2, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R2")
    e.op("XOR   R2, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op(f"LDI   R2, 0x{LINE_CFG_WORD:02X}")
    e.op("WCTL  LINE_CFG, R2")

    if timeout_polls is None:
        e.label("rx_sof")
        e.op("IN    R2, UIO_IN")
        e.op("AND   R2, R1")
        e.op("BZ    rx_sync")
        e.op("WAIT  4")
        e.op("JMP   rx_sof")
    else:
        assert timeout_target is not None
        e.op(f"LDI   R0, {timeout_polls}")
        e.op("LDI   R3, 1")
        e.label("rx_sof")
        e.op("IN    R2, UIO_IN")
        e.op("AND   R2, R1")
        e.op("BZ    rx_sync")
        e.op("WAIT  14")
        e.op("SUB   R0, R3")
        e.op("BNZ   rx_sof")
        e.op(f"JMP   {timeout_target}")

    e.label("rx_sync")
    e.op("XOR   R2, R2")
    e.op("WCTL  PM_ADDR, R2       ; clear rx_shift")
    e.op("WCTL  CRC_BIT, R2       ; feed SOF (0)")
    e.op("WCTL  LINE_PUT, R2      ; seed stuffer with SOF (0)")
    e.op(f"LDI   R0, {RX_POST_SOF_BITS}")
    e.wait("wrs", "to bit 1 sample point")
    e.op("JMP   rx_bit")

    e.sec(sec_name)
    e.label("rx_bit")
    e.wait("wr", "to next bit sample point")
    e.op("IN    R2, UIO_IN")
    e.op("AND   R2, R1")
    for _ in range(6):
        e.op("SHF   R2, RIGHT")
    e.op("WCTL  LINE_PUT, R2")
    e.op("RCTL  R3, LINE_OUT")
    e.op("SHF   R3, RIGHT         ; 1 - expected")
    e.op("XOR   R3, R2            ; 1 iff sampled == expected, 0 on stuff error")
    e.op(f"BZ    {err_target}")
    e.op("RCTL  R3, LINE_STUF")
    e.op("OR    R3, R3")
    e.op("BNZ   rx_skip")
    e.op("RCTL  R3, PM_ADDR")
    e.op("SHF   R3, LEFT")
    e.op("OR    R3, R2")
    e.op("WCTL  PM_ADDR, R3")
    e.op("LDI   R3, 1")
    e.op("SUB   R0, R3")
    e.op("BZ    rx_check          ; R2 = CRC delimiter, not fed to the CRC")
    e.op("WCTL  CRC_BIT, R2")
    if passive:
        # PM_ADDR holds the last eight destuffed bits. Check all 18 header
        # bits after SOF in overlapping windows, then accept the payload.
        # Each check costs seven cycles on either path (WAIT 3 = 4).
        e.op("RCTL  R3, PM_ADDR")
        header = (REQ_ID << 7) | DLC
        for received in (8, 11, 18):
            expected = (header >> (18 - received)) & 255
            e.op(f"LDI   R2, {RX_POST_SOF_BITS - received}")
            e.op("XOR   R2, R0")
            e.op(f"BNZ   pad_{received}")
            e.op(f"LDI   R2, 0x{expected:02X}")
            e.op("XOR   R2, R3            ; ID, RTR, IDE, r0 and DLC")
            e.op(f"BNZ   {err_target}")
            e.op(f"JMP   checked_{received}")
            e.label(f"pad_{received}")
            e.op("WAIT  3")
            e.label(f"checked_{received}")
    e.op("LDI   R2, 16")
    e.op("SUB   R2, R0")
    e.op("RCTL  R3, PM_ADDR       ; rx_shift again, for rx_save")
    e.op("BZ    rx_save")
    e.op("NOP")
    e.op("JMP   rx_bit")
    e.endsec()

    e.label("rx_save")
    e.op("WCTL  PM_DATA_HI, R3    ; latch 8-bit data byte at R0 == 16")
    e.op("JMP   rx_bit")

    e.label("rx_skip")
    e.wait("wrs2", "stuff-bit skip pad")
    e.op("JMP   rx_bit")

    e.label("rx_check")
    e.op("OR    R2, R2")
    e.op(f"BZ    {err_target}      ; dominant CRC delimiter -> form error, no ACK")
    e.op(f"LDI   R2, 0x{ADDR_RX_BYTE:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("WCTL  PM_DATA_LO, R2    ; PM[0xFE] = {rx_byte, _}; PM_ADDR -> 0xFF")
    e.op(f"LDI   R2, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R2")
    e.op("RCTL  R2, CRC_NEXT")
    e.op("RCTL  R3, CRC_NEXT")
    e.op("OR    R2, R3")
    e.op(f"BNZ   {err_target}      ; non-zero CRC-15 remainder -> no ACK")
    if passive:
        e.op("LDI   R2, 0x20")
        e.op("WCTL  UIO_DIR, R2       ; frame validated, W1 preloaded high")
    e.wait("wack_start", "to ACK slot start")
    e.op("LDI   R2, 0x00")
    e.op("OUT   UIO_OUT, R2       ; drive dominant ACK")
    e.wait("wack_hold", "400-cycle dominant ACK slot")
    e.op("LDI   R2, 0x20")
    e.op("OUT   UIO_OUT, R2       ; release to recessive ACK delimiter")
    e.op("LDI   R0, 22            ; 22 half-bits = 11 bit times (ACK delim + 7 EOF + 3 IFS)")
    e.op("LDI   R3, 1")
    e.label("rx_eif")
    e.wait("wheif", "half bit")
    e.op("SUB   R0, R3")
    e.op("BNZ   rx_eif")


def generate_peer(
    *,
    crc_poly: int = CRC_POLY,
    reply_delta: int = 1,
    passive: bool = False,
    bit_cycles: int = BIT,
) -> str:
    """Generate `firmware/asm/can_peer.asm`."""
    assert 0 <= crc_poly <= 0x7FFF
    assert 0 <= reply_delta <= 0xFF
    waits = derive_waits(bit_cycles)

    e = Emitter()
    if passive:
        # RCTL + three balanced header checks. Preserve sample points
        # across SOF, ordinary and stuffed bits, and the ACK edge.
        extra = 1 + 3 * 7
        waits["wr"] -= extra
        waits["wrs"] += extra
        waits["wrs2"] += extra
        waits["wack_start"] -= 2
    _emit_setup(e, REP_ID, crc_poly, passive=passive)
    _emit_idle_window(e, passive=passive)
    _emit_rx_engine(
        e,
        "can_peer_rx_bit",
        passive=passive,
        timeout_polls=None,
        timeout_target=None,
        err_target="idle_restart",
    )

    e.raw("")
    e.raw("; ---- prepare and transmit reply carrying (rx_byte + 1) & 0xFF")
    e.label("tx_reply")
    e.op(f"LDI   R2, 0x{ADDR_RX_BYTE:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("RCTL  R0, PM_DATA_HI")
    e.op(f"LDI   R3, 0x{reply_delta:02X}")
    e.op("ADD   R0, R3")
    e.op(f"LDI   R2, 0x{ADDR_DATA:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("WCTL  PM_DATA_HI, R0")
    e.op("LDI   R2, 8")
    e.op("WCTL  PM_DATA_LO, R2    ; PM[0xFC] = {(rx_byte + delta) & 0xFF, 8}")
    e.op(f"LDI   R2, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R2")
    e.op("XOR   R2, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op(f"LDI   R2, 0x{LINE_CFG_WORD:02X}")
    e.op("WCTL  LINE_CFG, R2")
    h0_rep, _, _ = header_chunks(REP_ID)
    e.op(f"LDI   R2, 0x{ADDR_CH1:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op(f"LDI   R0, 0x{h0_rep:02X}")
    e.op("LDI   R2, 8")

    _emit_tx_engine(
        e,
        "can_peer_tx_bit",
        err_target="idle_restart",
        after_tx_target="rx_arm",
    )

    sp = (bit_cycles * 3) // 4
    hdr = [
        "; can_peer.asm -- Classic CAN 2.0A listener/reply peer on the DR 0030 bus row",
        "; (issue #885, epic #862 phase 1). GENERATED by firmware/tools/gen_can_peer.py;",
        "; do not edit timing literals by hand.",
        ";",
        f"; BIT-PERIOD-CYCLES {bit_cycles}",
        ";",
        "; Pins (DR 0030 section 3, `on: \"can\"`):",
        ";   CAN_TXD (W1)  uio[5], push-pull (UIO_DIR = 0x20, UIO_OD = 0x00), idle HIGH",
        ";   CAN_RXD (W2)  uio[6], input sampled via UIO_IN",
        ";",
        "; Conversation: never transmits first. Waits for 12 consecutive recessive bit",
        "; times (4,800 cycles >= 11 bits) at startup and after any error, receives",
        f"; a standard data frame (ID 0x{REQ_ID:03X}, RTR=0, IDE=0, DLC={DLC}, 1 data byte,",
        f"; CRC-15 poly 0x{crc_poly:04X} seed 0 via DR 0015 P1, N=5 equal-bit stuffing via",
        "; DR 0015 P2), drives dominant ACK only when stuffing + CRC-15 + recessive CRC",
        "; delimiter all pass, waits EOF+IFS, transmits reply frame",
        f"; (ID 0x{REP_ID:03X}, DLC={DLC}, byte (rx + {reply_delta}) & 0xFF) at {bit_cycles} cycles/bit",
        f"; (sample point offset {sp} = {sp * 100 // bit_cycles}%), and loops forever.",
    ]
    if passive:
        hdr.append("; Classifier load (#891). W1 floats until a validated 0x321 request.")
    return "\n".join(hdr) + "\n\n" + e.render(waits)


def generate_sender(
    *,
    crc_poly: int = CRC_POLY,
    bit_cycles: int = BIT,
    first_value: int = FIRST_VALUE,
) -> str:
    """Generate `firmware/asm/can_sender.asm`."""
    assert 0 <= crc_poly <= 0x7FFF
    waits = derive_waits(bit_cycles)

    e = Emitter()
    _emit_setup(e, REQ_ID, crc_poly, init_sender_val=first_value)
    _emit_idle_window(e, include_restart_label=False)

    h0_req, _, _ = header_chunks(REQ_ID)
    e.raw("")
    e.raw("; ---- load current byte v from PM[0xFF] and transmit request frame")
    e.label("tx_send")
    e.op(f"LDI   R2, 0x{ADDR_SENDER_VAL:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("RCTL  R0, PM_DATA_HI")
    e.op(f"LDI   R2, 0x{ADDR_DATA:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("WCTL  PM_DATA_HI, R0")
    e.op("LDI   R2, 8")
    e.op("WCTL  PM_DATA_LO, R2    ; PM[0xFC] = {v, 8}")
    e.op(f"LDI   R2, 0x{CRC_CFG_WORD:02X}")
    e.op("WCTL  CRC_CFG, R2")
    e.op("XOR   R2, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op("WCTL  CRC_STATE, R2")
    e.op(f"LDI   R2, 0x{LINE_CFG_WORD:02X}")
    e.op("WCTL  LINE_CFG, R2")
    e.op(f"LDI   R2, 0x{ADDR_CH1:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op(f"LDI   R0, 0x{h0_req:02X}")
    e.op("LDI   R2, 8")

    _emit_tx_engine(
        e,
        "can_sender_tx_bit",
        err_target="tx_fail_idle",
        after_tx_target="rx_arm",
    )

    _emit_rx_engine(
        e,
        "can_sender_rx_bit",
        timeout_polls=250,
        timeout_target="tx_fail_idle",
        err_target="tx_fail_idle",
    )

    e.raw("")
    e.raw("; ---- verify reply_byte == (v + 1) & 0xFF (PM_ADDR is 0xFF after rx_check)")
    e.op("RCTL  R3, PM_DATA_HI    ; R3 = sent v from PM[0xFF]")
    e.op(f"LDI   R2, 0x{ADDR_RX_BYTE:02X}")
    e.op("WCTL  PM_ADDR, R2")
    e.op("RCTL  R0, PM_DATA_HI    ; R0 = reply_byte from PM[0xFE]")
    e.op("RCTL  R2, PM_DATA_LO    ; PM_ADDR -> 0xFF")
    e.op("LDI   R2, 1")
    e.op("ADD   R3, R2            ; R3 = (v + 1) & 0xFF")
    e.op("SUB   R0, R3")
    e.op("BNZ   tx_fail_idle      ; wrong reply payload -> fail pulse, retry same v")
    e.op("WCTL  PM_DATA_HI, R3")
    e.op("WCTL  PM_DATA_LO, R3    ; PM[0xFF] = {(v + 1) & 0xFF, _}")
    e.op("LDI   R2, 0x02")
    e.op("OUT   UO_OUT, R2        ; 2-cycle good-exchange pulse on uo_out[1]")
    e.op("LDI   R2, 0x00")
    e.op("OUT   UO_OUT, R2")
    e.op("JMP   tx_send")

    e.label("tx_fail_idle")
    e.op("LDI   R2, 0x20")
    e.op("OUT   UIO_OUT, R2")
    e.op("LDI   R2, 0x01")
    e.op("OUT   UO_OUT, R2        ; 2-cycle failed-exchange pulse on uo_out[0]")
    e.op("LDI   R2, 0x00")
    e.op("OUT   UO_OUT, R2")
    e.op("JMP   idle_win")

    sp = (bit_cycles * 3) // 4
    hdr = [
        "; can_sender.asm -- Classic CAN 2.0A initiator/checker on the DR 0030 bus row",
        "; (issue #885, epic #862 phase 1). GENERATED by firmware/tools/gen_can_peer.py;",
        "; do not edit timing literals by hand.",
        ";",
        f"; BIT-PERIOD-CYCLES {bit_cycles}",
        ";",
        "; Pins (DR 0030 section 3, `on: \"can\"`):",
        ";   CAN_TXD (W1)  uio[5], push-pull (UIO_DIR = 0x20, UIO_OD = 0x00), idle HIGH",
        ";   CAN_RXD (W2)  uio[6], input sampled via UIO_IN",
        ";   status        UO_OUT: 2-cycle pulse on bit 1 (good exchange) or bit 0 (failed)",
        ";",
        f"; Conversation: starts at v = 0x{FIRST_VALUE:02X}, waits for 12 consecutive recessive bit",
        f"; times, sends CAN 2.0A standard data frame (ID 0x{REQ_ID:03X}, DLC={DLC}, [v],",
        f"; CRC-15 poly 0x{crc_poly:04X} seed 0, N=5 equal-bit stuffing), verifies dominant ACK,",
        f"; awaits peer reply frame (ID 0x{REP_ID:03X}, DLC={DLC}) within 5,000 cycles (12.5 bits),",
        "; verifies stuffing + CRC-15 + delimiter, drives dominant ACK, checks",
        "; reply == (v + 1) & 0xFF, pulses uo_out[1] and advances v on pass, or pulses",
        f"; uo_out[0] and retries the same v on any error/timeout ({bit_cycles} cycles/bit,",
        f"; sample point offset {sp} = {sp * 100 // bit_cycles}%). Loops forever.",
    ]
    return "\n".join(hdr) + "\n\n" + e.render(waits)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--check",
        action="store_true",
        help="compare against the committed files; exit 1 on drift",
    )
    args = ap.parse_args(argv)

    outputs = (
        (OUT_PEER, generate_peer()),
        (OUT_SENDER, generate_sender()),
    )
    if args.check:
        drifted = False
        for path, expected in outputs:
            have = path.read_text(encoding="utf-8") if path.is_file() else ""
            if have != expected:
                print(f"drift: {path} differs from generator output", file=sys.stderr)
                drifted = True
            else:
                print(f"ok: {path} matches generator output")
        return 1 if drifted else 0

    for path, expected in outputs:
        path.write_text(expected, encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
