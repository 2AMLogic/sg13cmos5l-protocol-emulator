"""Keying, line codes and digitized media. FSK pins are logic-level zero crossings."""
from engine import Example, delay, wave

HZ = 50_000_000
BELL = "https://files.tapr.org/product_docs/Pic-E/datasheets/73k302l.pdf"


def morse(wpm=60):
    """Key '2AM' with PARIS timing, retaining fractional dot times."""
    if not 5 <= wpm <= 60:
        raise ValueError("choose 5–60 WPM")
    runs = []
    t = 0
    for letter in ("..---", ".-", "--"):
        for i, symbol in enumerate(letter):
            for level, units in [(1, 3 if symbol == "-" else 1), (0, 3 if i == len(letter)-1 else 1)]:
                end = t + units
                runs.append((level, round(60_000_000 * end / wpm) - round(60_000_000 * t / wpm)))
                t = end
    return wave(runs)


def ita2(code, ticks):
    bits = [1, 0] + [(code >> i) & 1 for i in range(5)]
    return wave([(b, ticks) for b in bits] + [(1, ticks * 3 // 2), (0, ticks), (1, ticks)])


def fsk(bits, baud, zero, one):
    """Continuous phase, integer decision times and no sampled audio."""
    phase, last, level = 0, 0, 1
    runs = []
    for i, bit in enumerate(bits):
        speed = 2 * (one if bit else zero)
        crossing = baud - phase
        while crossing <= speed:
            edge = round(HZ * (i * speed + crossing) / (baud * speed))
            runs.append((level, edge - last))
            level ^= 1
            last = edge
            crossing += baud
        phase = (phase + speed) % baud
    runs.append((level, 2))
    return wave(runs)


def spectrum():
    # Shortened pilot, sync pair and one byte, from the 3.5 MHz ROM timings.
    half = [2168] * 4 + [667, 735]
    for bit in f"{0xA6:08b}":
        half.extend([1710 if bit == "1" else 855] * 2)
    return wave([(1 - i % 2, round(n * 100 / 7)) for i, n in enumerate(half)] + [(1, 2)])


def datasette():
    # C64 PAL: short, medium and long pulses in units of 8 CPU cycles.
    widths = [86, 66]
    byte = 0xA6
    for b in [(byte >> i) & 1 for i in range(8)] + [1]:
        widths.extend([66, 48] if b else [48, 66])
    runs = []
    for n in widths:
        period = round(HZ * 8 * n / 985248)
        runs += [(1, period // 2), (0, period - period // 2)]
    return wave(runs + [(1, 2)])


def pocsag():
    """576 alternating bits, then the batch frame-sync word, MSB first."""
    ticks = round(HZ / 2400)
    # 96 trips of three high/low pairs. Delay loops consume only R2 and R3.
    s = "LDI R1, 96\nrepeat:\n"
    for i in range(6):
        s += f"LDI R0, {1-i%2}\nOUT UO_OUT, R0\n"
        if i == 5:
            s += delay(ticks-5, "preamble5")
            s += "LDI R2, 1\nSUB R1, R2\nBNZ repeat\n"
        else:
            s += delay(ticks-2, f"preamble{i}")
    tail = wave([(int(b), ticks) for b in f"{0x7CD215D8:032b}"] + [(1, 2)])
    return s + tail


def ax25():
    # UI frame to CQ from NOCALL-0, synthetic payload 0xFF forces stuffing.
    def address(call, final):
        return bytes([ord(c) << 1 for c in call.ljust(6)] + [0x60 | final])
    packet = address("CQ", 0x80) + address("NOCALL", 1) + b"\x03\xf0\xff"
    crc = 65535
    for octet in packet:
        crc ^= octet
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    bits = [int(x) for x in "01111110"]
    ones = 0
    for octet in packet + (65535 ^ crc).to_bytes(2, "little"):
        for i in range(8):
            b = octet >> i & 1
            bits.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                bits.append(0)
                ones = 0
    bits += [int(x) for x in "01111110"]
    level, runs = 0, []
    for b in bits:
        level ^= 1 - b
        runs.append((level, round(HZ / 9600)))
    return wave(runs + [(level ^ 1, 2)])


def reader(card):
    # External reader provides data and a conditioned active-high strobe.
    # Pack a card's 12 row lines into two result bytes. UO holds each
    # byte for a fixed slot before being cleared for the next column.
    return """LDI R2, 128
idle: IN R0, UIO_IN
AND R0, R2
BZ idle
IN R0, UI_IN
IN R1, UIO_IN
OUT UO_OUT, R0
WAIT 15
""" + ("""LDI R3, 15
AND R1, R3
OUT UO_OUT, R1
WAIT 15
""" if card else "") + """LDI R0, 0
OUT UO_OUT, R0
busy: IN R0, UIO_IN
AND R0, R2
BNZ busy
JMP idle
"""


def examples():
    def tx(key, name, rate, role, program, source):
        return Example(key, name, rate, role, "UO0 logic envelope", program, source)

    yield tx("morse", "International Morse", "60 WPM", "Key 2AM, configurable 5–60 WPM", morse(),
             "https://www.pa3fwm.nl/technotes/tn31-morse-timing.html")
    yield tx("american_morse", "American Morse", "30 ms unit", "Landline L long dash, then E",
             wave([(1, 9_000_000), (0, 4_500_000), (1, 1_500_000), (0, 2)]),
             "https://www.morsetelegraphclub.com/files/OldSiteArchive/files/TelegraphCodes.pdf")
    for key, name, code, rate in [("ita2", "Baudot / ITA2", 3, 45.454545),
                                  ("rtty", "RTTY", 19, 100)]:
        yield tx(key, name, f"{rate:.2f} baud", "Five-bit LSB-first character, 1½ stop bits, following start",
                 ita2(code, round(HZ / rate)), "https://www.w1hkj.org/modes/rtty.htm")
    for key, name, baud, low, high, bits, source in [
        ("bell103", "Bell 103", 300, 1070, 1270, [0, 1] * 2, BELL),
        ("bell202", "Bell 202", 1200, 2200, 1200, [1, 0, 0, 1], BELL),
        ("caller_id", "Caller ID Bell 202", 1200, 2200, 1200, [0, 1] * 6,
         "https://www.edn.com/make-the-call-with-caller-id-testing/"),
        ("kansas", "Kansas City Standard", 300, 1200, 2400, [0, 1, 0],
         "https://en.wikipedia.org/wiki/Kansas_City_standard"),
        ("bbc_tape", "BBC Micro cassette", 1200, 1200, 2400, [0, 1, 0, 1],
         "https://www.worldradiohistory.com/UK/Wireless-World/80s/Wireless-World-1985-06.pdf"),
    ]:
        role = "12-bit channel seizure prefix" if key == "caller_id" else "FSK test symbols"
        yield tx(key, name, f"{baud} baud", f"{role}, {low}/{high} Hz zero crossings",
                 fsk(bits, baud, low, high), source)
    yield tx("spectrum", "ZX Spectrum tape", "3.5 MHz T-states", "Four pilot pulses, sync and one ROM-format byte",
             spectrum(), "https://sinclair.wiki.zxnet.co.uk/wiki/Spectrum_tape_interface")
    yield tx("datasette", "Commodore Datasette", "PAL timing", "Byte marker and one byte with odd parity",
             datasette(), "https://www.c64-wiki.com/wiki/Datassette_Encoding")
    for key, name, ms, role, source in [
        ("wwvb", "WWVB", 800, "Power reduction marker",
         "https://tf.nist.gov/general/pdf/1780.pdf"),
        ("dcf77", "DCF77", 200, "Logical one amplitude envelope",
         "https://www.ptb.de/cms/fileadmin/internet/fachabteilungen/abteilung_4/4.4_zeit_und_frequenz/pdf/2011_PTBMitt_50a_DCF77_engl.pdf"),
        ("msf", "MSF", 500, "Minute marker",
         "https://www.npl.co.uk/getattachment/2afd4c3b-fc8d-486c-b2b9-fc9a5a66394c/msf-time-date-code-2019.pdf"),
    ]:
        yield tx(key, name, "1 symbol/s", role + " and next second edge",
                 wave([(1, ms*50000), (0, (1000-ms)*50000), (1, 2)]), source)
    yield tx("pocsag", "POCSAG", "2,400 bit/s", "Complete alternating preamble and sync word",
             pocsag(), "https://en.wikipedia.org/wiki/POCSAG")
    yield tx("ax25", "AX.25 HDLC", "9,600 bit/s", "UI frame, FCS, zero stuffing and NRZI",
             ax25(), "https://www.i8zse.it/wp-content/uploads/2022/04/Ax25-2.0.pdf")
    yield tx("rotary", "Rotary telephone dialing", "10 pulses/s", "Digit 3 with 60% break",
             wave([(1, 3_000_000), (0, 2_000_000)] * 3),
             "https://dl.ojocv.gov.et/admin_/book/understanding%20telephone%20electronics%204th%20edition.pdf")
    yield Example("card", "IBM punched card reader", "Strobed", "Acquire two 12-row Hollerith columns",
                  "UI + UIO0–3 data, UIO7 strobe, UO output", reader(True),
                  "https://www.columbia.edu/cu/computinghistory/029.html")
    yield Example("paper", "Paper tape reader", "Strobed", "Acquire eight parallel bits per sprocket",
                  "UI data, UIO7 strobe, UO output", reader(False),
                  "https://en.wikipedia.org/wiki/Punched_tape")
