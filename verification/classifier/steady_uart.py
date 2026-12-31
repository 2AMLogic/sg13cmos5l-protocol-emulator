# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""UART without long pauses, which generate.py's test mixture hardly contains.

generate.py pauses 0 to 40 bits after every byte. A terminal, a logger or a file
transfer sends its bytes one after another. on_chip_train.py trains on these signals
and exam/run.py --steady examines on them, each under seeds of its own.
"""
import math

from classifier import channel, generate

PAYLOADS = ("text", "random", "small", "lines", "repeat")
BAUDS = (1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 76800, 115200, 230400, 250000, 460800)


def steady(rng, payload=None):
    """UART as it is mostly sent: 4 to 60 bytes with pauses of 0 to 3 bits, or lines of text with a longer pause after each."""
    baud = rng.choice(BAUDS) if rng.random() < 0.5 else math.exp(rng.uniform(math.log(1200), math.log(460800)))
    bit = 1e9 / (baud * (1 + rng.uniform(-0.015, 0.015)))
    stop, n = 2 if rng.random() < 0.15 else 1, rng.randint(4, 60)
    payload = payload or rng.choice(("text", "text", "random", "small", "lines", "repeat"))
    if payload == "text":
        data = [rng.randrange(32, 127) for _ in range(n)]
    elif payload == "random":
        data = [rng.randrange(256) for _ in range(n)]
    elif payload == "small":
        data = [rng.randrange(32) for _ in range(n)]
    elif payload == "repeat":
        data = ([rng.randrange(256) for _ in range(rng.randint(1, 4))] * n)[:n]
    else:
        data = []
        while len(data) < n:
            data += [rng.choice(b"etaoin shrdlu0123456789,.:=-ETAOIN") for _ in range(rng.randint(3, 16))] + [13, 10]
    pauses, fixed, line_pause = rng.choice(("none", "none", "fixed", "vary")), rng.uniform(0, 3), rng.uniform(10, 300)
    s, first = generate.Signal(1), None
    t = lead = rng.uniform(1, 20) * bit
    for value in data:
        for level in [0] + [value >> i & 1 for i in range(8)] + [1]:
            s.add(t, level)
            t += bit
        t += (stop - 1) * bit
        first = first or int(t)
        t += 0 if pauses == "none" else fixed * bit if pauses == "fixed" else rng.uniform(0, 3) * bit
        if payload == "lines" and value == 10:
            t += line_pause * bit
    return channel.RawTraffic("uart", [channel.from_signal(s)], bit, int(lead), first,
                              {"kind": "uart", "baud": baud, "payload": payload, "pauses": pauses})
