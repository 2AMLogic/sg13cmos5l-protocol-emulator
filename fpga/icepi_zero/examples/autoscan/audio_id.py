"""Read the firmware's verdict alone. No host-side inspection of the input."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "firmware/tools"))
import asm  # noqa: E402

CODES = {1: "i2s16", 2: "i2s24", 3: "left16"}


def program():
    path = HERE / "audio_id.asm"
    source = path.read_text()
    return asm.assemble_text(source, str(path)).words, source


def verdict(trace):
    """A silent output means no positive decision, including incomplete input."""
    if trace.events == [(0, 0, 0, 0)]:
        return None
    if len(trace.events) != 2 or trace.events[0] != (0, 0, 0, 0):
        raise ValueError("unexpected classifier output transitions")
    tick, code, out, oe = trace.events[1]
    if tick <= 0 or out or oe or code not in CODES:
        raise ValueError("invalid classifier output or drive on the input bus")
    return CODES[code]
