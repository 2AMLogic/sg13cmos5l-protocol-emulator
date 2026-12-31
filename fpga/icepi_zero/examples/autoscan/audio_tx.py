"""Two finite stereo logic probes for the serial-loaded 50 MHz processor.

Follow firmware/asm/i2s_tx.asm for the pins and verification/reference_models/
i2s.py for the Philips delay convention. Both use WS low for left. Each
32-clock slot carries an odd diagnostic word so the last data bit is
observable. These are electrical test vectors for the isolated digital bench.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "firmware/tools"), str(ROOT / "verification")]
import asm  # noqa: E402

# Complementary extrema, walking bits and asymmetric fields distinguish
# channels, sign, MSB placement and the lowest transmitted data bit.
SAMPLES = {
    "i2s24": (
        (0x800001, 0xFFFFFF), (0x7FFFFF, 0x000001),
        (0xA55AA5, 0x5AA55B), (0xC10203, 0x812345),
        (0x200081, 0x400101), (0xF00F1F, 0x1807E1),
    ),
    "left16": (
        (0x8001, 0xFFFF), (0x7FFF, 0x0001),
        (0x96A5, 0x695B), (0xC103, 0x8123),
        (0x2081, 0x4101), (0xF01F, 0x18E1),
    ),
}
# Data width, then the number of bit periods between a WS change and MSB.
FORMATS = {"i2s24": (24, 1), "left16": (16, 0)}


def _byte(i):
    """One eight-trip serializer. Only the eighth bit takes the fetch path."""
    right = i >= 4
    hold_ws = "LDI R2, 32\nOR R1, R2\n" if right else ""
    # The following byte can fall across WS or the stereo frame boundary.
    if i == 7:
        # PM_DATA_HI was 0x10 on an LDI table entry and 0 on the NOP
        # sentinel. Test that tag, so zero sample bytes remain legal.
        next_byte = """NOP
OR R2, R2
BNZ shift0
OUT UO_OUT, R0
HALT
"""
    elif i >= 3:
        next_byte = "LDI R2, 32\nOR R1, R2\nNOP\n"
    else:
        next_byte = "WAIT 2\n"
    return f"""; Byte {i}. R0 holds the data, R1 the driven pins, R3 a one-hot bit counter.
shift{i}:
OUT UO_OUT, R1       ; cycle 0, BCLK low with new SD and WS
LDI R2, 64
OR R1, R2
SHF R3, LEFT
OR R3, R3
BZ fetch{i}
SHF R0, LEFT
NOP
OUT UO_OUT, R1       ; cycle 8, BCLK high
LDI R1, 128
AND R1, R0
{hold_ws}WAIT {1 if right else 3}
JMP shift{i}           ; cycle 15
fetch{i}:
RCTL R2, PM_DATA_HI  ; cycles 6 and 7, park low byte
OUT UO_OUT, R1       ; cycle 8, same phase as the ordinary bit path
RCTL R0, PM_DATA_LO  ; byte for the next iteration, PM_ADDR advances
LDI R3, 1
LDI R1, 128
AND R1, R0
{next_byte}"""


def _assemble(key):
    width, delay = FORMATS[key]
    # Encode the delayed MSB and trailing pad in the table, not in the
    # control flow. Both formats run the identical timed loop.
    initial = f"""; {key} diagnostic, {width} bits in a 32-clock slot
; UO6 BCLK = 3.125 MHz, UO5 WS = 48,828.125 Hz, UO7 SD, MSB first
LDI R0, 0
WCTL PM_ADDR, R0
RCTL R2, PM_DATA_HI
RCTL R0, PM_DATA_LO
LDI R3, 1
LDI R1, 128
AND R1, R0
"""
    code = initial + "".join(_byte(i) for i in range(8))
    address = len(asm.assemble_text(code).words)
    code = code.replace("LDI R0, 0\n", f"LDI R0, {address}\n", 1)
    code += "; Table entries below are data, one tagged byte per PM word.\n"
    for left, right in SAMPLES[key]:
        for value in (left, right):
            slot = value << (32 - width - delay)
            for byte in slot.to_bytes(4, "big"):
                code += f"LDI R0, 0x{byte:02X}\n"
    code += "NOP                  ; end of data, clear the pins and halt\n"
    return code


def programs():
    """Yield key, one-bank program words, observation duration and assembly text."""
    for key, samples in SAMPLES.items():
        source = _assemble(key)
        words = asm.assemble_text(source).words
        # First low phase at tick 10, then a full extra period after release.
        cycles = 10 + 1024 * len(samples) + 16
        yield key, words, cycles, source


def check(key, trace):
    """Read actual rising edges, verify setup, WS phase, pad, channels and words."""
    width, delay = FORMATS[key]
    expected = SAMPLES[key]
    # No data transition except alongside a falling clock or the initial
    # setup. Include reset, the final clock fall and the high-impedance bus.
    clocks = trace.edges(6)
    assert clocks == [(18 + i * 8, 1 - i % 2) for i in range(128 * len(expected))]
    assert trace.events[0] == (0, 0, 0, 0)
    assert trace.events[-1][1:] == (0, 0, 0)
    assert all(not (pins & 31 or io or oe) for _, pins, io, oe in trace.events)
    allowed = {10} | {t for t, value in clocks if not value}
    assert all(t in allowed for t, _ in trace.edges(5) + trace.edges(7))

    words = []
    rising = [t for t, value in clocks if value]
    for slot in range(len(expected) * 2):
        data = []
        for t in rising[slot * 32:(slot + 1) * 32]:
            pins = trace.at(t)[0]
            assert trace.at(t - 8)[0] == pins ^ 64
            assert pins >> 5 & 1 == slot % 2
            data.append(pins >> 7)
        assert not any(data[:delay]) and not any(data[delay + width:])
        value = 0
        for bit in data[delay:delay + width]:
            value = value * 2 + bit
        words.append(value)
    actual = tuple(zip(words[::2], words[1::2]))
    assert actual == expected, (key, actual, expected)
