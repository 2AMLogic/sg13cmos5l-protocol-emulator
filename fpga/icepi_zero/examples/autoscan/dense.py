"""Host-only stress test for tightly spaced UART and CAN on a single digital wire.

The generator varies the transmitter clock and the placement of individual
edges. No frame metadata, ground truth or observation length reaches identify.
Run from fpga/icepi_zero/examples with python3 -m autoscan.dense.
"""
from collections import Counter
from random import Random

from .common import Wave
from .detect import identify
from .sources import roster

UART = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 312500, 460800, 1000000)
CAN = (50000, 125000, 250000, 500000, 1000000)
SEED = 814307


def wire(bits, rate, phase, offset=0.0, jitter=0.0, rng=None):
    period = 50_000_000 / (rate * (1 + offset))
    events = [(0, 1)]
    for i, level in enumerate(bits):
        if events[-1][1] != level:
            error = rng.uniform(-jitter, jitter) if jitter else 0
            events.append((round(phase + (i + error) * period), level))
    return Wave(1, tuple(events))


def characters(data, gap=0, stops=1):
    """Emit LSB first. The stop interval plus idle can also describe 8N2."""
    for value in data:
        yield 0
        for bit in range(8):
            yield value >> bit & 1
        yield from [1] * (gap + stops)


def packet(identifier, data, ack=True, flip=None):
    can = roster.can_2a
    raw = can.frame_bits(identifier, data)
    check = can.crc_sequence(raw)
    if flip is not None:
        check[flip] ^= 1
    return can.stuff_bits(raw + check) + [1, int(not ack)] + [1] * 8


def cases(seed=SEED, repeats=2):
    rng = Random(seed)
    for gap in range(4):
        for stops in (1, 2):
            for rate in UART:
                for source in ("text", "binary"):
                    for _ in range(repeats):
                        payload = bytes(rng.randrange(32, 127) if source == "text" else rng.randrange(256)
                                        for _ in range(12))
                        bits = list(characters(payload, gap, stops))
                        phase = rng.uniform(9000, 200000)
                        offset = rng.uniform(-.015, .015)
                        for jitter in (0, .04):
                            wave = wire(bits, rate, phase, offset, jitter, rng)
                            yield "uart", rate, jitter, wave
    for rate in CAN:
        for length in range(9):
            for ack in (False, True):
                for _ in range(repeats):
                    identifier = rng.randrange(2048)
                    data = bytes(rng.randrange(256) for _ in range(length))
                    phase = rng.uniform(9000, 200000)
                    offset = rng.uniform(-.005, .005)
                    for flip in (None, rng.randrange(15)):
                        bits = packet(identifier, data, ack, flip)
                        for jitter in (0, .04):
                            wave = wire(bits, rate, phase, offset, jitter, rng)
                            yield "can_2a" if flip is None else "bad_crc", rate, jitter, wave


def score(seed=SEED, repeats=2):
    counts = {}
    for expected, rate, jitter, wave in cases(seed, repeats):
        answer = tuple(identify(wave))
        label = " + ".join(sorted(answer)) or "unidentified"
        counts.setdefault((expected, jitter, rate), Counter())[label] += 1
    return counts


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    print(f"Host scanner only. Seed {args.seed}, repeats {args.repeats}.")
    total = {}
    for (source, jitter, rate), results in sorted(score(args.seed, args.repeats).items()):
        print(source, rate, f"±{jitter:.0%}", dict(results))
        total.setdefault((source, jitter), Counter()).update(results)
    for key, results in total.items():
        print("TOTAL", *key, dict(results))
