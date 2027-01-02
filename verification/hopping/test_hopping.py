"""In-memory controls for the #902 observer. No simulator required."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import experiment as exp
import report
import run_log
from export import attempts, export_log
from reference_models import modbus_rtu

PUBLISHED = exp.ROOT / "verification/records/fpga-follow-demo/artifacts/20270102-054929-77e36d2"
META = dict(seed=902, git_commit="1234567", date_utc="2027-01-02T00:00:00Z")


def fixture(names):
    """Small v1 records with gaps and no answers, for exercising aggregation."""
    b = run_log.RunLogBuilder(source_kind="simulation", **META)
    b.add_lane("a", "a_to_b", 1)
    previous, gaps = None, []
    for i, name in enumerate(names):
        t = 100 * i
        control = name in exp.CONTROLS
        sw = b.add_protocol_switch(t, slot=i, protocol=None if control else name,
                                   slot_kind=name if control else "protocol",
                                   interaction=exp.CASES[name].mode)
        sw.update(mailbox=None, mailbox_writes=0, end_t_ns=t + 100)
        if control:
            gaps.append(name)
        else:
            sw.update(previous=previous, intervening=gaps)
            previous, gaps = name, []
        if name != "silence":
            b.add_wire_edge(t + 10, lane="a", level=0)
            b.add_wire_edge(t + 90, lane="a", level=1)
    return b


class HoppingTest(unittest.TestCase):
    def test_seeded_inventory_and_coverage(self):
        rows = []
        for seed in exp.SEEDS:
            names = exp.schedule(seed)
            self.assertEqual(names, exp.schedule(seed))
            self.assertTrue(set(exp.CONTROLS).issubset(names))
            shard = report.summarize(fixture(names).build_records())
            self.assertIsNone(shard[0].pair)
            rows.extend(shard)
        self.assertEqual(report.coverage(rows).total(), 1092)
        with self.assertRaisesRegex(ValueError, "ordered pair"):
            report.coverage(rows[:-1])
        out = report.render(rows)
        self.assertIn("Bench roster** — none", out["report.md"])
        self.assertEqual(ET.fromstring(out["heatmap.svg"]).tag, "{http://www.w3.org/2000/svg}svg")

    def test_strict_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "plan.json").write_text(json.dumps(dict(seeds=list(exp.SEEDS))))
            for seeds, reason in [(list(exp.SEEDS)[:-1], "seed"), (exp.SEEDS, "shard")]:
                (d / "runtime.json").write_text(json.dumps(dict(shards=[dict(seed=s) for s in seeds])))
                with self.assertRaisesRegex(ValueError, reason):
                    report.verify(d)

    def test_published_run_ignores_later_changes(self):
        git_dir = subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"], cwd=exp.ROOT, text=True)
        with tempfile.TemporaryDirectory() as tmp:
            # A later checkout with a changed roster and image, and modules that no longer load.
            root = Path(tmp) / "later"
            roster = json.loads((exp.ROOT / "firmware/roster.json").read_text())
            roster["families"].append(dict(id="later_family"))
            changed = {
                "firmware/roster.json": json.dumps(roster),
                "firmware/build/midi_rx.hex": "0000\n",
                "fpga/icepi_zero/follow_demo.py": "raise RuntimeError('live module used')\n",
                "verification/hopping/experiment.py": "raise RuntimeError('live module used')\n",
            }
            for name, text in changed.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            reporter = root / "verification/hopping/report.py"
            shutil.copyfile(report.__file__, reporter)

            def check(directory):
                return subprocess.run([sys.executable, reporter, directory], capture_output=True, text=True,
                                      env={**os.environ, "GIT_DIR": git_dir.strip()})

            done = check(PUBLISHED)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("uart, can_2a, i2c, spi", done.stdout)

            # The pins must still match what the run revision contains.
            altered = Path(tmp) / "altered"
            altered.mkdir()
            for path in PUBLISHED.iterdir():
                (altered / path.name).symlink_to(path)
            plan = json.loads((PUBLISHED / "plan.json").read_text())
            for commit, pin, reason in [
                (plan["git_commit"], "0" * 64, "inputs differ from run revision"),
                ("0" * 40, plan["inputs"]["firmware/roster.json"], "cannot read run revision"),
            ]:
                plan["git_commit"] = commit
                plan["inputs"]["firmware/roster.json"] = pin
                (altered / "plan.json").unlink()
                (altered / "plan.json").write_text(json.dumps(plan))
                done = check(altered)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(reason, done.stderr)

    def test_cross_controls_and_false_rejection(self):
        b = fixture(["uart", "uart", "silence", "noise", "midi", "ps2"])
        b.add_status_accepted(20, protocol="uart")
        b.add_round_trip(25, protocol="uart", sent_bytes=[1], reply_bytes=[0], verdict="wrong_reply")
        b.add_round_trip(35, protocol="uart", sent_bytes=[2], reply_bytes=[88])
        b.add_status_rejected(220, rejected_protocol="uart")
        b.add_status_accepted(420, protocol="outside")
        b.add_one_way_decode(430, protocol="midi", decoded_bytes=[0], verdict="wrong_value")
        b.add_one_way_decode(450, protocol="midi", decoded_bytes=[146, 60, 85])
        b.add_status_rejected(515)
        records = b.build_records()
        switches = [r for r in records if r["type"] == "protocol_switch"]
        for i, byte in [(0, 2), (1, 192), (4, 127)]:
            switches[i].update(mailbox=[100 * i + 15, byte], mailbox_writes=1)
        rows = report.summarize(records)
        self.assertEqual([r.observed for r in rows], ["uart", "unknown", "no answer", "no answer",
                                                      "0x7f", "no answer"])
        self.assertEqual([r.pair for r in rows if r.pair], [("uart", "midi"), ("midi", "ps2")])
        self.assertEqual(rows[4].gaps, ("silence", "noise"))
        self.assertEqual(rows[0].metrics.acceptance_ns, 10)
        self.assertEqual(rows[0].metrics.conversation_ns, 25)
        self.assertEqual(rows[0].wrong, 1)
        self.assertIsNone(rows[1].metrics.conversation_ns)
        self.assertTrue(rows[1].timeout)
        self.assertEqual(rows[2].metrics.false_rejection_count, 1)
        self.assertEqual(rows[4].accepted, ["outside"])
        self.assertTrue(rows[4].metrics.missed_switch)
        self.assertEqual(rows[4].metrics.wrong_name_count, 1)
        self.assertEqual(rows[4].metrics.one_way_decodes_failed, 1)
        self.assertEqual(rows[4].decode_ns, 40)
        self.assertFalse(rows[4].timeout)
        self.assertEqual(rows[5].metrics.rejection_ns, 5)
        self.assertTrue(rows[5].metrics.missed_switch)
        switches[1]["mailbox"] = None
        with self.assertRaisesRegex(ValueError, "classifier evidence"):
            report.summarize(records)

    def test_failure_and_threshold_boundaries(self):
        b = fixture(["uart", "uart", "uart"])
        b.add_status_accepted(15, protocol="uart")
        b.add_round_trip(40, protocol="uart", sent_bytes=[1], reply_bytes=[91])
        b.add_round_trip(140, protocol="uart", sent_bytes=[1], reply_bytes=[90], verdict="wrong_reply")
        b.add_status_rejected(220)
        ok, bad, fault = report.summarize(b.build_records())
        self.assertEqual(report.admission([bad]), (1, 1, 0, 0, "fail"))
        self.assertEqual(report.admission([ok] * 95 + [bad] * 4 + [fault])[-1], "pass")
        self.assertEqual(report.admission([ok] * 94 + [bad] * 6)[-1], "fail")
        self.assertEqual(report.admission([ok] * 98 + [fault] * 2)[-1], "fail")
        self.assertEqual(report.distribution([None, *range(20)]), (20, 9.5, 18, 19, 1))
        self.assertEqual(report.distribution([None]), (0, None, None, None, 1))

    def test_unobserved_attempts_are_distinct_from_zero(self):
        b = fixture(["uart", "modbus_rtu", "ps2"])
        b.add_round_trip(25, protocol="uart", sent_bytes=[1], reply_bytes=None, verdict="timeout")
        records = b.build_records()
        records[1]["results_without_request_byte"] = 0
        rows = report.summarize(records)
        for row in rows[1:]:
            self.assertEqual(report.faults([row])[3:7], ["–"] * 4)
            self.assertTrue(row.timeout)
        self.assertEqual(report.faults(rows)[3:7], [0, 0, 1, 0])
        self.assertEqual(report.faults(rows)[-1], 3)

    def test_modbus_timeout_needs_a_complete_request_and_silent_reply_wait(self):
        request = bytes.fromhex("11 06 00 00 12 34 86 2d")

        def capture(data):
            # DE rises before TX starts on W2. B's W1 stays released high.
            levels, stop = modbus_rtu.encode_wire(data, 8680, 6000)
            events = [(0, "W", 254), (1000, "W", 255)]
            events.extend((t, "W", 255 if bit else 251) for t, bit in levels)
            events.append((stop + 3000, "W", 254))
            return events

        events = capture(request)
        close = events[-1][0]
        end = close + 673200 + 4000  # Includes the final 200 muted clocks.
        self.assertEqual(report.modbus_timeouts(events, end), 1)
        self.assertEqual(report.modbus_timeouts(events, end - 20), 0)
        self.assertEqual(report.modbus_timeouts(capture(request[:-1]), end), 0)
        self.assertEqual(report.modbus_timeouts(capture(request[:-1] + b"\x2c"), end), 0)
        reply = [(close + 400000, "W", 222), (close + 408680, "W", 254)]
        self.assertEqual(report.modbus_timeouts(events + reply, end), 0)

    def test_uart_result_needs_wire_match(self):
        # The peer's stop bit midpoint is earlier than a 50 MHz assumption.
        events = []
        for start, period, mask, value in [(10, 26040, 4, 9), (280000, 26014, 32, 0x53)]:
            bits = [0, *(value >> i & 1 for i in range(8)), 1]
            for i, bit in enumerate(bits):
                events.append((start + i * period, "W", 255 if bit else 255 ^ mask))
        t = 280000 + 247250
        self.assertEqual(list(attempts("uart", events + [(t, "A", 2)], 255)),
                         [(t, 10, 9, 0x53, "ok")])
        events[11] = (events[11][0], "W", 223)  # invert reply bit zero
        with self.assertRaisesRegex(ValueError, "disagrees"):
            list(attempts("uart", events + [(t, "A", 2)], 255))
        self.assertEqual(list(attempts("uart", events + [(t, "A", 1)], 255)),
                         [(t, 10, 9, 0x52, "wrong_reply")])

    def test_can_return_lane_does_not_start_clock(self):
        names = ["can_2a"]
        _, c, words = next(exp.trials(902, names))
        end = (216 + 16 * len(words) + c.cycles) * 20
        # W1 on B changes together with the combined W2, then A starts at 80.
        raw = f"0 S can_2a\n10 W 219\n20 M 2\n40 W 255\n80 W 251\n90 M 4\n{end} E 0\n"
        row, = report.summarize(export_log(raw.encode(), names, **META))
        self.assertEqual(row.metrics.first_edge_t_ns, 80)
        self.assertEqual(row.observed, "can_2a")

    def test_raw_mailbox_and_anchor(self):
        names = ["midi"]
        _, c, words = next(exp.trials(902, names))
        end = (216 + 16 * len(words) + c.cycles) * 20
        raw = b"0 S midi\n5 M 2\n10 W 251\n20 M 192\n22 M 4\n30 W 255\n"
        with self.assertRaisesRegex(ValueError, "missing probe end"):
            export_log(raw, names, **META)
        raw += f"{end} E 0\n".encode()
        log = export_log(raw, names, **META)
        self.assertEqual(log[1]["mailbox_writes"], 2)
        row, = report.summarize(log)
        self.assertEqual(row.observed, "unknown")
        self.assertEqual(row.metrics.first_edge_t_ns, 10)
        self.assertTrue(row.timeout)
        with self.assertRaises(ValueError):
            export_log(raw, ["midi", "silence"], **META)
        with self.assertRaisesRegex(ValueError, "stimulus"):
            export_log(f"0 S midi\n{end} E 0\n".encode(), names, **META)


if __name__ == "__main__":
    unittest.main()
