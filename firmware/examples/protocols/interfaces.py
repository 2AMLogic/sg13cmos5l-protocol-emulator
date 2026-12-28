"""50 MHz protocol examples. All output timings are in core clock cycles.

Waveforms are generated on the host. Programs with IN instructions take live
inputs on the chip. The digital pins are on the logic side of any transceiver.
"""
from engine import Example, delay, wave

CLOCK = 50_000_000
LIN_SPEC = "https://www.lin-cia.org/fileadmin/microsites/lin-cia.org/resources/documents/LIN_2.2A.pdf"
WIEGAND_SPEC = "https://soyal.com/faq.php?act=view&id=732"


def _msb(value, width):
    return [(value >> i) & 1 for i in reversed(range(width))]


def _periodic(levels, rate):
    """Round absolute edge positions so fractional cycles never accumulate."""
    return [(level, round((i + 1) * CLOCK / rate) - round(i * CLOCK / rate))
            for i, level in enumerate(levels)]


def _parity(value):
    return bin(value).count("1") & 1


def _uart(byte, parity=False):
    return [0] + _msb(byte, 8)[::-1] + ([_parity(byte)] if parity else []) + [1]


def lin(identifier=0x12, data=b"\x34\xCD"):
    """LIN 2.x unconditional frame, enhanced checksum. Excludes diagnostic IDs."""
    if not (0 <= identifier < 60 and 1 <= len(data) <= 8):
        raise ValueError("LIN needs a normal frame ID and 1 to 8 bytes")
    pid = identifier | (_parity(identifier & 0x17) << 6) | ((1 ^ _parity(identifier & 0x3A)) << 7)
    total = pid
    for b in data:
        total += b
        if total > 255:
            total -= 255
    levels = [1] + [0] * 13 + [1]
    for b in (0x55, pid, *data, total ^ 255):
        levels += _uart(b)
    return wave(_periodic(levels, 19_200))


def sent(data=(7, 4, 8, 7, 4, 8)):
    """SAE J2716 recommended checksum. Status does not participate in CRC."""
    if len(data) != 6 or any(n not in range(16) for n in data):
        raise ValueError("expected six SENT nibbles")
    state = 5
    for n in (*data, 0):
        for _ in range(4):
            state = (state << 1) ^ (0x1D if state & 8 else 0)
        state ^= n
    tick = 150
    runs = [(1, tick)]
    for period in (56, 12, *(12 + n for n in data), 12 + state):
        runs.extend([(0, 5 * tick), (1, (period - 5) * tick)])
    # Falling edge of the following sync measures the last (CRC) nibble.
    runs.extend([(0, 5 * tick), (1, 51 * tick)])
    return wave(runs)


def dshot600(value=0, telemetry=True):
    """Unidirectional DShot. The supplied test vector requests motor stop."""
    if not 0 <= value < 2048:
        raise ValueError("DShot field exceeds 11 bits")
    field = value << 1 | int(telemetry)
    frame = field << 4 | ((field ^ (field >> 4) ^ (field >> 8)) & 15)
    runs = []
    for bit, period in _periodic(_msb(frame, 16), 600_000):
        high = round(CLOCK * (6 if bit else 3) / (8 * 600_000))
        runs.extend([(1, high), (0, period - high)])
    return wave(runs)


def spdif():
    """Three stereo frames. Diagnostic, invalid PCM words, V=1, U=C=0."""
    levels = []
    for i, preamble in enumerate((0xE8, 0xE4, 0xE2, 0xE4, 0xE2, 0xE4)):
        # The 28 bits beginning at slot 4 have even parity, so each
        # subframe finishes at the same level where the last one ended.
        levels.extend(_msb(preamble, 8))
        data = ((0x5A if i & 1 else 0xA5) << 16) | (1 << 24)
        for b in _msb(data | (_parity(data) << 27), 28)[::-1]:
            levels.append(1 - levels[-1])
            levels.append(levels[-1] ^ b)
    return wave(_periodic(levels, 48_000 * 128))


def wiegand(width):
    """Two open-drain outputs, synthetic alternating bytes, 50 µs pulses."""
    if width not in (26, 34):
        raise ValueError("choose 26 or 34")
    payload = _msb(0x5AA53CC3, width - 2)
    half = len(payload) // 2
    frame = [sum(payload[:half]) % 2, *payload, 1 - sum(payload[half:]) % 2]
    runs = [(3, 100)]
    for bit in frame:
        runs.extend([(3 ^ (1 << bit), 2500), (3, 47_500)])
    return wave(runs, od=3)


def inverse_atr():
    """Inverse convention TS and T0. No interface or historical bytes."""
    levels = [1]
    for b in (0x3F, 0):
        levels.extend([0, *_msb(b ^ 0xFF, 8), 1 ^ _parity(b), 1, 1])
    return wave(_periodic(levels, 9600), od=1)


def rc5():
    """32 carrier cycles per active half-bit. R0/R1 hold the two levels."""
    lines = ["LDI R0, 1", "LDI R1, 0"]
    bits = [1, 1, 0, *_msb(5, 5), *_msb(0x15, 6)]
    for i, b in enumerate(bits):
        # 1 + 172*(256+2) + 71 = 44,448 cycles (32 periods).
        quiet = ["LDI R2, 172", f"silence{i}: WAIT 255", "SUB R2, R0",
                 f"BNZ silence{i}", "WAIT 70"]
        # The active segment is 32*(463+926) plus one loop initialization.
        burst = ["LDI R2, 32", f"carrier{i}: OUT UO_OUT, R0",
                 "WAIT 255", "WAIT 205", "OUT UO_OUT, R1",
                 "WAIT 255", "WAIT 255", "WAIT 255", "WAIT 154",
                 "SUB R2, R0", f"BNZ carrier{i}"]
        lines.extend(quiet + burst if b else burst + quiet)
    return "\n".join(lines + ["HALT"])


def ft12(body=b"\x08\x01\x01\x01\x03\x01\x07\x00\x01"):
    """A variable-length FT1.2 frame, from link control through user data."""
    if not 2 <= len(body) <= 255:
        raise ValueError("user data must include control and address")
    levels = [1]
    for b in (0x68, len(body), len(body), 0x68, *body, sum(body) & 255, 0x16):
        levels.extend(_uart(b, parity=True))
    return wave(_periodic(levels, 19_200))


def _frames():
    yield Example("lin", "LIN", "19.2 kbaud",
                  "Commander TX with break, sync, protected ID, two bytes and enhanced checksum",
                  "UO0 TX", lin(), LIN_SPEC)
    yield Example("sent", "SENT (SAE J2716)", "3 µs tick",
                  "Fast-channel TX with status, six data nibbles and recommended CRC-4",
                  "UO0 SENT", sent(),
                  "https://www.renesas.com/en/document/apn/rl78f13f14f15-sent-single-edge-nibble-transmission-communication-application-notes-rev100")
    yield Example("dshot600", "DShot600", "600 kbit/s",
                  "16-bit motor-stop command with telemetry request and checksum",
                  "UO0 TX", dshot600(), "https://betaflight.com/docs/development/API/Dshot")
    yield Example("spdif", "S/PDIF", "48 kHz stereo",
                  "Three diagnostic frame pairs with B/W/M preambles, biphase mark, V=1 and parity",
                  "UO0 TX", spdif(), "https://www.ti.com/lit/ug/spru878b/spru878b.pdf")
    for n in (26, 34):
        yield Example(f"wiegand{n}", f"Wiegand-{n}", "1 kbit/s",
                      "Two-line open-drain TX with even and odd parity",
                      "UIO0 D0, UIO1 D1", wiegand(n), WIEGAND_SPEC)
    yield Example("iso7816", "ISO 7816-3", "9,600 baud",
                  "Card-side inverse convention ATR with TS, T0 and guard time",
                  "UIO0 I/O, open drain", inverse_atr(), "https://cardwerk.com/iso-7816-part-3/")
    yield Example("rc5", "RC-5 infrared", "36 kHz carrier",
                  "14-bit Manchester TX with 32-pulse bursts at one-third duty",
                  "UO0 TX", rc5(), "https://www.st.com/resource/en/application_note/an4834-implementation-of-transmitters-and-receivers-for-infrared-remote-control-protocols-with-stm32cube-stmicroelectronics.pdf")
    yield Example("ft12", "IEC 60870-style FT1.2", "19.2 kbaud",
                  "8E1 variable-length link frame TX with repeated length and checksum",
                  "UO0 TX", ft12(), "https://infosys.beckhoff.com/content/1033/ts650x_tcplc_iec60870-5-10x/11724721547.html")


def examples():
    yield from _frames()
