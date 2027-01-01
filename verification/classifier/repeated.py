# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""CAN and WS2812 as a device sends them: the same few short messages, again and again.

generate.py draws every identifier, byte and pixel at random and pauses at most 100
bits. A node that reports a temperature, or a lamp that holds a colour, does not.
"""
import math

from classifier import channel, generate
from reference_models import can_2a, ws2812


def _payload(rng, n):
    """n bytes of the k-th message: constant, a counter, small numbers or anything."""
    style = rng.choice(("constant", "counter", "small", "any"))
    base, step = rng.choice((0, 0, 255, rng.randrange(256))), rng.randint(1, 60)
    return lambda k: bytes({"constant": base, "counter": (base + (k * step if i == n - 1 else 0)) % 256,
                            "small": (i * step + k) % 16, "any": (base * (i + 1) * 31 + k * step) % 256}[style] for i in range(n))


def can(rng):
    bitrate = rng.choice((50e3, 100e3, 125e3, 250e3, 500e3, 1e6)) if rng.random() < 0.5 else math.exp(rng.uniform(math.log(50e3), math.log(1e6)))
    period = 1e9 / (bitrate * (1 + rng.uniform(-0.005, 0.005)))
    messages = []
    for _ in range(rng.choice((1, 1, 1, 2, 3))):
        n = rng.choice((0, 1, 1, 2, 2, 3, 4, 8))
        messages.append((rng.choice((rng.randrange(16), rng.randrange(0x800), rng.randrange(0x800))), _payload(rng, n)))
    acknowledged, gap = rng.random() < 0.7, math.exp(rng.uniform(math.log(3), math.log(1000)))
    line, first = generate.Signal(1), None
    t = lead = rng.uniform(3, 30) * period
    for k in range(rng.randint(2, 8)):
        ident, data = messages[k % len(messages)]
        bits, tail = can_2a.encode_frame(ident, data(k))
        for b in bits + ([1, 0] + tail[2:] if acknowledged else tail) + [1, 1, 1]:
            line.add(t, b)
            t += period
        first = first or int(t - 3 * period)
        t += gap * rng.uniform(0.9, 1.1) * period
    return channel.RawTraffic("can", [channel.from_signal(line)], period, int(lead), first, {"kind": "can", "bitrate": bitrate})


def leds(rng):
    scale, n = rng.uniform(0.825, 1.17), rng.choice((1, 1, 1, 2, 3, 4, 8, 16))
    data, reset = _payload(rng, 3 * n), math.exp(rng.uniform(math.log(52e3), math.log(20e6)))
    line, first = generate.Signal(0), None
    t = lead = rng.uniform(60e3, 500e3)
    for k in range(rng.randint(2, 6)):
        d = data(k)
        end = ws2812.encode_frame(line, [tuple(d[i:i + 3]) for i in range(0, 3 * n, 3)], t, t0h=400 * scale, t1h=800 * scale,
                                  t0l=850 * scale, t1l=450 * scale, reset_ns=reset)
        first = first or int(end - reset)
        t = end
    return channel.RawTraffic("ws2812", [channel.from_signal(line)], 1250 * scale, int(lead), first, {"kind": "ws2812", "scale": scale})
