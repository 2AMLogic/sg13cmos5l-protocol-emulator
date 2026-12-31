"""Instrument functions are operations, not additional wire protocols."""
PINS = {
    "photon": "r0", "geiger": "r0", "divider": "r0 o0",
    "coincidence": "r0 r1", "interval": "r0 r1", "pulse_width": "r0", "reciprocal": "r0",
    "delay": "r0 o0", "laser_sync": "r0 r1 o0", "quad_decode": "r0 r1",
    "pulse_train": "o0", "lock_in": "o0 o1", "spi_monitor": "r0 r1 r2", "manchester": "r0",
}

ALIASES = {
    "photon": "pulses", "geiger": "pulses", "pulse_width": "pulses", "reciprocal": "pulses",
    "coincidence": "overlap", "interval": "overlap", "quad_decode": "quadrature",
    "spi_monitor": "spi", "lock_in": "quadrature",
}


def scan(w):
    """Resolve behavior classes only where the operation changes the wires."""
    up, down = w.edges(0, 1), w.edges(0, 0)
    if w.n == 1:
        widths = w.runs()
        if len(up) == len(down) >= 3 and all(8 <= x <= 210 for x in widths):
            yield "pulses", f"{len(up)} positive pulses, high for {min(widths[::2])} to {max(widths[::2])} ticks. Several counters can read this."
        if (len(up) == len(down) >= 3 and all(480 <= b-a <= 520 for a, b in zip(up, up[1:]))
                and all(180 <= b-a <= 220 for a, b in zip(up, down))):
            yield "pulse_train", f"{len(up)} periodic pulses, about 100 kHz with 40% duty."
        if len(widths) >= 5 and up[0] < down[0]:
            half = min(widths)
            if 230 <= half <= 550 and all(abs(x/half-round(x/half)) < .05 and x < 2.1*half for x in widths):
                count = round((w.events[-1][0]-up[0])/half/2)
                if count >= 4 and all(w.bit(up[0]+(2*i+1.5)*half) != w.bit(up[0]+(2*i+2.5)*half)
                                      for i in range(count)):
                    yield "manchester", f"Opposite half-cell levels in {count} successive bits, {half} ticks per half-bit."
    elif w.n == 2:
        if (len(w.events) >= 9 and set(v for _, v in w.events) == {0, 1, 2, 3}
                and all(a ^ b in (1, 2) for (_, a), (_, b) in zip(w.events, w.events[1:-1]))
                and all(20 <= b-a <= 55 for (a, _), (b, _) in zip(w.events[1:], w.events[2:]))):
            jumps = sum(a ^ b == 3 for (_, a), (_, b) in zip(w.events, w.events[1:]))
            yield "quadrature", f"Two phases traverse all four Gray states. {jumps} illegal two-bit jumps."
        if len(up) == 1 and not down and len(w.edges(1)) == 2:
            a, b = w.edges(1)
            if 48 <= a-up[0] <= 56 and 9 <= b-a <= 11:
                yield "delay", f"Output pulse begins {a-up[0]} ticks after trigger."
        out = w.edges(1)
        if len(up) >= 8 and len(out) == len(up)//2 and all(0 < t-a <= 16 for a, t in zip(up[1::2], out)):
            yield "divider", f"One output transition every two input rises over {len(up)} rising edges."
        if (len(up) >= 3 and len(out) >= 4 and sum(v == 3 for _, v in w.events) >= 2 and
                len(w.events) <= 15 and all(30 <= b-a <= 230 for (a, _), (b, _) in zip(w.events[1:], w.events[2:]))
                and w.events[-1][1] == 0 and w.events[-2][1] == 3):
            yield "overlap", "Two active-high channels with overlapping pulses and a simultaneous release."
    elif w.n == 3 and len(w.edges(2)) == 2 and w.edges(1, 1):
        a, b = w.edges(2)
        if w.at(a) == 7 and 9 <= b-a <= 11 and 48 <= a-w.edges(1, 1)[0] <= 56:
            yield "laser_sync", "Trigger and gate overlap, with a delayed pulse on the third channel."
