"""One passive 50 MHz receiver for 110 baud 7E2 and two ITA2 rates.

UIO0 is a conditioned mark-high input. The first complete start follows
an idle mark. ITA2 must have a subsequent start, to expose the 1½ stop
interval. UO stays zero until a valid frame, then publishes a format tag
for one cycle and the decoded code until reset. No direction bits are set.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "firmware/examples/protocols"))
from engine import delay, pages  # noqa: E402

# Name, tag, bit time in clocks, possible run lengths from the first start
# through the first high bit (including the stop for a zero character).
FORMATS = (("ascii110", 0xA1, 50_000_000 / 110, 9),
           ("ita2", 0xA2, 1_100_000, 6),
           ("rtty", 0xA3, 500_000, 6))
QUANTUM = 50_000  # measure to the nearest millisecond


def _intervals(period, cells):
    # A leading run of k lows means a start bit followed by k-1 zeros.
    # Admit nearest-ms bins for the nominal period with a 1% allowance.
    for k in range(1, cells + 1):
        center = k * period / QUANTUM
        for count in range(round(center * 0.99), round(center * 1.01) + 1):
            yield count, k


def _dispatch():
    # Ignore short transients as the test bus settles. Poll often enough
    # to keep the unknown phase of the first falling edge under 260 clocks.
    s = """LDI R1, 1
LDI R0, 0
""" + delay(2048, "settle") + """idle: WAIT 249
IN R2, UIO_IN
AND R2, R1
BZ idle
start: WAIT 249
IN R2, UIO_IN
AND R2, R1
BNZ start
"""
    # One sample at 0.5 ms, then one every millisecond. R0 counts low
    # samples. Reject a held-low line before the counter can wrap.
    s += delay(QUANTUM // 2 - 3, "half")
    s += """measure: IN R2, UIO_IN
AND R2, R1
BNZ choose
ADD R0, R1
LDI R2, 140
XOR R2, R0
BZ reject
"""
    s += delay(QUANTUM - 8, "tick") + "JMP measure\nchoose:\n"
    observed = set()
    for name, _, period, cells in FORMATS:
        for count, _ in _intervals(period, cells):
            if count in observed:
                raise ValueError("ambiguous low-pulse bin")
            observed.add(count)
            s += f"LDI R2, {count}\nXOR R2, R0\nBZ go_{name}\n"
    s += "reject: HALT\n"
    for name, *_ in FORMATS:
        s += (f"go_{name}: LDI R2, page({name})\nWCTL PM_PAGE, R2\n"
              "LDI R2, 0\nWCTL RUN, R2\n")
    return s


def _receiver(name, tag, period, cells):
    # The dispatcher observed the rising edge about half a quantum after
    # it happened. Reconfirm the high near mid-cell before decoding it.
    s = delay(round((period - QUANTUM)/2), "center")
    s += "IN R3, UIO_IN\nAND R3, R1\nBZ bad\nMOV R2, R0\nLDI R0, 0\n"
    ascii_frame = name == "ascii110"
    if ascii_frame:
        # Width one, polynomial x+1: feeding the data and parity bits
        # must leave zero. The inferred leading zeros do not affect it.
        s += "WCTL CRC_CFG, R0\nWCTL CRC_POLY, R1\nWCTL CRC_CFG, R0\n"
    for count, k in _intervals(period, cells):
        s += f"LDI R3, {count}\nXOR R3, R2\nBZ sample{k}\n"
    s += "bad: HALT\n"
    for k in range(1, cells):
        s += f"sample{k}: IN R3, UIO_IN\nAND R3, R1\n"
        if ascii_frame:
            s += "WCTL CRC_BIT, R3\n"
        if k < cells - int(ascii_frame):
            s += f"BZ skip{k}\nLDI R2, {1 << (k-1)}\nOR R0, R2\nskip{k}:\n"
        s += delay(round(period) - 5, f"bit{k}")
    s += f"sample{cells}: IN R3, UIO_IN\nAND R3, R1\nBZ bad\n"
    if ascii_frame:
        s += "RCTL R3, CRC_NEXT\nAND R3, R1\nBNZ bad\n"
        s += delay(round(period), "second_stop")
        s += "IN R3, UIO_IN\nAND R3, R1\nBZ bad\n"
    else:
        # Sample on both sides of the next start at 7½ bit intervals.
        s += delay(round(period * 0.8), "before")
        s += "IN R3, UIO_IN\nAND R3, R1\nBZ bad\n"
        s += delay(round(period * 0.4), "after")
        s += "IN R3, UIO_IN\nAND R3, R1\nBNZ bad\n"
    return s + f"LDI R2, {tag}\nOUT UO_OUT, R2\nOUT UO_OUT, R0\nHALT\n"


def program():
    """Return the single linked image and annotated assembly page sources."""
    sources = [("dispatch", _dispatch())] + [(f[0], _receiver(*f)) for f in FORMATS]
    words, _ = pages.link(sources)
    return words, "\n".join(f"; {name}.asm\n{text}" for name, text in sources)


def verdict(trace):
    """Recover (profile, character) from UO alone, or (None, None)."""
    if any(io or oe for _, _, io, oe in trace.events):
        raise ValueError("passive receiver drove a bidirectional pin")
    if len(trace.events) != 3 or trace.events[0] != (0, 0, 0, 0):
        return None, None
    (_, (stamp, tag, _, _), (edge, code, _, _)) = trace.events
    if edge == stamp + 1:
        for name, value, *_ in FORMATS:
            if tag == value and 0 <= code < (128 if name == "ascii110" else 32):
                return name, code
    return None, None
