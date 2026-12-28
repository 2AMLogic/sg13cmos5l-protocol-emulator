"""Instrument examples. All pins represent the logic side of an external interface.

The examples are deliberately bounded. The controller supplies reset, clock,
mode selection and serial loading. Device identification, electrical isolation,
bus admission and physical line interfaces belong outside these programs.
"""
from engine import Example, wave


def _gpib(message):
    """Talk after address assignment. The listener can stretch either handshake."""
    code = """LDI R1, 1
LDI R2, 2
LDI R3, 0
OUT UIO_OUT, R3
"""
    for i, byte in enumerate(message):
        eoi = 2 if i == len(message) - 1 else 0
        # The input levels are the levels on the bus. DAV/EOI assert by
        # pulling low. Each DIO bit is active low at the external buffer.
        code += f"""reset{i}: IN R0, UI_IN
AND R0, R2
BNZ reset{i}
LDI R0, {byte ^ 255}
OUT UO_OUT, R0
LDI R0, {eoi}
WCTL UIO_OD, R0
WAIT {92 if i == 0 else 17}
ready{i}: IN R0, UI_IN
AND R0, R1
BZ ready{i}
LDI R0, {eoi | 1}
WCTL UIO_OD, R0
taken{i}: IN R0, UI_IN
AND R0, R2
BZ taken{i}
LDI R0, {eoi}
WCTL UIO_OD, R0
"""
    return code + "WAIT 9\nWCTL UIO_OD, R3\nLDI R0, 255\nOUT UO_OUT, R0\nHALT\n"


def _hpil(*frames):
    """HP 82166, figures 3-1 and 3-2. Encode C2 in a doubled pulse pair."""
    runs = []
    for frame in frames:
        for bit in range(10, -1, -1):
            sign = 1 if frame & (1 << bit) else 2
            runs.extend([(sign, 50), (3 - sign, 50)] * (2 if bit == 10 else 1))
            runs.append((0, 400))
    return wave(runs)


def _spacewire():
    """Repeat NULL until reset. One bit every 5 clocks, including the branch."""
    data = strobe = 0
    code = "null: "
    # Initial parity 0, control flag 1, ESC 11. The next parity protects
    # ESC's two bits and the new control flag. FCT has code 00.
    for i, bit in enumerate((0, 1, 1, 1, 0, 1, 0, 0)):
        if bit == data:
            strobe ^= 1
        data = bit
        code += f"LDI R0, {data | strobe << 1}\nOUT UO_OUT, R0\nWAIT {1 if i == 7 else 2}\n"
    return code + "JMP null\n"


def _read_scale(nibbles, request=False):
    """Latch one bit per falling clock. Present each LSB-first nibble with VALID."""
    setup = "LDI R2, 1\nLDI R3, %d\n" % nibbles
    if request:
        setup += "LDI R0, 0\nOUT UIO_OUT, R0\nWCTL UIO_OD, R2\n"
    code = setup + "nibble: LDI R1, 0\n"
    for bit in range(4):
        code += f"""fall{bit}: WAIT 63
IN R0, UI_IN
AND R0, R2
BNZ fall{bit}
"""
        if request and bit == 0:
            # The instrument begins its clock train in response to REQ.
            # On subsequent nibbles REQ is already released.
            code += "LDI R0, 0\nWCTL UIO_OD, R0\n"
        code += "IN R0, UI_IN\nSHF R0, RIGHT\nAND R0, R2\n"
        code += "SHF R0, LEFT\n" * bit
        code += f"""OR R1, R0
rise{bit}: WAIT 63
IN R0, UI_IN
AND R0, R2
BZ rise{bit}
"""
    return code + """LDI R0, 128
OR R1, R0
OUT UO_OUT, R1
WAIT 7
LDI R0, 0
OUT UO_OUT, R0
SUB R3, R2
BNZ nibble
HALT
"""


def examples():
    yield Example("gpib", "IEEE-488 / GPIB", "1 µs/byte after setup",
                  "Talker sends *IDN? and LF with listener backpressure and final EOI",
                  "UO DIO1–8 active low, UI0/1 NRFD/NDAC, UIO0/1 DAV/EOI open drain",
                  _gpib(b"*IDN?\n"),
                  "https://www.ni.com/docs/en-US/bundle/ni-488-2/page/gpib-handshake-lines.html")
    yield Example("hpil", "HP-IL", "100 kbit/s body, 1 µs pulses",
                  "Emit Interface Clear and a data frame with both sync polarities",
                  "UO0/1 positive/negative pulse enables for a three-level driver",
                  _hpil(0x490, 0x05A),
                  "https://literature.hpcalc.org/community/hp82166-is-en.pdf#page=86")
    yield Example("digimatic", "Mitutoyo Digimatic", "52 bits/reading",
                  "Request one d1 reading and collect 13 nibbles from the instrument clock",
                  "UI0/1 CK/DATA, UIO0 REQ open drain, UO3:0 nibble, UO7 valid",
                  _read_scale(13, request=True),
                  "https://manual.mitutoyo.co.jp/download/pdf?id=169578&type=web#page=102")
    yield Example("spacewire", "SpaceWire", "10 Mbit/s",
                  "Continuous startup NULLs with data/strobe encoding, through reset only",
                  "UO0 data, UO1 strobe to LVDS drivers", _spacewire(),
                  "https://ecss.nl/wp-content/uploads/2019/05/ECSS-E-ST-50-12C-Rev.1%2815May2019%29.pdf#page=69")
    yield Example("caliper", "Chinese caliper", "90 kHz nominal",
                  "Capture the 48-bit variant with two signed 24-bit words, aligned to first bit",
                  "UI0/1 clock/data, UO3:0 nibble, UO7 valid",
                  _read_scale(12), "https://www.shumatech.com/support/chinese_scales.htm")
