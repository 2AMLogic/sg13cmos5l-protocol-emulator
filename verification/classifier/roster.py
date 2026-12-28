"""Full-roster labelled bus recordings for two-step identification (issue #891, epic #888).

`generate.py` (#864) labels five protocols and folds MIDI, DMX512 and Modbus
into `uart`.  This module extends the data and the labels to the roster of
#890 (`firmware/roster.json`, the authority) without touching a byte of
#864's sets: MIDI, DMX512 and Modbus RTU are labels of their own here, and
so is every other roster member.  #864's test-set hash, scorer and recorded
results stay as they are; this set has its own seed and its own committed
hash (`roster_set.json`).

What is labelled what
---------------------
* A **member** is a roster entry that shipped on main and that the roster
  does not exclude: `MEMBERS` below (16).  `10base_t` is in the roster but
  excluded from the demo by the roster itself, so it is not admitted.
* Each member belongs to a **family**, `firmware/roster.json`'s
  `classifier_group`: step one of a two-step classifier names the family,
  step two the member.  `FAMILY` maps member ids and the five names the
  committed firmware can emit (`answers.ANSWER_BYTES`) into that vocabulary.
* `"unknown"` is everything a classifier must not name: the channel faults
  of #864 (`noise`, `idle`, `stuck`, built by #864's generator) and
  protocols outside the admitted roster (`eth_10bt`, `usb_fs`).

A trace of this set is a `RosterTrace`, a `traces.Trace` whose label may
name a member.  `traces.Trace` validates labels against its own six names,
so `RosterTrace` validates the label here and lets `Trace` validate every
other field unchanged (wires, duration, bit time, switches, params); the
canonical bytes (`traces.set_bytes`) and the digest are #864's code.

Sources and the split
---------------------
There is one split, `roster-v4`, seed `ROSTER_SEED`, `COMPOSITION` traces per
label.  All traffic comes from this module, built on the reference models'
encoders where one exists (`uart.encode_frame`, `dmx512.encode_packet`,
`modbus_rtu.encode_frame`, `i2s.encode_ideal`, `usb_ls.*`, `dali.cells`,
`can_2a.encode_frame`) and on the protocol definitions for PS/2, SWD, JTAG
and 10BASE-T. I2C, SPI, WS2812 and 1-Wire reuse #864's builders.  There is no independent second source here:
`roster_protocol.json` records that as a limitation, and a classifier
*trained* on this set needs one before it is scored on it.  The committed
`classify_rules.asm` was fitted on #864's `train` split only, so `roster-v4`
is held out for it.

The channel is #864's (`channel.finish`) with #864's test probabilities.
Jitter stays under a twentieth of the shortest pulse (a quarter of a
percent on the clocked multi-wire members, whose data must not cross a
clock edge).

    python3 verification/classifier/roster.py --print-hash
    python3 verification/classifier/roster.py --check            # exit 1 on a difference
    python3 verification/classifier/roster.py --out DIR/traces.jsonl
    python3 verification/classifier/roster.py --score rules      # host model, markdown report
    python3 verification/classifier/roster.py --score tree       # the roster-capable candidate
    python3 verification/classifier/roster.py --results run.jsonl # an RTL run's answers

The scorer
----------
`score_roster` judges each trace three ways, as fixed in
`roster_protocol.json` before any result existed:

* **member**: the answer is the trace's own member name.  `classify_rules.asm`
  can name only the members in `MEMBER_NAME`; `classify_roster.asm` answers
  in member names (`ROSTER_NAMES`).
* **family**: the answer names a member of the trace's family but not the
  trace's member (`uart` on MIDI, `i2c` on PS/2).  The signal was named,
  the member was not.
* **wrong**: the answer names a member of another family.

Under #869's rule every family answer is a wrong name too; the strict rate
is derived from the same verdict after mapping firmware names to members.
Both member and family matches are timed from the first edge.

Standard library + `classifier.{answers,channel,generate,score,traces}` and
the reference models.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import answers, baselines, channel, generate, rules, score, traces
from reference_models import can_2a, dali, dmx512, i2s, jtag, midi, modbus_rtu, onewire, swd, uart, usb_ls
from reference_models.waveform import Signal

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
ROSTER_JSON = REPO_ROOT / "firmware" / "roster.json"
MANIFEST = HERE / "roster_set.json"
PROTOCOL = HERE / "roster_protocol.json"

ROSTER = "roster-v4"
ROSTER_SEED = 891_001
GENERATOR = "generator"

#: The admitted roster: every `families` entry of `firmware/roster.json`
#: that shipped on main and is not excluded from the demo by the roster.
MEMBERS = (
    "uart", "can_2a", "i2c", "midi", "dmx512", "ws2812", "i2s", "modbus_rtu",
    "ps2", "spi", "onewire", "dali", "swd", "nec_ir", "jtag", "usb_ls",
)
NOT_ADMITTED = {"10base_t": "in the roster, excluded from the demo by the roster itself"}

#: Protocols outside the admitted roster, and the channel faults of #864.
UNKNOWN_KINDS = ("noise", "idle", "stuck", "eth_10bt", "usb_fs")

#: The member each committed-firmware name names, and vice versa.
MEMBER_NAME = {"uart": "uart", "can_2a": "can", "i2c": "i2c", "spi": "spi", "ws2812": "ws2812"}
NAME_MEMBER = {name: member for member, name in MEMBER_NAME.items()}

LABELS = MEMBERS + (traces.UNKNOWN,)
ANSWER_NAMES = tuple(answers.ANSWER_BYTES)

COMPOSITION = {member: 50 for member in MEMBERS}
COMPOSITION.update({kind: 40 for kind in UNKNOWN_KINDS})


def _roster_families() -> dict:
    data = json.loads(ROSTER_JSON.read_text(encoding="utf-8"))
    out = {}
    for entry in data["families"]:
        if entry["id"] in MEMBERS:
            out[entry["id"]] = entry["classifier_group"]
    return out


FAMILY = _roster_families()
if set(FAMILY) != set(MEMBERS):
    raise ImportError("firmware/roster.json no longer names every admitted member")
ANSWER_FAMILY = {name: FAMILY[member] for name, member in NAME_MEMBER.items()}
FAMILIES = tuple(dict.fromkeys(FAMILY[m] for m in MEMBERS))

#: Parameter tables.  Rates are the common ones; `offset` is the
#: transmitter's clock offset and `jitter` the share of the shortest pulse
#: the channel may move an edge by.
RANGES = {
    "uart": dict(rates=(4800, 9600, 19200, 31250, 38400, 57600, 115200, 230400, 460800),
                 offset=0.015, jitter=0.05, frames=(2, 10), gap_bits=(0.0, 40.0)),
    "midi": dict(baud=31250, offset=0.015, jitter=0.05, messages=(2, 8), gap_bits=(0.0, 2.0),
                 running_status_p=0.4),
    "dmx512": dict(baud=250000, offset=0.010, jitter=0.03, packets=(1, 3), slots=(24, 512),
                   break_ns=(88_000.0, 100_000.0), mab_ns=(8_000.0, 12_000.0), gap_us=(0.0, 300.0)),
    "modbus_rtu": dict(rates=(2400, 4800, 9600, 19200, 38400, 57600, 115200), offset=0.015,
                       jitter=0.05, exchanges=(1, 4), silence_chars=(3.6, 20.0), lead_chars=(4.0, 40.0)),
    "i2s": dict(fs_hz=(32000, 44100, 48000, 96000), offset=0.010, jitter=0.02, frames=(2, 16)),
    "ps2": dict(half_us=(30.0, 50.0), jitter=0.02, frames=(1, 8), gap_us=(60.0, 500.0)),
    "swd": dict(clk_hz=(1_000_000, 2_000_000, 4_000_000, 5_000_000, 10_000_000), offset=0.010,
                jitter=0.02, transfers=(1, 4)),
    "nec_ir": dict(unit_ns=562_500.0, tol=(0.9, 1.1), jitter=0.01, frames=(1, 3), repeat_p=0.3,
                   gap_ms=(20.0, 100.0)),
    "jtag": dict(clk_hz=(1_000_000, 2_000_000, 4_000_000, 5_000_000, 10_000_000), offset=0.010,
                 jitter=0.02, scans=(1, 3)),
    "usb_ls": dict(bit_rate=1_500_000, device_offset=0.015, jitter=0.02, transactions=(1, 4)),
    "eth_10bt": dict(bit_rate=10_000_000, jitter=0.02, frames=(1, 3), gap_bits=(96.0, 400.0)),
    "usb_fs": dict(bit_rate=12_000_000, device_offset=0.0025, jitter=0.02, transactions=(1, 4)),
    "dali": dict(offset=0.02, jitter=0.02, frames=(1, 4)),
    "can_2a": dict(generate.RANGES[generate.TEST]["can"], jitter=0.08),
    "onewire": dict(sessions=(1, 3), lead_ns=(1_000, 2_000_000), jitter=0.05),
    # Jitter only: these members reuse #864's builders at its test ranges.
    "i2c": dict(jitter=0.0), "spi": dict(jitter=0.06),
    "ws2812": dict(jitter=0.05),
}

CHANNEL = generate.CHANNEL[generate.TEST]
JITTER_CAP_PULSE = 0.05
CLOCKED_CAP_PULSE = 0.0025
CLOCKED = {"i2c", "spi", "i2s", "ps2", "swd", "jtag", "usb_ls", "eth_10bt", "usb_fs"}


# ----------------------------------------------------------------- the trace
@dataclass(frozen=True)
class RosterTrace(traces.Trace):
    """A `traces.Trace` whose label names a roster member or `"unknown"`.

    `Trace.__post_init__` validates the label against its own six names, so
    the label is checked here and `Trace` validates every other field with a
    stand-in label; the real label is put back afterwards.
    """

    def __post_init__(self):
        label, bit_time = self.label, self.bit_time_ns
        if label not in LABELS:
            raise traces.TraceError(f"label {label!r} is not one of {LABELS}")
        object.__setattr__(self, "label", label if label in traces.ANSWERS else "uart")
        super().__post_init__()
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "bit_time_ns", None if bit_time is None else float(bit_time))


def _offset(rng, limit: float) -> float:
    return rng.uniform(-limit, limit)


# ------------------------------------------------------------- new members
def _uart(rng, r):
    baud = rng.choice(r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (baud * (1.0 + offset))
    payload = [rng.randrange(256) for _ in range(rng.randint(*r["frames"]))]
    lead = int(rng.uniform(1.0, 20.0) * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    for data in payload:
        t = uart.encode_frame(data, baud * (1.0 + offset), line, t)
        first_end = first_end if first_end is not None else t
        t += rng.uniform(*r["gap_bits"]) * period
    return channel.RawTraffic(
        "uart", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="uart", baud=baud, clock_offset=offset, frames=len(payload), first_bytes=payload[:4]),
    )


def _midi(rng, r):
    baud = r["baud"]
    offset = _offset(rng, r["offset"])
    period = 1e9 / (baud * (1.0 + offset))
    lead = int(rng.uniform(1.0, 20.0) * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    messages = []
    previous = None
    for _ in range(rng.randint(*r["messages"])):
        if previous is not None and rng.random() < r["running_status_p"]:
            kind, channel_no = previous
            data = midi.encode(kind, channel_no, rng.randrange(128), rng.randrange(128))[1:]
        else:
            kind, channel_no = rng.choice(("note_off", "note_on", "control_change")), rng.randrange(16)
            data = midi.encode(kind, channel_no, rng.randrange(128), rng.randrange(128))
        previous = (kind, channel_no)
        for b in data:
            t = uart.encode_frame(b, baud * (1.0 + offset), line, t)
        first_end = first_end if first_end is not None else t
        messages.append([kind, channel_no, len(data)])
        t += rng.uniform(*r["gap_bits"]) * period
    return channel.RawTraffic(
        "midi", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="midi", baud=baud, clock_offset=offset, messages=len(messages), first_messages=messages[:3]),
    )


def _dmx512(rng, r):
    period = 1e9 / (r["baud"] * (1.0 + _offset(rng, r["offset"])))
    break_ns = rng.uniform(*r["break_ns"])
    mab_ns = rng.uniform(*r["mab_ns"])
    lead = int(rng.uniform(1.0, 20.0) * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    slots = 0
    for _ in range(rng.randint(*r["packets"])):
        levels = [rng.randrange(256) for _ in range(rng.randint(*r["slots"]))]
        slots = len(levels)
        t = dmx512.encode_packet(0, levels, period_ns=period, break_ns=break_ns, mab_ns=mab_ns, line=line, t0=t)
        first_end = first_end if first_end is not None else t
        t += rng.uniform(*r["gap_us"]) * 1000.0
    return channel.RawTraffic(
        "dmx512", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="dmx512", baud=r["baud"], break_ns=int(break_ns), mab_ns=int(mab_ns), slots=slots),
    )


def _modbus_rtu(rng, r):
    baud = rng.choice(r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (baud * (1.0 + offset))
    server = modbus_rtu.ServerState()
    lead = int(rng.uniform(*r["lead_chars"]) * modbus_rtu.FRAME_BITS * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    exchanges = 0
    request = []
    lengths = []
    for _ in range(rng.randint(*r["exchanges"])):
        address = rng.choice((modbus_rtu.SERVER_ADDRESS, modbus_rtu.SERVER_ADDRESS, rng.randrange(1, 248)))
        if rng.random() < 0.5:
            request = [address, modbus_rtu.FC_WRITE_SINGLE, 0, rng.randrange(2), rng.randrange(256), rng.randrange(256)]
        else:
            request = [address, modbus_rtu.FC_READ_HOLDING, 0, 0, 0, 2]
        wire = modbus_rtu.frame_bytes(bytes(request))
        transitions, t = modbus_rtu.encode_frame(bytes(request), period, t)   # adds the CRC itself
        for tt, v in transitions:
            line.add(tt, v)
        first_end = first_end if first_end is not None else t
        exchanges += 1
        lengths.append(len(wire))
        reply = server.reply(wire)
        t += rng.uniform(*r["silence_chars"]) * modbus_rtu.FRAME_BITS * period
        if reply is not None:
            transitions, t = modbus_rtu.encode_wire(reply, period, t)
            for tt, v in transitions:
                line.add(tt, v)
            lengths.append(len(reply))
            t += rng.uniform(*r["silence_chars"]) * modbus_rtu.FRAME_BITS * period
    return channel.RawTraffic(
        "modbus_rtu", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="modbus_rtu", baud=baud, clock_offset=offset, exchanges=exchanges,
             stop_bits=modbus_rtu.STOP_BITS, frame_lengths=lengths, last_request=request[:2]),
    )


def _i2s(rng, r):
    fs = rng.choice(r["fs_hz"])
    nominal = 1e9 / (fs * 64.0)
    period = nominal / (1.0 + _offset(rng, r["offset"]))
    frames = [(rng.randrange(1 << 16), rng.randrange(1 << 16)) for _ in range(rng.randint(*r["frames"]))]
    lead = int(round(rng.uniform(1.0, 20.0) * period))
    bclk, ws, sd = Signal(0), Signal(0), Signal(0)
    i2s.encode_ideal(bclk, ws, sd, float(lead), period, frames)
    return channel.RawTraffic(
        "i2s", [channel.from_signal(s) for s in (bclk, ws, sd)], period, lead, int(lead + 64 * period),
        dict(kind="i2s", fs_hz=fs, clock_offset=nominal / period - 1.0, frames=[list(f) for f in frames]),
    )


def _ps2(rng, r):
    low = rng.uniform(*r["half_us"]) * 1000.0               # each half period 30..50 us: 10..16.7 kHz
    high = rng.uniform(*r["half_us"]) * 1000.0
    period = low + high
    before_fall = rng.uniform(6.0, 24.0) * 1000.0           # DATA is set 5..25 us before the fall
    lead = int(rng.uniform(1.0, 20.0) * period)
    clk, data = Signal(1), Signal(1)
    t_low = float(lead) + before_fall
    first_end = None
    values = []
    for _ in range(rng.randint(*r["frames"])):
        value = rng.randrange(256)
        bits = [0] + [(value >> i) & 1 for i in range(8)] + [(bin(value).count("1") + 1) & 1, 1]
        data.add(t_low - before_fall, 0)                     # the start bit while CLK is high
        for i, _ in enumerate(bits):
            clk.add(t_low, 0)
            t_high = t_low + low
            clk.add(t_high, 1)
            t_low = t_high + high
            if i + 1 < len(bits):
                data.add(t_low - before_fall, bits[i + 1])
        first_end = first_end if first_end is not None else t_low
        values.append(value)
        t_low += rng.uniform(*r["gap_us"]) * 1000.0          # both lines idle high between frames
    return channel.RawTraffic(
        "ps2", [channel.from_signal(clk), channel.from_signal(data)], period, lead, int(first_end),
        dict(kind="ps2", clk_hz=int(round(1e9 / period)), frames=len(values), first_bytes=values[:3]),
    )


def _swd_bits(rng, r, idcode):
    """Connect, then read DPIDR and write SELECT on the debug port."""
    bits = [1] * rng.randint(swd.RESET_MIN_CYCLES, swd.RESET_MIN_CYCLES + 14)
    bits += [(swd.SWITCH_CODE >> i) & 1 for i in range(swd.SWITCH_BITS)]
    bits += [1] * swd.RESET_MIN_CYCLES
    bits += [0] * rng.randint(swd.IDLE_AFTER_SWITCH_MIN, 6)
    first_end = None
    for index in range(rng.randint(*r["transfers"])):
        read = index == 0 or rng.random() < 0.6
        reg = swd.DP_DPIDR_READ if read else swd.DP_SELECT_WRITE
        a2, a3 = reg & 1, reg >> 1
        bits += [1, 0, int(read), a2, a3, swd.request_parity(0, int(read), a2, a3), 0, 1]
        bits += [1, *swd.ACK_WIRE[swd.ACK_OK]]          # released turnaround, then target ACK
        value = idcode if read else rng.randrange(16) << 4
        data = [(value >> i) & 1 for i in range(32)] + [swd.read_value_parity(value)]
        # The return turnaround follows read data, but precedes host write data.
        bits += data + [1] if read else [1] + data
        if index == 0:
            first_end = len(bits)
        bits += [0] * rng.randint(2, 8)
    bits += [0] * rng.randint(swd.TRAILING_IDLE_MIN, 16)
    return bits, first_end


def _swd(rng, r):
    period = 1e9 / (rng.choice(r["clk_hz"]) * (1.0 + _offset(rng, r["offset"])))
    idcode = (rng.randrange(1 << 31) << 1) | 1
    bits, first_end = _swd_bits(rng, r, idcode)
    switch_at = bits.index(0)
    lead = int(rng.uniform(2.0, 20.0) * period)
    clk, dio = Signal(0), Signal(1)
    t = float(lead)
    for i, b in enumerate(bits):
        clk.add(t, 1)
        clk.add(t + period / 2.0, 0)
        dio.add(t + period / 2.0, bits[i + 1] if i + 1 < len(bits) else b)
        t += period
    return channel.RawTraffic(
        "swd", [channel.from_signal(dio), channel.from_signal(clk)], period, lead, int(lead + first_end * period),
        dict(kind="swd", swclk_hz=int(round(1e9 / period)), clock_bits=len(bits), switch_at=switch_at, idcode=idcode),
    )


def _nec_mark(line, t, width):
    line.add(t, 0)
    t += width
    line.add(t, 1)
    return t


def _nec_ir(rng, r):
    unit = r["unit_ns"] * rng.uniform(*r["tol"])
    lead = int(rng.uniform(1.0, 20.0) * unit)
    line = Signal(1)
    t = float(lead)
    first_end = None
    frames = []
    for i in range(rng.randint(*r["frames"])):
        if i > 0 and rng.random() < r["repeat_p"]:
            t = _nec_mark(line, t, 16 * unit)
            t += 4 * unit
            t = _nec_mark(line, t, unit)
            frames.append("repeat")
        else:
            t = _nec_mark(line, t, 16 * unit)
            t += 8 * unit
            address, command = rng.randrange(256), rng.randrange(256)
            for byte in (address, address ^ 0xFF, command, command ^ 0xFF):
                for b in range(8):
                    t = _nec_mark(line, t, unit)
                    t += (3 if (byte >> b) & 1 else 1) * unit
            t = _nec_mark(line, t, unit)
            frames.append([address, command])
        first_end = first_end if first_end is not None else t
        t += rng.uniform(*r["gap_ms"]) * 1e6
    return channel.RawTraffic(
        "nec_ir", [channel.from_signal(line)], unit, lead, int(first_end),
        dict(kind="nec_ir", wire="IR receiver module output (idle high, active low)", unit_ns=int(unit),
             frames=frames[:3]),
    )


def _jtag_cycles(rng, scans, ir_length, idcode):
    """TMS and TDI are sampled on this rise. TDO is driven for the next rise."""
    cycles = [(1, 0, None)] * rng.randint(jtag.TMS_RESET_MIN_CLOCKS, 8)
    cycles += [(0, 0, None)] * rng.randint(1, 4)             # Run-Test/Idle
    bypass = (1 << ir_length) - 1
    for scan in range(scans):
        instruction = bypass - 1 if rng.random() < 0.5 else bypass
        cycles += [(1, 0, None), (1, 0, None), (0, 0, None)]  # Select-DR, Select-IR, Capture-IR
        shift_ir = len(cycles)
        cycles.append((0, 0, 1))                             # enter Shift-IR, present capture bit 0
        for i in range(ir_length):
            last = i == ir_length - 1
            cycles.append((int(last), (instruction >> i) & 1, None if last else 0))
        if scan == 0:
            first_ir = (shift_ir, len(cycles))
        cycles += [(1, 0, None), (0, 0, None)]               # Update-IR, Run-Test/Idle
        cycles += [(1, 0, None), (0, 0, None)]               # Select-DR, Capture-DR
        body = [0] if instruction == bypass else [(idcode >> i) & 1 for i in range(32)]
        cycles.append((0, 0, body[0]))                       # enter Shift-DR
        cycles.extend((0, 0, bit) for bit in body[1:])
        cycles.append((1, 0, None))                          # final shift, including one-bit BYPASS
        cycles += [(1, 0, None), (0, 0, None)]               # Update-DR, Run-Test/Idle
        cycles += [(0, 0, None)] * rng.randint(1, 8)
    return cycles, first_ir


def _jtag(rng, r):
    period = 1e9 / (rng.choice(r["clk_hz"]) * (1.0 + _offset(rng, r["offset"])))
    scans = rng.randint(*r["scans"])
    ir_length = rng.choice((4, 5, 6, 8))
    idcode = (rng.randrange(1 << 31) << 1) | 1
    cycles, (shift_ir, update_ir) = _jtag_cycles(rng, scans, ir_length, idcode)
    lead = int(rng.uniform(2.0, 20.0) * period)
    tck, tms, tdi, tdo = Signal(0), Signal(1), Signal(0), Signal(0)
    t = float(lead)
    for i, (_, _, o) in enumerate(cycles):
        tck.add(t, 1)
        tck.add(t + period / 2.0, 0)
        if i + 1 < len(cycles):
            tms.add(t + period / 2.0, cycles[i + 1][0])
            tdi.add(t + period / 2.0, cycles[i + 1][1])
        if o is not None:
            tdo.add(t + period / 2.0, o)
        t += period
    return channel.RawTraffic(
        "jtag", [channel.from_signal(s) for s in (tck, tms, tdi, tdo)], period,
        round(lead + shift_ir * period), round(lead + (update_ir + 0.5) * period),
        dict(kind="jtag", tck_hz=int(round(1e9 / period)), tck_cycles=len(cycles), scans=scans,
             ir_length=ir_length, idcode=idcode),
    )


def _handshake_bits(pid_byte):
    return [(usb_ls.SYNC_BYTE >> i) & 1 for i in range(8)] + [(pid_byte >> i) & 1 for i in range(8)]


def _usb(rng, r, low_speed):
    """A low-speed (or full-speed) cable: token, data and handshake packets."""
    nominal = 1e9 / r["bit_rate"]
    host_bit = nominal / (1.0 + _offset(rng, 0.0005))
    device_bit = nominal / (1.0 + _offset(rng, r["device_offset"]))

    def pins(state):
        pair = usb_ls.state_to_pins(state)
        return pair if low_speed else pair[::-1]

    d_plus, d_minus = (Signal(level) for level in pins("J"))

    def drive(t, state):
        p, m = pins(state)
        d_plus.add(t, p)
        d_minus.add(t, m)

    t = rng.randint(2, 10) * host_bit
    lead = round(t)
    first_end = None
    packets = 0
    for _ in range(rng.randint(*r["transactions"])):
        addr, endp = rng.randrange(128), rng.randrange(16)
        token_type = rng.choice((0x9, 0x1, 0xD))                               # IN, OUT, SETUP
        incoming = token_type == 0x9
        token = usb_ls.encode_token_bits(usb_ls.make_pid(token_type), addr, endp)
        group = [(token, host_bit)]
        if incoming and rng.random() < 0.25:
            handshake = _handshake_bits(usb_ls.make_pid(rng.choice((0xA, 0xE))))   # NAK or STALL
            group.append((handshake, device_bit))
        else:
            setup = token_type == 0xD
            length = 8 if setup else rng.randint(1, 8)
            payload = bytes(rng.randrange(256) for _ in range(length))
            data_pid = 0x3 if setup else rng.choice((0x3, 0xB))              # SETUP requires DATA0
            data = usb_ls.encode_data_bits(usb_ls.make_pid(data_pid), payload)
            ack = _handshake_bits(usb_ls.make_pid(0x2))
            group.extend(((data, device_bit), (ack, host_bit)) if incoming
                         else ((data, host_bit), (ack, device_bit)))
        for i, (pkt, bit) in enumerate(group):
            if i:
                # DR 0031 measures turnaround from the SE0-to-J edge.
                t += rng.randint(3, 6) * nominal
            wire_bits = usb_ls.usb_stuff_bits(pkt)[0]
            for k, state in enumerate(usb_ls.nrzi_encode_ls(wire_bits, initial_state="J")):
                drive(t + k * bit, state)
            drive(t + len(wire_bits) * bit, "SE0")
            t += (len(wire_bits) + 2) * bit
            drive(t, "J")
            if first_end is None:
                first_end = round(t)
            packets += 1
        t += rng.randint(20, 40) * nominal     # idle between host transactions
    return channel.RawTraffic(
        "usb_ls" if low_speed else traces.UNKNOWN, [channel.from_signal(d_plus), channel.from_signal(d_minus)],
        host_bit if low_speed else None, lead, first_end,
        dict(kind="usb_ls" if low_speed else "usb_fs", bit_rate=r["bit_rate"], packets=packets),
    )


def _eth_10bt(rng, r):
    bit = 1e9 / r["bit_rate"]
    td_plus, td_minus = Signal(0), Signal(0)
    lead = int(rng.uniform(2.0, 20.0) * bit)
    t = float(lead)
    first_end = None
    frames = rng.randint(*r["frames"])
    for _ in range(frames):
        octets = bytes(rng.randrange(256) for _ in range(12))
        octets += rng.randrange(0x0600, 0x10000).to_bytes(2, "big")
        octets += bytes(rng.randrange(256) for _ in range(46))
        octets += zlib.crc32(octets).to_bytes(4, "little")
        burst = b"\x55" * 7 + b"\xd5" + octets
        for octet in burst:
            for shift in range(8):
                level = (octet >> shift) & 1
                td_plus.add(t, 1 - level)
                td_minus.add(t, level)
                td_plus.add(t + bit / 2, level)
                td_minus.add(t + bit / 2, 1 - level)
                t += bit
        first_end = t if first_end is None else first_end
        # The firmware holds positive differential voltage for 5 bit times
        # (TP_IDL), then idles both lines low.
        td_plus.add(t, 1)
        td_minus.add(t, 0)
        t += 5 * bit
        td_plus.add(t, 0)
        t += rng.uniform(*r["gap_bits"]) * bit
    return channel.RawTraffic(
        traces.UNKNOWN, [channel.from_signal(td_plus), channel.from_signal(td_minus)],
        None, lead, int(first_end), dict(kind="eth_10bt", bit_rate=r["bit_rate"], frames=frames),
    )


def _can(rng, r):
    bitrate = generate._rate(rng, r["rates"])
    offset = _offset(rng, r["offset"])
    period = 1e9 / (bitrate * (1.0 + offset))
    count = rng.randint(*r["frames"])
    lead = int(rng.uniform(3.0, 30.0) * period)
    line = Signal(1)
    t = float(lead)
    first_end = None
    frames = []
    for _ in range(count):
        can_id = rng.randrange(0x800)
        data = bytes(rng.randrange(256) for _ in range(rng.randint(0, 8)))
        bits, tail = can_2a.encode_frame(can_id, data)
        acknowledged = rng.random() < 0.8
        if acknowledged:
            tail[1] = 0
        for level in bits + tail:
            line.add(t, level)
            t += period
        first_end = t if first_end is None else first_end
        t += (can_2a.IFS_BITS + rng.uniform(*r["gap_bits"])) * period
        frames.append([can_id, list(data), acknowledged])
    return channel.RawTraffic(
        "can_2a", [channel.from_signal(line)], period, lead, int(first_end),
        dict(kind="can_2a", bitrate=bitrate, clock_offset=offset, frames=count, first_frames=frames[:2]),
    )


def _dali(rng, r):
    # The reference measures TE in cycles at a nominal 50 MHz.
    te = float(dali.TE) * 20 * (1 + _offset(rng, r["offset"]))
    lead = round(rng.uniform(1, 5) * te)
    line = Signal(1)
    t = float(lead)
    first_end = None
    frames = []
    width = None
    for _ in range(rng.randint(*r["frames"])):
        next_width = 8 if width != 8 and rng.random() < 0.3 else 16
        if width is not None:
            gap = (8, 20) if next_width == 8 else (24, 30)
            t += rng.uniform(*gap) * te
        width = next_width
        word = rng.randrange(1 << width)
        frames.append([round(t), width, word])
        for level in dali.cells(word, width):
            line.add(t, level)
            t += te
        first_end = t if first_end is None else first_end
    return channel.RawTraffic(
        "dali", [channel.from_signal(line)], 2 * te, lead, round(first_end),
        dict(kind="dali", te_ns=te, frames=frames),
    )


def _onewire(rng, r):
    """Single-drop scratchpad reads of an already converted temperature."""
    us = onewire.US
    controller = onewire.OneWireController(
        reset_low_ns=rng.randint(500, 850) * us,
        reset_high_ns=rng.randint(500, 750) * us,
        write1_low_ns=rng.randint(3, 10) * us,
        write0_low_ns=rng.randint(62, 70) * us,
        read_low_ns=rng.randint(3, 8) * us,
        slot_ns=rng.randint(75, 90) * us,
    )
    presence_delay = rng.randint(20, 55) * us
    presence_hold = rng.randint(75, 225) * us
    read0_low = rng.randint(30, 55) * us
    temperature = rng.randint(-55 * 16, 125 * 16)
    scratchpad = [temperature & 0xFF, (temperature >> 8) & 0xFF, 75, 70, 0x7F, 0xFF, 0x0C, 0x10]
    scratchpad.append(onewire.crc8(scratchpad))

    line = Signal(1)
    lead = rng.randint(*r["lead_ns"])
    t = lead
    first_end = None

    def pulse(start, width):
        line.add(start, 0)
        line.add(start + width, 1)

    def slots(values, low_one, low_zero):
        nonlocal t
        for value in values:
            for i in range(8):
                pulse(t, low_one if (value >> i) & 1 else low_zero)
                t += controller.slot_ns

    sessions = rng.randint(*r["sessions"])
    for _ in range(sessions):
        pulse(t, controller.reset_low_ns)
        t += controller.reset_low_ns
        pulse(t + presence_delay, presence_hold)
        t += controller.reset_high_ns
        slots((onewire.SKIP_ROM, onewire.READ_SCRATCHPAD), controller.write1_low_ns, controller.write0_low_ns)
        # For a zero the device takes over the controller's low and holds it
        # past the sample point, so the resolved wire has one continuous pulse.
        slots(scratchpad, controller.read_low_ns, read0_low)
        if first_end is None:
            first_end = t
        t += rng.randint(50, 250) * us
    return channel.RawTraffic(
        "onewire", [channel.from_signal(line)], controller.slot_ns, lead, round(first_end),
        dict(kind="onewire", sessions=sessions),
    )


_BUILDERS = {
    "uart": _uart, "midi": _midi, "dmx512": _dmx512, "modbus_rtu": _modbus_rtu, "i2s": _i2s, "ps2": _ps2,
    "swd": _swd, "nec_ir": _nec_ir, "jtag": _jtag, "eth_10bt": _eth_10bt,
    "can_2a": _can, "dali": _dali, "onewire": _onewire,
    "usb_ls": lambda rng, r: _usb(rng, r, True), "usb_fs": lambda rng, r: _usb(rng, r, False),
}
FROM_864 = {"i2c", "spi", "ws2812", "noise", "idle", "stuck"}


def build(label, rng) -> channel.RawTraffic:
    """The waveform for `label` before the channel."""
    if label in FROM_864:
        return generate.build(generate.TEST, label, rng)
    return _BUILDERS[label](rng, RANGES[label])


def impairments(raw) -> channel.Impairments:
    """#864's test channel, with a jitter that stays clear of the shortest pulse."""
    imp = dict(CHANNEL)
    kind = raw.params["kind"]
    if kind == "idle":
        imp["glitch_p"] = 0.0
    if raw.label == traces.UNKNOWN and kind not in ("eth_10bt", "usb_fs"):
        imp["tail_bits"], imp["cut_p"], imp["jitter_ns"] = None, 0.0, 0
    else:
        pulse = generate._shortest_pulse(raw)
        cap = CLOCKED_CAP_PULSE if kind in CLOCKED else JITTER_CAP_PULSE
        imp["jitter_ns"] = int(min(RANGES[kind]["jitter"] * pulse, cap * pulse))
        if raw.label == traces.UNKNOWN:
            # a protocol outside the roster: no bit time, but a tail long enough
            # (0.1 .. 5 ms) for a watch to time out and commit
            imp["tail_bits"], imp["tail_ns"] = None, (100_000, 5_000_000)
    return channel.Impairments(**imp)


def finish(raw, rng, imp, trace_id) -> RosterTrace:
    """Record `raw` through #864's channel and give the trace its roster label."""
    stand_in = raw.label if raw.label in traces.ANSWERS else ("uart" if raw.label in MEMBERS else traces.UNKNOWN)
    wrapped = channel.RawTraffic(stand_in, raw.wires, raw.bit_time_ns, raw.frame_start_ns, raw.frame_end_ns,
                                 raw.params, raw.duration_ns)
    done = channel.finish(wrapped, rng, imp, trace_id, GENERATOR)
    return RosterTrace(done.trace_id, raw.label, done.wires, done.duration_ns, bit_time_ns=raw.bit_time_ns,
                       source=done.source, time_resolution_ns=done.time_resolution_ns, switches=done.switches,
                       params=done.params)


def one(label, rng, index) -> RosterTrace:
    raw = build(label, rng)
    if raw.label != (traces.UNKNOWN if label in UNKNOWN_KINDS else label):
        raise ValueError(f"the generator built {raw.label!r} for {label!r}")
    return finish(raw, rng, impairments(raw), f"{ROSTER}-{label}-gen-{index:05d}")


def generate_roster(seed=None) -> list:
    """Every trace of the roster set from its committed seed unless `seed`
    is given; the order is fixed, so the set's bytes depend on nothing else."""
    master = random.Random(ROSTER_SEED if seed is None else seed)
    return [one(label, random.Random(master.getrandbits(64)), index)
            for label, count in COMPOSITION.items() for index in range(count)]


# ------------------------------------------------------------------- file I/O
def _from_obj(obj: dict) -> RosterTrace:
    try:
        return RosterTrace(
            trace_id=obj["id"], label=obj["label"],
            wires=tuple(traces.Wire(w[0], tuple((e[0], e[1]) for e in w[1])) for w in obj["wires"]),
            duration_ns=obj["duration_ns"], bit_time_ns=obj["bit_time_ns"], source=obj["source"],
            time_resolution_ns=obj["time_resolution_ns"],
            switches=tuple((s[0], s[1]) for s in obj["switches"]),
            params=tuple((k, v) for k, v in obj["params"].items()),
        )
    except (KeyError, TypeError, IndexError) as e:
        raise traces.TraceError(f"not a trace object: {e!r}") from e


def read_set(data: bytes) -> list:
    """Parse the bytes `traces.set_bytes` wrote for a roster set."""
    lines = data.decode("ascii").splitlines()
    if not lines or json.loads(lines[0]) != {"format_version": traces.FORMAT_VERSION}:
        raise traces.TraceError("not a trace set: the first line must name the format version")
    return [_from_obj(json.loads(line)) for line in lines[1:] if line]


def set_digest(trace_set) -> str:
    return traces.set_digest(trace_set)


# ------------------------------------------------------------------ the scorer
MEMBER, FAMILY_OK, WRONG, UNKNOWN_ANSWER = "member", "family", "wrong", "unknown"


@dataclass(frozen=True)
class RosterOutcome:
    trace_id: str
    label: str
    family: Optional[str]
    answer: Optional[str]
    verdict: str
    no_answer: bool
    strict_verdict: str
    t_rec_ns: Optional[int]
    bit_times: Optional[float]
    kind: Optional[str] = None


@dataclass(frozen=True)
class RosterResult:
    """`score.Result` for a classifier that answers in roster member names."""

    trace_id: str
    answer: Optional[str]
    commit_ns: Optional[int]
    events: tuple = ()

    def __post_init__(self):
        if self.answer is not None and self.answer not in LABELS:
            raise ValueError(f"answer {self.answer!r} is not a roster member, 'unknown' or None")
        if (self.answer is None) != (self.commit_ns is None):
            raise ValueError("an answer and a commit time come together")


def read_roster_results(path) -> list:
    """JSON lines of `RosterResult` (`score.write_results` writes them)."""
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [RosterResult(r["trace_id"], r["answer"], r["commit_ns"]) for r in rows]


#: What a classifier's answer names: answer -> member, and the report's columns.
FIVE_NAMES = (NAME_MEMBER, ANSWER_NAMES)
ROSTER_NAMES = ({m: m for m in MEMBERS}, LABELS)


def judge_roster(trace, result, names=FIVE_NAMES) -> RosterOutcome:
    """Apply #864's commit checks, then score both readings from the same member mapping."""
    name_member = names[0]
    checked = result
    if result is not None and result.answer is not None and result.answer != traces.UNKNOWN:
        # `score.judge` knows #864's names only; any protocol name gets the same commit checks
        checked = score.Result(result.trace_id, "uart", result.commit_ns)
    base = score.judge(trace, checked)
    answer = None if base.answer is None else result.answer
    family = None if trace.label == traces.UNKNOWN else FAMILY[trace.label]
    if answer is None or answer == traces.UNKNOWN:
        verdict = UNKNOWN_ANSWER
        strict = score.CORRECT if family is None else score.UNKNOWN_ANSWER
    elif name_member[answer] == trace.label:
        verdict, strict = MEMBER, score.CORRECT
    elif FAMILY[name_member[answer]] == family:
        verdict, strict = FAMILY_OK, score.WRONG
    else:
        verdict, strict = WRONG, score.WRONG
    t_rec = bit_times = None
    if verdict in (MEMBER, FAMILY_OK):
        first = trace.waveform().first_edge_ns()
        if first is not None:
            t_rec = result.commit_ns - first
            bit_times = t_rec / trace.bit_time_ns
    return RosterOutcome(trace.trace_id, trace.label, family, answer, verdict, base.no_answer,
                         strict, t_rec, bit_times, trace.param("kind"))


@dataclass
class RosterReport:
    outcomes: list
    member_matrix: dict = field(default_factory=dict)
    family_matrix: dict = field(default_factory=dict)
    rates: list = field(default_factory=list)
    times: list = field(default_factory=list)
    names: tuple = FIVE_NAMES

    @property
    def wrong(self) -> int:
        return sum(o.verdict == WRONG for o in self.outcomes)

    @property
    def wrong_strict(self) -> int:
        return sum(o.strict_verdict == score.WRONG for o in self.outcomes)


def _column(answer) -> str:
    return "no answer" if answer is None else answer


def score_roster(trace_set, results, names=FIVE_NAMES) -> RosterReport:
    """Score a classifier's results over the roster set, at member and family level."""
    if any(t.switches for t in trace_set):
        raise ValueError("a trace with a protocol switch is not scored here")
    by_id = score._pair(results)
    stray = set(by_id) - {t.trace_id for t in trace_set}
    if stray:
        raise ValueError(f"results for traces that are not in the set: {sorted(stray)[:3]}")
    report = RosterReport([judge_roster(t, by_id.get(t.trace_id), names) for t in trace_set], names=names)
    _matrices(report)
    _rates(report)
    _times(report)
    return report


def _matrices(report):
    columns = report.names[1] + ("no answer",)            # the names already hold "unknown"
    for label in LABELS:
        report.member_matrix[label] = {c: 0 for c in columns}
    rows = FAMILIES + (traces.UNKNOWN,)
    for row in rows:
        report.family_matrix[row] = {c: 0 for c in FAMILIES + (traces.UNKNOWN, "no answer")}
    for o in report.outcomes:
        report.member_matrix[o.label][_column(o.answer)] += 1
        row = o.family if o.family is not None else traces.UNKNOWN
        col = "no answer" if o.answer is None else (
            traces.UNKNOWN if o.answer == traces.UNKNOWN else FAMILY[report.names[0][o.answer]])
        report.family_matrix[row][col] += 1


def _count(report, pred) -> int:
    return sum(pred(o) for o in report.outcomes)


def _rates(report):
    total = len(report.outcomes)
    known = [o for o in report.outcomes if o.family is not None]
    out = [score.Rate("wrong name, all traces (#869 rule)", report.wrong_strict, total,
                      *score.wilson(report.wrong_strict, total)),
           score.Rate("wrong family, all traces", report.wrong, total, *score.wilson(report.wrong, total))]
    for member in MEMBERS:
        n = sum(o.label == member for o in report.outcomes)
        k = _count(report, lambda o, m=member: o.label == m and o.verdict == MEMBER)
        f = _count(report, lambda o, m=member: o.label == m and o.verdict == FAMILY_OK)
        u = _count(report, lambda o, m=member: o.label == m and o.verdict == UNKNOWN_ANSWER)
        out.append(score.Rate(f"{member}: member named", k, n, *score.wilson(k, n)))
        out.append(score.Rate(f"{member}: family named (member or family)", k + f, n, *score.wilson(k + f, n)))
        out.append(score.Rate(f"{member}: answered unknown", u, n, *score.wilson(u, n)))
        out.append(score.Rate(f"{member}: named wrong (#869 rule)",
                              _count(report, lambda o, m=member: o.label == m and o.strict_verdict == score.WRONG),
                              n, *score.wilson(_count(report, lambda o, m=member: o.label == m and o.strict_verdict == score.WRONG), n)))
    for family in FAMILIES:
        n = sum(o.family == family for o in known)
        k = _count(report, lambda o, f=family: o.family == f and o.verdict in (MEMBER, FAMILY_OK))
        w = _count(report, lambda o, f=family: o.family == f and o.verdict == WRONG)
        out.append(score.Rate(f"family {family}: named", k, n, *score.wilson(k, n)))
        out.append(score.Rate(f"family {family}: named wrong (another family)", w, n, *score.wilson(w, n)))
    n_known = len(known)
    k = _count(report, lambda o: o.verdict == MEMBER)
    f = _count(report, lambda o: o.verdict == FAMILY_OK)
    out.append(score.Rate("known traffic: member named", k, n_known, *score.wilson(k, n_known)))
    out.append(score.Rate("known traffic: family named (member or family)", k + f, n_known, *score.wilson(k + f, n_known)))
    known_wrong = _count(report, lambda o: o.family is not None and o.verdict == WRONG)
    out.append(score.Rate("known traffic: named wrong (another family)", known_wrong, n_known, *score.wilson(known_wrong, n_known)))
    n_unknown = total - n_known
    named = _count(report, lambda o: o.family is None and o.verdict == WRONG)
    known_strict_wrong = report.wrong_strict - _count(
        report, lambda o: o.family is None and o.strict_verdict == score.WRONG)
    out.append(score.Rate("known traffic: named wrong (#869 rule)", known_strict_wrong, n_known,
                          *score.wilson(known_strict_wrong, n_known)))
    out.append(score.Rate("unknown traffic named (wrong)", named, n_unknown, *score.wilson(named, n_unknown)))
    for kind in UNKNOWN_KINDS:
        n = sum(o.label == traces.UNKNOWN and o.kind == kind for o in report.outcomes)
        named_k = _count(report, lambda o, k=kind: o.label == traces.UNKNOWN and o.kind == k and o.verdict == WRONG)
        out.append(score.Rate(f"unknown kind {kind}: named (wrong)", named_k, n, *score.wilson(named_k, n)))
    report.rates = out


def _times_for(report, name, pred):
    rows = [o for o in report.outcomes if pred(o) and o.t_rec_ns is not None]
    ns = [o.t_rec_ns for o in rows]
    bt = [o.bit_times for o in rows]
    return score.Times(name, len(rows), score._med(ns), score.percentile(ns, 95), score._med(bt), score.percentile(bt, 95))


def _times(report):
    report.times = [_times_for(report, f"{member} (member named)",
                               lambda o, m=member: o.label == m and o.verdict == MEMBER) for member in MEMBERS]
    report.times += [_times_for(report, f"family {family} (named)",
                               lambda o, f=family: o.family == f and o.verdict in (MEMBER, FAMILY_OK))
                     for family in FAMILIES]
    report.times.append(_times_for(report, "all known traffic (family named)",
                                   lambda o: o.verdict in (MEMBER, FAMILY_OK)))


# ------------------------------------------------------------------- output
def _pct(rate: score.Rate) -> str:
    if rate.value is None:
        return "n/a"
    return f"{100 * rate.value:.2f} % [{100 * rate.lo:.2f}, {100 * rate.hi:.2f}]"


def _us(ns) -> str:
    return "n/a" if ns is None else f"{ns / 1000:.1f}"


def _num(x) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def format_report(report: RosterReport, title: str = "roster set") -> str:
    """The report as Markdown tables: member and family confusion, rates, times."""
    columns = report.names[1] + ("no answer",)
    out = [f"### {title}: member x answer", "",
           "| label \\ answer | " + " | ".join(columns) + " |", "|---|" + "---|" * len(columns)]
    for label in LABELS:
        out.append(f"| {label} | " + " | ".join(str(report.member_matrix[label][c]) for c in columns) + " |")
    fcols = FAMILIES + (traces.UNKNOWN, "no answer")
    out += ["", "### family x family of the answer", "",
            "| family \\ answer | " + " | ".join(fcols) + " |", "|---|" + "---|" * len(fcols)]
    for row in FAMILIES + (traces.UNKNOWN,):
        out.append(f"| {row} | " + " | ".join(str(report.family_matrix[row][c]) for c in fcols) + " |")
    out += ["", "### rates", "", "| rate | value % [95 % Wilson] | k / n |", "|---|---|---|"]
    for rate in report.rates:
        out.append(f"| {rate.name} | {_pct(rate)} | {rate.k} / {rate.n} |")
    out += ["", "### time to a correct answer (from the first edge)", "",
            "| | n | median µs | 95th µs | median bit times | 95th bit times |", "|---|---|---|---|---|---|"]
    for t in report.times:
        out.append(f"| {t.name} | {t.n} | {_us(t.median_ns)} | {_us(t.p95_ns)} | {_num(t.median_bt)} | {_num(t.p95_bt)} |")
    return "\n".join(out)


def report_obj(report: RosterReport) -> dict:
    return {
        "traces": len(report.outcomes),
        "wrong_strict": report.wrong_strict,
        "wrong_family": report.wrong,
        "member_matrix": report.member_matrix,
        "family_matrix": report.family_matrix,
        "rates": [{"name": r.name, "k": r.k, "n": r.n, "lo": r.lo, "hi": r.hi} for r in report.rates],
        "times": [{"name": t.name, "n": t.n, "median_ns": t.median_ns, "p95_ns": t.p95_ns,
                   "median_bt": t.median_bt, "p95_bt": t.p95_bt} for t in report.times],
        "outcomes": [{"trace_id": o.trace_id, "label": o.label, "answer": o.answer, "verdict": o.verdict,
                      "strict_verdict": o.strict_verdict, "no_answer": o.no_answer, "t_rec_ns": o.t_rec_ns} for o in report.outcomes],
    }


def host_model(name: str):
    if name == "rules":
        return rules.RulesClassifier()
    if name == "tree":
        from classifier import roster_tree          # it reads `roster_tree.json`
        return roster_tree.RosterTreeClassifier()
    if name == "always-unknown":
        return baselines.AlwaysUnknown()
    raise ValueError(f"unknown host model {name!r}")


def results_of(model, trace_set, kind=score.Result) -> list:
    return [kind(t.trace_id, *model.classify(t.waveform())) for t in trace_set]


# --------------------------------------------------------------------- the CLI
def _manifest_obj(trace_set) -> dict:
    return {
        "schema": 2,
        "supersedes": {"split": "roster-v3", "sha256": "06d840944c2666ca87b6aeb45859dbc4d82b42f4476511b2d54fe3b4bbf39bfe"},
        "issue": 891,
        "epic": 888,
        "roster": "firmware/roster.json",
        "admitted_members": list(MEMBERS),
        "not_admitted": NOT_ADMITTED,
        "unknown_kinds": list(UNKNOWN_KINDS),
        "protocol": "verification/classifier/roster_protocol.json",
        "sets": {ROSTER: {"seed": ROSTER_SEED, "traces": len(trace_set), "composition": COMPOSITION,
                          "sha256": set_digest(trace_set)}},
    }


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", help="write the traces, one JSON line each, to this file")
    parser.add_argument("--print-hash", action="store_true", help="print the set's SHA-256")
    parser.add_argument("--check", action="store_true", help="exit 1 unless the set's hash is the pinned one")
    parser.add_argument("--pin", action="store_true", help="write the set's hash (a deliberate re-freeze)")
    parser.add_argument("--score", choices=("rules", "tree", "always-unknown"), help="score this host model on the set")
    parser.add_argument("--results", help="score this JSONL of results (an RTL run) instead of a host model")
    parser.add_argument("--member-names", action="store_true",
                        help="--results holds roster member names (`--score tree` implies it)")
    parser.add_argument("--json", help="write the report as JSON here")
    parser.add_argument("--markdown", help="write the report as Markdown here")
    args = parser.parse_args(argv)

    trace_set = generate_roster()
    scoring = args.score or args.results
    if args.check or (not scoring and (args.print_hash or args.pin)):
        digest = set_digest(trace_set)
    if args.check:
        pinned = json.loads(MANIFEST.read_text(encoding="utf-8"))["sets"][ROSTER]
        if pinned["sha256"] != digest or pinned["traces"] != len(trace_set):
            print(f"roster set moved: pinned {pinned['sha256']} ({pinned['traces']} traces), "
                  f"regenerated {digest} ({len(trace_set)} traces)", file=sys.stderr)
            return 1
        if not scoring:
            print(f"roster set matches {digest}")
    if not scoring:
        if args.print_hash:
            print(digest)
        if args.out:
            traces.write_traces(trace_set, args.out)
        if args.pin:
            MANIFEST.write_text(json.dumps(_manifest_obj(trace_set), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(f"pinned {MANIFEST.name}: {digest}")
        return 0

    member_names = args.member_names or args.score == "tree"
    if args.results:
        results = (read_roster_results if member_names else score.read_results_from)(args.results)
        title = f"{ROSTER} set, results from {Path(args.results).name}"
    else:
        results = results_of(host_model(args.score), trace_set, RosterResult if member_names else score.Result)
        title = f"{ROSTER} set, host model {args.score}"
    report = score_roster(trace_set, results, ROSTER_NAMES if member_names else FIVE_NAMES)
    text = format_report(report, title)
    print(text)
    if args.json:
        Path(args.json).write_text(json.dumps(report_obj(report), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
