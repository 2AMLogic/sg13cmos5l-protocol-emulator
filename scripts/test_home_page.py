#!/usr/bin/env python3
"""The home page's figures come from the committed records, and the build stops when they do not (#898)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "home"))

import build  # noqa: E402

READ_TEXT = Path.read_text
READ_BYTES = Path.read_bytes


def altered(name: str, old: str, new: str):
    """Read every file as committed, except `name`, where `old` reads as `new`."""
    def read(path, *args, **kwargs):
        text = READ_TEXT(path, *args, **kwargs)
        if path.as_posix().endswith("/" + name):
            if old not in text:         # not an AssertionError: the cases below expect those
                raise LookupError(f"{name} no longer holds {old!r}")
            text = text.replace(old, new)
        return text
    return mock.patch.object(Path, "read_text", read)


def damaged(name: str):
    """Read every file as committed, except `name`, which gains a byte."""
    def read(path):
        return READ_BYTES(path) + (b" " if path.as_posix().endswith("/" + name) else b"")
    return mock.patch.object(Path, "read_bytes", read)


def other_result(name: str, old: bytes, new: bytes):
    """A record whose artifact `name` says something else, with a matching hash."""
    artifact = build.artifact

    def read(experiment, record, wanted):
        raw = artifact(experiment, record, wanted)
        if wanted != name:
            return raw
        if old not in raw:
            raise LookupError(f"{name} no longer holds {old!r}")
        return raw.replace(old, new)
    return mock.patch.object(build, "artifact", read)


class HomePageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        measured = build.explorer.regrade(ROOT / "site/sample/icepi.json")
        records = build.check_recognition(ROOT / "site/sample/recognition.json")
        _, catalog = build.explorer.render(build.PROTOCOLS, build.REPO, measured)
        cls.page = staticmethod(lambda: build.page(measured, records, catalog))

    def test_template_holds_no_result_figure(self):
        template = READ_TEXT(ROOT / "site" / "home" / "template.html", encoding="utf-8")
        for figure in ("1,400", "2.2 %", "3.3 %", "1 % ", "21 of 140", "400 to", "400 ns", "480 ns", "December",
                       "2,497", "2,587", "2.6 times", " 87 ", "All 90", " 56 ", " 34 ", " 23 ", " 217 ", "zero damaged",
                       "800 UART", " 431 ", " 239 ", " 130", "19 of", "28 changes", "all four bytes", "five tests",
                       "160 ns", "320 ns", "All 40", " 76 ", "eight gapless", "eight SWD", "recorded eight", "CAFEBABE", "156.25", "four I²C",
                       "all 16", "all 32", "after 30", "all 2,000", "<b>0</b>", "Bar 29"):
            self.assertNotIn(figure, template)

    def test_a_source_that_stops_supporting_a_figure_stops_the_build(self):
        track = f"{build.TRACK}.md"
        cases = (
            (f"{build.FOLLOW}.md", "**Timestamp / author**: 2026", "**Timestamp / author**: in 2026"),
            ("silicon_assurance_summary.json", "x 3 corners", "x some corners"),
            ("contest_summary.json", '"outcome": "neither_qualifies"', '"outcome": "winner"'),
            ("contest_protocol.json", '"max_wrong_name_rate": 0.01', '"max_wrong_name_rate": 0.05'),
            (track, "changes to UART", "changes to something"),
            (track, "no wrong name while a known protocol was playing", "some wrong names"),
            ("icepi_zero/README.md", "arrives as about 480 ns", "arrives late"),
            ("ws2812_sender.asm", "(0: 20 high", "(0: 25 high"),
        )
        for name, old, new in cases:
            with self.subTest(name=name, old=old), altered(name, old, new):
                with self.assertRaises((SystemExit, AssertionError)):
                    self.page()

    def test_a_changed_artifact_stops_the_build(self):
        for name in (f"{build.UART_REPLAY}/summary.json", f"{build.UART_REPLAY}/steady_summary.json",
                     f"{build.TOLERANCE}/sweep.jsonl.gz", f"{build.TOLERANCE}/report.md",
                     f"{build.HOST_TXN}/regrade-report.json", f"{build.SALEAE}/all16_s6.json",
                     f"{build.CLASSIFIER_DATA}/framed-report.md", f"{build.CLASSIFIER_DATA}/gapless-report.md",
                     f"{build.FOLLOW}/7601.jsonl.gz"):
            with self.subTest(name=name), damaged(name), self.assertRaises(ValueError):
                self.page()

    def test_the_figures_follow_their_artifacts(self):
        cases = (
            (build.uart_replay, "summary.json", b'"full_recovery_count": 214', b'"full_recovery_count": 210',
             b'"lost_count": 135', b'"lost_count": 139', {"UFULL": "427", "ULOST": "243", "UNONAME": "130", "UMSG": "800"}),
            (build.analyzer, "all16_s6.json", b'"verified_bits_in_rle": 30', b'"verified_bits_in_rle": 29',
             b"", b"", {"IRTRACE": "29", "IRBITS": "32", "TRACES": "16", "ANALYZED": "eight"}),
            (build.host_transactions, "regrade-report.json", b'"swclk_hz": 156250', b'"swclk_hz": 125000',
             b"", b"", {"SWDKHZ": "125", "HOSTI2C": "four", "HOSTSWD": "eight"}),
        )
        for figures, name, old, new, old2, new2, expected in cases:
            with self.subTest(name=name), other_result(name, old, new), other_result(name, old2, new2):
                self.assertLessEqual(expected.items(), figures().items())
        with other_result("summary.json", b'"silent_wrong_count": 0', b'"silent_wrong_count": 1'):
            self.assertRaises(ValueError, build.uart_replay)
        with other_result("report.md", b"| 30 | 0 | 30 | 27 |", b"| 30 | 1 | 29 | 27 |"):
            self.assertRaises(ValueError, build.timing_sweep)

    def test_the_contest_figures_are_the_result_files(self):
        path = ROOT / "verification/records/classifier-contest/artifacts" / build.CONTEST / "contest_summary.json"
        total = json.loads(READ_TEXT(path, encoding="utf-8"))["dataset"]["total_traces"]
        self.assertIn(f"on {total:,} recordings", self.page())

    def test_the_demo_plays_the_recorded_run(self):
        self.assertEqual(build.demo_problems(), [])
        with damaged(f"site/{build.DEMO_LOG}"):
            self.assertTrue(build.demo_problems())
        with altered("main.js", 'const DEFAULT_LOG = "recorded/follow-sim.jsonl";', 'const DEFAULT_LOG = "sample/handmade-log.json";'):
            self.assertTrue(build.demo_problems())

    def test_the_demo_record_must_list_the_saved_run(self):
        with altered(f"{build.DEMO_LINK}.md", f"artifacts/{build.DEMO}/run.jsonl", "artifacts/other/run.jsonl"):
            self.assertTrue(build.demo_problems())

    def test_the_demo_links_to_a_live_record(self):
        with mock.patch.object(sys, "path", [str(ROOT / "verification"), *sys.path]):
            import check_docs_records

        # A re-export can leave the log byte-identical while replacing its evidence.
        demo = ("fpga-follow-demo", build.DEMO_LINK)
        records, superseded = check_docs_records.load_records(build.RECORDS, {demo})
        self.assertIn(demo, records)
        self.assertNotIn(demo, superseded)
        with altered("site/index.html", f"/{build.DEMO_LINK}.md", "/old.md"):
            self.assertTrue(build.demo_problems())


if __name__ == "__main__":
    unittest.main()
