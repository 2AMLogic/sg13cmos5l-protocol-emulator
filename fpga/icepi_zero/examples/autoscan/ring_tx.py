"""IEEE 802.5 free-token diagnostic on UO0 at a nominal 4 Mbit/s.

One bit represents polarity on the logic side of a transceiver. No physical
ring, transformer, insertion logic, token arbitration or MAC is present.
The 50 MHz engine rounds each ideal 125 ns element boundary to a clock edge.
That gives six or seven clocks per element, with no cumulative phase error.

IEEE Std 802.5-1998, clauses 3.1.1, 3.2.1–2, 3.2.8, 3.2.10, 4.3.1 and 5.3:
https://hallaweb.jlab.org/tech/Detectors/public_html/manuals/data_sheets-manuals/G-I/I/ieee/802/802-5/802.5-1998.pdf
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "firmware/tools"), str(ROOT / "firmware/examples/protocols")]
import asm  # noqa: E402

PINS = {"token": "o0"}
ALIASES = {}
ELEMENT = 50_000_000 / 8_000_000


def programs():
    """Send a newly released priority-zero token with no reservation."""
    # Two octets of fill on each side make the timing and the otherwise
    # invisible leading J observable even in this finite capture.
    fields = (
        ("fill", "0" * 16),
        ("SD", "JK0JK000"),
        ("AC: PPP T M RRR", "00000000"),
        ("ED: JK1JK1 I E", "JK1JK100"),
        ("fill", "0" * 16),
    )
    lines = ["; IEEE 802.5 free token, 4 Mbit/s average, UO0 polarity", "LDI R1, 1"]
    level = index = 0
    for label, symbols in fields:
        lines.append(f"; {label}  {symbols}")
        for symbol in symbols:
            # Zero and K reverse polarity at the symbol boundary. Only
            # data symbols have the mid-symbol reversal.
            first = level ^ (symbol in "0K")
            level = first ^ (symbol in "01")
            for value in (first, level):
                duration = round((index+1) * ELEMENT) - round(index * ELEMENT)
                lines += [f"OUT UO_OUT, R{value}", f"WAIT {duration - 2}"]
                index += 1
    source = "\n".join([*lines, "HALT", ""])
    yield "token", asm.assemble_text(source).words, 3 + round(index * ELEMENT), source


def _symbols(transitions, offset):
    """Interpret boundary and midpoint transition pairs, independent of polarity."""
    # No change = J, midpoint alone = one, boundary alone = K, both = zero.
    return "".join("J1K0"[2*a + b]
                   for a, b in zip(transitions[offset::2], transitions[offset+1::2]))


def scan(w):
    """Recover the element grid and test both possible symbol alignments."""
    if w.n != 1:
        return
    intervals = w.runs()
    if len(intervals) < 24:
        return
    # A legal J-K pair can extend a polarity run across three elements.
    counts = [round(t / ELEMENT) for t in intervals]
    if min(counts) < 1 or max(counts) > 3:
        return
    period = sum(intervals) / sum(counts)
    if abs(period / ELEMENT - 1) > 0.04:
        return
    if any(abs(span - n * period) > 2 for span, n in zip(intervals, counts)):
        return
    transitions = [1]
    for n in counts:
        transitions += [0] * (n - 1) + [1]
    for phase in (0, 1):
        message = _symbols(transitions, phase)
        for i in range(len(message) - 23):
            if not message.startswith("JK0JK000", i):
                continue
            access = message[i+8:i+16]
            # Recognize the clean token profile. Exclude frames (T=1),
            # non-data AC symbols and delimiters with I or E asserted.
            if set(access) - {"0", "1"} or access[3] != "0":
                continue
            if message[i+16:i+24] != "JK1JK100":
                continue
            priority, reserve = int(access[:3], 2), int(access[5:], 2)
            yield "token", (f"Differential Manchester at {25/period:.2f} Mbit/s, "
                            f"24 symbols including both J/K delimiters. "
                            f"Free token T=0, priority {priority}, M={access[4]}, "
                            f"reservation {reserve}, I=E=0.")
            return


def check(key, trace):
    """Verify every transition, including fill, and all unused pins."""
    assert key == "token" and trace.events and trace.events[0] == (0, 0, 0, 0)
    assert all(out in (0, 1) and io == oe == 0 for _, out, io, oe in trace.events)
    changes = trace.edges()
    assert len(changes) + 1 == len(trace.events)
    grid = [0] * 112
    for edge, _ in changes:
        slot = round((edge - 3) * 4 / 25)
        assert 0 <= slot < len(grid) and grid[slot] == 0
        assert abs((edge - 3) * 4 - slot * 25) <= 2
        grid[slot] = 1
    symbols = _symbols(grid, 0)
    assert symbols[:16] == symbols[-16:] == "0" * 16
    assert symbols[16:24] == "JK0JK000"
    assert symbols[24:32] == "00000000"
    assert symbols[32:40] == "JK1JK100"
