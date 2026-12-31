"""Controller ports at the digital side of a level shifter, 50 MHz clock.

The programs expose raw reports to a host. Each poll starts after MODE drops.
Inputs on unused lines are ignored. The host must reset on a missing Joybus
reply. The two RC examples require external discharge/timer and comparator
circuits. The console and computer names identify the signalling formats.
"""
from engine import Example, delay, wave


def _drive(mask=255):
    """Preload the latch before enabling the UIO outputs."""
    return f"LDI R0, 0\nOUT UIO_OUT, R0\nLDI R0, {mask}\nWCTL UIO_DIR, R0\n"


JOYSTICK = """LDI R1, 31
scan: IN R0, UIO_IN
XOR R0, R1
AND R0, R1
OUT UO_OUT, R0
JMP scan
"""

# Two more contacts than the eight dedicated outputs can display.
NEO_GEO = _drive(0x30) + """LDI R0, 255
LDI R1, 3
scan: IN R2, UI_IN
IN R3, UIO_IN
XOR R2, R0
XOR R3, R1
AND R3, R1
SHF R3, LEFT
SHF R3, LEFT
SHF R3, LEFT
SHF R3, LEFT
OUT UO_OUT, R2
OUT UIO_OUT, R3
JMP scan
"""


def _rc(mask, initial):
    """A single simultaneous read per tick, including coincident crossings.

    Start the external timing circuit with a 5 us pulse. At each change
    emit the 10 us timestamp, then the new vector one cycle later. The
    host recovers individual axis times by XORing adjacent vectors.
    """
    return _drive() + f"""LDI R0, 128
OUT UO_OUT, R0
WAIT 247
LDI R0, {initial}
OUT UO_OUT, R0
MOV R1, R0
LDI R0, 1
WAIT 255
WAIT 240
sample: IN R3, UI_IN
LDI R2, {mask}
AND R3, R2
XOR R1, R3
BZ unchanged
OUT UIO_OUT, R0
OUT UO_OUT, R3
JMP next
unchanged: WAIT 2
next: MOV R1, R3
LDI R2, 1
ADD R0, R2
BZ done
WAIT 255
WAIT 230
JMP sample
done: HALT
"""


def _multiplex(selectors, mask, *, clear=False):
    """Scan active-low banks with 5 us slots and a 200 ns result strobe."""
    src = _drive(mask)
    if clear:
        # PC Engine SEL high, pulse CLR to reset the controller chain.
        src += "LDI R0, 1\nOUT UO_OUT, R0\nWAIT 97\nLDI R0, 3\nOUT UO_OUT, R0\nWAIT 97\n"
    for sel in selectors:
        src += f"""LDI R0, {sel}
OUT UO_OUT, R0
WAIT 95
IN R1, UI_IN
LDI R2, {mask}
AND R1, R2
XOR R1, R2
OUT UIO_OUT, R1
LDI R0, {sel | 128}
OUT UO_OUT, R0
WAIT 7
LDI R0, {sel}
OUT UO_OUT, R0
WAIT 134
"""
    return src + "LDI R0, 1\nOUT UO_OUT, R0\nHALT\n"


def _shift_pad(count, *, latch=True):
    """NES/SNES latch and shift, or clock two consecutive 3DO pad words.

    Each byte appears on UIO in wire order, first bit in bit 7. The
    controller can shift the next bit on the rising edge of CLK. We sample
    five clocks before it. UO2 pulses on every complete byte.
    """
    half = 300 if latch else 100
    src = _drive()
    if latch:
        src += "LDI R0, 3\nOUT UO_OUT, R0\n" + delay(598, "lat")
    src += "LDI R0, 1\nOUT UO_OUT, R0\n"
    src += delay((300 if latch else 25000) - 4, "idle")
    src += "LDI R1, 1\n"
    for i in range(count):
        src += f"""LDI R3, 8
bit{i}: LDI R0, 0
OUT UO_OUT, R0
{delay(half - 6, f'setup{i}')}IN R0, UI_IN
AND R0, R1
SHF R2, LEFT
OR R2, R0
LDI R0, 1
OUT UO_OUT, R0
SUB R3, R1
BZ push{i}
{delay(half - 5, f'hi{i}')}JMP bit{i}
push{i}: OUT UIO_OUT, R2
LDI R0, 5
OUT UO_OUT, R0
WAIT 9
LDI R0, 1
OUT UO_OUT, R0
"""
        src += delay(half - 20, f"next{i}")
    return src + "HALT\n"


def _joybus(request, size):
    """MSB first. UIO0 is open drain, UIO1 strobes each received byte."""
    src = """LDI R1, 1
OUT UIO_OUT, R1
LDI R0, 2
WCTL UIO_DIR, R0
WCTL UIO_OD, R1
LDI R2, 0
WAIT 95
"""
    for byte in request:
        for bit in range(7, -1, -1):
            low = 50 if byte & (1 << bit) else 150
            src += f"""OUT UIO_OUT, R2
WAIT {low - 2}
OUT UIO_OUT, R1
WAIT {198 - low}
"""
    src += "OUT UIO_OUT, R2\nWAIT 48\nOUT UIO_OUT, R1\n"
    # Reacquire each falling edge. The +/-2 cycle polling uncertainty is
    # small compared to the 50-cycle margin at either side of the sample.
    for i in range(size):
        src += f"""LDI R3, 8
start{i}: IN R0, UIO_IN
AND R0, R1
BNZ start{i}
WAIT 96
IN R0, UIO_IN
AND R0, R1
SHF R2, LEFT
OR R2, R0
finish{i}: IN R0, UIO_IN
AND R0, R1
BZ finish{i}
SUB R3, R1
BNZ start{i}
OUT UO_OUT, R2
LDI R0, 3
OUT UIO_OUT, R0
OUT UIO_OUT, R1
"""
    return src + "HALT\n"


def _link(rate, value):
    """Internal-clock Game Boy transfer. Round each edge independently."""
    src = _drive() + "LDI R0, 1\nOUT UO_OUT, R0\n"
    elapsed = 0
    for i in range(8):
        bit = value >> (7 - i) & 1
        for clk in (0, 1):
            edge = round((2 * i + clk + 1) * 25_000_000 / rate)
            src += delay(edge - elapsed - 2, f"half{i}_{clk}")
            src += f"LDI R0, {2 * bit + clk}\nOUT UO_OUT, R0\n"
            elapsed = edge
        src += "IN R2, UI_IN\nLDI R3, 1\nAND R2, R3\nSHF R1, LEFT\nOR R1, R2\n"
        elapsed += 5
    return src + "OUT UIO_OUT, R1\nHALT\n"


def _mouse(st):
    """Eight X steps and four reverse Y steps. DE9 pins 1 and 4 swap."""
    runs = []
    for step in range(9):
        x, y = step % 4, (-(step // 2)) % 4
        xb, yb = (x ^ (x >> 1)) & 1, (y ^ (y >> 1)) & 1
        if st:
            yb, xb = xb, yb
        pins = yb | (x & 2) | ((y & 2) << 1) | (xb << 3)
        buttons = (0 if 1 <= step < 4 else 16) | (0 if 5 <= step < 8 else 32)
        runs.append((pins | buttons, 2500))
    return wave(runs)


def _maple():
    """Transmit Device Info to port A, main unit. External line driver.

    See also https://mc.pp.se/dc/maplewire.html for sync and end sequences.
    The two pins swap clock and data roles on every successive frame bit.
    """
    sync = [(3, 100), (2, 12)] + [(0, 13), (2, 12)] * 4 + [(3, 12)]
    runs = []
    clock, data = 1, 2
    for byte in (0, 0, 0x20, 1, 0x21):
        for bit in reversed(range(8)):
            level = data if byte >> bit & 1 else 0
            runs.extend(((clock, 8), (clock | level, 8), (level, 9)))
            clock, data = data, clock
    end = [(3, 12), (1, 13), (0, 12), (1, 13), (0, 12), (1, 13), (3, 100)]
    return wave(sync + runs + end)


def _psx():
    """Poll in digital mode. End the transaction on a missing or stuck ACK."""
    pages = []
    src = _drive() + """LDI R0, 7
OUT UO_OUT, R0
WAIT 97
LDI R0, 3
OUT UO_OUT, R0
""" + delay(497, "select")
    for i, tx in enumerate((1, 0x42, 0, 0, 0)):
        src += "LDI R2, 128\n"
        for bit in range(8):
            cmd = 2 * (tx >> bit & 1)
            src += f"""LDI R0, {cmd}
OUT UO_OUT, R0
WAIT 97
LDI R0, {cmd + 1}
OUT UO_OUT, R0
IN R0, UI_IN
AND R0, R2
SHF R1, RIGHT
OR R1, R0
"""
            if bit < 7:
                src += "WAIT 93\n"
        src += """OUT UIO_OUT, R1
LDI R0, 11
OUT UO_OUT, R0
WAIT 9
LDI R0, 3
OUT UO_OUT, R0
"""
        if i < 4:
            # Retain any low seen over 18 us. Require release by the next byte.
            src += f"""LDI R1, 1
LDI R3, 1
LDI R2, 150
ack{i}: IN R0, UI_IN
AND R1, R0
WAIT 1
SUB R2, R3
BNZ ack{i}
AND R1, R1
BNZ abort
IN R0, UI_IN
AND R0, R3
BZ abort
"""
            if i % 2:
                src += f"LDI R0, page(p{len(pages) + 1})\nWCTL PM_PAGE, R0\n"
                src += "LDI R0, 0\nWCTL RUN, R0\n"
            else:
                src += "WAIT 69\n"
        else:
            src += "WAIT 18\n"
        if i % 2 or i == 4:
            pages.append(src + "abort: LDI R0, 7\nOUT UO_OUT, R0\nHALT\n")
            src = "WAIT 64\n"
    return pages


def _nunchuk():
    """Read a prepared six-byte report at 0x52. No clock stretching.

    SDA is released during the address ACK and data phases. Both lines
    require pull-ups. The host ACKs five bytes, then NACKs and sends STOP.
    """
    src = """LDI R0, 3
OUT UIO_OUT, R0
WCTL UIO_OD, R0
LDI R1, 1
WAIT 249
LDI R0, 2
OUT UIO_OUT, R0
"""
    # R1 also holds the level for SCL low and SDA released.
    def low(level, wait):
        if level:
            return f"WAIT {wait + 1}\nOUT UIO_OUT, R1\n"
        return f"WAIT {wait}\nLDI R0, 0\nOUT UIO_OUT, R0\n"

    sda = 0
    for bit in reversed(range(8)):
        prev, sda = sda, 0xA5 >> bit & 1
        src += low(prev, 247) + low(sda, 7)
        src += f"WAIT 237\nLDI R0, {sda | 2}\nOUT UIO_OUT, R0\n"
    src += low(1, 247) + """WAIT 247
LDI R0, 3
OUT UIO_OUT, R0
WAIT 123
IN R0, UIO_IN
AND R0, R1
BNZ nack
WAIT 119
LDI R3, 8
LDI R0, 1
"""
    for i in range(6):
        ack = int(i == 5)
        src += f"""read{i}: OUT UIO_OUT, R0
WAIT 8
OUT UIO_OUT, R1
WAIT 237
LDI R0, 3
OUT UIO_OUT, R0
WAIT 123
IN R0, UIO_IN
AND R0, R1
SHF R2, LEFT
OR R2, R0
MOV R0, R1
SUB R3, R1
WAIT 117
BNZ read{i}
OUT UIO_OUT, R1
OUT UO_OUT, R2
WAIT 6
LDI R0, {ack}
OUT UIO_OUT, R0
WAIT 237
LDI R0, {ack + 2}
OUT UIO_OUT, R0
WAIT 246
LDI R3, 8
LDI R0, {ack}
"""
    return src + """stop: OUT UIO_OUT, R0
WAIT 7
LDI R0, 0
OUT UIO_OUT, R0
WAIT 237
LDI R0, 2
OUT UIO_OUT, R0
WAIT 247
LDI R0, 3
OUT UIO_OUT, R0
HALT
nack: WAIT 119
LDI R0, 1
JMP stop
"""


def examples():
    yield Example(
        "atari_joystick", "Atari 2600 joystick", "Asynchronous",
        "Scan five active-low contacts every 100 ns.",
        "UIO0..4 up, down, left, right, fire → UO0..4 pressed",
        JOYSTICK, "https://nakardo.github.io/emu-docs/Atari%202600/Controllers/2600cont.html")
    yield Example(
        "atari_paddles", "Atari 2600 paddles", "10 µs resolution",
        "Time two rising comparator edges after discharging external RC networks.",
        "UO7 discharge, UI0..1 comparators → UO0..1 levels, UIO elapsed ticks",
        _rc(3, 0), "https://alienbill.com/2600/101/docs/stella.html")
    yield Example(
        "nes", "NES controller", "83.33 kHz",
        "Latch and read eight raw button bits, first bit in bit 7.",
        "UO0 clock, UO1 latch, UI0 data → UIO byte, UO2 valid",
        _shift_pad(1), "https://www.nesdev.org/wiki/4021")
    yield Example(
        "snes", "SNES controller", "83.33 kHz",
        "Latch and read 16 bits including the four trailing bits.",
        "UO0 clock, UO1 latch, UI0 data → UIO bytes, UO2 valid",
        _shift_pad(2), "https://pages.hmc.edu/harris/class/e155/projects02/snes.pdf#page=5")
    yield Example(
        "n64_joybus", "Nintendo 64 Joybus", "250 kbit/s",
        "Send status command 01 and receive four bytes. Reset on absent reply.",
        "UIO0 open-drain bus → UO bytes, UIO1 valid",
        _joybus([1], 4),
        "https://sites.google.com/site/consoleprotocols/home/nintendo-joy-bus-documentation/n64-specific/standardcontroller")
    yield Example(
        "gamecube", "GameCube controller", "250 kbit/s",
        "Send poll 40 03 00 and receive eight bytes. Reset on absent reply.",
        "UIO0 open-drain bus → UO bytes, UIO1 valid",
        _joybus([0x40, 3, 0], 8), "https://www.int03.co.uk/crema/hardware/gamecube/gc-control.htm")
    yield Example(
        "genesis3", "Sega Genesis 3-button", "5 µs per bank",
        "Read the two six-bit button banks.",
        "UO0 select, UI0..5 data → UIO0..5 pressed, UO7 valid",
        _multiplex((1, 0), 63),
        "https://www.raspberryfield.life/2019/02/15/sega-mega-drive-genesis-3-button-abc-controller/")
    yield Example(
        "genesis6", "Sega Genesis 6-button", "40 µs scan",
        "Scan eight phases including the extended buttons from an idle pad.",
        "UO0 select, UI0..5 data → UIO0..5 inverted banks, UO7 valid",
        _multiplex((1, 0) * 4, 63),
        "https://www.raspberryfield.life/2019/03/25/sega-mega-drive-genesis-6-button-xyz-controller/")
    yield Example(
        "saturn", "Sega Saturn controller", "5 µs per bank",
        "Read all four nibbles of a digital pad.",
        "UO0..1 S0/S1, UI0..3 data → UIO0..3 pressed, UO7 valid",
        _multiplex((3, 2, 1, 0), 15), "https://www.hardwarebook.info/Saturn_controller")
    yield Example(
        "dreamcast_maple", "Dreamcast Maple", "2 Mbit/s",
        "Transmit a Device Info request to the main unit on port A, including XOR.",
        "UO0 SDCKA, UO1 SDCKB → external driver", _maple(), "https://www.dreamcast.wiki/Maple_bus")
    yield Example(
        "playstation", "PlayStation 1/2", "250 kHz",
        "Poll a digital-mode pad in full duplex and abort on missing ACK.",
        "UO0..2 CLK/CMD/ATT, UI7 DAT, UI0 ACK → UIO bytes, UO3 valid",
        _psx(), "https://nakardo.github.io/emu-docs/PlayStation/psxcont/")
    link = "https://eldred.fr/pandocs/Serial_Data_Transfer_%28Link_Cable%29.html"
    for key, title, rate, tx in (
        ("gameboy", "Game Boy Link Cable", 8192, 0x6A),
        ("gameboy_color", "Game Boy Color fast link", 262144, 0xB3),
    ):
        yield Example(
            key, title, f"{rate / 1000} kHz",
            "Supply clock and exchange one byte in full duplex, MSB first.",
            "UO0 clock, UO1 serial out, UI0 serial in → UIO received byte",
            _link(rate, tx), link)
    yield Example(
        "pc_engine", "PC Engine / TurboGrafx-16", "5 µs per bank",
        "Pulse CLR and read direction and button nibbles from a two-button pad.",
        "UO0 SEL, UO1 CLR, UI0..3 data → UIO0..3 pressed, UO7 valid",
        _multiplex((1, 0), 15, clear=True), "https://github.com/pce-devel/PCE_Controller_Info")
    yield Example(
        "neo_geo", "Neo Geo AES", "Asynchronous",
        "Scan ten contacts every 240 ns, sampling the ports 20 ns apart.",
        "UI directions and ABCD, UIO0..1 start/select → UO and UIO4..5 pressed",
        NEO_GEO, "https://www.infania.net/misc/hardwarebook/connector/userinput/neogeojoystick.html")
    yield Example(
        "wii_nunchuk", "Wii Nunchuk", "100 kHz",
        "Read six bytes from a prepared report at I²C address 0x52, no stretching.",
        "UIO0 SDA, UIO1 SCL open drain → UO report bytes",
        _nunchuk(), "https://dejazzer.com/coen4720/labs/lab7_nunchuck.pdf")
    for st, key, name in ((False, "amiga_mouse", "Amiga mouse"), (True, "atari_st_mouse", "Atari ST mouse")):
        yield Example(
            key, name, "20k / 10k edges/s",
            "Emulate two quadrature axes moving in opposite directions and two clicks.",
            "UO0..3 DE9 pins 1..4, UO4..5 left/right contacts",
            _mouse(st), "https://www.kameli.net/marq/?p=1150")
    yield Example(
        "pc_gameport", "PC gameport", "10 µs resolution",
        "Time four falling edges from external one-shots in parallel.",
        "UO7 trigger, UI0..3 timers → UO0..3 levels, UIO elapsed ticks",
        _rc(15, 15), "https://book.martypc.net/io-devices/game-port")
    yield Example(
        "three_do", "3DO controller", "250 kHz",
        "Read two daisy-chained 16-bit pads after a 500 µs frame gap.",
        "UO0 clock, UI0 serial data → UIO bytes, UO2 valid",
        _shift_pad(4, latch=False), "https://github.com/retronicdesign/USBJoystickAdapter_v3.2/wiki/3DO-joypad")
