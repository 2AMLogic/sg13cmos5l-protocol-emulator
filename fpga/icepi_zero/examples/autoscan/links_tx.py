"""Digital-only 50 MHz transmitter probes and their independent wire decoders.

DCC exposes bridge polarity at logic level. There is no track power stage.
CEC assumes an idle pulled-up line. The sender releases both broadcast ACK
slots and has no arbitration, retries, physical HDMI driver or attached TV.
Neither example establishes interoperability with external devices.

References:
NMRA S-9.1 timing and S-9.2 packet format and idle example
https://www.nmra.org/index-nmra-standards-and-recommended-practices
https://www.nmra.org/sites/default/files/standards/sandrp/DCC/S/s-9.1_electrical_standards_for_digital_command_control.pdf
https://www.nmra.org/sites/default/files/standards/sandrp/DCC/S/s-92-2004-07.pdf
ST RM0410, HDMI-CEC data framing and bit timing
https://www.st.com/resource/en/reference_manual/rm0410-stm32f76xxx-and-stm32f77xxx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=1876
Linux CEC_MSG_REQUEST_ACTIVE_SOURCE
https://github.com/torvalds/linux/blob/master/include/uapi/linux/cec.h
"""
from itertools import groupby
from pathlib import Path
import sys

from .common import project

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "firmware/examples/protocols"))
from engine import delay  # noqa: E402
import asm  # noqa: E402

PINS = {"dcc": "o0", "cec": "p0"}
ALIASES = {}


def _dcc():
    # Preamble, followed by one zero separator before each MSB-first byte.
    bits = "1" * 14 + "".join(f"0{value:08b}" for value in (255, 0, 255)) + "1"
    source = "; DCC idle packet FF 00 FF, 58/110 us half-cells\nLDI R1, 1\n"
    duration = 0
    for i, (bit, group) in enumerate(groupby(bits)):
        n = len(list(group))
        half = 2900 if bit == "1" else 5500
        duration += 2 * half * n
        # Keep R0 as repetition counter. The timed waits only clobber R2/R3.
        # The next LDI takes the same clock as the loop-back JMP.
        source += (f"LDI R0, {n}\npart{i}: OUT UO_OUT, R1\n"
                   + delay(half - 2, f"pos{i}") + "LDI R3, 0\nOUT UO_OUT, R3\n"
                   + delay(half - 4, f"neg{i}")
                   + f"SUB R0, R1\nBZ next{i}\nJMP part{i}\nnext{i}:\n")
    # Expose the far boundary of the end bit before stopping.
    return source + "NOP\nOUT UO_OUT, R1\nHALT\n", 4 + duration + 1


def _cec():
    # Seven 2.4 ms cells of idle before the 4.5 ms start bit.
    source = ("; HDMI-CEC broadcast 0F 85, Request Active Source\n"
              "LDI R1, 1\nOUT UIO_OUT, R1\nWCTL UIO_OD, R1\n"
              + delay(840_000 - 2, "free") + "LDI R3, 0\nOUT UIO_OUT, R3\n"
              + delay(185_000 - 1, "start") + "OUT UIO_OUT, R1\n"
              + delay(40_000 - 5, "start_high"))
    for j, value in enumerate((0x0F, 0x85)):
        # Eight MSB-first bits, with the remaining count in PM_ADDR.
        # Both paths complete each 120,000-clock cell at the next OUT.
        source += (f"LDI R0, {value}\nLDI R2, 8\nWCTL PM_ADDR, R2\n"
                   f"bit{j}: LDI R3, 0\nOUT UIO_OUT, R3\n"
                   f"LDI R3, 128\nAND R3, R0\nBZ zero{j}\n"
                   + delay(30_000 - 4, f"one_low{j}") + "OUT UIO_OUT, R1\n"
                   + delay(90_000 - 8, f"one_high{j}") + f"JMP shift{j}\n"
                   + f"zero{j}: " + delay(75_000 - 4, f"zero_low{j}") + "OUT UIO_OUT, R1\n"
                   + delay(45_000 - 7, f"zero_high{j}") + f"shift{j}: SHF R0, LEFT\n"
                   + "RCTL R2, PM_ADDR\nSUB R2, R1\nWCTL PM_ADDR, R2\n" + f"BNZ bit{j}\n")
        # End-of-message on the final byte only. For a broadcast the
        # released acknowledge slot stays high unless a follower rejects it.
        eom_low = 75_000 if j == 0 else 30_000
        source += ("LDI R3, 0\nOUT UIO_OUT, R3\n"
                   + delay(eom_low - 1, f"eom_low{j}") + "OUT UIO_OUT, R1\n"
                   + delay(120_000 - eom_low - 2, f"eom_high{j}")
                   + "LDI R3, 0\nOUT UIO_OUT, R3\n"
                   + delay(30_000 - 1, f"ack_low{j}") + "OUT UIO_OUT, R1\n")
        if j == 0:
            source += delay(90_000 - 5, "ack_high")
    return source + "HALT\n", 4 + 840_000 + 225_000 + 20 * 120_000


def programs():
    """Yield key, assembled words, capture clocks and stand-alone source."""
    for key, generator in (("dcc", _dcc), ("cec", _cec)):
        text, cycles = generator()
        yield key, asm.assemble_text(text).words, cycles, text


def _read_dcc(w):
    """Decode symmetric DCC cells, byte separators and XOR error detection."""
    widths = w.runs()
    if len(widths) < 2 * (10 + 3 * 9 + 1):
        return
    bits = []
    for a, b in zip(widths[::2], widths[1::2]):
        if abs(a - b) > 0.08 * max(a, b):
            return
        half_us = (a + b) / 100
        if 52 <= half_us <= 64:
            bits.append(1)
        elif 95 <= half_us <= 10_000:
            bits.append(0)
        else:
            return
    if 0 not in bits:
        return
    preamble = bits.index(0)
    if preamble < 10:
        return
    data, residue, pos = [], 0, preamble
    while pos + 9 < len(bits) and bits[pos] == 0:
        value = sum(b << (7-i) for i, b in enumerate(bits[pos+1:pos+9]))
        data.append(value)
        residue ^= value
        pos += 9
    if 3 <= len(data) <= 6 and bits[pos] == 1 and residue == 0:
        return preamble, data


def _read_cec(w):
    down, up = w.edges(level=0), w.edges(level=1)
    if not 11 <= len(down) <= 161 or len(down) != len(up) or (len(down)-1) % 10:
        return
    if not 3.5 <= (up[0]-down[0])/50_000 <= 3.9:
        return
    if not 4.3 <= (down[1]-down[0])/50_000 <= 4.7:
        return
    if any(not 2.05 <= (b-a)/50_000 <= 2.75 for a, b in zip(down[1:], down[2:])):
        return
    bits = []
    for a, b in zip(down[1:], up[1:]):
        low_ms = (b-a) / 50_000
        if 0.4 <= low_ms <= 0.8:
            bits.append(1)
        elif 1.3 <= low_ms <= 1.7:
            bits.append(0)
        else:
            return
    data, acks = [], []
    for j in range(0, len(bits), 10):
        if bits[j+8] != int(j+10 == len(bits)):
            return
        data.append(sum(bit << (7-k) for k, bit in enumerate(bits[j:j+8])))
        acks.append(bits[j+9])
    broadcast = (data[0] & 15) == 15
    # Directed transfers need a follower ACK (low) to keep sending. In a
    # broadcast, a high slot instead permits the initiator to continue.
    if any(ack != int(broadcast) for ack in acks[:-1]):
        return
    return data, acks


def scan(w):
    if w.n != 1:
        return
    frame = _read_dcc(w)
    if frame:
        preamble, data = frame
        yield "dcc", (f"{preamble} preamble ones and {len(data)} MSB-first bytes, "
                      f"address {data[0]:#04x}, symmetric half-cycles and valid XOR.")
    frame = _read_cec(w)
    if frame:
        data, acks = frame
        yield "cec", (f"CEC start pulse, {len(data)} ten-bit block(s) from {data[0] >> 4:X} "
                      f"to {data[0] & 15:X}, final EOM and {sum(acks)} high ACK slot(s).")


def check(key, trace):
    """Verify the particular diagnostic exchanges at the physical pin boundary."""
    line = project(PINS[key], trace.events, {})
    if key == "dcc":
        assert all(0 <= out <= 1 and io == oe == 0 for _, out, io, oe in trace.events)
        assert len(trace.events) == 86 and trace.events[1] == (4, 1, 0, 0)
        assert len(line.runs()) == 84 and set(line.runs()) == {2900, 5500}
        assert _read_dcc(line) == (14, [0xFF, 0, 0xFF])
    else:
        assert trace.events[:3] == [(0, 0, 0, 0), (3, 0, 1, 0), (4, 0, 0, 0)]
        assert all(out == io == 0 and oe in (0, 1) for _, out, io, oe in trace.events[3:])
        assert _read_cec(line) == ([0x0F, 0x85], [1, 1])
        falls = line.edges(level=0)
        assert falls[0] == 840_004
        assert falls[1:] == [falls[0] + 225_000 + i * 120_000 for i in range(20)]
        assert line.runs(level=0)[0] == 185_000
        assert set(line.runs(level=0)[1:]) == {30_000, 75_000}
