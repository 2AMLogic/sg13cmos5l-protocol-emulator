"""50 MHz protocol examples. All output timings are in core clock cycles.

Waveforms are generated on the host. Programs with IN instructions take live
inputs on the chip. The digital pins are on the logic side of any transceiver.
"""
from engine import Example, delay, wave

CLOCK = 50_000_000
LIN_SPEC = "https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/16-bit/18786/3/LIN_Specification_Package_2.2A.pdf"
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
                  "UIO0 I/O, open drain", inverse_atr(), "https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ApplicationNotes/ApplicationNotes/01370A.pdf#page=5")
    yield Example("rc5", "RC-5 infrared", "36 kHz carrier",
                  "14-bit Manchester TX with 32-pulse bursts at one-third duty",
                  "UO0 TX", rc5(), "https://www.st.com/resource/en/application_note/an4834-implementation-of-transmitters-and-receivers-for-infrared-remote-control-protocols-with-stm32cube-stmicroelectronics.pdf")
    yield Example("ft12", "IEC 60870-style FT1.2", "19.2 kbaud",
                  "8E1 variable-length link frame TX with repeated length and checksum",
                  "UO0 TX", ft12(), "https://infosys.beckhoff.com/content/1033/ts650x_tcplc_iec60870-5-10x/11724721547.html")


def lin_sync():
    """Detect a break, estimate bit time on 0x55, then sample the PID.

    R1 counts loops of 25 clocks during the sync start bit. R2 = 1 throughout
    the calibration. Half a measured bit positions sampling in the middle of
    the PID's start bit. R3 is the serial-in/parallel-out register.
    """
    def wait_level(label, branch):
        return (f"{label}: IN R0, UIO_IN\nAND R0, R2\n{branch} {label}\n")

    s = "LDI R2, 1\n" + wait_level("break_start", "BNZ")
    # Require 112 consecutive low samples at intervals of 255 clocks. A
    # regular 8N1 character can hold the line low for only nine bit times.
    s += """LDI R1, 112
long_low: WAIT 249
IN R0, UIO_IN
AND R0, R2
BNZ break_start
SUB R1, R2
BNZ long_low
"""
    s += wait_level("delimiter", "BZ") + wait_level("sync", "BNZ")
    # R1 was decremented to zero by long_low.
    s += """cal: ADD R1, R2
WAIT 20
IN R0, UIO_IN
AND R0, R2
BZ cal
OUT UO_OUT, R1
"""
    for i in range(4):
        s += wait_level(f"sync_fall{i}", "BNZ") + wait_level(f"sync_rise{i}", "BZ")
    s += wait_level("pid", "BNZ") + """MOV R0, R1
SHF R0, RIGHT
center: WAIT 22
SUB R0, R2
BNZ center
"""
    for i in range(8):
        s += (f"MOV R0, R1\nbit{i}: WAIT 22\nSUB R0, R2\nBNZ bit{i}\n"
              "IN R0, UIO_IN\nAND R0, R2\nSHF R3, RIGHT\n"
              + "SHF R0, LEFT\n" * 7 + "OR R3, R0\n")
    return s + "OUT UO_OUT, R3\nHALT\n"


def quadrature():
    """Sample both phases, count every legal change and flag skipped states."""
    lines = ["LDI R1, 3"]
    seq = [0, 1, 3, 2]
    for i, old in enumerate(seq):
        forward, reverse = seq[(i+1) % 4], seq[i-1]
        # Each XOR compares the sample with another constant by changing
        # the existing XOR mask. A two-bit transition is never counted.
        lines += [f"state{old}: IN R3, UI_IN", "AND R3, R1", f"LDI R2, {old}",
                  "XOR R3, R2", f"BZ state{old}", f"LDI R2, {old ^ forward}",
                  "XOR R3, R2", f"BZ inc{old}", "XOR R3, R1", "BNZ illegal",
                  "LDI R2, 1", "SUB R0, R2", "OUT UO_OUT, R0", f"JMP state{reverse}",
                  f"inc{old}: LDI R2, 1", "ADD R0, R2", "OUT UO_OUT, R0", f"JMP state{forward}"]
    lines += ["illegal: LDI R2, 1", "OUT UIO_OUT, R2", "WCTL UIO_DIR, R2", "HALT"]
    return "\n".join(lines)


def mdio():
    """Clause 22 read of PHY 1 register 2. Change MDIO on falling MDC."""
    s = """LDI R1, 1
OUT UIO_OUT, R1
LDI R2, 3
WCTL UIO_DIR, R2
LDI R0, 31
WAIT 1
preamble: OUT UIO_OUT, R2
WAIT 8
OUT UIO_OUT, R1
WAIT 6
SUB R0, R1
BNZ preamble
OUT UIO_OUT, R2
LDI R0, 2
"""
    # R3..R0 can now drive the four possible MDC:MDIO states.
    for i, b in enumerate([0, 1, 1, 0, *_msb(1, 5), *_msb(2, 5)]):
        s += (f"WAIT {7 if i == 0 else 8}\nOUT UIO_OUT, R{1 if b else 3}\n"
              f"WAIT 8\nOUT UIO_OUT, R{2 if b else 0}\n")
    # Release the data line, turn around Z then 0, require a PHY response.
    s += """WAIT 5
WCTL UIO_DIR, R0
WAIT 1
OUT UIO_OUT, R3
WAIT 8
OUT UIO_OUT, R0
WAIT 8
OUT UIO_OUT, R3
WAIT 8
OUT UIO_OUT, R0
IN R2, UIO_IN
AND R2, R1
BNZ missing
WAIT 5
OUT UIO_OUT, R3
WAIT 8
"""
    for i in range(16):
        s += ("OUT UIO_OUT, R0\nIN R3, UIO_IN\nAND R3, R1\n"
              "SHF R2, LEFT\nOR R2, R3\n")
        s += "OUT UO_OUT, R2\nWAIT 2\n" if i in (7, 15) else "WAIT 3\n"
        s += "LDI R3, 0\nOUT UIO_OUT, R3\nWAIT 8\n"
    return s + "HALT\nmissing: WAIT 5\nOUT UIO_OUT, R3\nLDI R2, 255\nOUT UO_OUT, R2\nHALT\n"


def ssi():
    """Read a 16-bit SSI word twice, leaving the clock high between polls."""
    s = """LDI R0, 2
LDI R1, 1
OUT UIO_OUT, R0
WCTL UIO_DIR, R0
LDI R3, 2
WCTL PM_ADDR, R3
frame: WAIT 249
""" + "WAIT 249\n" * 5 + "LDI R3, 0\nOUT UIO_OUT, R3\nWAIT 23\n"
    for i in range(16):
        s += ("OUT UIO_OUT, R0\nWAIT 11\nIN R3, UIO_IN\nAND R3, R1\n"
              "SHF R2, LEFT\nOR R2, R3\n")
        s += "OUT UO_OUT, R2\nWAIT 5\n" if i in (7, 15) else "WAIT 6\n"
        s += "LDI R3, 0\nOUT UIO_OUT, R3\nWAIT 23\n"
    # Seventeenth rising edge starts the high, quiet interval.
    return s + """OUT UIO_OUT, R0
RCTL R3, PM_ADDR
SUB R3, R1
WCTL PM_ADDR, R3
BNZ frame
HALT
"""


def biss():
    """One point-to-point BiSS-C read. Allow 1..8 ACK cells before START."""
    # CRC-6/BiSS with inverted output and all-zero initial state.
    a = """LDI R0, 0x45
WCTL CRC_CFG, R0
LDI R0, 3
WCTL CRC_POLY, R0
LDI R0, 0x45
WCTL CRC_CFG, R0
LDI R0, 2
LDI R1, 1
OUT UIO_OUT, R0
WCTL UIO_DIR, R0
WAIT 7
OUT UIO_OUT, R3
WAIT 10
OUT UIO_OUT, R0
WAIT 11
OUT UIO_OUT, R3
WAIT 10
OUT UIO_OUT, R0
WAIT 4
IN R3, UIO_IN
AND R3, R1
BNZ fail
LDI R2, 8
WAIT 2
OUT UIO_OUT, R3
WAIT 10
ack: OUT UIO_OUT, R0
WAIT 4
IN R3, UIO_IN
AND R3, R1
BNZ start
SUB R2, R1
BZ fail
WAIT 1
OUT UIO_OUT, R3
WAIT 9
JMP ack
fail: LDI R2, 255
OUT UO_OUT, R2
HALT
start: LDI R3, 0
LDI R2, 0
WAIT 1
OUT UIO_OUT, R3
WAIT 10
OUT UIO_OUT, R0
WAIT 11
OUT UIO_OUT, R3
WAIT 10
"""
    # After CDS, process 16 position bits, nE, nW, and six inverted CRC bits.
    # 13 clocks high, 12 low. Fold the 5-cycle page change into one low time.
    b = "WAIT 5\n"
    for i in range(24):
        bit = ("OUT UIO_OUT, R0\nWAIT 4\nIN R3, UIO_IN\nAND R3, R1\n"
               + ("WCTL CRC_BIT, R3\n" if i < 18 else "NOP\n")
               + "SHF R2, LEFT\nOR R2, R3\n"
               + ("OUT UO_OUT, R2\n" if i in (7, 15, 23) else "NOP\n")
               + "LDI R3, 0\nOUT UIO_OUT, R3\n")
        if i < 12:
            a += bit
            a += ("LDI R3, page(p1)\nWCTL PM_PAGE, R3\nLDI R3, 0\nWCTL RUN, R3\n"
                  if i == 11 else "WAIT 10\n")
        else:
            b += bit + "WAIT 10\n"
    b += """OUT UIO_OUT, R0
RCTL R3, CRC_NEXT
XOR R3, R2
LDI R1, 63
AND R3, R1
LDI R2, 0xA5
BZ done
LDI R2, 0x5A
done: OUT UO_OUT, R2
HALT
"""
    return [a, b]


def hub75():
    """32 columns × 16 row pairs, one RGB bit plane with vertical stripes."""
    s = """LDI R2, 16
OUT UIO_OUT, R2
LDI R3, 31
WCTL UIO_DIR, R3
row: OUT UIO_OUT, R2
WAIT 1
"""
    for i in range(32):
        color = (0x21, 0x12, 0x0C, 0)[i // 8]
        s += (f"LDI R0, {color}\nOUT UO_OUT, R0\n"
              f"LDI R0, {color + 64}\nOUT UO_OUT, R0\nNOP\n")
    return s + """LDI R0, 0
OUT UO_OUT, R0
LDI R0, 128
OUT UO_OUT, R0
WAIT 1
LDI R0, 0
OUT UO_OUT, R0
LDI R1, 16
XOR R2, R1
OUT UIO_OUT, R2
WAIT 249
OR R2, R1
OUT UIO_OUT, R2
LDI R1, 1
ADD R2, R1
LDI R3, 32
XOR R3, R2
BNZ row
HALT
"""


def _buses():
    yield Example("lin_sync", "LIN sync reader", "19.2 kbaud",
                  "RX checks break length, measures sync bit time and samples the protected ID",
                  "UIO0 RX, UO count then PID", lin_sync(), LIN_SPEC)
    yield Example("quadrature", "Quadrature encoder", "1 Medge/s",
                  "Count either direction modulo 256, latch illegal two-bit jumps",
                  "UI0 A, UI1 B, UO count, UIO0 fault", quadrature(),
                  "https://www.ni.com/docs/en-US/csh?context=nidaqmx_measfunds_quadencoders")
    yield Example("mdio", "MDIO Clause 22", "2.5 MHz",
                  "Read PHY 1 register 2 with turnaround and missing-PHY detection",
                  "UIO1 MDC, UIO0 MDIO, UO high then low byte", mdio(),
                  "https://www.totalphase.com/support/articles/200349206-mdio-background/")
    yield Example("ssi", "SSI", "1 MHz",
                  "Controller reads two 16-bit positions with a 30 µs inter-frame gap",
                  "UIO1 CLK, UIO0 DATA, UO high then low byte", ssi(),
                  "https://www.rls.si/eng/faq/binary-synchronous-serial-output-ssi")
    yield Example("biss_c", "BiSS-C", "2 MHz",
                  "Controller handles variable ACK, 16-bit position, nE/nW and inverted CRC-6",
                  "UIO1 MA, UIO0 SLO, UO bytes then status", biss(),
                  "https://www.ti.com/lit/ug/tidue73b/tidue73b.pdf")
    yield Example("hub75", "HUB75", "10 MHz",
                  "One 32×32 RGB bit-plane scan with row addressing, blanking and latch",
                  "UO0–5 RGB1/2, UO6 CLK, UO7 LAT, UIO0–3 A–D, UIO4 nOE", hub75(),
                  "https://blog.mbedded.ninja/electronics/components/displays/led-matrix-displays/")



def sd_block(address=123):
    """Read one 512-byte block on an already-selected, block-addressed card.

    The controller checks the response index and CRC, skips status bits, then
    verifies DAT0 and its CRC. It reports integrity only and stores no block.
    The test fixture responds within 64 CMD clocks and 256 DAT poll clocks.
    """
    if not 0 <= address < 1 << 32:
        raise ValueError("out of range SD block number")
    command = _msb(0x51, 8) + _msb(address, 32)
    crc = 0
    for bit in command:
        feedback = bit ^ (crc >> 6)
        crc = ((crc << 1) & 127) ^ (9 if feedback else 0)
    # R2 clock high, R1 CMD high, R3 both. Prepare the CRC-7 engine for R1.
    a = """LDI R3, 6
WCTL CRC_CFG, R3
LDI R1, 9
WCTL CRC_POLY, R1
WCTL CRC_CFG, R3
LDI R1, 2
LDI R2, 4
OUT UIO_OUT, R1
WCTL UIO_DIR, R3
WAIT 2
"""
    for bit in command + _msb(crc, 7):
        a += f"OUT UIO_OUT, R{bit}\nWAIT 3\nOUT UIO_OUT, R{bit + 2}\nWAIT 3\n"
    # Stop bit, release CMD, cross to the next page in one low half-period.
    a += """OUT UIO_OUT, R1
WAIT 3
OUT UIO_OUT, R3
LDI R3, page(p1)
WCTL PM_PAGE, R3
WAIT 1
OUT UIO_OUT, R1
WCTL UIO_DIR, R2
LDI R3, 128
WCTL RUN, R0
"""
    b = """wait_r1: OUT UIO_OUT, R2
IN R0, UIO_IN
AND R0, R1
BZ response
LDI R0, 0
OUT UIO_OUT, R0
SUB R3, R1
BZ timeout
NOP
JMP wait_r1
response: LDI R0, 0
OUT UIO_OUT, R0
LDI R3, 0
WAIT 2
"""
    # Transmission bit + 6-bit command index. Only CLK is driven from here.
    header = """OUT UIO_OUT, R2
IN R0, UIO_IN
AND R0, R1
SHF R0, RIGHT
WCTL CRC_BIT, R0
OUT UIO_OUT, R1
SHF R3, LEFT
OR R3, R0
"""
    b += (header + "WAIT 1\n") * 6 + header
    # Include all 32 status and seven check bits. The remainder must be zero.
    b += """LDI R0, 17
XOR R3, R0
OUT UIO_OUT, R2
BNZ bad
IN R0, UIO_IN
SHF R0, RIGHT
WCTL CRC_BIT, R0
OUT UIO_OUT, R1
LDI R1, 1
LDI R3, 38
WAIT 1
status: OUT UIO_OUT, R2
IN R0, UIO_IN
SHF R0, RIGHT
WCTL CRC_BIT, R0
LDI R0, 0
OUT UIO_OUT, R0
WAIT 1
SUB R3, R1
BNZ status
OUT UIO_OUT, R2
IN R0, UIO_IN
LDI R3, 2
AND R0, R3
BZ bad
OUT UIO_OUT, R0
RCTL R0, CRC_NEXT
OR R0, R0
BNZ bad
OUT UO_OUT, R1
"""
    # CRC_NEXT left the byte pointer at 1 and R0 is zero on success.
    # Clear both state bytes before widening CRC, still clocking at 5 MHz.
    b += """OUT UIO_OUT, R2
WCTL CRC_STATE, R0
LDI R3, 15
WCTL CRC_CFG, R3
WCTL CRC_STATE, R0
OUT UIO_OUT, R1
WCTL CRC_CFG, R3
LDI R0, 0x21
WCTL CRC_POLY, R0
LDI R0, 0x10
OUT UIO_OUT, R2
WCTL CRC_POLY, R0
WCTL CRC_CFG, R3
LDI R0, page(p2)
WCTL PM_PAGE, R0
OUT UIO_OUT, R1
LDI R3, 0
NOP
WCTL RUN, R3
timeout: LDI R0, 255
OUT UO_OUT, R0
HALT
bad: OUT UIO_OUT, R1
LDI R0, 0xE1
OUT UO_OUT, R0
HALT
"""
    c = """wait_dat: OUT UIO_OUT, R2
IN R0, UIO_IN
AND R0, R1
BZ token
NOP
OUT UIO_OUT, R1
SUB R3, R1
BZ timeout
NOP
JMP wait_dat
timeout: LDI R0, 255
OUT UO_OUT, R0
HALT
token: LDI R3, 0
OUT UIO_OUT, R1
LDI R0, 2
OUT UO_OUT, R0
WAIT 1
"""
    # R3 starts at zero and wraps, so 16 loops of 256 bits = 512 bytes.
    def read_bits(label):
        return (f"{label}: OUT UIO_OUT, R2\nIN R0, UIO_IN\nWCTL CRC_BIT, R0\n"
                f"WAIT 1\nOUT UIO_OUT, R1\nWAIT 1\nSUB R3, R1\nBNZ {label}\n")
    for j in range(16):
        c += read_bits(f"data{j}")
    c += """OUT UIO_OUT, R2
IN R0, UIO_IN
WCTL CRC_BIT, R0
LDI R3, 15
NOP
OUT UIO_OUT, R1
WAIT 3
""" + read_bits("crc")
    # Check the data end bit and residue, then supply eight more clocks.
    c += """OUT UIO_OUT, R2
IN R0, UIO_IN
AND R0, R1
BZ bad_end
NOP
OUT UIO_OUT, R1
RCTL R0, CRC_NEXT
RCTL R3, CRC_NEXT
OR R0, R3
NOP
OUT UIO_OUT, R2
BZ good
LDI R0, 0x5A
JMP result
good: LDI R0, 0xA5
NOP
result: OUT UO_OUT, R0
OUT UIO_OUT, R1
LDI R3, 7
WAIT 2
trailing: OUT UIO_OUT, R2
WAIT 3
OUT UIO_OUT, R1
WAIT 1
SUB R3, R1
BNZ trailing
HALT
bad_end: OUT UIO_OUT, R1
LDI R0, 0xE2
OUT UO_OUT, R0
HALT
"""
    return [a, b, c]


def _wait_line(tag, high):
    """Wait for a level on UIO0, using R1=1."""
    return (f"{tag}: IN R0, UIO_IN\nAND R0, R1\n"
            f"{'BZ' if high else 'BNZ'} {tag}\n")


def _pulse_byte(tag, active_high, intervals):
    """Sample ~5 µs × intervals after the active edge. Pack MSB first."""
    return ("LDI R3, 8\n" + _wait_line(f"begin{tag}", active_high)
            + f"LDI R0, {intervals}\nhold{tag}: WAIT 246\nSUB R0, R1\nBNZ hold{tag}\n"
            "IN R0, UIO_IN\nAND R0, R1\nSHF R2, LEFT\nOR R2, R0\n"
            + _wait_line(f"end{tag}", not active_high)
            + f"SUB R3, R1\nBNZ begin{tag}\nOUT UO_OUT, R2\n")


def adb():
    """Host Talk register 0, address 2. Sample the two-byte keyboard response."""
    runs = [(0, 40_000), (1, 3250)]
    for bit in _msb(0x2C, 8):
        low = 1750 if bit else 3250
        runs.extend([(0, low), (1, 5000 - low)])
    runs.extend([(0, 3500), (1, 2)])
    tx = wave(runs, od=1).removesuffix("HALT\n")
    # Discard the response start bit. Data ones release before the center.
    return (tx + "LDI R1, 1\n" + _wait_line("start", False)
            + _wait_line("release", True)
            + _pulse_byte("hi", False, 10) + _pulse_byte("lo", False, 10)
            + _wait_line("stop", False) + _wait_line("idle", True) + "HALT\n")


def dht22():
    """Drive start for 1.1 ms, read five bytes, check the additive checksum."""
    s = ("LDI R0, 0\nOUT UIO_OUT, R0\nLDI R1, 1\nWCTL UIO_OD, R1\n"
         + delay(54_999, "start") + "OUT UIO_OUT, R1\nWCTL PM_ADDR, R0\n"
         + _wait_line("ack", False) + _wait_line("mark", True)
         + _wait_line("first", False))
    # The rising edge starts the variable-width part of each bit. Test at
    # 45 µs, between the short (~26 µs) and long (~70 µs) high pulses.
    for i in range(5):
        s += _pulse_byte(str(i), True, 9) + "RCTL R0, PM_ADDR\n"
        if i < 4:
            s += "ADD R0, R2\nWCTL PM_ADDR, R0\n"
    return s + """XOR R0, R2
LDI R0, 0xA5
BZ done
LDI R0, 0x5A
done: OUT UO_OUT, R0
HALT
"""


def _hosts():
    yield Example("sd_1bit", "SD card, native 1-bit", "5 MHz",
                  "Selected card CMD17 read with R1 index and CRC-7, 512 bytes and CRC-16 check",
                  "UIO2 CLK, UIO1 CMD, UIO0 DAT0, UO status", sd_block(),
                  "https://www.sdcard.org/cms/wp-content/themes/sdcard-org/dl.php?f=Part1_Physical_Layer_Simplified_Specification_Ver7.10.pdf")
    yield Example("adb", "Apple Desktop Bus (ADB)", "10 kbit/s",
                  "Host Talk command to address 2, register 0, and two-byte response RX",
                  "UIO0 bus, open drain, UO received bytes", adb(),
                  "https://vintageapple.org/inside_o/pdf/Guide_to_Macintosh_Family_Hardware_2nd_Edition_1990.pdf#page=358")
    yield Example("dht22", "DHT22", "50 µs low, 26/70 µs high",
                  "Host requests and reads humidity, temperature and checksum with pass/fail",
                  "UIO0 bus, open drain, UO bytes then status", dht22(),
                  "https://www.george-smart.co.uk/wordpress/wp-content/uploads/2020/02/Aosong_DHT22_datasheet.pdf")


def examples():
    yield from _frames()
    yield from _buses()
    yield from _hosts()
