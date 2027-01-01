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


class HomePageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        measured = build.explorer.regrade(ROOT / "site/sample/icepi.json")
        records = build.check_recognition(ROOT / "site/sample/recognition.json")
        _, catalog = build.explorer.render(build.PROTOCOLS, build.REPO, measured)
        cls.page = staticmethod(lambda: build.page(measured, records, catalog))

    def test_template_holds_no_result_figure(self):
        template = READ_TEXT(ROOT / "site" / "home" / "template.html", encoding="utf-8")
        for figure in ("1,400", "2.2 %", "3.3 %", "1 % ", "21 of 140", "400 to", "400 ns", "480 ns", "December"):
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

    def test_the_contest_figures_are_the_result_files(self):
        path = ROOT / "verification/records/classifier-contest/artifacts" / build.CONTEST / "contest_summary.json"
        total = json.loads(READ_TEXT(path, encoding="utf-8"))["dataset"]["total_traces"]
        self.assertIn(f"on {total:,} recordings", self.page())

    def test_the_demo_plays_the_recorded_run(self):
        self.assertEqual(build.demo_problems(), [])
        with altered("main.js", 'const DEFAULT_LOG = "recorded/follow-sim.jsonl";', 'const DEFAULT_LOG = "sample/handmade-log.json";'):
            self.assertTrue(build.demo_problems())


if __name__ == "__main__":
    unittest.main()
