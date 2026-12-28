"""Small instruments implemented entirely by the 50 MHz instruction stream."""
from engine import Example, delay

ARCH = "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md"


def counter(mask=1, holdoff=0, divide=False):
    # Count once until every input has returned low. Coincidence requires
    # overlap at one sample, not merely two edges somewhere in a window.
    result = """MOV R0, R1
SHF R0, RIGHT
OUT UO_OUT, R0""" if divide else "OUT UO_OUT, R1"
    return f"""LDI R2, {mask}
LDI R3, 1
arm: IN R0, UIO_IN
AND R0, R2
XOR R0, R2
BNZ arm
ADD R1, R3
{result}
{f'WAIT {holdoff - 1}' if holdoff else ''}
release: IN R0, UIO_IN
AND R0, R2
BNZ release
JMP arm
"""


def timestamps(mode):
    # The low-byte read atomically snapshots the high byte. Each byte is
    # valid at the rising strobe on UIO6 (low) or UIO7 (high).
    def stamp():
        return """RCTL R0, CYC_LO
OUT UO_OUT, R0
LDI R1, 64
OUT UIO_OUT, R1
RCTL R0, CYC_HI
OUT UO_OUT, R0
LDI R1, 128
OUT UIO_OUT, R1
LDI R1, 0
OUT UIO_OUT, R1
"""
    def poll(label, branch):
        return f"{label}: IN R0, UIO_IN\nAND R0, R2\n{branch} {label}\n"
    start = """LDI R2, 1
LDI R1, 192
OUT UIO_OUT, R0
WCTL UIO_DIR, R1
"""
    second = {"period": poll("low", "BNZ") + poll("again", "BZ"),
              "width": poll("low", "BNZ"),
              "interval": "LDI R2, 2\n" + poll("stop", "BZ")}[mode]
    return start + poll("start", "BZ") + stamp() + second + stamp() + "HALT\n"


def trigger(gated=False):
    return f"""LDI R2, {3 if gated else 1}
LDI R1, 1
arm: IN R0, UIO_IN
AND R0, R2
XOR R0, R2
BNZ arm
WAIT 45
OUT UO_OUT, R1
WAIT 8
OUT UO_OUT, R0
HALT
"""


def periodic(states, ticks):
    # State-to-state periods include the LDI, OUT and final loop branch.
    body = "repeat:\n"
    for i, (value, n) in enumerate(zip(states, ticks)):
        body += f"LDI R0, {value}\nOUT UO_OUT, R0\n"
        body += delay(n - 2 - (i == len(states) - 1), f"state{i}")
    return body + "JMP repeat\n"


def quadrature():
    states = [0, 1, 3, 2]
    def wait(i):
        a = states[i]
        text = f"s{a}: IN R0, UIO_IN\nLDI R3, 3\nAND R0, R3\n"
        for val, op in ((states[(i+1) % 4], "ADD"), (states[i-1], "SUB")):
            text += f"""LDI R3, {val}
XOR R0, R3
BNZ skip{a}_{val}
{op} R1, R2
OUT UO_OUT, R1
JMP s{val}
skip{a}_{val}: XOR R0, R3
"""
        return text + f"JMP s{a}\n"
    # R2 must be the +/-1 constant during transitions. R3 is free at entry.
    return "LDI R2, 1\n" + "".join(wait(i) for i in range(4))


def spi_monitor():
    # Passive mode 0. Abandon an incomplete byte at chip-select release.
    body = "restart: LDI R1, 0\n"
    for i in range(8):
        body += f"""fall{i}: IN R0, UIO_IN
LDI R2, 1
AND R0, R2
BNZ fall{i}
rise{i}: IN R0, UIO_IN
MOV R3, R0
LDI R2, 4
AND R3, R2
BNZ restart
LDI R2, 1
AND R0, R2
BZ rise{i}
IN R0, UIO_IN
SHF R0, RIGHT
AND R0, R2
SHF R1, LEFT
OR R1, R0
"""
    return body + "OUT UO_OUT, R1\nJMP restart\n"


def manchester():
    # Training pulse spans one half-bit H. Each pass measures 5 clocks.
    # Sample in the second half of each following Manchester bit.
    # A 1 is low then high. UO shows the accumulated four bits.
    s = """LDI R2, 1
start: IN R0, UIO_IN
AND R0, R2
BZ start
measure: ADD R1, R2
IN R0, UIO_IN
AND R0, R2
NOP
BNZ measure
LDI R3, 0
"""
    for i in range(4):
        if i == 0:
            s += "MOV R0, R1\nSHF R0, RIGHT\nhalf: WAIT 2\nSUB R0, R2\nBNZ half\n"
        else:
            s += f"MOV R0, R1\nextra{i}: WAIT 2\nSUB R0, R2\nBNZ extra{i}\n"
        s += f"""MOV R0, R1
delay{i}: WAIT 2
SUB R0, R2
BNZ delay{i}
IN R0, UIO_IN
AND R0, R2
SHF R3, LEFT
OR R3, R0
OUT UO_OUT, R3
"""
    return s + "HALT\n"


def examples():
    def tool(key, name, rate, role, pins, code):
        return Example(key, name, rate, role, pins, code, ARCH)
    counts = "UIO0 input, UO count"
    yield tool("photon", "Photon counter", "4-cycle poll", "Count detector logic pulses, modulo 256", counts, counter())
    yield tool("coincidence", "Two-channel coincidence", "80 ns poll", "Count overlapping digital highs, rearm on both low",
               "UIO0/1 inputs, UO count", counter(3))
    for key, name, desc, mode in [
        ("reciprocal", "Reciprocal frequency counter", "Two rising-edge stamps, host computes 50 MHz / difference", "period"),
        ("pulse_width", "Pulse-width analyzer", "Rising and falling stamps", "width"),
        ("interval", "Time interval counter", "Start on channel 0, stop on channel 1", "interval"),
    ]:
        yield tool(key, name, "20 ns ticks", desc + ", 16-bit wrap",
                   "UIO0" + ("/1" if mode == "interval" else "") + " input, UIO6/7 strobes, UO bytes", timestamps(mode))
    yield tool("delay", "Digital delay generator", "1 µs", "Sample to one-shot output, 200 ns high", "UIO0 in, UO0 out", trigger())
    yield tool("pulse_train", "Pulse train generator", "100 kHz", "40% duty loop, integer cycle settings",
               "UO0", periodic([1, 0], [200, 300]))
    yield tool("quad_decode", "Quadrature decoder", "1 Medge/s", "Count forward and reverse from 00, modulo 256",
               "UIO0/1 A/B, UO count", quadrature())
    yield tool("geiger", "Geiger counter interface", "5 µs holdoff", "Count digital pulses with a 250-cycle inhibit", counts, counter(holdoff=250))
    yield tool("laser_sync", "Laser synchronization", "1 µs", "Gated logic timing pulse for a simulated trigger input",
               "UIO0 trigger, UIO1 gate, UO0 sync", trigger(True))
    yield tool("lock_in", "Lock-in reference", "500 kHz", "Continuous 90° square-wave pair",
               "UO0/1 I and Q", periodic([1, 3, 2, 0], [25] * 4))
    yield tool("spi_monitor", "SPI logic analyzer", "500 kHz", "Read back-to-back mode-0 MOSI bytes and discard a partial byte",
               "UIO0/1/2 SCK/MOSI/CS, UO bytes", spi_monitor())
    yield tool("manchester", "Manchester clock recovery", "50–100 kbit/s", "Measure a training pulse, recover four bits",
               "UIO0 signal, UO decoded prefix", manchester())
    yield tool("divider", "Frequency divider", "÷4", "Count input edges, UO0 changes every second rising edge",
               "UIO0 in, UO0 divided clock", counter(divide=True))
