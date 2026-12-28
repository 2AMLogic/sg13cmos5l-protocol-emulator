"""Retro serial peripherals, 50 MHz. Run with external transceivers as needed.

The clocked receivers expect a live peer. They wait for an edge indefinitely
if the peer stalls. Restart from reset to abandon an incomplete transfer.
"""
from engine import Example, delay


def _io(release, outputs):
    """Set the open drain lines to released before enabling any drivers."""
    return f"""LDI R0, {release}
OUT UIO_OUT, R0
WCTL UIO_OD, R0
LDI R0, {outputs}
WCTL UIO_DIR, R0
"""


def _wait(label, high, interval=64):
    """Poll a UIO clock masked by R1. Clobbers only R0 and flags."""
    branch = "BZ" if high else "BNZ"
    return f"{label}: WAIT {interval - 4}\nIN R0, UIO_IN\nAND R0, R1\n{branch} {label}\n"


def _iec():
    """One slow serial byte at a previously addressed IEC listener.

    Pull DATA low while busy. Once the talker releases CLK, release DATA
    and detect EOI from the absence of the first CLK low for 200 us.
    CLK and DATA levels are physical. Bit value 1 leaves DATA high.
    See https://skoolkid.github.io/sk6502/c64rom/asm/ED40.html
    """
    src = _io(128, 6) + """LDI R0, 0
OUT UIO_OUT, R0
LDI R1, 1
""" + _wait("ready", True)
    src += f"""LDI R0, 128
OUT UIO_OUT, R0
LDI R2, 100
timeout: WAIT 94
IN R0, UIO_IN
AND R0, R1
BZ ordinary
SUB R2, R1
BNZ timeout
LDI R0, 2
OUT UIO_OUT, R0
{delay(3998, 'confirm')}LDI R0, 130
OUT UIO_OUT, R0
{_wait('after_eoi', False)}LDI R3, 2
JMP receive
ordinary: LDI R3, 0
receive: LDI R2, 0
"""
    for i in range(8):
        src += _wait(f"valid{i}", True)
        src += """IN R0, UIO_IN
LDI R1, 128
AND R0, R1
SHF R2, RIGHT
OR R2, R0
LDI R1, 1
"""
        src += _wait(f"end{i}", False)
    return src + """OUT UO_OUT, R2
LDI R1, 4
OR R3, R1
OUT UIO_OUT, R3
HALT
"""


def _read_legacy_pc(at):
    """The IBM XT variant has two starting edges. AT uses odd parity."""
    src = "LDI R1, 1\nLDI R3, 0\n"
    frames = "SddddddddPT" if at else "STdddddddd"
    for i, field in enumerate(frames):
        # Read very close to the falling edge for the brief XT start bit.
        src += _wait(f"edge{i}", False)
        src += "IN R0, UIO_IN\nLDI R1, 128\nAND R0, R1\n"
        if field == "S":
            src += "BNZ error\n"
        elif field == "T":
            src += "BZ error\n"
        elif field == "d":
            src += "SHF R2, RIGHT\nOR R2, R0\n"
            if at:
                src += "XOR R3, R0\n"
        elif field == "P":
            src += "XOR R3, R0\nBZ error\n"
        src += "LDI R1, 1\n" + _wait(f"up{i}", True)
    return src + """OUT UO_OUT, R2
LDI R0, 131
OUT UIO_OUT, R0
HALT
error: LDI R0, 133
OUT UIO_OUT, R0
HALT
"""


def _at():
    """Send F4 (enable scanning), verify the ACK bit and read the reply.

    Command reference, IBM Personal Computer AT Technical Reference
    https://bitsavers.trailing-edge.com/pdf/ibm/pc/at/6183355_PC_AT_Technical_Reference_Mar86.pdf#page=159
    """
    src = _io(129, 6)
    src += f"""LDI R1, 1
LDI R0, 128
OUT UIO_OUT, R0
{delay(5998, 'inhibit')}LDI R0, 0
OUT UIO_OUT, R0
{delay(498, 'request')}LDI R0, 1
OUT UIO_OUT, R0
"""
    bits = [0xF4 >> n & 1 for n in range(8)]
    bits += [1 - sum(bits) % 2, 1]  # odd parity, stop
    for i, bit in enumerate(bits):
        src += _wait(f"tx{i}", False) + delay(850, f"setup{i}")
        src += f"LDI R0, {1 + 128 * bit}\nOUT UIO_OUT, R0\n"
        src += _wait(f"sample{i}", True)
    src += _wait("ack", False)
    src += "IN R0, UIO_IN\nLDI R1, 128\nAND R0, R1\nBNZ error\nLDI R1, 1\n"
    src += _wait("release", True)
    src += """LDI R0, page(p1)
WCTL PM_PAGE, R0
LDI R0, 0
WCTL RUN, R0
error: LDI R0, 133
OUT UIO_OUT, R0
HALT
"""
    return [src, _read_legacy_pc(True)]


def _amiga():
    """MSB of the Amiga code follows bit 0. Undo the inversion and rotation."""
    src = _io(1, 2) + "LDI R1, 128\nLDI R2, 0\n"
    for i in range(8):
        src += _wait(f"fall{i}", False) + _wait(f"rise{i}", True)
        src += "IN R0, UIO_IN\nLDI R1, 1\nAND R0, R1\n"
        src += "SHF R2, LEFT\n" if i < 7 else "SHF R0, LEFT\n" * 7
        src += "OR R2, R0\nLDI R1, 128\n"
    return src + f"""LDI R1, 255
XOR R2, R1
OUT UO_OUT, R2
{delay(1500, 'turnaround')}LDI R0, 2
OUT UIO_OUT, R0
{delay(4498, 'handshake')}LDI R0, 3
OUT UIO_OUT, R0
HALT
"""


def _mac():
    """Request the M0110 model byte using the keyboard-supplied clock.

    Drive the command on falling edges. Leave the last bit low through
    the keyboard's sample 80 us after the last rising edge.
    """
    src = _io(1, 2) + "LDI R1, 128\nWAIT 97\nLDI R0, 0\nOUT UIO_OUT, R0\n"
    for i in range(8):
        src += _wait(f"tx{i}", False, 250)
        src += f"LDI R0, {0x14 >> (7 - i) & 1}\nOUT UIO_OUT, R0\n"
        src += _wait(f"sample{i}", True, 250)
    src += delay(6000, "turnaround") + "LDI R0, 1\nOUT UIO_OUT, R0\n"
    for i in range(8):
        src += _wait(f"rx{i}", False, 250) + _wait(f"read{i}", True, 250)
        src += "IN R0, UIO_IN\nLDI R1, 1\nAND R0, R1\n"
        src += "SHF R2, LEFT\nOR R2, R0\nLDI R1, 128\n"
    return src + "OUT UO_OUT, R2\nLDI R0, 3\nOUT UIO_OUT, R0\nHALT\n"


def _sun():
    """Reset and then receive successive 1200 baud negative-logic 8N1 bytes."""
    # On the wire, reset (01) is high for start, low for bit 0, high for
    # seven bits, then low at stop. Reception runs until a framing error.
    src = "LDI R0, 255\nWCTL UIO_DIR, R0\n"
    prev = -503
    for i, bit in [(0, 1), (1, 0), (2, 1), (9, 0)]:
        now = round(i * 50_000_000 / 1200)
        src += delay(now - prev - 2, f"tx{i}") + f"LDI R0, {bit}\nOUT UO_OUT, R0\n"
        prev = now
    src += """listen: LDI R3, 128
start: WAIT 100
IN R0, UI_IN
AND R0, R3
BZ start
"""
    # Sample the middle of the start, data and stop bits. Delay loops
    # use R2/R3, preserving the accumulator in R1.
    prev = 2
    for i in range(10):
        now = round((i + 0.5) * 50_000_000 / 1200)
        src += delay(now - prev - 1, f"rx{i}")
        src += "IN R0, UI_IN\nLDI R3, 128\nAND R0, R3\n"
        if i == 0:
            src += "BZ listen\n"
            prev = now + 3
        elif i < 9:
            src += "SHF R1, RIGHT\nOR R1, R0\n"
            prev = now + 4
    return src + """BNZ error
LDI R0, 255
XOR R1, R0
OUT UIO_OUT, R1
LDI R0, 2
OUT UO_OUT, R0
WAIT 97
LDI R0, 0
OUT UO_OUT, R0
JMP listen
error: LDI R0, 4
OUT UO_OUT, R0
HALT
"""


def _lk201():
    """Set the selected LEDs. External RS-423 driver takes positive-logic TX."""
    src = """IN R1, UI_IN
LDI R0, 15
AND R1, R0
LDI R0, 128
OR R1, R0
LDI R0, 1
OUT UO_OUT, R0
"""
    prev = -500
    for i in range(21):
        edge = round(i * 50_000_000 / 4800)
        if 11 <= i <= 18:
            src += delay(edge - prev - 4, f"data{i}")
            src += "LDI R0, 1\nAND R0, R1\nSHF R1, RIGHT\nOUT UO_OUT, R0\n"
        else:
            if i in (0, 10):
                value = 0  # start
            elif i in (9, 19):
                value = 1  # stop
            elif i == 20:
                value = 3  # mark complete while leaving TX high
            else:
                value = 0x13 >> (i - 1) & 1
            src += delay(edge - prev - 2, f"frame{i}")
            src += f"LDI R0, {value}\nOUT UO_OUT, R0\n"
        prev = edge
    return src + "HALT\n"


def examples():
    yield Example(
        "commodore_iec", "Commodore IEC serial bus", "60 µs half-bit",
        "Receive one byte as an addressed listener, including EOI detection and ACK.",
        "UIO0 CLK, UIO7 DATA open drain → UO byte, UIO1 EOI, UIO2 valid",
        _iec(), "https://www.pagetable.com/201")
    yield Example(
        "ibm_xt", "IBM Model F XT keyboard", "Keyboard clock",
        "Read a scan code from the two-start-bit IBM variant.",
        "UIO0 clock, UIO7 data → UO scan code, UIO1 valid, UIO2 error",
        _io(129, 6) + _read_legacy_pc(False),
        "https://github.com/tmk/tmk_keyboard/wiki/IBM-PC-XT-Keyboard-Protocol")
    yield Example(
        "ibm_at", "IBM AT keyboard", "12.5 kHz",
        "Send enable scanning, check ACK bit and receive an odd-parity reply.",
        "UIO0 clock, UIO7 data open drain → UO reply, UIO1 valid, UIO2 error",
        _at(), "https://www.sra.uni-hannover.de/Lehre/WS23/L_BST/doc/ps2.html")
    yield Example(
        "sun_type4", "Sun Type 4 keyboard", "1,200 baud",
        "Send reset and read the inverted 8N1 response with stop-bit checks.",
        "UO0 TX, UI7 RX → UIO bytes, UO1 valid, UO2 framing error",
        _sun(), "https://github.com/tmk/tmk_keyboard/wiki/Sun-Keyboard-Protocol")
    yield Example(
        "lk201", "DEC LK201 keyboard", "4,800 baud",
        "Transmit the LED-enable command with a user-selected lamp mask.",
        "UI0..3 Wait/Compose/Lock/Hold → UO0 TX to RS-423 driver, UO1 done",
        _lk201(), "https://netbsd.org/docs/Hardware/Machines/DEC/lk201.html")
    yield Example(
        "amiga_keyboard", "Amiga keyboard", "60 µs per bit",
        "Decode an inverted, rotated key event and acknowledge for 90 µs.",
        "UIO7 KCLK, UIO0 KDAT open drain → UO code, UIO1 valid",
        _amiga(), "https://www.amigarealm.com/computing/knowledge/hardref/aph.htm")
    yield Example(
        "mac_m0110", "Macintosh M0110 keyboard", "400 / 330 µs per bit",
        "Request the keyboard model and read its reply using the keyboard clock.",
        "UIO7 clock, UIO0 data open drain → UO model, UIO1 valid",
        _mac(), "https://github.com/tmk/tmk_keyboard/wiki/Apple-M0110-Keyboard-Protocol")
