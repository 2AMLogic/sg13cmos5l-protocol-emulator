"""Canonical answer-byte and bus-wire contract for the protocol classifier (#867).

Shared across the epic #862 pipeline:
  * #867 (rules-based classifier) and #868 (learned classifier) encode their
    verdict as one non-zero byte written to `MBOX_DATA` (`0x1D`, DR 0027)
    addressed to Engine 0 (`WCTL MBOX_STATUS` with destination `0`), and mirror
    that byte to `UO_OUT` for single-engine gate-level verification.
  * #866 (`firmware/asm/supervisor.asm` on Engine 0) reads `MBOX_DATA`:
      - `cmd[7:6]` selects target engine (`00`/`10` -> Engine 2, `01` ->
        Engine 1, `11` -> Engine 3) and `cmd[5:0]` selects flash slot `0..63`
        (`0` stops the target engine and releases its pin masks without any
        SPI-flash transaction);
      - when bit 7 (`NO_FLASH_SLOT_MASK = 0x80`) is clear, the byte is the
        direct slot index in `firmware/flash_layout.json` (DR 0030 §5) of the
        protocol image to load into Engine 2 (`0x02` UART, `0x04` CAN, `0x05`
        I2C, `0x06` SPI);
      - when bit 7 is set (`0x80` WS2812 -> target Engine 2 slot 0, `0xC0`
        unknown -> target Engine 3 slot 0), `cmd[5:0] == 0` tells
        `supervisor.asm` not to load any flash slot and to keep `uio[7:4]`
        undriven while preserving distinct non-zero answer bytes for scoring.
  * #869 scores both classifiers from the JSONL lines produced by decoding
    these bytes back into `classifier.traces.ANSWERS` names.

Bus-wire mapping (DR 0030 §§2-4)
--------------------------------
Logical trace wires `wires[0..3]` map 1-to-1 onto the lower `uio` Pmod row
`W0..W3` = `uio[4..7]` (`BUS_WIRE_BITS = (4, 5, 6, 7)`). Any wire index a trace
does not carry (`len(waveform.wires) < 4`) is held at logic high (`1`,
`UNCONNECTED_WIRE_LEVEL`) by the bench pull-ups required by DR 0030 §4.

Standard library only.
"""

from __future__ import annotations

from typing import Iterable, Optional

from classifier import traces

#: DR 0027 engine assignments in epic #862: Engine 1 classifies, Engine 0 supervises.
SUPERVISOR_ENGINE_ID = 0
CLASSIFIER_ENGINE_ID = 1

#: DR 0030 §§2-3 unknown-bus pins (`W0..W3` on the lower `uio` Pmod row).
BUS_WIRE_BITS = (4, 5, 6, 7)
BUS_WIRE_MASK = 0xF0

#: Idle pull-up level driven by the bench on any unused bus wire (DR 0030 §4).
UNCONNECTED_WIRE_LEVEL = 1

#: High-bit flag marking verdicts that have no flash slot in `firmware/flash_layout.json`.
NO_FLASH_SLOT_MASK = 0x80

#: Canonical non-zero answer bytes compatible with `firmware/asm/supervisor.asm`:
#: loadable protocols use `cmd[7:6]=00` (Engine 2) + slot `k`; non-loadable
#: verdicts use `cmd[5:0]=0` (stop/no-load, zero flash traffic) with `bit 7 = 1`.
UART_BYTE = 0x02
CAN_BYTE = 0x04
I2C_BYTE = 0x05
SPI_BYTE = 0x06
WS2812_BYTE = 0x80
UNKNOWN_BYTE = 0xC0

ANSWER_BYTES: dict[str, int] = {
    "uart": UART_BYTE,
    "can": CAN_BYTE,
    "i2c": I2C_BYTE,
    "spi": SPI_BYTE,
    "ws2812": WS2812_BYTE,
    "unknown": UNKNOWN_BYTE,
}

BYTE_TO_ANSWER: dict[int, str] = {byte: name for name, byte in ANSWER_BYTES.items()}


def encode_answer(answer: str) -> int:
    """Return the canonical non-zero mailbox byte for a `traces.ANSWERS` name."""
    try:
        return ANSWER_BYTES[answer]
    except KeyError as exc:
        raise ValueError(f"unknown classifier answer {answer!r}; expected one of {traces.ANSWERS}") from exc


def decode_answer(byte: int) -> str:
    """Decode a mailbox answer byte into a `traces.ANSWERS` name."""
    if isinstance(byte, bool) or not isinstance(byte, int) or not 0 <= byte <= 0xFF:
        raise ValueError(f"answer byte must be an int in 0..255, got {byte!r}")
    try:
        return BYTE_TO_ANSWER[byte]
    except KeyError as exc:
        raise ValueError(f"unassigned classifier answer byte {byte:#04x}") from exc


def has_flash_slot(answer_or_byte: str | int) -> bool:
    """True when the verdict names a loadable protocol slot in `flash_layout.json`."""
    byte = encode_answer(answer_or_byte) if isinstance(answer_or_byte, str) else int(answer_or_byte)
    if byte not in BYTE_TO_ANSWER:
        raise ValueError(f"unassigned classifier answer {answer_or_byte!r}")
    return (byte & NO_FLASH_SLOT_MASK) == 0


def flash_slot_for(answer_or_byte: str | int) -> Optional[int]:
    """Return the `firmware/flash_layout.json` slot index, or None when non-loadable."""
    byte = encode_answer(answer_or_byte) if isinstance(answer_or_byte, str) else int(answer_or_byte)
    if byte not in BYTE_TO_ANSWER:
        raise ValueError(f"unassigned classifier answer {answer_or_byte!r}")
    return None if (byte & NO_FLASH_SLOT_MASK) else byte


def pack_uio_in(wire_levels: Iterable[int], low_nibble: int = 0) -> int:
    """Pack 1..4 logical wire levels onto `uio[7:4]` (`W0..W3`), pulling missing wires high."""
    levels = list(wire_levels)
    if not 1 <= len(levels) <= len(BUS_WIRE_BITS):
        raise ValueError(f"expected 1..{len(BUS_WIRE_BITS)} wire levels, got {len(levels)}")
    val = low_nibble & 0x0F
    for idx, bit in enumerate(BUS_WIRE_BITS):
        lv = levels[idx] if idx < len(levels) else UNCONNECTED_WIRE_LEVEL
        if lv:
            val |= 1 << bit
    return val
