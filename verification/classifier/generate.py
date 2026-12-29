"""Training and test traces for the classifier contest (issue #864).

Two waveform sources feed the sets, and only this module feeds training:

* the generators here, built on the reference models' encoders
  (`uart.encode_frame`, `can_2a.encode_frame`, `i2c.encode_transfer`,
  `spi.encode_burst`, `ws2812.encode_frame`, `dmx512.encode_packet` and
  `dali.cells`).  This is the **training** source, and 60 % of the test
  set;
* `independent_source.py`, encoders written from the protocol definitions
  that share no code with these.  The other 40 % of the test set, which
  training never sees.

Both then go through `channel.py`, which records the traffic the way a
capture is recorded: a start inside the first frame, swapped or unused
wires, jitter and glitches.

What is labelled what
---------------------
UART covers everything that differs only in speed, so MIDI (31 250 baud),
DMX512 (250 kbit/s, a break and two stop bits) and Modbus rates are all
`"uart"`.  `"unknown"` covers noise, an idle line, a stuck line and two
protocols no classifier is trained to name, DALI and 1-Wire.  The trace's
`params["kind"]` keeps the kind for the record.

Parameter ranges are disjoint by design.  Training draws its bit rates
from short tables of common rates; the test set draws them continuously
between the table's ends, so a test rate coincides with a training one
only by chance.  Every range, and the seed of each set, is fixed here.

Reproducibility
---------------
Every trace is drawn from its own `random.Random`, seeded from the set's
master seed, and nothing else is random.  `generate("test")` therefore
gives byte-identical traces on any machine, `test_set.json` pins the
SHA-256 of the result, and `test_classifier_traces.py` fails when the
generator changes the test set.

    python3 verification/classifier/generate.py --split test --out DIR/traces.jsonl
    python3 verification/classifier/generate.py --split test --print-hash
    python3 verification/classifier/generate.py --split test --check

`--check` compares the regenerated set with the pinned hash and exits 1
on a difference.  `--pin` writes the new hash: a deliberate re-freeze,
never to be done after a classifier has been tuned on the old set.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import channel, traces
from classifier.independent_source import INDEPENDENT_KINDS, traffic as independent_traffic
from reference_models import can_2a, dali, dmx512, i2c, spi, uart, ws2812
from reference_models.waveform import Signal

TRAIN, TEST, SWITCH = "train", "test", "switch"
SEEDS = {TRAIN: 864_001, TEST: 864_002, SWITCH: 864_003}
GENERATOR, INDEPENDENT = "generator", "independent"

UNKNOWN_KINDS = ("noise", "idle", "stuck", "dali", "onewire")

#: How many traces of each kind each set holds.  The test set's size is
#: set by #869's rule: with zero wrong names, the 95 % Wilson upper bound
#: on the wrong-name rate stays under 1 % only above about 400 traces.
COMPOSITION = {
    TRAIN: {
        "uart": 600, "can": 600, "i2c": 600, "spi": 600, "ws2812": 600,
        "noise": 150, "idle": 100, "stuck": 150, "dali": 100, "onewire": 100,
    },
    TEST: {
        "uart": 200, "can": 200, "i2c": 200, "spi": 200, "ws2812": 200,
        "noise": 100, "idle": 50, "stuck": 100, "dali": 75, "onewire": 75,
    },
}

#: The share of the test set's traffic that comes from the independent
#: source, as ``INDEPENDENT_EVERY``-ths: every trace whose index gives 0
#: or 1 modulo 5.
INDEPENDENT_EVERY = 5
INDEPENDENT_TAKE = 2

#: Bit rates and impairments of the known protocols, per split.
RATES_LOG = "log"
RANGES = {
    TRAIN: {
        "uart": dict(rates=(4800, 9600, 19200, 31250, 38400, 57600, 115200, 250000),
                     offset=0.010, jitter=0.03, frames=(2, 6), gap_bits=(0.0, 3.0),
                     dmx_p=0.10),
        "can": dict(rates=(125000, 250000, 500000, 1000000), offset=0.0025, jitter=0.04,
                    frames=(1, 4), gap_bits=(3.0, 20.0)),
        "i2c": dict(rates=((False, 50000), (False, 95000), (True, 200000), (True, 380000)),
                    offset=0.010, jitter=0.0, jitter_cap_ns=20, transfers=(1, 3),
                    bytes=(1, 8), gap_clocks=(0.5, 10.0)),
        "spi": dict(rates=(100000, 250000, 500000, 1000000, 2000000, 4000000, 8000000),
                    offset=0.010, jitter=0.03, bursts=(1, 4), bytes=(1, 8),
                    gap_periods=(0.5, 10.0)),
        "ws2812": dict(scale=(0.88, 1.12), jitter=0.03, frames=(1, 3), pixels=(1, 10),
                       reset_us=(60.0, 400.0)),
    },
    TEST: {
        "uart": dict(rates=(RATES_LOG, 1200, 460800), offset=0.015, jitter=0.05,
                     frames=(2, 10), gap_bits=(0.0, 40.0), dmx_p=0.10),
        "can": dict(rates=(RATES_LOG, 50000, 1000000), offset=0.005, jitter=0.08,
                    frames=(1, 6), gap_bits=(3.0, 100.0)),
        "i2c": dict(rates=(RATES_LOG, 20000, 95000, 110000, 380000), offset=0.020,
                    jitter=0.0, jitter_cap_ns=20, transfers=(1, 4), bytes=(1, 16),
                    gap_clocks=(0.5, 40.0)),
        "spi": dict(rates=(RATES_LOG, 50000, 12500000), offset=0.030, jitter=0.06,
                    bursts=(1, 6), bytes=(1, 16), gap_periods=(0.5, 50.0)),
        "ws2812": dict(scale=(0.825, 1.17), jitter=0.05, frames=(1, 4), pixels=(1, 16),
                       reset_us=(60.0, 400.0)),
    },
}

#: The "unknown" kinds, per split.
UNKNOWN_RANGES = {
    TRAIN: dict(noise_wires=(1, 4), noise_edges=(2, 80), noise_gap_ns=(200.0, 5.0e6),
                idle_wires=(1, 4), idle_duration_ns=(5.0e5, 1.0e8),
                stuck_wires=(1, 4), stuck_edges=(1, 12), stuck_width_ns=(1.0e3, 5.0e5),
                stuck_lead_ns=(1_000, 500_000),
                dali_frames=(1, 3), dali_te=(0.9, 1.1), dali_lead_ns=(1_000, 500_000),
                onewire_sessions=(1, 2), onewire_lead_ns=(1_000, 500_000)),
    TEST: dict(noise_wires=(1, 4), noise_edges=(2, 160), noise_gap_ns=(100.0, 2.0e7),
               idle_wires=(1, 4), idle_duration_ns=(2.0e5, 5.0e8),
               stuck_wires=(1, 4), stuck_edges=(1, 20), stuck_width_ns=(3.0e2, 2.0e6),
               stuck_lead_ns=(1_000, 2_000_000),
               dali_frames=(1, 4), dali_te=(0.8, 1.25), dali_lead_ns=(1_000, 2_000_000),
               onewire_sessions=(1, 3), onewire_lead_ns=(1_000, 2_000_000)),
}

#: How often the channel does each thing, per split.
CHANNEL = {
    TRAIN: dict(cut_p=0.20, glitch_p=0.15, glitch_count=(1, 3), glitch_width_ns=(3, 30),
                swap_p=0.15, pad_p=0.30, tail_bits=(1.0, 20.0), tail_ns=(1_000, 200_000)),
    TEST: dict(cut_p=0.25, glitch_p=0.25, glitch_count=(1, 5), glitch_width_ns=(3, 60),
               swap_p=0.25, pad_p=0.40, tail_bits=(1.0, 20.0), tail_ns=(1_000, 500_000)),
}

#: A wire's edges move by at most this fraction of its shortest pulse.
JITTER_CAP_PULSE = 0.10

MANIFEST = Path(__file__).with_name("test_set.json")


# --------------------------------------------------------------- drawing
def _log_uniform(rng, lo: float, hi: float) -> float:
    """Log-uniform in [lo, hi].  Callers round the result to a whole
    number (a rate in bit/s or a time in ns)."""
    return 10.0 ** rng.uniform(math.log10(lo), math.log10(hi))


def _rate(rng, spec) -> int:
    """A bit rate in bit/s: one of a tuple, or (``"log"``, lo, hi) for a
    whole number log-uniform in [lo, hi]."""
    if spec[0] == RATES_LOG:
        return int(round(_log_uniform(rng, spec[1], spec[2])))
    return rng.choice(spec)


def _offset(rng, limit: float) -> float:
    return rng.uniform(-limit, limit)


# ------------------------------------------------------- known protocols
def _uart(rng, r, split):
    baud = _rate(rng, r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (baud * (1.0 + offset))
    n_frames = rng.randint(*r["frames"])
    lead = int(rng.uniform(1.0, 20.0) * period)
    variant = "dmx512" if baud == 250000 and rng.random() < r["dmx_p"] else "8N1"
    line = Signal(1)
    t = float(lead)
    first_end = None
    payload = []
    if variant == "dmx512":
        levels = [rng.randrange(256) for _ in range(rng.randint(8, 48))]
        for _ in range(n_frames):
            t = dmx512.encode_packet(0, levels, period_ns=period, line=line, t0=t)
            first_end = first_end if first_end is not None else t
            t += rng.uniform(*r["gap_bits"]) * period
        payload = levels
    else:
        payload = [rng.randrange(256) for _ in range(n_frames)]
        for data in payload:
            t = uart.encode_frame(data, baud * (1.0 + offset), line, t)
            first_end = first_end if first_end is not None else t
            t += rng.uniform(*r["gap_bits"]) * period
    return channel.RawTraffic(
        "uart", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="uart", variant=variant, baud=baud, clock_offset=offset, frames=n_frames,
             first_bytes=payload[:4]),
    )


def _can(rng, r, split):
    bitrate = _rate(rng, r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (bitrate * (1.0 + offset))
    n_frames = rng.randint(*r["frames"])
    lead = int(rng.uniform(3.0, 30.0) * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    frames = []
    for _ in range(n_frames):
        can_id = rng.randrange(0x800)
        data = bytes(rng.randrange(256) for _ in range(rng.randint(0, 8)))
        # Reproduce the #864 corpus byte for byte. Its original encoder
        # omitted a stuff bit due immediately after the last CRC bit.
        bits, tail = can_2a.encode_frame(can_id, data, terminal_stuff=False)
        acknowledged = rng.random() < 0.8
        if acknowledged:
            tail = tail[:1] + [0] + tail[2:]
        for b in bits + tail + [1, 1, 1]:
            line.add(t, b)
            t += period
        first_end = first_end if first_end is not None else t - 3 * period
        t += rng.uniform(*r["gap_bits"]) * period
        frames.append([can_id, list(data), acknowledged])
    return channel.RawTraffic(
        "can", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="can", bitrate=bitrate, clock_offset=offset, frames=n_frames,
             first_frames=frames[:2]),
    )


def _i2c(rng, r, split):
    if r["rates"][0] == RATES_LOG:
        fast = rng.random() < 0.6
        scl_hz = _rate(rng, (RATES_LOG, r["rates"][3] if fast else r["rates"][1],
                             r["rates"][4] if fast else r["rates"][2]))
    else:
        fast, scl_hz = rng.choice(r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (scl_hz * (1.0 + offset))
    period = max(period, i2c.minimum_period_ns(fast) * 1.001)
    low = max(rng.uniform(0.4, 0.6) * period, 1.05 * i2c.minimum_ns("t_LOW", fast))
    high = max(period - low, 1.05 * i2c.minimum_ns("t_HIGH", fast))
    n_transfers = rng.randint(*r["transfers"])
    lead = int(rng.uniform(1.0, 20.0) * period)
    scl, sda = Signal(1), Signal(1)
    t = float(lead)
    first_end = None
    transfers = []
    for _ in range(n_transfers):
        address = rng.randrange(0x08, 0x78)
        read_bit = rng.random() < 0.3
        data = [rng.randrange(256) for _ in range(rng.randint(*r["bytes"]))]
        acks = [rng.random() < 0.85 for _ in data]
        extra = {}
        if rng.random() < 0.2:
            extra["stretch_ns"] = rng.uniform(1.0, 10.0) * period
            extra["stretch_after_byte"] = rng.randrange(len(data))
        if len(data) >= 2 and rng.random() < 0.15:
            extra["repeated_start_after_byte"] = rng.randrange(len(data) - 1)
        t_end = i2c.encode_transfer(address, read_bit, data, acks, fast, scl, sda, t0=t,
                                    clock_low_ns=low, clock_high_ns=high, **extra)
        first_end = first_end if first_end is not None else t_end
        t = t_end + rng.uniform(*r["gap_clocks"]) * period
        transfers.append([address, read_bit, len(data)])
    return channel.RawTraffic(
        "i2c", [channel.from_signal(scl), channel.from_signal(sda)], low + high, lead,
        int(first_end),
        dict(kind="i2c", scl_hz=scl_hz, fast_mode=fast, clock_offset=offset,
             transfers=n_transfers, first_transfers=transfers[:2]),
    )


def _spi(rng, r, split):
    sclk_hz = _rate(rng, r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (sclk_hz * (1.0 + offset))
    mode = spi.MODES[rng.randrange(4)]
    n_bursts = rng.randint(*r["bursts"])
    lead = int(rng.uniform(1.0, 20.0) * period)
    sclk, mosi, miso, cs = Signal(mode.idle), Signal(rng.randrange(2)), Signal(rng.randrange(2)), Signal(1)
    t = float(lead)
    first_end = None
    for _ in range(n_bursts):
        n_bytes = rng.randint(*r["bytes"])
        mosi_bytes = [rng.randrange(256) for _ in range(n_bytes)]
        miso_bytes = [rng.randrange(256) for _ in range(n_bytes)]
        t_end = spi.encode_burst(mosi_bytes, miso_bytes, mode, period, sclk, mosi, miso, cs, t0=t)
        first_end = first_end if first_end is not None else t_end
        t = t_end + rng.uniform(*r["gap_periods"]) * period
    return channel.RawTraffic(
        "spi", [channel.from_signal(s) for s in (sclk, mosi, miso, cs)], period, lead,
        int(first_end),
        dict(kind="spi", sclk_hz=sclk_hz, mode=mode.number, clock_offset=offset, bursts=n_bursts),
    )


def _ws2812(rng, r, split):
    scale = rng.uniform(*r["scale"])
    n_frames = rng.randint(*r["frames"])
    lead = int(rng.uniform(60.0, 500.0) * 1000.0)
    line = Signal(0)
    t = float(lead)
    first_end = None
    for _ in range(n_frames):
        pixels = [(rng.randrange(256), rng.randrange(256), rng.randrange(256))
                  for _ in range(rng.randint(*r["pixels"]))]
        reset_ns = rng.uniform(*r["reset_us"]) * 1000.0
        t_end = ws2812.encode_frame(line, pixels, t, t0h=400.0 * scale, t1h=800.0 * scale,
                                    t0l=850.0 * scale, t1l=450.0 * scale, reset_ns=reset_ns)
        first_end = first_end if first_end is not None else t_end - reset_ns
        t = t_end
    return channel.RawTraffic(
        "ws2812", [channel.from_signal(line)], 1250.0 * scale, lead, int(first_end),
        dict(kind="ws2812", scale=scale, frames=n_frames),
    )


# --------------------------------------------------------------- unknown
def _noise(rng, u, split):
    wires = []
    last = 0
    for _ in range(rng.randint(*u["noise_wires"])):
        initial = rng.randrange(2)
        level = initial
        edges = []
        t = 0
        for _ in range(rng.randint(*u["noise_edges"])):
            t += int(_log_uniform(rng, *u["noise_gap_ns"]))
            level = 1 - level
            edges.append((t, level))
        wires.append((initial, edges))
        last = max(last, t)
    return channel.RawTraffic(
        traces.UNKNOWN, wires, None, 0, 1,
        dict(kind="noise", wires=len(wires)),
        duration_ns=last + rng.randint(1_000, 500_000),
    )


def _idle(rng, u, split):
    wires = [(rng.randrange(2), []) for _ in range(rng.randint(*u["idle_wires"]))]
    duration = int(_log_uniform(rng, *u["idle_duration_ns"]))
    return channel.RawTraffic(
        traces.UNKNOWN, wires, None, 0, 1, dict(kind="idle", wires=len(wires), edges=0),
        duration_ns=duration,
    )


def _stuck(rng, u, split):
    n_wires = rng.randint(*u["stuck_wires"])
    stuck_at = rng.randrange(n_wires)
    t = rng.randint(*u["stuck_lead_ns"])
    level = 1
    edges = []
    for _ in range(rng.randint(*u["stuck_edges"])):
        t += int(_log_uniform(rng, *u["stuck_width_ns"]))
        level = 1 - level
        edges.append((t, level))
    wires = []
    for i in range(n_wires):
        if i == stuck_at:
            wires.append((1, edges))
        else:
            wires.append((rng.randrange(2), []))
    flat_for = int(rng.uniform(2.0, 20.0) * t)
    return channel.RawTraffic(
        traces.UNKNOWN, wires, None, 0, 1,
        dict(kind="stuck", wires=n_wires, edges=len(edges), ends_at=level),
        duration_ns=t + max(flat_for, 1_000),
    )


def _dali(rng, u, split):
    te = 1.0e6 / 1200.0 * rng.uniform(*u["dali_te"])
    line = Signal(1)
    t = float(rng.randint(*u["dali_lead_ns"]))
    frames = []
    for _ in range(rng.randint(*u["dali_frames"])):
        bits = 16 if rng.random() < 0.7 else 8
        word = rng.randrange(1 << bits)
        frames.append([int(round(t)), bits, word])
        for level in dali.cells(word, bits):
            line.add(t, level)
            t += te
        t += rng.uniform(1.0, 10.0) * te
    return channel.RawTraffic(
        traces.UNKNOWN, [channel.from_signal(line)], None, 0, 1,
        dict(kind="dali", te_ns=te, frames=frames),
    )


def _onewire(rng, u, split):
    us = 1000.0
    line = Signal(1)
    t = float(rng.randint(*u["onewire_lead_ns"]))

    def reset(now):
        line.add(now, 0)
        now += rng.uniform(480.0, 960.0) * us
        line.add(now, 1)
        now += rng.uniform(15.0, 60.0) * us
        line.add(now, 0)
        now += rng.uniform(60.0, 240.0) * us
        line.add(now, 1)
        return now + us

    def write_byte(now, value):
        for k in range(8):
            start = now
            line.add(start, 0)
            if (value >> k) & 1:
                low = rng.uniform(1.0, 15.0) * us
            else:
                low = rng.uniform(60.0, 120.0) * us
            line.add(start + low, 1)
            now = max(start + rng.uniform(61.0, 70.0) * us, start + low + us)
        return now

    def read_byte(now):
        value = 0
        for k in range(8):
            start = now
            line.add(start, 0)
            line.add(start + rng.uniform(1.0, 8.0) * us, 1)
            bit = rng.randrange(2)
            end = start + rng.uniform(61.0, 70.0) * us
            if not bit:
                line.add(start + 15.0 * us, 0)
                released = start + rng.uniform(60.0, 120.0) * us
                line.add(released, 1)
                end = max(end, released + us)
            value |= bit << k
            now = end
        return now, value

    for _ in range(rng.randint(*u["onewire_sessions"])):
        t = reset(t)
        for command in (0xCC, 0x44):
            t = write_byte(t, command)
        t += rng.uniform(1.0, 5.0) * us
        t = reset(t)
        t = write_byte(t, 0xCC)
        t = write_byte(t, 0xBE)
        for _ in range(9):
            t, _value = read_byte(t)
        t += rng.uniform(1.0, 5.0) * us
    return channel.RawTraffic(
        traces.UNKNOWN, [channel.from_signal(line)], None, 0, 1,
        dict(kind="onewire", slots_bytes=13),
    )


_BUILDERS = {
    "uart": _uart, "can": _can, "i2c": _i2c, "spi": _spi, "ws2812": _ws2812,
    "noise": _noise, "idle": _idle, "stuck": _stuck, "dali": _dali, "onewire": _onewire,
}


def build(split, kind, rng) -> channel.RawTraffic:
    """This module's waveform for ``kind``, before the channel."""
    if kind in traces.KNOWN:
        return _BUILDERS[kind](rng, RANGES[split][kind], split)
    return _BUILDERS[kind](rng, UNKNOWN_RANGES[split], split)


# ---------------------------------------------------------------- a trace
def impairments(split, raw) -> channel.Impairments:
    """The channel for ``raw``: the split's probabilities, with a jitter
    that stays under a tenth of the traffic's shortest pulse."""
    spec = CHANNEL[split]
    imp = dict(spec)
    if raw.params.get("kind") == "idle":
        imp["glitch_p"] = 0.0
    jitter_ns = 0
    ranges = RANGES[split].get(raw.label)
    if ranges is not None:
        pulse = _shortest_pulse(raw)
        jitter_ns = int(ranges["jitter"] * pulse)
        jitter_ns = min(jitter_ns, int(JITTER_CAP_PULSE * pulse), ranges.get("jitter_cap_ns", 10**9))
        imp["tail_bits"] = spec["tail_bits"]
    else:
        imp["tail_bits"] = None
        imp["cut_p"] = 0.0
    imp["jitter_ns"] = max(jitter_ns, 0)
    return channel.Impairments(**imp)


def _shortest_pulse(raw) -> float:
    """The shortest interval between consecutive edges on any wire."""
    shortest = None
    for _, edges in raw.wires:
        ts = [0] + [t for t, _ in edges]
        for a, b in zip(ts, ts[1:]):
            if shortest is None or b - a < shortest:
                shortest = b - a
    if shortest is None:
        return raw.bit_time_ns
    return float(shortest)


def one(split, kind, rng, source, index) -> traces.Trace:
    """Trace ``index`` of ``kind`` from ``source``, recorded through the
    channel.  Its id names the split, the kind, the source and the index:
    ``test-uart-ind-00007``."""
    if source == INDEPENDENT:
        raw = independent_traffic(kind, rng, split)
    else:
        raw = build(split, kind, rng)
    expected = traces.UNKNOWN if kind in UNKNOWN_KINDS else kind
    if raw.label != expected:
        raise ValueError(f"the {source} source built {raw.label!r} for {kind!r}")
    trace_id = f"{split}-{kind}-{tag(source)}-{index:05d}"
    return channel.finish(raw, rng, impairments(split, raw), trace_id, source)


def generate(split, seed=None) -> list:
    """Every trace of a split, from its committed seed unless ``seed`` is
    given.  The order is fixed (by kind, then index), so the set's bytes
    depend on nothing but the seed and the code."""
    seed = SEEDS[split] if seed is None else seed
    master = random.Random(seed)
    out = []
    for kind, count in COMPOSITION[split].items():
        for index in range(count):
            rng = random.Random(master.getrandbits(64))
            out.append(one(split, kind, rng, source_for(split, kind, index), index))
    return out


def tag(source) -> str:
    return "ind" if source == INDEPENDENT else "gen"


def splice(first: traces.Trace, second: traces.Trace, trace_id: str) -> traces.Trace:
    """One trace out of two: ``first`` plays for its whole duration, then
    ``second``'s wires continue on the same wires.  The switch is recorded
    at the first edge at or after the splice.  ``second``'s first wire
    lands on ``first``'s first wire, and so on; wires only one side has
    stay flat where the other side has none."""
    shift = first.duration_ns
    n = max(len(first.wires), len(second.wires))
    wires = []
    for i in range(n):
        a = first.wires[i] if i < len(first.wires) else None
        b = second.wires[i] if i < len(second.wires) else None
        initial = a.initial if a is not None else b.initial
        edges = list(a.edges) if a is not None else []
        level = edges[-1][1] if edges else initial
        if b is not None:
            if a is not None and b.initial != level:
                edges.append((shift, b.initial))
            edges.extend((t + shift, v) for t, v in b.edges)
        wires.append((initial, edges))
    t_switch = min(t for _, edges in wires for t, _ in edges if t >= shift)
    return traces.make_trace(
        trace_id, first.label, wires, shift + second.duration_ns,
        bit_time_ns=first.bit_time_ns, source="generator:switch", time_resolution_ns=1,
        switches=((t_switch, second.label),),
        params={"kind": "switch", "from": first.label, "to": second.label,
                "from_trace": first.trace_id, "to_trace": second.trace_id,
                "switch_ns": t_switch},
    )


SWITCH_PER_PAIR = 10


def generate_switch(n_per_pair=SWITCH_PER_PAIR, seed=None) -> list:
    """A change of protocol part-way through, for every ordered pair of
    known protocols: ``n_per_pair`` traces each, built like test traces."""
    seed = SEEDS[SWITCH] if seed is None else seed
    master = random.Random(seed)
    out = []
    for a in traces.KNOWN:
        for b in traces.KNOWN:
            if a == b:
                continue
            for index in range(n_per_pair):
                first = _switch_half(TEST, a, master, index)
                second = _switch_half(TEST, b, master, index)
                out.append(splice(first, second, f"switch-{a}-to-{b}-{index:03d}"))
    return out


def source_for(split, kind, index) -> str:
    """Where trace ``index`` of ``kind`` comes from.  Only the test set
    draws from the independent source: two of every five traces of a kind
    it covers, never the training set."""
    if split != TRAIN and kind in INDEPENDENT_KINDS and index % INDEPENDENT_EVERY < INDEPENDENT_TAKE:
        return INDEPENDENT
    return GENERATOR


def _switch_half(split, kind, master, index):
    rng = random.Random(master.getrandbits(64))
    return one(split, kind, rng, source_for(split, kind, index), index)


# ------------------------------------------------------------ sets on disk
def pinned() -> dict:
    """The committed manifest: seeds and hashes of the frozen sets."""
    return json.loads(MANIFEST.read_text())


def set_for(split, seed=None) -> list:
    if split == SWITCH:
        return generate_switch(seed=seed)
    return generate(split, seed=seed)


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--split", choices=(TRAIN, TEST, SWITCH), required=True)
    parser.add_argument("--out", help="write the traces, one JSON line each, to this file")
    parser.add_argument("--print-hash", action="store_true", help="print the set's SHA-256")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 unless the set's hash is the pinned one")
    parser.add_argument("--pin", action="store_true",
                        help="write the set's hash into test_set.json (a deliberate re-freeze)")
    args = parser.parse_args(argv)
    split = args.split
    traces_set = set_for(split)
    digest = traces.set_digest(traces_set)
    if args.out:
        traces.write_traces(traces_set, args.out)
        print(f"wrote {len(traces_set)} traces to {args.out}")
    if args.print_hash:
        print(digest)
    if args.check:
        frozen = pinned()["sets"][split]
        if frozen["sha256"] != digest:
            print(f"{split}: regenerated hash {digest} differs from the pinned "
                  f"{frozen['sha256']}", file=sys.stderr)
            return 1
    if args.pin:
        manifest = pinned()
        manifest["sets"][split] = {"seed": SEEDS[split], "traces": len(traces_set),
                                   "sha256": digest}
        MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        print(f"pinned {split} -> {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
