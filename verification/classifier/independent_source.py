"""A second waveform source, written independently of the generator (issue #864).

Synthetic traffic flatters a classifier trained on it, so the test set
draws part of its traffic from encoders that share no code with
`generate.py` or with the reference models' encoders.  Every waveform here
is built from the protocol's public definition, as runs of levels or as
event lists, and not by calling an encoder that training uses:

* UART: a level per bit, run-length encoded, with one or two stop bits;
* CAN: the frame as a bit list, the CRC-15 as an integer polynomial
  remainder, stuffing as a look-back over the last five bits;
* I2C: SCL and SDA as event lists from the UM10204 Table 10 numbers, with
  data changed a third of the way into the low phase;
* SPI: clock, data and chip-select event lists, a quarter-period setup;
* WS2812: high and low runs drawn inside the data sheet's windows;
* noise: edges at Poisson intervals;
* DALI and 1-Wire ("unknown" to every classifier): a Manchester frame and
  a read-ROM / scratchpad session.

The protocols covered are the five the classifiers name (UART, CAN, I2C,
SPI, WS2812) plus three of the "unknown" kinds (noise, DALI, 1-Wire).  An
idle line and a stuck line have no encoder to write twice.

This module imports the standard library and the trace container and
channel modules only; `test_classifier_traces.py` checks that it imports
nothing else, and that the reference decoders accept what it builds.  It
never feeds the training set.
"""

from __future__ import annotations

import math

from classifier import channel, traces

INDEPENDENT_KINDS = traces.KNOWN + ("noise", "dali", "onewire")

_UART_RATES = (14400, 28800, 56000, 76800, 128000, 153600, 230400)
_CAN_RATES = (80000, 100000, 200000, 400000, 800000, 900000)
_I2C_TIMING = {
    "std": dict(low=4700.0, high=4000.0, hd_sta=4000.0, su_sto=4000.0, buf=4700.0,
                rates=(30000, 80000)),
    "fast": dict(low=1300.0, high=600.0, hd_sta=600.0, su_sto=600.0, buf=1300.0,
                 rates=(150000, 300000, 375000)),
}
_SPI_RATES = (150000, 750000, 1500000, 3000000, 6000000, 10000000)


# --------------------------------------------------------------- helpers
def _wire(runs) -> tuple:
    """``(initial, edges)`` in whole nanoseconds from level runs.

    ``runs`` is ``[(duration_ns, level), ...]``: the wire sits at each
    level for that long, from time zero.  A run whose level equals the
    previous one adds no edge.
    """
    initial = runs[0][1]
    level = initial
    t = 0.0
    edges = []
    for duration, new_level in runs:
        if new_level != level:
            ti = int(round(t))
            if ti < 0:
                raise ValueError("an edge precedes time zero")
            if edges and ti <= edges[-1][0]:
                raise ValueError("two edges of one wire share a nanosecond")
            edges.append((ti, new_level))
            level = new_level
        t += duration
    return initial, edges


def _events(initial, events) -> tuple:
    """``(initial, edges)`` from ``[(time_ns, level), ...]`` in order."""
    edges = []
    level = initial
    for t, new_level in events:
        if new_level == level:
            continue
        ti = int(round(t))
        if edges and ti <= edges[-1][0]:
            raise ValueError("two events of one wire share a nanosecond")
        if ti < 0:
            raise ValueError("an event precedes time zero")
        edges.append((ti, new_level))
        level = new_level
    return initial, edges


def _rate(rng, table) -> int:
    if rng.random() < 0.7:
        return rng.choice(table)
    return rng.randint(table[0], table[-1])


def _lead(rng, period: float, lo=1.0, hi=20.0) -> float:
    return rng.uniform(lo, hi) * period


# --------------------------------------------------------------- protocols
def _uart(rng):
    baud = _rate(rng, _UART_RATES)
    bit = 1e9 / baud * (1.0 + rng.uniform(-0.02, 0.02))
    stop = 2 if rng.random() < 0.25 else 1
    lead = _lead(rng, bit)
    runs = [(lead, 1)]
    frames = rng.randint(2, 10)
    for _ in range(frames):
        value = rng.randrange(256)
        for level in [0] + [(value >> k) & 1 for k in range(8)] + [1] * stop:
            runs.append((bit, level))
        runs.append((rng.uniform(0.0, 50.0) * bit, 1))
    return channel.RawTraffic(
        "uart", [_wire(runs)], bit, int(lead), int(lead + (9 + stop) * bit),
        dict(kind="uart", baud=baud, stop_bits=stop, frames=frames),
    )


def _crc15(bits) -> int:
    """The remainder of the message bits (MSB first) followed by fifteen
    zeros, modulo x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1."""
    value = 0
    for b in bits:
        value = (value << 1) | b
    value <<= 15
    poly = 0x4599 | (1 << 15)
    for shift in range(value.bit_length() - 1, 14, -1):
        if (value >> shift) & 1:
            value ^= poly << (shift - 15)
    return value & 0x7FFF


def _stuff(bits) -> list:
    out = []
    for b in bits:
        if len(out) >= 5 and out[-5:] == [out[-1]] * 5:
            out.append(1 - out[-1])
        out.append(b)
    return out


def _can(rng, rate=None, offset=None):
    """``rate`` (bit/s) and ``offset`` (a clock offset fraction) may be
    given instead of drawn, which lets a test put the frame on an exact
    grid."""
    if rate is None:
        rate = _rate(rng, _CAN_RATES)
    if offset is None:
        offset = rng.uniform(-0.005, 0.005)
    bit = 1e9 / rate * (1.0 + offset)
    lead = _lead(rng, bit, 3.0, 30.0)
    runs = [(lead, 1)]
    frames = rng.randint(1, 6)
    for _ in range(frames):
        identifier = rng.randrange(0x800)
        data = [rng.randrange(256) for _ in range(rng.randint(0, 8))]
        bits = [0]
        bits += [(identifier >> k) & 1 for k in range(10, -1, -1)]
        bits += [0, 0, 0] + [(len(data) >> k) & 1 for k in range(3, -1, -1)]
        for byte in data:
            bits += [(byte >> k) & 1 for k in range(7, -1, -1)]
        crc = _crc15(bits)
        bits += [(crc >> k) & 1 for k in range(14, -1, -1)]
        ack = 0 if rng.random() < 0.75 else 1
        wire = _stuff(bits) + [1, ack, 1] + [1] * 7
        for level in wire:
            runs.append((bit, level))
        runs.append((rng.uniform(3.0, 100.0) * bit, 1))
    return channel.RawTraffic(
        "can", [_wire(runs)], bit, int(lead), int(lead + (len(wire)) * bit),
        dict(kind="can", bitrate=rate, frames=frames),
    )


def _i2c(rng):
    mode = rng.choice(("std", "fast"))
    tm = dict(_I2C_TIMING[mode])
    rate = _rate(rng, tm.pop("rates"))
    margin = 1.3
    period = max(1e9 / rate * (1.0 + rng.uniform(-0.02, 0.02)),
                 1.001 * (tm["low"] + tm["high"]))
    low = max(margin * tm["low"], rng.uniform(0.4, 0.6) * period)
    high = max(margin * tm["high"], period - low)
    lead = _lead(rng, period)
    scl, sda = [], []
    t = lead
    first_end = None
    transfers = rng.randint(1, 4)
    for _ in range(transfers):
        address = rng.randrange(0x08, 0x78)
        read_bit = rng.random() < 0.3
        data = [rng.randrange(256) for _ in range(rng.randint(1, 16))]
        sda.append((t, 0))
        t += margin * tm["hd_sta"]
        stream = [(address >> k) & 1 for k in range(6, -1, -1)] + [1 if read_bit else 0, 0]
        for byte in data:
            stream += [(byte >> k) & 1 for k in range(7, -1, -1)] + [0 if rng.random() < 0.85 else 1]
        for level in stream:
            scl.append((t, 0))
            sda.append((t + low / 3.0, level))
            t += low
            scl.append((t, 1))
            t += high
        scl.append((t, 0))
        sda.append((t + low / 3.0, 0))
        t += low
        scl.append((t, 1))
        t += margin * tm["su_sto"]
        sda.append((t, 1))
        first_end = first_end if first_end is not None else t
        t += margin * tm["buf"] + rng.uniform(0.0, 40.0) * period
    return channel.RawTraffic(
        "i2c", [_events(1, scl), _events(1, sda)], low + high, int(lead), int(first_end),
        dict(kind="i2c", scl_hz=rate, fast_mode=(mode == "fast"), transfers=transfers),
    )


def _spi(rng):
    rate = _rate(rng, _SPI_RATES)
    period = 1e9 / rate * (1.0 + rng.uniform(-0.03, 0.03))
    cpol, cpha = rng.randrange(2), rng.randrange(2)
    idle, active = cpol, 1 - cpol
    half = period / 2.0
    setup = period / 4.0
    lead = _lead(rng, period)
    sclk, mosi, miso, cs = [], [], [], []
    t = lead
    first_end = None
    bursts = rng.randint(1, 6)
    for _ in range(bursts):
        out = [rng.randrange(256) for _ in range(rng.randint(1, 16))]
        inn = [rng.randrange(256) for _ in out]
        cs.append((t, 0))
        first = t + setup
        count = 8 * len(out)
        for i in range(count):
            leading = first + i * period
            trailing = leading + half
            byte, bit = i // 8, 7 - (i % 8)
            when = (leading - half if i else t) if cpha == 0 else leading
            mosi.append((when, (out[byte] >> bit) & 1))
            miso.append((when, (inn[byte] >> bit) & 1))
            sclk.append((leading, active))
            sclk.append((trailing, idle))
        t = first + (count - 1) * period + half + setup
        cs.append((t, 1))
        first_end = first_end if first_end is not None else t
        t += rng.uniform(0.5, 50.0) * period
    return channel.RawTraffic(
        "spi", [_events(idle, sclk), _events(0, mosi), _events(0, miso), _events(1, cs)],
        period, int(lead), int(first_end),
        dict(kind="spi", sclk_hz=rate, mode=2 * cpol + cpha, bursts=bursts),
    )


def _ws2812(rng):
    t0h = rng.uniform(300.0, 500.0)
    t1h = rng.uniform(700.0, 900.0)
    period = rng.uniform(max(1100.0, t1h + 300.0, t0h + 700.0),
                         min(1400.0, t1h + 600.0, t0h + 1000.0))
    reset = rng.uniform(60.0, 400.0) * 1000.0
    lead = rng.uniform(60.0, 500.0) * 1000.0
    runs = [(lead, 0)]
    frames = rng.randint(1, 4)
    for _ in range(frames):
        for _ in range(rng.randint(1, 16)):
            word = rng.randrange(1 << 24)
            for k in range(23, -1, -1):
                high = t1h if (word >> k) & 1 else t0h
                runs.append((high, 1))
                runs.append((period - high, 0))
        runs.append((reset, 0))
    return channel.RawTraffic(
        "ws2812", [_wire(runs)], period, int(lead), int(lead + 24 * period),
        dict(kind="ws2812", t0h_ns=t0h, t1h_ns=t1h, frames=frames),
    )


# ------------------------------------------------------- unknown traffic
def _noise(rng):
    wires = []
    last = 0
    for _ in range(rng.randint(1, 4)):
        mean = 10.0 ** rng.uniform(math.log10(2.0e2), math.log10(1.0e7))
        initial = rng.randrange(2)
        level = initial
        edges = []
        t = 0.0
        for _ in range(rng.randint(2, 160)):
            t -= mean * math.log(1.0 - rng.random())
            ti = int(round(t))
            if ti <= (edges[-1][0] if edges else -1):
                continue
            level = 1 - level
            edges.append((ti, level))
        wires.append((initial, edges))
        last = max(last, edges[-1][0] if edges else 0)
    return channel.RawTraffic(
        traces.UNKNOWN, wires, None, 0, 1, dict(kind="noise", wires=len(wires)),
        duration_ns=last + rng.randint(1_000, 500_000),
    )


def _dali(rng):
    te = 1.0e6 / 1200.0 * rng.uniform(0.85, 1.15)
    lead = float(rng.randint(1_000, 2_000_000))
    runs = [(lead, 1)]
    now = lead
    frames = []
    for _ in range(rng.randint(1, 4)):
        width = 16 if rng.random() < 0.7 else 8
        word = rng.randrange(1 << width)
        frames.append([int(round(now)), width, word])
        for bit in [1] + [(word >> k) & 1 for k in range(width - 1, -1, -1)]:
            runs.append((te, 1 - bit))
            runs.append((te, bit))
        runs += [(te, 1)] * 4
        gap = rng.uniform(1.0, 10.0) * te
        runs.append((gap, 1))
        now += (2 * (width + 1) + 4) * te + gap
    return channel.RawTraffic(
        traces.UNKNOWN, [_wire(runs)], None, 0, 1, dict(kind="dali", te_ns=te, frames=frames),
    )


def _onewire(rng):
    us = 1000.0 * rng.uniform(0.95, 1.05)
    runs = [(float(rng.randint(1_000, 2_000_000)), 1)]

    def seg(duration_us, level):
        runs.append((duration_us * us, level))

    def reset():
        seg(530.0, 0)
        seg(20.0, 1)
        seg(100.0, 0)
        seg(480.0, 1)

    def write(value):
        for k in range(8):
            if (value >> k) & 1:
                seg(6.0, 0)
                seg(55.0, 1)
            else:
                seg(60.0, 0)
                seg(1.0, 1)

    def read(value):
        for k in range(8):
            seg(1.0, 0)
            if (value >> k) & 1:
                seg(60.0, 1)
            else:
                seg(14.0, 1)
                seg(45.0, 0)
                seg(1.0, 1)

    sessions = rng.randint(1, 3)
    for _ in range(sessions):
        reset()
        write(0x33)
        for _ in range(8):
            read(rng.randrange(256))
        reset()
        write(0xCC)
        write(0x4E)
        for _ in range(3):
            write(rng.randrange(256))
        reset()
        write(0xCC)
        write(0xBE)
        for _ in range(9):
            read(rng.randrange(256))
        seg(10.0, 1)
    return channel.RawTraffic(
        traces.UNKNOWN, [_wire(runs)], None, 0, 1, dict(kind="onewire", sessions=sessions),
    )


_SOURCES = {
    "uart": _uart, "can": _can, "i2c": _i2c, "spi": _spi, "ws2812": _ws2812,
    "noise": _noise, "dali": _dali, "onewire": _onewire,
}


def traffic(kind, rng, split) -> channel.RawTraffic:
    """This source's waveform for ``kind``, before the channel.  It is a
    test-set source: asking for the training split is an error."""
    if split == "train":
        raise ValueError("the independent source never feeds the training set")
    return _SOURCES[kind](rng)
