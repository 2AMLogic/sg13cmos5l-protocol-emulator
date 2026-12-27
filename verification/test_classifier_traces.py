"""Simulator-free checks on the classifier traces (issue #864): the format,
the committed test-set hash, the training/test split, what the channel
does, and that both waveform sources put the protocol on their label.

Run: python3 verification/test_classifier_traces.py
"""

import ast
import dataclasses
import json
import random
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

from classifier import channel, generate, independent_source, score, traces
from reference_models import can_2a, dali, dmx512, i2c, spi, uart, ws2812
from reference_models.waveform import Signal

REPO_ROOT = Path(__file__).resolve().parent.parent
SEEDS_PER_PROTOCOL = 40


def _signal(wire):
    initial, edges = wire
    sig = Signal(initial)
    for t, v in edges:
        sig.add(t, v)
    return sig


def wire_level_before(wire, t):
    level = wire[0]
    for tt, v in wire[1]:
        if tt < t:
            level = v
    return level


def _last_edge(raw):
    return max(t for _, edges in raw.wires for t, _ in edges)


# ------------------------------------------- what the labels claim
def check_uart(raw):
    if raw.params.get("variant") == "dmx512":
        decoded = dmx512.Dmx512Receiver(period_ns=raw.bit_time_ns).decode(_signal(raw.wires[0]))
        assert not decoded.violations and decoded.ends_clean, (decoded.violations, decoded.ends_clean)
        assert len(decoded.packets) == raw.params["frames"]
        for packet in decoded.packets:
            assert all(dmx512.Dmx512Receiver.check_slot(slot) for slot in packet.slots)
        return
    reports = uart.UartDecoder(1e9 / raw.bit_time_ns).decode(_signal(raw.wires[0]))
    assert reports
    for report in reports:
        assert report.stop_ok and report.drift_pct <= uart.MAX_FRAME_DRIFT_PCT, report
    if raw.params.get("frames"):
        assert len(reports) == raw.params["frames"], (len(reports), raw.params["frames"])
    if "first_bytes" in raw.params:
        assert [r.data for r in reports[:4]] == raw.params["first_bytes"]


def check_can(raw):
    """Sample the frame on the transmitter's uniform clock, then let the
    reference model destuff it, check its CRC and parse it."""
    sig = _signal(raw.wires[0])
    period = raw.bit_time_ns
    sof = sig.transitions[0][0]
    levels = [sig.value_at(sof + (i + 0.5) * period)
              for i in range(int((_last_edge(raw) - sof) / period) + 40)]
    index = frames = 0
    while index < len(levels):
        if levels[index] != 0:
            index += 1
            continue
        body, _ = can_2a.destuff_bits(levels[index:index + 200])
        assert len(body) >= 19
        dlc = (body[15] << 3) | (body[16] << 2) | (body[17] << 1) | body[18]
        need = 19 + 8 * dlc + 15
        assert len(body) >= need, (len(body), need)
        body = body[:need]
        assert can_2a.crc15_check(body), "CRC remainder not zero"
        can_id = 0
        for k in range(11):
            can_id = (can_id << 1) | body[1 + k]
        data = [sum(body[19 + 8 * m + k] << (7 - k) for k in range(8)) for m in range(dlc)]
        expected = raw.params.get("first_frames")
        if expected and frames < len(expected):
            assert [can_id, data] == expected[frames][:2], (can_id, data, expected[frames])
        # Both frozen sources use the #864 wire format.
        stuffed = len(can_2a.stuff_bits(body, terminal_stuff=False))
        tail = levels[index + stuffed:index + stuffed + 10]
        assert tail[0] == 1 and tail[2:] == [1] * 8, tail
        index += stuffed + 13
        frames += 1
    assert frames == raw.params["frames"], (frames, raw.params["frames"])


def check_can_exact_grid(raw):
    """The reference receiver itself, on a frame whose bit period is a
    whole number of nanoseconds (its resync compares float bit boundaries,
    so only an exact grid is meaningful here).  The receiver samples a
    fixed worst-case number of bits whatever the frame's length, so it
    also grades the idle between frames; only what it says inside a frame
    is about the frame."""
    sig = _signal(raw.wires[0])
    period = raw.bit_time_ns
    result = can_2a.CanReceiver(period).decode(sig, 0, _last_edge(raw) + 20 * period)
    assert len(result.frames) == raw.params["frames"], (len(result.frames), raw.params["frames"])
    for frame in result.frames:
        assert frame.crc_ok, frame
        inside = [v for v in result.violations if frame.t_start <= v.t_ns <= frame.t_end]
        assert not inside, inside


def check_i2c(raw):
    scl, sda = _signal(raw.wires[0]), _signal(raw.wires[1])
    stops = [t for t, v in sda.transitions if v == 1 and scl.value_at(t) == 1]
    start = 0.0
    for stop in stops:
        report = i2c.check_transfer(scl, sda, start, stop, fast_mode=raw.params["fast_mode"])
        assert report.ok, report
        start = stop
    assert len(stops) == raw.params["transfers"], (len(stops), raw.params["transfers"])


def check_spi(raw):
    sclk, mosi, miso, cs = [_signal(w) for w in raw.wires]
    mode = spi.MODES[raw.params["mode"]]
    falls = [t for t, v in cs.transitions if v == 0]
    rises = [t for t, v in cs.transitions if v == 1]
    assert len(falls) == len(rises) == raw.params["bursts"]
    for begin, end in zip(falls, rises):
        report = spi.check_burst(sclk, mosi, miso, cs, mode, 1e9, t0=begin, t1=end)
        assert report.ok and report.mosi_bytes, report


def check_ws2812(raw):
    decoded = ws2812.Ws2812Decoder().decode(_signal(raw.wires[0]), 0, _last_edge(raw) + 100_000)
    assert not decoded.violations, decoded.violations[:3]
    assert len(decoded.latched_frames) == raw.params["frames"]


def check_dali(raw):
    """Every frame is Manchester at the trace's own TE: a start bit, the
    data MSB first, two idle stop bits.  Forward frames go through the
    reference model's own decoder."""
    sig = _signal(raw.wires[0])
    te = raw.params["te_ns"]
    assert raw.params["frames"]
    for start, width, word in raw.params["frames"]:
        count = 2 * (width + 1)
        symbols = [sig.value_at(start + (i + 0.5) * te) for i in range(count + 4)]
        assert symbols[:2] == [0, 1], "no start bit"
        assert all(symbols[i] != symbols[i + 1] for i in range(2, count, 2)), "a bit without a transition"
        assert symbols[count:] == [1, 1, 1, 1], "no stop bits"
        if width == 16:
            assert dali.decode_forward(symbols[:34]) == word, (symbols, word)


def check_onewire(raw):
    """Every reset (a low of at least 480 us) is answered by a presence
    pulse: a low of 60 to 240 us that starts 15 to 60 us after the release."""
    sig = _signal(raw.wires[0])
    assert sig.initial == 1
    lows = [(t, nxt - t) for (t, v), (nxt, _) in zip(sig.transitions, sig.transitions[1:]) if v == 0]
    resets = [(t, width) for t, width in lows if width >= 480_000]
    assert resets
    for t, width in resets:
        after = [(tt, ww) for tt, ww in lows if tt > t + width]
        assert after, "reset without a presence pulse"
        tt, ww = after[0]
        assert 15_000 <= tt - (t + width) <= 60_000, ("presence delay", tt - (t + width))
        assert 60_000 <= ww <= 240_000, ("presence low", ww)


REFERENCE = {"uart": check_uart, "can": check_can, "i2c": check_i2c, "spi": check_spi,
             "ws2812": check_ws2812, "dali": check_dali, "onewire": check_onewire}


def build(split, kind, source, seed):
    rng = random.Random(f"{kind}:{source}:{split}:{seed}")
    if source == "independent":
        return independent_source.traffic(kind, rng, "test")
    return generate.build(split, kind, rng)


# ================================================================ format
class WireAndTraceFormatTest(unittest.TestCase):
    def test_wire_invariants(self):
        traces.Wire(1, ((5, 0), (9, 1)))
        for build in (lambda: traces.Wire(2, ()), lambda: traces.Wire(0, ((3, 1), (3, 0))),
                      lambda: traces.Wire(0, ((3, 1), (2, 0))), lambda: traces.Wire(0, ((-1, 1),)),
                      lambda: traces.Wire(0, (-1, 1)),
                      lambda: traces.Wire(0, ((3, 0),)), lambda: traces.Wire(0, ((3, 1), (4, 1))),
                      lambda: traces.Wire(0, ((3.0, 1),)), lambda: traces.Wire(0, ((True, 1),))):
            with self.subTest(build=build), self.assertRaises(traces.TraceError):
                build()

    def _trace(self, **changes):
        fields = dict(trace_id="t", label="uart", wires=(traces.Wire(1, ((10, 0), (20, 1))),),
                      duration_ns=100, bit_time_ns=10.0)
        fields.update(changes)
        return traces.Trace(**fields)

    def test_trace_invariants(self):
        self._trace()
        self._trace(label="unknown", bit_time_ns=None)
        self._trace(switches=((10, "can"), (20, "spi")))
        bad = [
            lambda: self._trace(label="unknown"),
            lambda: self._trace(bit_time_ns=None),
            lambda: self._trace(bit_time_ns=0),
            lambda: self._trace(bit_time_ns=10, label="unknown"),
            lambda: self._trace(wires=()),
            lambda: self._trace(wires=(traces.Wire(1, ()),) * 5),
            lambda: self._trace(duration_ns=20),
            lambda: self._trace(duration_ns=0),
            lambda: self._trace(trace_id=""),
            lambda: self._trace(label="rs232"),
            lambda: self._trace(switches=((15, "can"),)),
            lambda: self._trace(switches=((150, "can"),)),
            lambda: self._trace(switches=((30, "can"), (20, "spi"))),
            lambda: self._trace(switches=((30, "modbus"),)),
            lambda: self._trace(time_resolution_ns=0),
            lambda: self._trace(params=(("a", 1), ("a", 2))),
            lambda: self._trace(params=(("a", object()),)),
            lambda: self._trace(params=(("", 1),)),
            lambda: self._trace(params=(("a", [1, object()]),)),
        ]
        for build in bad:
            with self.subTest(build=build), self.assertRaises(traces.TraceError):
                build()

    def test_bit_time_is_normalised_to_float(self):
        self.assertIsInstance(self._trace(bit_time_ns=10).bit_time_ns, float)

    def test_make_trace_rejects_fractional_times(self):
        with self.assertRaises(traces.TraceError):
            traces.make_trace("t", "uart", [(1, [(10.5, 0)])], 100, 10.0)

    def test_waveform_carries_no_label_side_field(self):
        names = [f.name for f in dataclasses.fields(traces.Waveform)]
        self.assertEqual(names, ["wires", "duration_ns", "time_resolution_ns"])

    def test_level_lookup_and_first_edge(self):
        wire = traces.Wire(1, ((10, 0), (20, 1)))
        self.assertEqual([wire.level_at(t) for t in (0, 9, 10, 19, 20)], [1, 1, 0, 0, 1])
        self.assertEqual(wire.first_edge_ns(), 10)
        self.assertIsNone(traces.Wire(0).first_edge_ns())
        self.assertEqual(self._trace().waveform().first_edge_ns(), 10)
        flat = self._trace(wires=(traces.Wire(1, ()),), label="unknown", bit_time_ns=None)
        self.assertIsNone(flat.waveform().first_edge_ns())
        self.assertEqual(flat.wires[0].signal().value_at(50), 1)

    def test_bytes_round_trip_and_digest(self):
        kwargs = dict(source="generator", time_resolution_ns=1, switches=((20, "can"),),
                      params={"a": 1, "b": [1, 2], "c": 0.5, "d": "x", "e": None, "f": True})
        a = traces.make_trace("b", "uart", [(1, [(10, 0), (20, 1)])], 100, 1e9 / 9600, **kwargs)
        b = traces.make_trace("a", "unknown", [(0, [])], 50, None, source="independent")
        data = traces.set_bytes([a, b])
        self.assertEqual([t.trace_id for t in traces.read_traces(data)], ["a", "b"])
        self.assertEqual(traces.read_traces(data), [b, a])
        self.assertEqual(traces.set_bytes([b, a]), data)
        self.assertEqual(len(traces.set_digest([a, b])), 64)
        self.assertNotEqual(traces.set_digest([a, b]), traces.set_digest([a]))
        with self.assertRaises(traces.TraceError):
            traces.set_bytes([a, a])
        for data in (b'{"format_version": 99}\n', b'{"format_version": 1}\n{"id": "x"}\n',
                     b'{"format_version": 1}\n[1, 2]\n'):
            with self.subTest(data=data), self.assertRaises(traces.TraceError):
                traces.read_traces(data)

    def test_optional_fields_are_optional_and_round_trip(self):
        plain = self._trace()
        self.assertEqual((plain.source, plain.time_resolution_ns, plain.switches, plain.params),
                         ("", None, (), ()))


class SetTestCase(unittest.TestCase):
    _cache = {}

    @classmethod
    def whole(cls, split):
        if split not in cls._cache:
            cls._cache[split] = generate.set_for(split)
        return cls._cache[split]


# ================================================================ the set
class HashTest(SetTestCase):
    def test_test_set_matches_the_pinned_hash(self):
        pinned = generate.pinned()["sets"]
        for split in (generate.TEST, generate.SWITCH):
            with self.subTest(split=split):
                self.assertEqual(traces.set_digest(self.whole(split)), pinned[split]["sha256"])
                self.assertEqual(pinned[split]["seed"], generate.SEEDS[split])
                self.assertEqual(pinned[split]["traces"], len(self.whole(split)))

    def test_committed_command_prints_the_pinned_hash(self):
        manifest = generate.pinned()
        self.assertEqual(manifest["commands"][generate.TEST],
                         "python3 verification/classifier/generate.py --split test --print-hash")
        for split in (generate.TEST, generate.SWITCH):
            command = manifest["commands"][split]
            out = subprocess.run(shlex.split(command), cwd=REPO_ROOT, capture_output=True,
                                 text=True, check=True)
            with self.subTest(split=split, command=command):
                self.assertEqual(out.stdout.split()[-1], manifest["sets"][split]["sha256"])

    def test_check_exit_codes(self):
        self.assertEqual(generate._main(["--split", generate.TEST, "--check"]), 0)
        manifest = generate.pinned()
        manifest["sets"][generate.TEST]["sha256"] = "0" * 64
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test_set.json"
            path.write_text(json.dumps(manifest))
            original, generate.MANIFEST = generate.MANIFEST, path
            try:
                self.assertEqual(generate._main(["--split", generate.TEST, "--check"]), 1)
            finally:
                generate.MANIFEST = original

    def test_same_seed_same_bytes_and_another_seed_another_set(self):
        def subset(split, seed):
            master = random.Random(seed)
            return [generate.one(split, kind, random.Random(master.getrandbits(64)),
                                 generate.source_for(split, kind, 0), 0)
                    for kind in generate.COMPOSITION[split]]
        for split in (generate.TRAIN, generate.TEST):
            with self.subTest(split=split):
                self.assertEqual(traces.set_bytes(subset(split, 7)), traces.set_bytes(subset(split, 7)))
                self.assertNotEqual(traces.set_bytes(subset(split, 7)), traces.set_bytes(subset(split, 8)))

    def test_a_generator_change_moves_the_hash(self):
        """What the pin is for: with the generator changed, the digest no
        longer equals the pinned one."""
        pinned = generate.pinned()["sets"][generate.TEST]["sha256"]
        composition = generate.COMPOSITION[generate.TEST]
        original = composition["idle"]
        try:
            composition["idle"] = original + 1
            self.assertNotEqual(traces.set_digest(generate.generate(generate.TEST)), pinned)
        finally:
            composition["idle"] = original

    def test_written_traces_read_back_identically(self):
        whole = self.whole(generate.TEST)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "traces.jsonl"
            generate._main(["--split", generate.TEST, "--out", str(path)])
            self.assertEqual(traces.set_digest(traces.read_traces_from(path)),
                             traces.set_digest(whole))


class SplitTest(SetTestCase):
    def test_training_never_sees_the_independent_source(self):
        train, test = self.whole(generate.TRAIN), self.whole(generate.TEST)
        self.assertEqual({t.source for t in train}, {generate.GENERATOR})
        self.assertEqual({t.source for t in test}, {generate.GENERATOR, generate.INDEPENDENT})
        self.assertFalse({t.trace_id for t in train} & {t.trace_id for t in test})
        with self.assertRaises(ValueError):
            independent_source.traffic("uart", random.Random(0), generate.TRAIN)
        for kind in independent_source.INDEPENDENT_KINDS:
            count = generate.COMPOSITION[generate.TEST][kind]
            share = sum(t.source == generate.INDEPENDENT for t in test if t.param("kind") == kind)
            with self.subTest(kind=kind):
                self.assertEqual(share, 2 * count // generate.INDEPENDENT_EVERY)

    def test_unknown_kinds_and_labels(self):
        for split in (generate.TRAIN, generate.TEST):
            whole = self.whole(split)
            self.assertEqual({t.label for t in whole}, set(traces.ANSWERS))
            self.assertEqual({t.param("kind") for t in whole if t.label == traces.UNKNOWN},
                             set(generate.UNKNOWN_KINDS))
            for trace in whole:
                self.assertEqual(trace.label == traces.UNKNOWN, trace.bit_time_ns is None, trace.trace_id)
                if trace.label != traces.UNKNOWN:
                    self.assertEqual(trace.label, trace.param("kind"))

    def test_idle_lines_have_no_edge_and_stuck_lines_stop(self):
        whole = self.whole(generate.TEST)
        idle = [t for t in whole if t.param("kind") == "idle"]
        stuck = [t for t in whole if t.param("kind") == "stuck"]
        self.assertTrue(idle and stuck)
        for trace in idle:
            self.assertIsNone(trace.waveform().first_edge_ns(), trace.trace_id)
        for trace in stuck:
            self.assertIsNotNone(trace.waveform().first_edge_ns(), trace.trace_id)

    def test_known_traffic_always_has_an_edge(self):
        for split in (generate.TRAIN, generate.TEST, generate.SWITCH):
            for trace in self.whole(split):
                if trace.label != traces.UNKNOWN:
                    self.assertIsNotNone(trace.waveform().first_edge_ns(), trace.trace_id)

    def test_every_trace_well_formed_and_inside_its_capture(self):
        for split in (generate.TRAIN, generate.TEST, generate.SWITCH):
            for trace in self.whole(split):
                self.assertTrue(all(t < trace.duration_ns for w in trace.wires for t, _ in w.edges))
                self.assertTrue(all(a < b for w in trace.wires for (a, _), (b, _) in zip(w.edges, w.edges[1:])))

    def test_test_rates_are_not_training_rates(self):
        grid = set(generate.RANGES[generate.TRAIN]["uart"]["rates"])
        train_bauds = {t.param("baud") for t in self.whole(generate.TRAIN) if t.label == "uart"}
        test_bauds = {t.param("baud") for t in self.whole(generate.TEST)
                      if t.label == "uart" and t.source == generate.GENERATOR}
        self.assertLessEqual(train_bauds, grid)
        self.assertFalse(test_bauds & grid)
        self.assertLess(min(test_bauds), min(grid))
        self.assertGreater(max(test_bauds), max(grid))

    def test_variety_in_the_training_set(self):
        train = self.whole(generate.TRAIN)
        uart_traces = [t for t in train if t.label == "uart"]
        self.assertGreaterEqual(len({t.param("baud") for t in uart_traces}), 6)
        self.assertTrue(any(t.param("variant") == "dmx512" for t in uart_traces))
        self.assertGreater(len({tuple(t.param("first_bytes")) for t in uart_traces}), 50)
        self.assertTrue(any(t.param("glitches") for t in train))
        self.assertTrue(any(t.param("layout") == "swapped" for t in train))
        self.assertTrue(any(t.param("layout") == "swapped+padded" for t in train))
        self.assertTrue(any(t.param("cut_ns") is not None for t in train))
        self.assertTrue(any((t.param("clock_offset") or 0) > 0 for t in train))
        self.assertTrue(any((t.param("clock_offset") or 0) < 0 for t in train))
        self.assertEqual({t.param("mode") for t in train if t.label == "spi"}, {0, 1, 2, 3})
        self.assertGreater(len({len(t.wires) for t in train}), 1)
        self.assertGreater(len({len(t.wires) for t in train if t.label == "uart"}), 1)
        self.assertTrue(any(t.param("jitter_ns") for t in train))

    def test_i2c_variants_appear(self):
        i2c_traces = [t for t in self.whole(generate.TRAIN) if t.label == "i2c"]
        self.assertEqual({t.param("fast_mode") for t in i2c_traces}, {True, False})
        self.assertGreater(len({t.param("first_transfers")[0][2] for t in i2c_traces}), 1)

    def test_test_set_size_resolves_one_percent(self):
        n = len(self.whole(generate.TEST))
        self.assertGreaterEqual(n, 400)
        self.assertLess(score.wilson(0, n)[1], 0.01)

    def test_switch_traces(self):
        switched = self.whole(generate.SWITCH)
        self.assertEqual(len(switched), 20 * generate.SWITCH_PER_PAIR)
        self.assertEqual({(t.label, t.switches[0][1]) for t in switched},
                         {(a, b) for a in traces.KNOWN for b in traces.KNOWN if a != b})
        for trace in switched:
            t_switch, new_label = trace.switches[0]
            self.assertEqual(trace.label, trace.param("from"))
            self.assertEqual(new_label, trace.param("to"))
            edges = sorted(t for w in trace.wires for t, _ in w.edges)
            self.assertEqual(min(t for t in edges if t >= t_switch), t_switch)
            self.assertGreater(t_switch, max(t for t in edges if t < t_switch))


# ============================================== what the channel does
def _jitter_raises(wire, amplitude, rng):
    try:
        channel.jitter(wire, amplitude, rng)
    except ValueError:
        return True
    return False


class ChannelTest(unittest.TestCase):
    def test_cut_keeps_a_suffix_and_moves_time_zero(self):
        wire = (1, [(10, 0), (20, 1), (30, 0)])
        self.assertEqual(channel.cut(wire, 20), (1, [(10, 0)]))
        self.assertEqual(channel.cut(wire, 19), (0, [(1, 1), (11, 0)]))
        self.assertEqual(channel.cut((0, []), 5), (0, []))

    def test_jitter_stays_inside_its_amplitude_and_in_order(self):
        wire = (1, [(100, 0), (200, 1), (300, 0)])
        moved_seen = set()
        for seed in range(50):
            moved = channel.jitter(wire, 9, random.Random(seed))[1]
            self.assertEqual([v for _, v in moved], [0, 1, 0])
            self.assertTrue(all(abs(a[0] - b) <= 9 for a, b in zip(moved, [100, 200, 300])))
            self.assertTrue(all(a[0] < b[0] for a, b in zip(moved, moved[1:])))
            moved_seen.add(tuple(t for t, _ in moved))
        self.assertGreater(len(moved_seen), 10)
        self.assertEqual(channel.jitter(wire, 0, random.Random(0)), wire)
        self.assertTrue(any(_jitter_raises((1, [(100, 0), (101, 1), (102, 0)]), 9, random.Random(seed))
                            for seed in range(40)))
        self.assertTrue(any(_jitter_raises((1, [(3, 0), (100, 1)]), 9, random.Random(seed))
                            for seed in range(40)))

    def test_glitch_is_a_short_pulse_that_returns(self):
        wire = (1, [(1000, 0), (2000, 1), (9000, 0)])
        added = 0
        for seed in range(40):
            new = channel.add_glitch(wire, 20, random.Random(seed), 10_000)
            if new is wire:
                continue
            added += 1
            edges = new[1]
            self.assertEqual(new[0], 1)
            self.assertEqual(len(edges), 5)
            level = 1
            for t, v in edges:
                self.assertNotEqual(v, level)
                level = v
            extra = [e for e in edges if e not in wire[1]]
            self.assertEqual(len(extra), 2, edges)
            self.assertEqual(extra[1][0] - extra[0][0], 20, edges)
            self.assertEqual(extra[0][1], 1 - wire_level_before(wire, extra[0][0]))
        self.assertTrue(added)
        self.assertIs(channel.add_glitch(wire, 20, random.Random(0), 1900), wire)
        tight = (1, [(10, 0), (30, 1)])
        self.assertIs(channel.add_glitch(tight, 20, random.Random(0), 40), tight)

    def test_place_swaps_and_pads(self):
        wires = [(1, []), (0, [(5, 1)]), (1, [(9, 0)])]
        seen = set()
        for seed in range(60):
            placed, how = channel.place(wires, random.Random(seed), 0.5, 0.5)
            seen.add(how)
            if "swapped" in how:
                self.assertNotEqual(placed[:3], wires)
            else:
                self.assertEqual(placed[:3], wires)
            self.assertLessEqual(len(placed), 4)
            self.assertEqual(len([w for w in placed if w[1]]), 2)
            self.assertTrue(all(w[1] == [] for w in placed[3:]))
            self.assertEqual(len(placed), 4 if "padded" in how else 3)
        self.assertEqual(seen, {"plain", "swapped", "plain+padded", "swapped+padded"})

    def test_single_wire_moves_off_the_first_position(self):
        positions = set()
        for seed in range(40):
            placed, _how = channel.place([(1, [(5, 0)])], random.Random(seed), 0.0, 1.0)
            self.assertEqual(len([w for w in placed if w[1]]), 1)
            positions.add(placed.index((1, [(5, 0)])))
            self.assertLessEqual(len(placed), 4)
        self.assertGreater(len(positions), 1)

    def test_finish_applies_everything_and_records_it(self):
        raw = channel.RawTraffic("uart", [(1, [(100, 0), (150, 1), (200, 0), (250, 1)])],
                                 50.0, 100, 150, dict(kind="uart"))
        imp = channel.Impairments(cut_p=1.0, jitter_ns=3, glitch_p=1.0, glitch_count=(2, 2),
                                  glitch_width_ns=(5, 5), swap_p=0.0, pad_p=1.0, tail_ns=(100, 100))
        trace = channel.finish(raw, random.Random(11), imp, "t", "generator")
        self.assertEqual((trace.label, trace.bit_time_ns), ("uart", 50.0))
        self.assertIsNotNone(trace.param("cut_ns"))
        self.assertEqual((trace.param("jitter_ns"), trace.param("glitches"), trace.param("layout")),
                         (3, 2, "plain+padded"))
        self.assertEqual(trace.waveform().time_resolution_ns, 1)
        last = max(t for w in trace.wires for t, _ in w.edges)
        self.assertLess(last, trace.duration_ns)

    def test_idle_traffic_gets_no_glitch(self):
        raw = generate.build(generate.TEST, "idle", random.Random(1))
        imp = generate.impairments(generate.TEST, raw)
        self.assertEqual(imp.glitch_p, 0.0)
        trace = channel.finish(raw, random.Random(2), imp, "i", "generator")
        self.assertIsNone(trace.waveform().first_edge_ns())

    def test_a_cut_never_leaves_an_edge_at_time_zero_under_jitter(self):
        for seed in range(60):
            raw = build(generate.TEST, "can", "generator", seed)
            imp = generate.impairments(generate.TEST, raw)
            trace = channel.finish(raw, random.Random(seed), imp, "c", "generator")
            first = trace.waveform().first_edge_ns()
            self.assertGreaterEqual(first, 1)

    def test_splice(self):
        first = traces.make_trace("a", "uart", [(1, [(10, 0), (20, 1)])], 100, 10.0)
        second = traces.make_trace("b", "can", [(1, [(40, 0), (50, 1)])], 70, 5.0)
        both = generate.splice(first, second, "s")
        self.assertEqual((both.label, both.duration_ns, both.bit_time_ns), ("uart", 170, 10.0))
        self.assertEqual(both.switches, ((140, "can"),))
        self.assertEqual(both.wires[0].edges, ((10, 0), (20, 1), (140, 0), (150, 1)))
        self.assertEqual(both.source, "generator:switch")
        low_start = traces.make_trace("c", "ws2812", [(0, [(30, 1), (40, 0)])], 60, 1.0)
        self.assertEqual(generate.splice(first, low_start, "s").switches, ((100, "ws2812"),))
        wider = traces.make_trace("d", "i2c", [(1, [(40, 0)]), (0, [])], 70, 4.0)
        spliced = generate.splice(first, wider, "s")
        self.assertEqual([len(w.edges) for w in spliced.wires], [3, 0])
        self.assertEqual(spliced.wires[1].initial, 0)


# ============================== the labels are true (reference models)
class LabelsAreTrueTest(unittest.TestCase):
    def check(self, kind, source, split):
        for seed in range(SEEDS_PER_PROTOCOL):
            raw = build(split, kind, source, seed)
            with self.subTest(kind=kind, source=source, split=split, seed=seed):
                REFERENCE[kind](raw)
                expected = traces.UNKNOWN if kind in generate.UNKNOWN_KINDS else kind
                self.assertEqual(raw.label, expected)
                self.assertEqual(raw.bit_time_ns is None, expected == traces.UNKNOWN)

    def test_generator_traffic_is_what_the_reference_models_accept(self):
        for kind in traces.KNOWN:
            self.check(kind, "generator", generate.TRAIN)
            self.check(kind, "generator", generate.TEST)
        for kind in ("dali", "onewire"):
            self.check(kind, "generator", generate.TEST)

    def test_independent_traffic_is_what_the_reference_models_accept(self):
        for kind in traces.KNOWN + ("dali", "onewire"):
            self.check(kind, "independent", generate.TEST)

    def test_can_receiver_on_an_exact_grid(self):
        ranges = dict(generate.RANGES[generate.TRAIN]["can"], offset=0.0)
        for seed in range(10):
            check_can_exact_grid(generate._can(random.Random(seed), ranges, generate.TRAIN))
            check_can_exact_grid(independent_source._can(random.Random(seed), rate=1_000_000, offset=0.0))
            check_can_exact_grid(independent_source._can(random.Random(seed), rate=100_000, offset=0.0))


class IndependentSourceTest(unittest.TestCase):
    def test_it_imports_nothing_shared(self):
        tree = ast.parse(Path(independent_source.__file__).read_text())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add((node.module or "").split(".")[0])
                if node.module == "classifier":
                    self.assertEqual({alias.name for alias in node.names}, {"channel", "traces"})
        self.assertLessEqual(modules, {"__future__", "math", "classifier"})
        text = Path(independent_source.__file__).read_text()
        for forbidden in ("reference_models", "encode_frame", "encode_burst", "encode_transfer",
                          "encode_packet", "Signal", "cells("):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)

    def test_covered_kinds(self):
        self.assertEqual(independent_source.INDEPENDENT_KINDS,
                         traces.KNOWN + ("noise", "dali", "onewire"))
        for kind in independent_source.INDEPENDENT_KINDS:
            raw = independent_source.traffic(kind, random.Random(3), generate.TEST)
            self.assertEqual(raw.label, traces.UNKNOWN if kind not in traces.KNOWN else kind)

    def test_its_crc15_matches_a_published_check_value_and_the_reference(self):
        bits = [(byte >> k) & 1 for byte in b"123456789" for k in range(7, -1, -1)]
        self.assertEqual(independent_source._crc15(bits), 0x059E)
        self.assertEqual(can_2a.crc15_shift(bits), 0x059E)
        for seed in range(50):
            rng = random.Random(seed)
            message = [rng.randrange(2) for _ in range(rng.randint(1, 80))]
            self.assertEqual(independent_source._crc15(message), can_2a.crc15_shift(message))

    def test_its_stuffing_agrees_with_the_reference(self):
        for seed in range(50):
            rng = random.Random(100 + seed)
            message = [rng.randrange(2) for _ in range(rng.randint(1, 60))]
            self.assertEqual(independent_source._stuff(message),
                             can_2a.stuff_bits(message, terminal_stuff=False))


if __name__ == "__main__":
    unittest.main()
