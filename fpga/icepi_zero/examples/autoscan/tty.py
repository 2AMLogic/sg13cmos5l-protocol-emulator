"""Uppercase ASCII on a 110 baud current-loop logic envelope.

This demo chooses even parity for the eighth bit. It tests the eleven-unit
framing of a Model 33 style terminal, without connecting to a current loop.
"""
from .sensors import cells, number

MESSAGE = b"2AM\r\n"
RATE = 110
CLOCK = 50_000_000
PINS = {"ascii110": "o0"}
ALIASES = {}


def transmitter(message):
    from engine import wave
    bits = [1]
    for ch in message:
        if not 0 <= ch < 128:
            raise ValueError("7-bit characters only")
        bits.extend((0, *[ch >> i & 1 for i in range(7)], ch.bit_count() % 2, 1, 1))
    return wave([(v, round((i+1)*CLOCK/RATE)-round(i*CLOCK/RATE)) for i, v in enumerate(bits)])


def programs():
    import pages
    code = transmitter(MESSAGE)
    sources = code if isinstance(code, list) else [code]
    image, _ = pages.link([(f"p{i}", section) for i, section in enumerate(sources)])
    yield "ascii110", image, (1+11*len(MESSAGE))*CLOCK//RATE + 10, sources


def read(w):
    if w.n != 1 or len(w.events) < 8 or w.events[-1][1] != 1:
        return
    down = w.edges(0, 0)
    if not down:
        return
    # Estimate the period from all edges after the first start bit.
    gaps = [t for t in w.runs() if t > 0.7*CLOCK/RATE]
    units = [round(x*RATE/CLOCK) for x in gaps]
    if not gaps or min(units) != 1:
        return
    step = sum(gaps)/sum(units)
    if abs(step*RATE/CLOCK-1) > .04 or any(abs(dt/step-k) > .08 for dt, k in zip(gaps, units)):
        return
    data, start = bytearray(), down[0]
    for t in down:
        if t < start-.25*step:
            continue
        word = cells(w, t, step, 11)
        if abs(t-start) > step/4 or word[0] or sum(word[1:9]) % 2 or word[9:] != [1, 1]:
            return
        data.append(number(word[1:8][::-1]))
        start = t+11*step
    if len(data) >= 3 and all(32 <= x <= 95 or x in (7, 10, 13) for x in data):
        return bytes(data)


def scan(w):
    data = read(w)
    if data:
        text = data.decode("ascii").encode("unicode_escape").decode("ascii")
        yield "ascii110", f"110 baud, 7 data bits, even parity, two stop bits. ASCII {text!r}."


def check(key, trace):
    from .common import project
    assert all(0 <= v <= 1 and not (b or e) for _, v, b, e in trace.events)
    assert read(project(PINS[key], trace.events, {})) == MESSAGE
