"""Finite, digital H/V sync probes for a 50 MHz core. No pixels or DAC.

The frequencies and polarities target the CGA 200-line, EGA 350-line
and VGA 480-line families. A sync pair cannot prove the active raster,
pixel clock, colour encoding or electrical interface.

* IBM 5154, p. 3, gives both 200- and 350-line polarities and scan rates.
  https://minuszerodegrees.net/oa/OA%20-%20IBM%20Enhanced%20Color%20Display%20%285154%29.pdf#page=7
* CGA 912 x 262 raster and external sync shaping (64 dots, 3 lines).
  https://book.martypc.net/display-graphics/cga
  https://www.reenigne.org/blog/cga-why-the-80-column-text-mode-requires-the-border-color-to-be-set/
  https://int10h.org/blog/2023/03/cga-6845-crtc-phantom-vsync-glitch/
* EGA 640 x 350 example modeline for counts only. Use IBM's negative
  vertical polarity to select the high-rate mode on the 5154.
  https://retrocomputing.stackexchange.com/a/32893
* VGA 640 x 480 at 59.94 Hz.
  https://projectf.io/posts/video-timings-vga-720p-1080p/
"""
from pathlib import Path
from statistics import median
import sys
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "firmware/tools"))
import asm  # noqa: E402

CLOCK = 50_000_000


class Mode(NamedTuple):
    dot_hz: int
    dots: int
    h_start: int
    h_width: int
    lines: int
    v_width: int
    h_positive: int
    v_positive: int


MODES = {
    "cga": Mode(14_318_182, 912, 752, 64, 262, 3, 1, 1),
    "ega": Mode(16_257_000, 744, 656, 64, 364, 3, 1, 0),
    "vga": Mode(25_175_000, 800, 656, 96, 525, 2, 0, 0),
}
PINS = {k: "o0 o1" for k in MODES}


def _wait(ticks):
    assert ticks >= 0
    whole, part = divmod(ticks, 256)
    return "WAIT 255\n" * whole + (f"WAIT {part - 1}\n" if part else "")


def _burst(mode):
    # Each interval is rounded to the nearest 20 ns. Keep H free-running
    # across both edges of V, including rollover of the 8-bit line counter.
    period, start, width = (round(n * CLOCK / mode.dot_hz)
                            for n in (mode.dots, mode.h_start, mode.h_width))
    idle = (1 - mode.h_positive) | ((1 - mode.v_positive) << 1)
    source = f"""; UO0 HSYNC, UO1 VSYNC. One complete frame between two vertical pulses.
LDI R0, {idle}
OUT UO_OUT, R0
LDI R2, 1
"""
    total = 0
    for lines, active in ((4, False), (mode.v_width, True), (mode.lines - mode.v_width, False),
                          (mode.v_width, True), (4, False)):
        level = idle ^ (2 if active else 0)
        while lines:
            count = min(lines, 255)
            # At the end of a block the next LDI R1 takes the cycle
            # otherwise used by JMP. All three OUTs retain their phase.
            source += f"""LDI R1, {count}
line{total}:
LDI R0, {level}
OUT UO_OUT, R0
{_wait(start - 2)}LDI R0, {level ^ 1}
OUT UO_OUT, R0
{_wait(width - 2)}LDI R0, {level}
OUT UO_OUT, R0
{_wait(period - start - width - 5)}SUB R1, R2
BZ done{total}
JMP line{total}
done{total}:
"""
            total += count
            lines -= count
    return source + "HALT\n", 7 + total * period


def programs():
    for key, mode in MODES.items():
        source, cycles = _burst(mode)
        yield key, asm.assemble_text(source).words, cycles, source


def check(key, trace):
    """Independent pin oracle in 20 ns units, including every line boundary."""
    # Period, H offset and width, lines/frame, lines/V, H and V active levels.
    period, offset, width, lines, vlines, hp, vp = {
        "cga": (3185, 2626, 223, 262, 3, 1, 1),
        "ega": (2288, 2018, 197, 364, 3, 1, 0),
        "vga": (1589, 1303, 191, 525, 2, 0, 0),
    }[key]
    assert trace.events[0] == (0, 0, 0, 0)
    assert all(0 <= uo < 4 and io == oe == 0 for _, uo, io, oe in trace.events)
    h = [] if hp else [(3, 1)]
    v = [] if vp else [(3, 1)]
    for line in range(8 + lines + vlines):
        t = 7 + line * period + offset
        h.extend([(t, hp), (t + width, 1 - hp)])
    for line in (4, 4 + lines):
        t = 7 + line * period
        v.extend([(t, vp), (t + vlines * period, 1 - vp)])
    assert trace.edges(0) == h, f"{key} horizontal sync"
    assert trace.edges(1) == v, f"{key} vertical sync"


def scan(w):
    """Require a full V period, line count, polarities and pulse widths."""
    if w.n != 2:
        return
    for key, mode in MODES.items():
        h = w.edges(0, mode.h_positive)
        v = w.edges(1, mode.v_positive)
        if len(v) < 2 or len(h) < mode.lines:
            continue
        periods = [b - a for a, b in zip(h, h[1:])]
        line = median(periods)
        nominal = CLOCK * mode.dots / mode.dot_hz
        if abs(line / nominal - 1) > 0.03 or any(abs(p / line - 1) > 0.02 for p in periods):
            continue
        widths = w.runs(0, mode.h_positive)
        if not widths or any(abs(d / line - mode.h_width / mode.dots) > 0.01 for d in widths):
            continue
        frames = [b - a for a, b in zip(v, v[1:])]
        if any(abs(p / line - mode.lines) > 0.25 for p in frames):
            continue
        if any(abs(d / line - mode.v_width) > 0.03 for d in w.runs(1, mode.v_positive)):
            continue
        hsign, vsign = ("-+"[p] for p in (mode.h_positive, mode.v_positive))
        yield key, (f"{key.upper()}-compatible sync timing only. "
                    f"H{hsign} {CLOCK / line / 1000:.3f} kHz, "
                    f"V{vsign} {CLOCK / median(frames):.2f} Hz, "
                    f"{mode.lines} lines per frame.")
