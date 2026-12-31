"""Assemble and grade one passive SENT fast-channel receiver.

Drive UIO0 with idle high and a frame ending on the following sync. Run at
least 1,000 clocks past the last falling edge. The engine measures each
interval, including calibration, on its own 50 MHz cycle counter. It
publishes status, six data nibbles, the received checksum and a CRC verdict.
"""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "firmware/tools"))
import asm  # noqa: E402


def program():
    """A single engine page, reserving addresses 254 and 255 for scratch."""
    path = HERE / "sent_rx.asm"
    source = path.read_text()
    words = asm.assemble_text(source, path.name).words
    if len(words) > 254:
        raise ValueError("SENT receiver overlaps its two scratch words")
    return words, source


def decode(trace):
    """Read only external pins. Require the firmware's own CRC verdict."""
    if (not trace.events or trace.events[0] != (0, 0, 0, 0)
            or any(io or oe for _, _, io, oe in trace.events)):
        raise ValueError("receiver must start idle and never drive UIO")
    values = [v for _, v, _, _ in trace.events[1:]]
    if values and values[-1] == 3:
        raise ValueError("SENT receiver reported a timing error")
    if len(values) != 9 or [v >> 4 for v in values[:-1]] != list(range(8, 16)):
        raise ValueError("missing or unordered SENT symbols")
    digits = [v & 15 for v in values[:-1]]
    # Independent table for the augmented CRC, excluding status.
    remainder = (0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5)
    state = 5
    for n in digits[1:7]:
        state = remainder[state] ^ n
    valid = digits[7] == remainder[state]
    if values[-1] != (1 if valid else 2):
        raise ValueError("receiver verdict disagrees with the recovered nibbles")
    return dict(status=digits[0], data=digits[1:7], crc=digits[7], crc_ok=valid)


def check(trace):
    """Grade the existing sent example. Use decode() for other payloads."""
    result = decode(trace)
    if result != dict(status=0, data=[7, 4, 8, 7, 4, 8], crc=3, crc_ok=True):
        raise ValueError(f"unexpected SENT readback {result}")
    return result
