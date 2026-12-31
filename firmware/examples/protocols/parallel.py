"""Parallel ports, TI DBus and host terminal links at the transceiver pins."""
from engine import Example, wave


def examples():
    yield Example("centronics", "Centronics parallel printer", "1 µs strobe",
                  "Host prints OK and CR/LF with BUSY and ACK handshaking",
                  "UO data, UI0 BUSY, UI1 nACK, UIO0 nSTROBE open drain",
                  _centronics(b"OK\r\n"),
                  "https://vtda.org/docs/computing/Centronics/101_101A_101AL_102A_306_SpecificationsInterfaceInformation.pdf#page=10")
    yield Example("epp", "IEEE 1284 EPP", "Interlocked",
                  "Address write then data read with bus turnaround and peripheral WAIT",
                  "UIO data bus, UI0 WAIT, UO0–2 nWrite/nAddrStrobe/nDataStrobe, UO7:4 read nibbles, UO3 valid",
                  _epp(), "https://users.utcluj.ro/~baruch/sie/labor/IEEE1284/epp.pdf#page=4")
    yield Example("ti_link", "TI calculator link", "Asynchronous",
                  "Send one DBus byte LSB first with a two-wire handshake per bit",
                  "UIO0 tip and UIO1 ring open drain, UO0 byte complete",
                  _ti_link(0xC9), "https://debrouxl.github.io/tilp-linkguide/hardware.html")
    yield Example("ibm3270", "IBM 3270 coax", "2.3587 Mbit/s nominal",
                  "Emit a clean TT/AR response including quiesce, sync, even parity and termination",
                  "UO0 biphase data, UO1 enable to coax transceiver",
                  _terminal([1] + [0] * 10, 2_358_700, coax=True),
                  "https://bitsavers.trailing-edge.com/pdf/ibm/pc/3270/83X9705_IBM_3270_Connection_Technical_Reference_198704.pdf#page=14")
    # The single-frame Poll retains the station address. Frame bit 15
    # comes first, followed by bits 14..7 (command) and 6..4 (address).
    poll = [1] + [0x10 >> i & 1 for i in range(8)] + [3 >> i & 1 for i in range(3)]
    yield Example("ibm5250", "IBM 5250 twinax", "1 Mbit/s",
                  "Emit a system-unit Poll to station 3 with bit and frame synchronization",
                  "UO0 biphase data, UO1 enable to twinax transceiver",
                  _terminal(poll, 1_000_000),
                  "https://www.bitsavers.org/pdf/ibm/5250_5251/5250_Information_Display_System_to_S36_S38_AS400_System_Units_Product_Attachment_Information_198910.pdf#page=23")


def _centronics(message):
    # The printer must be ready with nACK inactive before each byte.
    # Sample ACK after deasserting the strobe and hold data until complete.
    code = """LDI R1, 1
LDI R2, 2
LDI R3, 0
OUT UIO_OUT, R3
"""
    for i, byte in enumerate(message):
        code += f"""ready{i}: IN R0, UI_IN
AND R0, R1
BNZ ready{i}
IN R0, UI_IN
AND R0, R2
BZ ready{i}
LDI R0, {byte}
OUT UO_OUT, R0
WAIT 48
WCTL UIO_OD, R1
WAIT 48
WCTL UIO_OD, R3
ack{i}: IN R0, UI_IN
AND R0, R2
BNZ ack{i}
idle{i}: IN R0, UI_IN
AND R0, R2
BZ idle{i}
"""
    return code + "OUT UO_OUT, R3\nHALT\n"


def _epp():
    # nWrite low for the address phase. Both strobes must wait for WAIT
    # low, and can only be released once WAIT is high. Float the data bus
    # before raising nWrite, then sample on the data strobe's trailing edge.
    return """LDI R2, 1
LDI R3, 0
LDI R1, 7
OUT UO_OUT, R1
LDI R1, 6
OUT UO_OUT, R1
LDI R0, 49
OUT UIO_OUT, R0
LDI R0, 255
WCTL UIO_DIR, R0
addr: IN R0, UI_IN
AND R0, R2
BNZ addr
LDI R0, 4
OUT UO_OUT, R0
taken: IN R0, UI_IN
AND R0, R2
BZ taken
OUT UO_OUT, R1
WAIT 2
WCTL UIO_DIR, R3
LDI R1, 7
OUT UO_OUT, R1
ready: IN R0, UI_IN
AND R0, R2
BNZ ready
LDI R0, 3
OUT UO_OUT, R0
valid: IN R0, UI_IN
AND R0, R2
BZ valid
IN R0, UIO_IN
OUT UO_OUT, R1
MOV R3, R0
SHF R0, LEFT
SHF R0, LEFT
SHF R0, LEFT
SHF R0, LEFT
LDI R2, 15
OR R0, R2
OUT UO_OUT, R0
WAIT 7
OUT UO_OUT, R1
LDI R2, 240
AND R3, R2
LDI R2, 15
OR R3, R2
OUT UO_OUT, R3
WAIT 7
OUT UO_OUT, R1
HALT
"""


def _ti_link(byte):
    # Released lines read high. Pull tip for zero or ring for one, wait
    # for the peer to pull the other line, release, then wait for idle.
    code = """LDI R1, 3
LDI R3, 0
OUT UIO_OUT, R3
"""
    for bit in range(9):
        code += f"""both{bit}: IN R0, UIO_IN
AND R0, R1
XOR R0, R1
BNZ both{bit}
"""
        if bit < 8:
            line = 1 << (byte >> bit & 1)
            code += f"""LDI R0, {line}
WCTL UIO_OD, R0
LDI R2, {3 ^ line}
ack{bit}: IN R0, UIO_IN
AND R0, R2
BNZ ack{bit}
WCTL UIO_OD, R3
"""
    return code + "LDI R0, 1\nOUT UO_OUT, R0\nHALT\n"


def _terminal(bits, rate, *, coax=False):
    # Five quiesce ones followed by a deliberate code violation, common
    # to the IBM coax and twinax line codes. One is high then low.
    phases = [1, 0] * 5 + [1] * 3 + [0] * 3
    for bit in bits + [sum(bits) % 2]:
        phases += [bit, 1 - bit]
    if coax:
        phases += [0, 1] + [0] * 4  # zero and two bit times without transitions
    else:
        phases += [0, 1] * 3  # fill bits
    edge = 0
    runs = []
    for i, level in enumerate(phases, 1):
        end = (i * 25_000_000 + rate // 2) // rate
        runs.append((2 | level, end - edge))
        edge = end
    return wave(runs + [(0, 2)])
