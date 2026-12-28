"""Magnetic media, infrared printing and the 1-Wire temperature iButton.

All timings assume a 50 MHz core. Disk writes use a level that toggles on
each flux reversal. The MFM input is a pulse per reversal from a read channel.
"""
from binascii import crc_hqx
from itertools import groupby

from engine import Example, delay


FLOPPY = "https://docs.mamedev.org/techspecs/floppy.html"


def _bits(value, n):
    return [(value >> k) & 1 for k in reversed(range(n))]


def _marks(pattern):
    return [i for i, bit in enumerate(pattern) if bit]


def _flux(groups, *, more=False):
    """Compress repeated disk symbols on the chip. One cell is 4 µs.

    The first cell of each symbol is a reversal. SUB, BZ and JMP at the
    end of a repetition consume the same time as SUB, BZ and the next LDI.
    """
    code = ""
    for j, (count, cells) in enumerate(groups):
        if cells[0] != 1 or not 1 <= count <= 256:
            raise ValueError("invalid disk symbol or count")
        marks = _marks(cells)
        code += f"LDI R2, {count % 256}\nmark{j}: "
        for i, (a, b) in enumerate(zip(marks, marks[1:] + [len(cells)])):
            code += "XOR R0, R1\nOUT UO_OUT, R0\n"
            remaining = (b - a) * 200 - 2
            if b < len(cells):
                code += delay(remaining, f"gap{j}_{i}")
            elif j == len(groups) - 1:
                if count != 1:
                    raise ValueError("end the page on one non-repeating symbol")
                if more:
                    code += (delay(remaining - 6, "page_gap")
                             + "LDI R2, page(p1)\nWCTL PM_PAGE, R2\nLDI R2, 0\nWCTL RUN, R2\n")
                else:
                    code += "HALT\n"
            else:
                code += (delay(remaining - 3, f"gap{j}")
                         + f"SUB R2, R1\nBZ next{j}\nJMP mark{j}\nnext{j}:\n")
    return code


def disk_ii():
    """Apple II 16-sector format. Emit a full data field filled with 0xA5."""
    gcr = bytes.fromhex(
        "96 97 9A 9B 9D 9E 9F A6 A7 AB AC AD AE AF B2 B3 "
        "B4 B5 B6 B7 B9 BA BB BC BD BE BF CB CD CE CF D3 "
        "D6 D7 D9 DA DB DC DD DE DF E5 E6 E7 E9 EA EB EC "
        "ED EE EF F2 F3 F4 F5 F6 F7 F9 FA FB FC FD FE FF")
    payload = bytes([0xA5]) * 256
    # 86 auxiliary symbols pack the bit-reversed low pairs, followed by
    # 256 high-six-bit symbols. Only two pairs fit in the last two groups.
    aux = [0] * 86
    for i, value in enumerate(payload):
        pair = ((value & 1) << 1) | ((value & 2) >> 1)
        aux[i % 86] |= pair << (2 * (i // 86))
    values = aux + [b >> 2 for b in payload]
    symbols = [gcr[a ^ b] for a, b in zip([0] + values, values + [0])]
    runs = [(len(list(group)), _bits(symbol, 8)) for symbol, group in groupby(symbols)]
    # 10-cell self-sync words, data prologue, 6-and-2 GCR and epilogue.
    start = [(6, [1] * 8 + [0, 0])] + [(1, _bits(v, 8)) for v in (0xD5, 0xAA, 0xAD)]
    end = [(1, _bits(v, 8)) for v in (0xDE, 0xAA, 0xEB)]
    return ["LDI R1, 1\n" + _flux(start + runs[:5], more=True), _flux(runs[5:] + end)]


def commodore():
    """Select one representative header per speed zone using UI1:0."""
    gcr = [10, 11, 18, 19, 14, 15, 22, 23, 9, 25, 26, 27, 13, 29, 30, 21]
    dispatch = """LDI R1, 1
IN R2, UI_IN
LDI R3, 3
AND R2, R3
SHF R2, LEFT
SHF R2, LEFT
SHF R2, LEFT
SHF R2, LEFT
BZ outer
WCTL PM_PAGE, R2
WCTL RUN, R0
outer: WAIT 2
"""
    pages = []
    for zone, track in enumerate((1, 18, 25, 31)):
        # Ticks per cell doubled to represent half clocks in two zones.
        ticks2 = 325 + zone * 25

        def at(bit):
            return (bit * ticks2 + 1) // 2

        sector, id2, id1 = 2, 0x4D, 0x32
        header = [8, track ^ sector ^ id2 ^ id1, sector, track, id2, id1, 15, 15]
        cells = [1] * 40
        for byte in header:
            cells += _bits(gcr[byte >> 4], 5) + _bits(gcr[byte & 15], 5)
        marks = _marks(cells)
        # Compress 38 of the 40 sync cells in pairs, preserving phase.
        s = (dispatch if zone == 0 else "") + "LDI R2, 19\npair: "
        toggle = "XOR R0, R1\nOUT UO_OUT, R0\n"
        s += (toggle + delay(at(1) - 2, "odd") + toggle
              + delay(at(2) - at(1) - 4, "even") + "SUB R2, R1\nBNZ pair\n")
        for a, b in zip(marks[38:], marks[39:]):
            s += toggle + delay(at(b) - at(a) - 2, f"mark{a}")
        pages.append(s + toggle + "HALT\n")
    return pages


def fm():
    """IBM FM ID address mark with missing clocks, CHRN and CRC."""
    header = bytes([0xFE, 3, 0, 7, 0])
    crc = crc_hqx(header, 0xFFFF).to_bytes(2, "big")
    groups = [(6, _bits(0xAAAA, 16)), (1, _bits(0xF57E, 16))]
    for value in header[1:] + crc:
        groups.append((1, [cell for b in _bits(value, 8) for cell in (1, b)]))
    return ["LDI R1, 1\n" + _flux(groups[:4], more=True), _flux(groups[4:])]


def mfm():
    """Re-phase every reversal. Decode 2T/3T/4T intervals at T=1 µs.

    An initial clock pulse establishes phase. Each reversal identifies the
    next one or two data bits according to which slot (clock/data) carried
    the preceding pulse. The exceptional clock-to-clock 4T spacing allows
    the missing clock in the sync mark. A gap ends the read.
    """
    program = """LDI R1, 1
WCTL UIO_DIR, R1
LDI R0, 8
WCTL PM_ADDR, R0
prime: IN R0, UI_IN
AND R0, R1
BZ prime
WAIT 25
JMP clock
"""
    transitions = {
        "clock": [("0", "clock"), ("1", "data"), ("00", "clock")],
        "data": [("1", "data"), ("00", "clock"), ("01", "data")],
    }
    for phase, choices in transitions.items():
        # Five clocks per poll. Relative sample windows start at 70, 126
        # and 177 clocks after the preceding reversal was detected.
        program += f"{phase}: WAIT 38\n"
        for n, tries in enumerate((11, 10, 15)):
            tag = f"{phase}{n}"
            program += (f"LDI R3, {tries}\npoll{tag}: IN R0, UI_IN\nAND R0, R1\n"
                        f"BNZ got{tag}\nSUB R3, R1\nBNZ poll{tag}\n")
        program += "HALT\n"
        for n, (bits, following) in enumerate(choices):
            program += f"got{phase}{n}: "
            for i, bit in enumerate(bits):
                tag = f"{phase}{n}_{i}"
                program += ("SHF R2, LEFT\n" + ("OR R2, R1\n" if bit == "1" else "NOP\n")
                            + "RCTL R0, PM_ADDR\nSUB R0, R1\nWCTL PM_ADDR, R0\n"
                            + f"BNZ skip{tag}\nOUT UO_OUT, R2\nOUT UIO_OUT, R1\n"
                            + "LDI R0, 0\nOUT UIO_OUT, R0\nLDI R0, 8\nWCTL PM_ADDR, R0\n"
                            + f"JMP next{tag}\nskip{tag}: WAIT 6\nnext{tag}:\n")
            if len(bits) == 1:
                program += "WAIT 12\n"
            program += f"JMP {following}\n"
    return program


def hp_printer():
    """Send A and line feed to an HP 82240B. Seven IR pulses per burst."""
    # The first three half-bit intervals carry START bursts. Four Hamming
    # parity bits precede the eight data bits, all sent most significant first.
    bursts = []
    for i, byte in enumerate(b"A\n"):
        parity = [bin(byte & mask).count("1") & 1 for mask in (0x78, 0xE6, 0xD5, 0x8B)]
        bursts.extend([30 * i + n for n in range(3)])
        for j, value in enumerate(parity + _bits(byte, 8)):
            bursts.append(30 * i + 3 + 2 * j + (1 - value))

    pages = ["LDI R1, 1\n"]
    for j, start in enumerate(bursts):
        pages[-1] += (f"LDI R2, 7\npulse{j}: OUT UO_OUT, R1\n"
                      "WAIT 255\nWAIT 255\nWAIT 249\nOUT UO_OUT, R0\n"
                      "WAIT 255\nWAIT 255\nWAIT 247\nSUB R2, R1\n"
                      f"BNZ pulse{j}\n")
        if j == len(bursts) - 1:
            pages[-1] += "HALT\n"
            break
        # A half-bit is 14 reference cycles. Use 21,362 clocks so seven
        # intervals never exceed 98 cycles of an exact 32,768 Hz reference.
        gap = (bursts[j + 1] - start) * 21_362 - 7 * 1526 - 1
        split = j in (7, 14, 22)
        pages[-1] += delay(gap - (5 if split else 0), f"space{j}")
        if split:
            pages[-1] += (f"LDI R2, page(p{len(pages)})\nWCTL PM_PAGE, R2\n"
                          "LDI R2, 0\nWCTL RUN, R2\n")
            pages.append("")
    return pages


def ibutton():
    """Single DS1920 Read ROM, standard 1-Wire speed. Open drain only."""
    # 500 µs reset low, sample presence 70 µs after release, allow recovery.
    s = ("LDI R1, 1\nLDI R0, 0\nOUT UIO_OUT, R0\nWCTL UIO_OD, R1\n"
         + delay(24_999, "reset") + "OUT UIO_OUT, R1\n"
         + delay(3499, "presence") + "IN R0, UIO_IN\nAND R0, R1\nBNZ absent\n"
         + delay(21_497, "recovery"))
    for i in range(8):
        duration = 300 if (0x33 >> i) & 1 else 3000
        s += ("OUT UIO_OUT, R0\n" + delay(duration - 1, f"low{i}")
              + "OUT UIO_OUT, R1\n"
              + delay(3500 - duration - 1 - (10 if i == 7 else 0), f"high{i}"))
    # Reflected CRC-8/MAXIM-DOW, initialized to zero. Issue read slots every
    # 70 µs and sample 13 µs after each falling edge. Assemble LSB first.
    s += """LDI R2, 0x27
WCTL CRC_CFG, R2
LDI R2, 0x8C
WCTL CRC_POLY, R2
LDI R2, 0x27
WCTL CRC_CFG, R2
LDI R2, 8
WCTL PM_ADDR, R2
LDI R3, 8
LDI R2, 0
slot: OUT UIO_OUT, R0
WAIT 255
WAIT 42
OUT UIO_OUT, R1
WAIT 255
WAIT 92
IN R0, UIO_IN
AND R0, R1
WCTL CRC_BIT, R0
SHF R2, RIGHT
""" + "SHF R0, LEFT\n" * 7
    s += """OR R2, R0
LDI R0, 0
SUB R3, R1
BZ report
WAIT 6
JMP next
report: OUT UO_OUT, R2
RCTL R3, PM_ADDR
SUB R3, R1
WCTL PM_ADDR, R3
BZ finish
LDI R3, 8
WAIT 1
next: WAIT 9
""" + "WAIT 255\n" * 11
    return s + """JMP slot
finish: RCTL R3, CRC_NEXT
AND R3, R3
LDI R3, 0xA5
BZ done
LDI R3, 0x5A
done: OUT UO_OUT, R3
HALT
absent: LDI R3, 255
OUT UO_OUT, R3
HALT
"""


def examples():
    yield Example("disk_ii", "Apple II Disk II", "4 µs cell",
                  "Write a full 256-byte 6-and-2 data field with self-sync and XOR checksum",
                  "UO0 flux polarity", disk_ii(),
                  "https://github.com/TomHarte/CLK/wiki/Apple-GCR-disk-encoding")
    yield Example("c1541", "Commodore 1541 GCR", "3.25–4 µs cell",
                  "Write one 4-to-5 GCR sector header per selectable density zone",
                  "UI1:0 zone, UO0 flux polarity", commodore(),
                  "https://www.c64copyprotection.com/wp-content/uploads/2012/11/Copy-II_64-128_V4.0_Manual.pdf#page=86")
    yield Example("mfm", "PC floppy MFM", "500 kbit/s",
                  "Recover bytes from clock-aligned flux pulses including missing-clock A1 marks",
                  "UI0 read pulses, UO recovered byte, UIO0 byte strobe", mfm(), FLOPPY)
    yield Example("fm", "FM floppy", "125 kbit/s",
                  "Write sync, missing-clock ID address mark, sector header and CRC-16",
                  "UO0 flux polarity", fm(), FLOPPY)
    yield Example("hp_ir", "HP calculator infrared printer", "32.768 kHz carrier",
                  "Two HP 82240B characters with error-correction bits, carrier and frame gap",
                  "UO0 IR TX", hp_printer(),
                  "https://www.keesvandersanden.nl/calculators/downloads/82240bte.pdf")
    yield Example("ibutton", "Dallas iButton", "70 µs slot",
                  "Single DS1920 Read ROM with presence detection and CRC-8",
                  "UIO0 bus, open drain, UO bytes then status", ibutton(),
                  "https://www.analog.com/media/en/technical-documentation/data-sheets/ds1920.pdf")
