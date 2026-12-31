"""Anonymous bus stimuli for classify_rules.hex and bounded host replay.

Only four sampled wire levels reach the 50 MHz firmware. The host replays
the same input log against the observed decision tick. The ring limits
pending input, while the offline reference decoders keep the delivered
waveforms. Decoder settings (UART and CAN rates, SPI mode and pin order)
are fixed bench conventions. The chip identifies only the protocol.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "firmware/examples/protocols"), str(ROOT / "verification")]
from engine import Case  # noqa: E402
from classifier import answers, rules, traces  # noqa: E402
from reference_models import can_2a, i2c, spi, uart, ws2812  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

IMAGE = ROOT / "firmware/build/classify_rules.hex"
CLOCK_NS = 20
CAPACITY = 64

# Expected receiver output, independent of the command encoders below.
EXPECTED = {
    "uart": dict(baud=31250, bytes=[85, 166, 105, 129]),
    "can": dict(bitrate=500000, id=291, data=[18, 52, 86, 120], ack=True, crc_ok=True),
    "i2c": dict(address=82, read=False, data=[165, 105, 60], acks=[True] * 4),
    "spi": dict(mode=0, mosi=[159, 0, 0, 0], miso=[0, 239, 65, 21]),
    "ws2812": dict(grb=[[31, 46, 61], [240, 225, 210]]),
}


def _sources():
    line = Signal(1)
    end = 10000
    for byte in bytes.fromhex("55 A6 69 81"):
        end = uart.encode_frame(byte, 31250, line, end)
    yield "uart", [line], end

    line = Signal(1)
    body, tail = can_2a.encode_frame(0x123, bytes.fromhex("12 34 56 78"))
    tail[1] = 0  # dominant ACK
    end = 10000
    for bit in body + tail + [1] * 3:
        line.add(end, bit)
        end += 2000
    yield "can", [line], end

    # Keep 100 ns of period margin for two edges with opposite ±2 tick
    # sampling errors. The initial idle preserves the original regression's
    # UO decision time after making the separate SDA transitions visible.
    scl, encoded = Signal(1), Signal(1)
    end = i2c.encode_transfer(0x52, False, [0xA5, 0x69, 0x3C], [True] * 3, False,
                              scl, encoded, t0=37000, clock_low_ns=5100, clock_high_ns=5000)
    # Leave START and STOP alone. During data and ACK, wait 20 clocks
    # after the falling SCL edge, beyond the capture engine's 11-cycle gap.
    sda = Signal(1)
    for t, value in encoded.transitions:
        if not scl.value_at(t):
            fall = max(edge for edge, level in scl.transitions if edge <= t and not level)
            t = fall + 20 * CLOCK_NS
        sda.add(t, value)
    yield "i2c", [scl, sda], end

    bus = [Signal(v) for v in (0, 0, 0, 1)]  # SCLK, MOSI, MISO, CS
    end = spi.encode_burst([0x9F, 0, 0, 0], [0, 0xEF, 0x41, 0x15],
                           spi.MODES[0], 4000, *bus, t0=10000)
    yield "spi", bus, end

    line = Signal(0)
    end = ws2812.encode_frame(line, [(0x1F, 0x2E, 0x3D), (0xF0, 0xE1, 0xD2)],
                              60000, t0l=840, t1l=440)
    yield "ws2812", [line], end


def _inputs(lines):
    """Quantize to the first sampling edge, combining simultaneous changes."""
    levels = [line.initial for line in lines]
    inputs = {1: (0, answers.pack_uio_in(levels))}
    for ns, k, value in sorted((t, k, v) for k, line in enumerate(lines)
                               for t, v in line.transitions):
        levels[k] = value
        tick = (int(ns) + CLOCK_NS - 1) // CLOCK_NS
        inputs[tick] = (0, answers.pack_uio_in(levels))
    return inputs


class EdgeBuffer:
    """Bounded pending queue. Never overwrite unread data, including sequence 0."""

    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.slots = [None] * capacity
        self.written = self.read = 0
        self.last_tick = 0

    def push(self, tick, levels):
        if tick <= self.last_tick:
            raise ValueError("input ticks must increase")
        if self.written - self.read == len(self.slots):
            raise OverflowError("decision too late to preserve the start of the capture")
        self.slots[self.written % len(self.slots)] = (self.written, tick, levels)
        self.last_tick = tick
        self.written += 1

    def drain(self):
        while self.read != self.written:
            index = self.read % len(self.slots)
            record = self.slots[index]
            if record is None or record[0] != self.read:
                raise RuntimeError("sequence discontinuity")
            self.slots[index] = None
            self.read += 1
            yield record


def handoff(records, decision_tick, capacity):
    """A simultaneous input change precedes the observed output decision.

    Deliver the retained prefix exactly once and forward subsequent samples
    immediately. Both paths share the same sequence numbers and read cursor.
    """
    ring = EdgeBuffer(capacity)
    pending = True
    for tick, levels in records:
        if pending and tick > decision_tick:
            yield from ring.drain()
            pending = False
        ring.push(tick, levels)
        if not pending:
            yield from ring.drain()
    yield from ring.drain()


def _decode(protocol, lines, end_ns):
    if protocol == "uart":
        decoded = uart.UartDecoder(31250).decode(lines[0])
        assert decoded and all(r.stop_ok and r.drift_pct <= uart.MAX_FRAME_DRIFT_PCT for r in decoded)
        return dict(baud=31250, bytes=[r.data for r in decoded])
    if protocol == "can":
        decoded = can_2a.CanReceiver(2000).decode(lines[0], 0, end_ns)
        assert not decoded.violations and len(decoded.frames) == 1
        frame = decoded.frames[0]
        assert frame.crc_ok and frame.stuff_error_at is None and not frame.rtr
        return dict(bitrate=500000, id=frame.can_id, data=list(frame.data),
                    ack=frame.ack_slot_level == 0, crc_ok=frame.crc_ok)
    if protocol == "i2c":
        r = i2c.check_transfer(*lines[:2], 0, end_ns, fast_mode=False)
        assert r.ok, r.violations
        return dict(address=r.address, read=bool(r.read_bit), data=list(r.data_bytes), acks=list(r.acks))
    if protocol == "spi":
        r = spi.check_burst(*lines, spi.MODES[0], 1e9, t0=0, t1=end_ns)
        assert r.ok, r.violations
        return dict(mode=0, mosi=list(r.mosi_bytes), miso=list(r.miso_bytes))
    if protocol == "ws2812":
        r = ws2812.Ws2812Decoder().decode(lines[0], 0, end_ns)
        assert not r.violations and len(r.latched_frames) == 1
        return dict(grb=[list(pixel) for pixel in r.latched_frames[0].pixels()])
    raise ValueError("unknown protocol, no decoder selected")


def decode_recorded(records, answer_byte, end_tick):
    """Decode only recorded (tick, UIO[7:4] in place) pairs, never the source.

    Prepend the starting state to the changes, e.g. tick zero and the first
    capture's levels XOR changed mask. Timestamps must already be unwrapped.
    """
    protocol = answers.decode_answer(answer_byte)
    if protocol == "unknown":
        raise ValueError("unknown protocol, no decoder selected")
    if type(end_tick) is not int or end_tick < 1:
        raise ValueError("invalid capture duration")
    previous_tick, previous = -1, None
    lines = []
    for tick, levels in records:
        if type(tick) is not int or not previous_tick < tick <= end_tick:
            raise ValueError("nonmonotonic or out-of-range capture tick")
        if type(levels) is not int or levels & ~answers.BUS_WIRE_MASK:
            raise ValueError("expected the sampled upper UIO nibble")
        if levels == previous:
            raise ValueError("duplicate capture levels")
        if previous is None:
            lines = [Signal(levels >> bit & 1) for bit in answers.BUS_WIRE_BITS]
        else:
            for line, bit in zip(lines, answers.BUS_WIRE_BITS):
                line.add(tick * CLOCK_NS, levels >> bit & 1)
        previous_tick, previous = tick, levels
    if not any(line.transitions for line in lines):
        raise ValueError("incomplete input stream")
    return _decode(protocol, lines, end_tick * CLOCK_NS)


def replay(case, decision_tick, answer_byte, capacity=CAPACITY):
    """Dispatch by observed firmware answer only. The case supplies just pins and duration."""
    if not 1 <= decision_tick <= case.cycles:
        raise ValueError("decision outside capture")
    first_edge = None
    total = buffered = 0

    def delivered():
        nonlocal first_edge, total, buffered
        records = ((tick, io) for tick, (_, io) in case.inputs.items())
        for seq, tick, levels in handoff(records, decision_tick, capacity):
            if seq != total:
                raise RuntimeError("missing or duplicate sequence number")
            if seq == 1:
                first_edge = tick
            total += 1
            buffered += tick <= decision_tick
            yield tick, levels
        if total != len(case.inputs):
            raise ValueError("incomplete input stream")

    payload = decode_recorded(delivered(), answer_byte, case.cycles)
    return dict(protocol=answers.decode_answer(answer_byte), decision_tick=decision_tick,
                answer_byte=answer_byte, first_edge=first_edge, buffered=buffered, live=total - buffered,
                total=total, capacity=capacity, payload=payload)


def waveform(case):
    """Reconstruct only the sampled wires for the separate cycle-exact oracle."""
    wires = []
    for bit in answers.BUS_WIRE_BITS:
        line = Signal(case.inputs[1][1] >> bit & 1)
        for tick, (_, io) in case.inputs.items():
            line.add(tick * CLOCK_NS, io >> bit & 1)
        wires.append(traces.Wire(line.initial, tuple((int(t), v) for t, v in line.transitions)))
    return traces.Waveform(tuple(wires), case.cycles * CLOCK_NS)


def _case(name, lines, end):
    def check(trace):
        # The mailbox write precedes OUT UO_OUT by exactly one core clock.
        oracle, commit_ns = rules.classify(waveform(case))
        assert oracle == name and commit_ns is not None
        assert trace.events == [(0, 0, 0, 0), (commit_ns // CLOCK_NS + 1, answers.encode_answer(name), 0, 0)]
        tick, byte, _, _ = trace.events[1]
        assert replay(case, tick, byte)["payload"] == EXPECTED[name]

    case = Case(int(end) // CLOCK_NS + 500, check, _inputs(lines))
    return case


def fixtures():
    """Yield (name, words, case) for capture_examples.stimulus and rtl.run."""
    words = [int(line, 16) for line in IMAGE.read_text().split()]
    if len(words) != rules.PROGRAM_WORDS:
        raise ValueError("unexpected classifier image length")
    for name, lines, end in _sources():
        yield name, words, _case(name, lines, end)
