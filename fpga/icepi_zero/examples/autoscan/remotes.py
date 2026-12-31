"""Passive host recognition of two conditioned digital envelopes at 50 MHz.

The fixtures are synthetic logic-analyzer inputs. There is no radio, optical
front end, physical device addressing or live transmitter here. The trinary
profile reports only timing and agreement between the two dummy words.

SIRC timings and LSB-first fields
https://www.st.com/resource/en/application_note/an4834-implementation-of-transmitters-and-receivers-for-infrared-remote-control-protocols-with-stm32cube-stmicroelectronics.pdf#page=8
https://arduino-irremote.github.io/Arduino-IRremote/ir__Sony_8hpp_source.html

HT6026 figures 2 and 3, MC145026 figures 11 and 12
https://www.holtek.com/webapi/116711/HT6026v120.pdf#page=4
https://www.nxp.com/docs/en/data-sheet/MC145026.pdf#page=13
"""
from statistics import median

from .common import Wave


def fixtures():
    """One synthetic TV button and a dummy two-word timing exercise."""
    # Receiver idle is high. Three 12-bit frames start 45 ms apart.
    tv = [(0, 1)]
    for repeat in range(3):
        start = 50_000 + repeat * 2_250_000
        tv.extend(((start, 0), (start+120_000, 1)))
        t = start + 150_000
        for bit in range(12):
            width = 60_000 if 0x093 & (1 << bit) else 30_000
            tv.extend(((t, 0), (t+width, 1)))
            t += width + 30_000
    yield "sirc", Wave(1, tuple(tv))

    # Conditioned active-high pulses. Dummy trits cover each legal pairing.
    # Each half oscillator cycle lasts 25 µs. The two pilot intervals
    # consume 18 and 24 oscillator cycles respectively.
    pulses = [(0, 0)]
    half = 1250
    t = 0
    for pilot in (18, 24):
        t += pilot * 2 * half
        for high in (1, 1, 7, 1, 7, 7, 7, 7, 1, 1, 7, 1, 7, 1, 7, 7, 1, 1):
            pulses.extend(((t+half, 1), (t+(1+high)*half, 0)))
            t += 8*half
    yield "trinary", Wave(1, tuple(pulses))


def _near(width, expected, tolerance=.12):
    return abs(width-expected) <= tolerance * expected


def _sirc(pulses):
    """Allow one complete frame. Check repetition whenever present."""
    if len(pulses) < 13:
        return
    frames = []
    bits = []
    start = previous = None
    for rise, fall in pulses:
        mark = fall-rise
        if _near(mark, 120_000):
            if start is not None:
                if not _near(rise-start, 2_250_000, .07) or rise-previous < 90_000:
                    return
                frames.append(bits)
            bits = []
            start = rise
        else:
            if previous is None or not _near(rise-previous, 30_000, .2):
                return
            if _near(mark, 30_000, .2):
                bits.append(0)
            elif _near(mark, 60_000, .15):
                bits.append(1)
            else:
                return
        previous = fall
    frames.append(bits)
    size = len(bits)
    if start is None or size not in (12, 15, 20) or any(frame != bits for frame in frames):
        return
    word = sum(bit << i for i, bit in enumerate(bits))
    command = word & 127
    address = (word >> 7) & (255 if size == 15 else 31)
    ext = f", extension {word >> 12}" if size == 20 else ""
    copies = f"{len(frames)} matching frames at 45 ms" if len(frames) > 1 else "one frame"
    return (f"Sony SIRC-{size}, 2.4 ms leader and 600 µs spaces, {copies}. "
            f"Command {command}, device {address}{ext}.")


def _trinary(pulses):
    """Recover the half-cycle from pulse spacing, independent of oscillator."""
    if len(pulses) != 36:
        return
    spacing = [b-a for (a, _), (b, _) in zip(pulses, pulses[1:])]
    half = median(spacing)/8
    clock_khz = 25_000/half
    if not .95 <= clock_khz <= 420:  # HT6026 oscillator range with drift margin
        return
    # The two 72-clock words are separated by a 24-clock pilot.
    # The first pilot merges into idle and has no observable start.
    if not all(_near(period, half*(56 if i == 17 else 8), .08)
               for i, period in enumerate(spacing)):
        return
    symbols = []
    for a, b in pulses:
        if _near(b-a, half, .25):
            symbols.append(0)
        elif _near(b-a, 7*half, .05):
            symbols.append(1)
        else:
            return
    # Check the low complements too. A narrow notch can otherwise hide
    # inside separate tolerance windows for width and period.
    for i, ((_, end), (start, _)) in enumerate(zip(pulses, pulses[1:])):
        low = (1 if symbols[i] else 7) + (48 if i == 17 else 0)
        if not _near(start-end, low*half, .3 if low == 1 else .08):
            return
    # Short-short, long-long and long-short are legal. Short-long is unused.
    if any(a < b for a, b in zip(symbols[::2], symbols[1::2])):
        return
    if symbols[:18] != symbols[18:]:
        return
    return (f"HT6026/MC145026 pattern. Two matching nine-trit words with a 24-clock pilot and valid pulse pairs. "
            f"Inferred oscillator {clock_khz:.2f} kHz.")


def scan(w):
    """Use both transitions of each mark, independent of receiver polarity."""
    if w.n != 1 or len(w.events) % 2 == 0:
        return
    pulses = [(a, b) for (a, _), (b, _) in zip(w.events[1::2], w.events[2::2])]
    for key, read in (("sirc", _sirc), ("trinary", _trinary)):
        evidence = read(pulses)
        if evidence:
            yield key, evidence
