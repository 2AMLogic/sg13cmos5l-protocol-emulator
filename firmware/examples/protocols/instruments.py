"""Instrument examples. All pins represent the logic side of an external interface.

The examples are deliberately bounded. The controller supplies reset, clock,
mode selection and serial loading. Device identification, electrical isolation,
bus admission and physical line interfaces belong outside these programs.
"""
from engine import Example, delay, wave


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
    yield Example("camac", "CAMAC", "1 Mtransfer/s",
                  "Three fixed N1 A0 F0 reads, low byte only, strobed by S1 then S2",
                  "UO0–3 B/N1/S1/S2, UI R1–8 all active low, UIO captured byte",
                  _camac(), "https://www.quark.kj.yamagata-u.ac.jp/report/etc/CAMAC.pdf#page=151")
    yield Example("nim", "NIM logic", "80 ns sampling",
                  "Detect overlap of two stretched pulses, fire once per overlap",
                  "UI0/1 positive logic from receivers, UO0 gate to converter",
                  _nim(), "https://www.ortec-online.com/products/electronic-instruments/delays-and-gates/499")
    yield Example("sdi12", "SDI-12", "1,200 baud",
                  "Recorder break, mark and 0M! measurement command with bus release",
                  "UO0 negative-logic 7E1, UO1 enable for bidirectional buffer",
                  _uart(b"0M!", 1200, width=7, parity=0, sdi=True),
                  "https://sdi-12.org/current_specification/SDI-12%20Specification%201.4%20February%2020%202023.pdf#page=13")
    command = bytes([2, 128, 0, 0])
    yield Example("hart", "HART", "1,200 bit/s",
                  "Primary master requests unique ID at address 0 with five preambles",
                  "UO0 8O1 data, UO1 TX enable to external FSK modem",
                  _uart(b"\xff" * 5 + command + bytes([_checksum(command)]), 1200, parity=1),
                  "https://www.ti.com/lit/an/slaaeh0/slaaeh0.pdf#page=7")
    heading = b"GPHDT,90.0,T"
    yield Example("nmea0183", "NMEA 0183", "4,800 baud",
                  "Talker sends true heading with ASCII checksum and CR/LF",
                  "UO0 8N1 data, UO1 enable for differential line driver",
                  _uart(b"$" + heading + b"*%02X\r\n" % _checksum(heading), 4800),
                  "https://receiverhelp.trimble.com/oem-gnss/nmea0183-messages-hdt.html")
    yield Example("camera", "Nikon/Canon camera trigger", "10 ms steps",
                  "On trigger, sequence half press, full press, then release for a prefocused camera",
                  "UI0 trigger, UO0/1 focus/shutter to isolated contact closures",
                  _camera(), "https://www.diff.net/peter/photography/canon_n3_connector_info.shtml")
    yield from _timing_examples()


def _camac():
    # Assert B and N1 throughout. A and F are externally fixed at zero.
    # Capture at S1 midpoint. The next read begins when S2 clears plus 100 ns.
    code = """LDI R0, 15
OUT UO_OUT, R0
LDI R1, 255
WCTL UIO_DIR, R1
LDI R2, 12
LDI R3, 8
OUT UO_OUT, R2
"""
    read = """WAIT 18
OUT UO_OUT, R3
WAIT 3
IN R0, UI_IN
XOR R0, R1
OUT UIO_OUT, R0
WAIT 1
OUT UO_OUT, R2
LDI R0, 4
WAIT 2
OUT UO_OUT, R0
WAIT 8
OUT UO_OUT, R2
"""
    return code + (read + "WAIT 4\n") * 2 + read + "WAIT 2\nLDI R0, 15\nOUT UO_OUT, R0\nHALT\n"


def _nim():
    return """LDI R1, 3
LDI R2, 1
sample: IN R0, UI_IN
AND R0, R1
XOR R0, R1
BNZ sample
OUT UO_OUT, R2
WAIT 7
OUT UO_OUT, R0
release: IN R0, UI_IN
AND R0, R1
XOR R0, R1
BZ release
JMP sample
"""


def _camera():
    trigger = """LDI R1, 1
armed: IN R0, UI_IN
AND R0, R1
BZ armed
"""
    return trigger + wave([(level, 500_000) for level in (1, 3, 1, 0)])


def _checksum(message):
    value = 0
    for byte in message:
        value ^= byte
    return value


def _uart(message, baud, *, width=8, parity=None, sdi=False):
    # Round absolute symbol boundaries so fractional clocks cannot accumulate.
    idle = 0 if sdi else 1
    runs = [(3, 600_000), (2, 450_000)] if sdi else [(3, 50_000)]
    edge = symbols = 0
    for byte in message:
        data = [byte >> i & 1 for i in range(width)]
        if parity is not None:
            data.append(sum(data) % 2 ^ parity)
        for bit in [0, *data, 1]:
            symbols += 1
            end = (symbols * 50_000_000 + baud // 2) // baud
            runs.append((2 | (bit ^ sdi), end - edge))
            edge = end
    return wave(runs + [(idle, 2)])


def _timing_examples():

    for kind, period, hz in [("B", 500_000, "100"), ("A", 50_000, "1,000")]:
        yield Example(f"irig_{kind.lower()}", f"IRIG-{kind}", f"{hz} pulses/s",
                      "Continuous DC level pulse decoder for zero, one and position markers",
                      "UI0 pulse, UO1:0 symbol 0/1/2, UO7 valid",
                      _irig(period), "https://irig106.org/docs/rcc/200-16_IRIG_Serial_Time_Code_Formats.pdf#page=35")
    yield Example("ltc", "SMPTE LTC", "2 kbit/s",
                  "One 25 fps timecode word with sync and biphase polarity correction",
                  "UO0 biphase mark", _ltc(12, 34, 56, 7),
                  "https://pub.smpte.org/pub/st12-1/st0012-1-2014.pdf#page=15")
    yield Example("endat", "EnDat", "1 MHz",
                  "Master clocks the EnDat 2.1 position request through direction reversal",
                  "UO0 clock, UO1 data, UO2 data enable to differential drivers",
                  _endat(), "https://gatchina.cnc360.ru/files/995/heidenhain-bidirection-cn.pdf#page=6")
    yield Example("teds", "IEEE 1451.4 Basic TEDS", "70 µs slots",
                  "Read all 64 bits of a single DS2430A application register after presence",
                  "UIO0 open drain to digital interface, UO0 data, UO7 valid",
                  _teds(), "https://standards.ieee.org/wp-content/uploads/import/documents/tutorials/manid.pdf#page=1")


def _irig(period):
    # Measure each pulse independently. Samples at 35% and 65% of one cell
    # separate the nominal 20/50/80% widths. Their sum is the decoded symbol.
    return f"""start: LDI R1, 1
rise: WAIT 255
IN R0, UI_IN
AND R0, R1
BZ rise
{delay(period * 35 // 100, 'first')}IN R1, UI_IN
{delay(period * 30 // 100, 'second')}IN R0, UI_IN
LDI R2, 1
AND R0, R2
AND R1, R2
ADD R0, R1
LDI R3, 128
OR R0, R3
OUT UO_OUT, R0
{delay(period // 4, 'hold')}LDI R2, 1
fall: IN R0, UI_IN
AND R0, R2
BNZ fall
OUT UO_OUT, R0
JMP start
"""


def _ltc(hours, minutes, seconds, frames):
    bits = []
    for value in (frames, seconds, minutes, hours):
        for digit in (value % 10, value // 10):
            bits.extend(digit >> i & 1 for i in range(8))
    bits.extend(int(b) for b in "0011111111111101")
    bits[59] = bits.count(0) % 2
    level = 0
    runs = []
    for bit in bits:
        level ^= 1
        runs.append((level, 12_500))
        level ^= bit
        runs.append((level, 12_500))
    return wave(runs)


def _endat():
    # Idle high. The first two clocks latch position, then M2..M0 and
    # their complements transfer while the master owns DATA.
    runs = [(1, 50)]
    for data in (None, None, 0, 0, 0, 1, 1, 1, None, None):
        pins = 0 if data is None else 4 | (data << 1)
        runs.extend([(pins, 25), (pins | 1, 25)])
    return wave(runs)


def _teds():
    # DS2430A data sheet, figures 6 and 11. 500 us reset. A device must
    # pull low 70 us after release. Skip ROM on this single-drop bus.
    code = f"""LDI R0, 0
LDI R1, 1
OUT UIO_OUT, R0
WCTL UIO_OD, R1
{delay(24_999, 'reset')}WCTL UIO_OD, R0
{delay(3499, 'presence')}IN R2, UIO_IN
AND R2, R1
BZ found
HALT
found: NOP
{delay(21_496, 'recover')}"""
    # Send Skip ROM, Read Application Register, then eight zero address
    # bits. A zero drives low for 62 us and a one for 5 us.
    for byte in (0xCC, 0xC3):
        for i in range(8):
            low = 250 if byte >> i & 1 else 3100
            label = f"cmd{byte}_{i}"
            code += ("WCTL UIO_OD, R1\n" + delay(low - 1, label)
                     + "WCTL UIO_OD, R0\n" + delay(3499 - low, label + "_high"))
    # The last data slot is followed by two setup instructions for the
    # address counter. Clock in 64 register bits, sampling at 13 us.
    return code + f"""LDI R1, 8
addr: LDI R0, 1
WCTL UIO_OD, R0
{delay(3098, 'zero')}LDI R0, 0
WCTL UIO_OD, R0
{delay(395, 'gap')}LDI R2, 1
SUB R1, R2
BNZ addr
LDI R1, 64
read: LDI R0, 1
WCTL UIO_OD, R0
{delay(298, 'low')}LDI R0, 0
WCTL UIO_OD, R0
{delay(349, 'valid')}IN R2, UIO_IN
LDI R3, 1
AND R2, R3
LDI R3, 128
OR R2, R3
OUT UO_OUT, R2
WAIT 24
OUT UO_OUT, R0
{delay(2814, 'next')}LDI R2, 1
SUB R1, R2
BNZ read
LDI R0, 1
WCTL UIO_OD, R0
{delay(24_998, 'stop')}LDI R0, 0
WCTL UIO_OD, R0
HALT
"""
