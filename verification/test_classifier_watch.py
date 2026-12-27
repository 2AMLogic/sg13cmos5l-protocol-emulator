"""Self-tests of the watch chain's host model (issue #886, DR 0034).

Standard library only; no simulator. `test_firmware_protocol_switch.py` holds
the firmware to this model on the RTL.

* The first post of `classify_watch.asm` is the frozen classifier's answer
  on the same edge, wherever the frozen classifier did not answer `unknown`
  out of silence (`test_posts_match_the_frozen_first_answer`).
* The judge of `supervisor_watch.asm` as DR 0034 section 2.3 states it
  (`test_judge_*`).
* `switch_measure.py`'s sets are a function of their seeds and the scorer
  reads the chain's timeline as DR 0034 section 3 reads it.
"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "firmware" / "tools"))

from classifier import answers, generate, rules, score, switch_measure, traces, watch  # noqa: E402


def uart_then_can_waveform(seed: int = 1, n_uart: int = 40, n_can: int = 40) -> traces.Waveform:
    from reference_models import can_2a, uart
    from reference_models.waveform import Signal
    import random
    rng = random.Random(seed)
    line = Signal(1)
    t = 0.0
    bit = 1e9 / 19200
    for _ in range(n_uart):
        t = uart.encode_frame(rng.randrange(256), 19200, line, t)
        t += rng.uniform(0, 2) * bit
    t += 20 * bit
    per = 8_000.0
    for _ in range(n_can):
        bits, tail = can_2a.encode_frame(rng.randrange(0x800), bytes([rng.randrange(256)]), terminal_stuff=False)
        tail = tail[:1] + [0] + tail[2:]
        for b in bits + tail + [1, 1, 1]:
            line.add(t, b)
            t += per
        t += rng.uniform(3, 20) * per
    edges = tuple((int(round(tt)), lv) for tt, lv in line.transitions)
    return traces.Waveform((traces.Wire(1, edges),), int(t + 500_000))


class Images(unittest.TestCase):
    """The two watch images on the tree are what their sources build to, and
    the watch supervisor's loader is the frozen one word for word."""

    def test_watch_images_match_their_sources(self):
        import asm
        from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles
        root = Path(__file__).resolve().parent.parent
        build = root / "firmware" / "watch"      # outside the signed-off build/ image counts
        for name in ("classify_watch", "supervisor_watch"):
            src = root / "firmware" / "asm" / "watch" / f"{name}.asm"
            prog = asm.assemble_file(src)
            self.assertEqual(list(prog.words), parse_hex_image(build / f"{name}.hex"), name)
            self.assertEqual(asm.check_against(prog, build), [], name)
            cyc = (build / f"{name}.cycles.txt").read_text(encoding="utf-8")
            self.assertEqual(total_cycles(cyc), prog.total_cycles, name)
        self.assertEqual(len(parse_hex_image(build / "classify_watch.hex")), 236)
        self.assertLessEqual(len(parse_hex_image(build / "supervisor_watch.hex")), 255)
        self.assertEqual(parse_cycle_sections((build / "supervisor_watch.cycles.txt").read_text())["spi_read_bit"][2], 11)

    def test_supervisor_watch_loader_is_the_frozen_loader(self):
        root = Path(__file__).resolve().parent.parent / "firmware" / "asm"
        frozen = (root / "supervisor.asm").read_text(encoding="utf-8")
        watch_src = (root / "watch" / "supervisor_watch.asm").read_text(encoding="utf-8")
        loader = frozen[frozen.index("handle_cmd:"):]
        self.assertEqual(watch_src[watch_src.index("handle_cmd:"):], loader)
        self.assertNotIn("LINE_CFG", loader)
        self.assertNotIn("UO_OUT", loader)


class FirmwareJudge(unittest.TestCase):
    """`supervisor_watch.asm` itself, on the ISA model, fed verdicts while the
    mailbox is otherwise idle: the judge of DR 0034 section 2.3 in silicon's
    own instructions (the first run of the RTL bench found a judge that never
    set its flag; this is the check that would have caught it)."""

    def test_supervisor_watch_judge_on_the_isa_model(self):
        from firmware_artifacts import parse_hex_image
        from reference_models import isa
        emu = isa.MultiEngineEmulator({0: parse_hex_image(Path(__file__).resolve().parent.parent / "firmware" / "watch" / "supervisor_watch.hex")})
        for _ in range(60_000):                 # the Slot-1 bootstrap fails (no flash): poll_mbox
            emu.step(0x20, 0)
        e = emu.engines[0]

        accepted = []

        def feed(byte, own=False, cycles=400):
            """One verdict, then `cycles` cycles; after an acceptance the frozen
            loader runs (52,495 cycles with a dead flash) before polling resumes,
            and the next verdict must wait for it."""
            emu.mbox_data[0] = byte
            emu.mbox_valid |= 1
            for k in range(cycles):               # W1 low for the first 100 cycles, then released
                emu.step(0x20, 0x20 if own and k < 100 else 0)
            status = emu.row.uo_out
            if status & 0x40 and status not in accepted:
                accepted.append(status)
                for _ in range(60_000):
                    emu.step(0x20, 0x20 if own else 0)
            return emu.row.uo_out, e.line_cfg

        self.assertEqual(feed(answers.CAN_BYTE), (0x44, 0x04))
        self.assertEqual(feed(answers.CAN_BYTE), (0x44, 0x04))        # consistent
        self.assertEqual(feed(answers.UNKNOWN_BYTE), (0x44, 0x04))    # no evidence
        self.assertEqual(feed(answers.I2C_BYTE), (0x44, 0x24))        # contrary, once
        self.assertEqual(feed(answers.UART_BYTE), (0x80, 0x00))       # the second rejects
        self.assertEqual(feed(answers.UART_BYTE), (0x42, 0x02))       # the next name is accepted


class Posts(unittest.TestCase):
    def test_posts_match_the_frozen_first_answer(self):
        """On every test trace: a frozen protocol name is the watch image's
        first post, same edge; a frozen `unknown` is either that, on the same
        edge, or (out of silence) a later post or none; no answer is none."""
        checked = later = 0
        for trace in generate.set_for("test"):
            wf = trace.waveform()
            frozen, commit_ns = rules.classify(wf)
            got, _ = watch.posts(wf)
            if frozen in traces.KNOWN:
                self.assertEqual(got[0], (commit_ns // watch.CLK_PERIOD_NS, answers.encode_answer(frozen)), trace.trace_id)
                checked += 1
            elif frozen == traces.UNKNOWN:
                if got and got[0] == (commit_ns // watch.CLK_PERIOD_NS, answers.UNKNOWN_BYTE):
                    checked += 1
                else:
                    later += 1
            else:
                self.assertEqual(got, [], trace.trace_id)
        self.assertGreater(checked, 1000)
        self.assertGreater(later, 0, "no trace exercised the silence rule")

    def test_posts_keep_coming_and_silence_is_not_posted(self):
        wf = uart_then_can_waveform()
        got, _ = watch.posts(wf)
        self.assertGreater(len(got), 40)
        # a quiet line posts nothing at all, however long
        idle = traces.Waveform((traces.Wire(1, ()),), 20_000_000)
        self.assertEqual(watch.posts(idle)[0], [])
        # a line stuck low is the frozen unknown, once per silence budget
        stuck = traces.Waveform((traces.Wire(0, ()),), 12_000_000)
        lows = watch.posts(stuck)[0]
        self.assertEqual([b for _, b in lows], [answers.UNKNOWN_BYTE] * 3)
        # 179,467 edges to the first (3.58 ms of 0x7F wraps, then the judge),
        # then one silence budget plus the re-entry's 18 edges each time
        self.assertEqual([b - a for a, b in zip([e for e, _ in lows], [e for e, _ in lows][1:])], [179468, 179468])
        self.assertGreater(lows[0][0], 179_000)


class Judge(unittest.TestCase):
    def read(self, seq):
        j = watch.Judge()
        return [j.read(t, byte, own) for t, byte, own in seq], j

    def test_accept_consistent_contrary_reject_accept(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.UART_BYTE, False),
                             (20, answers.CAN_BYTE, False), (30, answers.UNKNOWN_BYTE, False),
                             (40, answers.CAN_BYTE, False), (50, answers.CAN_BYTE, False)])
        self.assertEqual(acts, ["accept", "consistent", "contrary", "no-evidence", "reject", "accept"])
        self.assertEqual(j.events, [(0, 0x42), (40, 0x80), (50, 0x44)])

    def test_a_consistent_verdict_between_clears_the_contrary_flag(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.CAN_BYTE, False),
                             (20, answers.UART_BYTE, False), (30, answers.CAN_BYTE, False)])
        self.assertEqual(j.events, [(0, 0x42)])
        self.assertEqual(acts[-1], "contrary")

    def test_unknown_alone_never_rejects(self):
        seq = [(0, answers.UART_BYTE, False)] + [(10 * i, answers.UNKNOWN_BYTE, False) for i in range(1, 50)]
        _acts, j = self.read(seq)
        self.assertEqual(j.events, [(0, 0x42)])

    def test_own_traffic_vetoes_only_the_two_wire_names(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.I2C_BYTE, True),
                             (20, answers.SPI_BYTE, True), (30, answers.CAN_BYTE, True),
                             (40, answers.UNKNOWN_BYTE, True), (50, answers.CAN_BYTE, True)])
        self.assertEqual(acts, ["accept", "own", "own", "contrary", "no-evidence", "reject"])
        self.assertEqual(j.events, [(0, 0x42), (50, 0x80)])
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.UART_BYTE, True)])
        self.assertEqual(acts, ["accept", "consistent"])

    def test_i2c_and_ws2812_are_held_and_never_rejected_but_spi_is_judged(self):
        acts, j = self.read([(0, answers.WS2812_BYTE, False), (10, answers.CAN_BYTE, False),
                             (20, answers.CAN_BYTE, False), (30, answers.UNKNOWN_BYTE, False)])
        self.assertEqual(acts, ["accept"] + ["held-without-image"] * 3)
        self.assertEqual(j.events, [(0, 0x47)])
        acts, j = self.read([(0, answers.I2C_BYTE, False), (10, answers.UART_BYTE, False)])
        self.assertEqual(j.events, [(0, 0x45)])
        self.assertEqual(acts[1], "held-without-image")
        acts, j = self.read([(0, answers.SPI_BYTE, False), (10, answers.UART_BYTE, False),
                             (20, answers.UNKNOWN_BYTE, False), (30, answers.UART_BYTE, False)])
        self.assertEqual(acts, ["accept", "contrary", "no-evidence", "reject"])
        self.assertEqual(j.events, [(0, 0x46), (30, 0x80)])

    def test_unknown_with_nothing_held_changes_nothing(self):
        acts, j = self.read([(0, answers.UNKNOWN_BYTE, False), (10, answers.UNKNOWN_BYTE, False)])
        self.assertEqual(acts, ["none", "none"])
        self.assertEqual(j.events, [])
        self.assertEqual(j.status, 0x00)

    def test_status_bytes_and_codes(self):
        self.assertEqual(watch.status_name(0x00), None)
        self.assertEqual(watch.status_name(0x80), "unknown")
        self.assertEqual([watch.status_name(0x40 | c) for c in (2, 4, 5, 6, 7)],
                         ["uart", "can", "i2c", "spi", "ws2812"])
        self.assertEqual(watch.code_of(answers.WS2812_BYTE), 7)
        self.assertEqual(watch.code_of(answers.UNKNOWN_BYTE), None)
        with self.assertRaises(ValueError):
            watch.code_of(0x00)


class ChainAndSets(unittest.TestCase):
    def test_chain_result_is_what_the_scorer_reads(self):
        wf = uart_then_can_waveform()
        judge = watch.chain(wf, load_ns=switch_measure.LOAD_NS)
        w = wf.wires[0]
        trace = traces.make_trace("t", "uart", [(w.initial, w.edges)], wf.duration_ns, bit_time_ns=1e9 / 19200,
                                  source="test", time_resolution_ns=1)
        res = watch.result(trace, judge)
        timeline = score._timeline(res)
        self.assertEqual(timeline[0][1], "uart")
        self.assertIn("unknown", [a for _, a in timeline])
        self.assertIn("can", [a for _, a in timeline])
        # a rejection turns the answer to unknown, an acceptance to the name
        for (t0, a0), (t1, a1) in zip(timeline, timeline[1:]):
            self.assertLess(t0, t1)
            self.assertNotEqual(a0, a1)

    def test_steady_traffic_never_rejects_at_the_rates_of_the_steady_set(self):
        for kind, rates in switch_measure.STEADY_RATES.items():
            trace = switch_measure.steady_trace(kind, rates[0], 2, random.Random(7), 0)
            judge = watch.chain(trace.waveform(), load_ns=switch_measure.LOAD_NS)
            count, hours = score.false_rejections([trace], [watch.result(trace, judge)])
            self.assertEqual(count, 0, (kind, rates[0], judge.log))

    def test_sets_are_their_seeds(self):
        a = switch_measure.switch_set(seed=5)
        self.assertEqual([t.trace_id for t in a], [t.trace_id for t in switch_measure.switch_set(seed=5)])
        self.assertNotEqual(a[0].wires, switch_measure.switch_set(seed=6)[0].wires)
        self.assertEqual(len(a), len(switch_measure.PAIRS) * switch_measure.SWITCH_PER_PAIR)
        for t in a:
            self.assertEqual(len(t.switches), 1)
            self.assertEqual(t.switches[0][1], t.trace_id.split("-")[3])
        # the steady set is the same function of its seed (one short trace is
        # enough to show it: the committed set is twelve simulated minutes)
        a = switch_measure.steady_trace("uart", 19200, 1, random.Random(5), 0)
        b = switch_measure.steady_trace("uart", 19200, 1, random.Random(5), 0)
        self.assertEqual(a.wires, b.wires)
        self.assertNotEqual(a.wires, switch_measure.steady_trace("uart", 19200, 1, random.Random(6), 0).wires)
        self.assertEqual((a.label, a.bit_time_ns), ("uart", 1e9 / 19200))
        self.assertEqual(switch_measure.spec()["steady"]["seconds_per_trace"], switch_measure.STEADY_SECONDS)


if __name__ == "__main__":
    unittest.main()
