#!/usr/bin/env python3
"""Unit tests for `scripts/render_classifier_contest.py` (issue #869, epic #862).

Covers:
  1. Pre-registered contest decision rules (`contest_protocol.json`):
     - `<= 1%` wrong-name threshold across all 1,400 test traces (`<= 14 / 1400`),
       including boundary (`14` qualifies, `15` fails).
     - Anti-`AlwaysUnknown` known-protocol recognition floor (`>= 500 / 1000`
       and `>= 1` correct trace on each of the five target protocols).
     - Shared-correct intersection (`S_both`) pooled median recognition time in
       `µs`, preventing easy-trace selection bias.
     - `10%` simplicity tie-break favouring `classify_rules.asm` (including exact
       `10.0%` boundary `90.0 µs` vs `100.0 µs`), and `classify_learned.asm` win
       when strictly more than `10%` faster (`< 0.90 * median_rules_us`).
     - Sole-qualifier and neither-qualifies dispositions (never relaxing `1%`).
  2. Deterministic Markdown + self-contained SVG chart generation (`--write`)
     and drift detection (`--check`), including count-only (no `%`) formatting
     for `can` and `ws2812` in companion real-capture tables.
  3. Live repository `--check` verification once a `classifier-contest` record
     is present under `verification/records/classifier-contest/`.

Standard library only.
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
VERIFICATION_DIR = REPO_ROOT / "verification"
for _p in (SCRIPTS_DIR, VERIFICATION_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import render_classifier_contest as rcc  # noqa: E402
from classifier import score, traces  # noqa: E402


def _load_committed_protocol() -> dict:
    path = REPO_ROOT / "verification" / "classifier" / "contest_protocol.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _synthetic_metrics(
    *,
    rules_wrong: int = 2,
    learned_wrong: int = 4,
    rules_known_correct: int = 760,
    learned_known_correct: int = 580,
    rules_per_proto: dict[str, int] | None = None,
    learned_per_proto: dict[str, int] | None = None,
    rules_inter_median_ns: float = 100_000.0,
    learned_inter_median_ns: float = 95_000.0,
    intersection_n: int = 520,
) -> dict:
    if rules_per_proto is None:
        rules_per_proto = {"uart": 120, "can": 120, "i2c": 195, "spi": 150, "ws2812": 175}
    if learned_per_proto is None:
        learned_per_proto = {"uart": 90, "can": 80, "i2c": 160, "spi": 110, "ws2812": 140}
    return {
        "total_traces": 1400,
        "known_traces": 1000,
        "unknown_traces": 400,
        "finalists": {
            "classify_rules": {
                "wrong_all_k": rules_wrong,
                "known_correct_k": rules_known_correct,
                "per_protocol_correct_k": dict(rules_per_proto),
                "unconditioned_median_ns": 110_000.0,
            },
            "classify_learned": {
                "wrong_all_k": learned_wrong,
                "known_correct_k": learned_known_correct,
                "per_protocol_correct_k": dict(learned_per_proto),
                "unconditioned_median_ns": 105_000.0,
            },
        },
        "intersection": {
            "n": intersection_n,
            "classify_rules_median_ns": rules_inter_median_ns,
            "classify_learned_median_ns": learned_inter_median_ns,
        },
    }


class ContestDecisionRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.protocol = _load_committed_protocol()

    def test_both_qualify_rules_faster_wins(self) -> None:
        metrics = _synthetic_metrics(
            rules_inter_median_ns=42_000.0,
            learned_inter_median_ns=115_000.0,
        )
        decision = rcc.evaluate_contest_decision(self.protocol, metrics)
        self.assertTrue(decision["qualifies"]["classify_rules"]["qualified"])
        self.assertTrue(decision["qualifies"]["classify_learned"]["qualified"])
        self.assertEqual(decision["winner"], "classify_rules")
        self.assertEqual(decision["loser"], "classify_learned")
        self.assertEqual(decision["outcome"], "rules_faster")

    def test_both_qualify_within_10pct_including_exact_boundary_favours_rules(self) -> None:
        # 7.5% faster -> within 10%, rules wins.
        m_close = _synthetic_metrics(
            rules_inter_median_ns=100_000.0,
            learned_inter_median_ns=92_500.0,
        )
        d_close = rcc.evaluate_contest_decision(self.protocol, m_close)
        self.assertEqual(d_close["winner"], "classify_rules")
        self.assertEqual(d_close["outcome"], "rules_within_10pct_tiebreak")

        # Exact 10.0% boundary (90.0 us vs 100.0 us): difference is AT MOST 10%
        # of rules median, so simplicity tie-break awards classify_rules.
        m_exact = _synthetic_metrics(
            rules_inter_median_ns=100_000.0,
            learned_inter_median_ns=90_000.0,
        )
        d_exact = rcc.evaluate_contest_decision(self.protocol, m_exact)
        self.assertEqual(d_exact["winner"], "classify_rules")
        self.assertEqual(d_exact["outcome"], "rules_within_10pct_tiebreak")

    def test_both_qualify_learned_strictly_more_than_10pct_faster_wins(self) -> None:
        metrics = _synthetic_metrics(
            rules_inter_median_ns=100_000.0,
            learned_inter_median_ns=89_980.0,
        )
        decision = rcc.evaluate_contest_decision(self.protocol, metrics)
        self.assertEqual(decision["winner"], "classify_learned")
        self.assertEqual(decision["loser"], "classify_rules")
        self.assertEqual(decision["outcome"], "learned_faster_by_more_than_10pct")

    def test_negative_controls_wrong_name_threshold_and_always_unknown_floor(self) -> None:
        # Boundary 14 / 1400 (1.00%) qualifies; 15 / 1400 (1.07%) fails!
        m_14 = _synthetic_metrics(rules_wrong=14, learned_wrong=15)
        d_14 = rcc.evaluate_contest_decision(self.protocol, m_14)
        self.assertTrue(d_14["qualifies"]["classify_rules"]["qualified"])
        self.assertFalse(d_14["qualifies"]["classify_learned"]["qualified"])
        self.assertEqual(d_14["winner"], "classify_rules")
        self.assertEqual(d_14["outcome"], "sole_qualifier")

        # AlwaysUnknown / < 50% known recognition (0 wrong names, 499 / 1000 known) MUST fail!
        m_au = _synthetic_metrics(
            rules_wrong=0,
            rules_known_correct=0,
            rules_per_proto={"uart": 0, "can": 0, "i2c": 0, "spi": 0, "ws2812": 0},
            learned_wrong=3,
            learned_known_correct=500,
        )
        d_au = rcc.evaluate_contest_decision(self.protocol, m_au)
        self.assertFalse(d_au["qualifies"]["classify_rules"]["qualified"])
        self.assertTrue(d_au["qualifies"]["classify_learned"]["qualified"])
        self.assertEqual(d_au["winner"], "classify_learned")
        self.assertEqual(d_au["outcome"], "sole_qualifier")

        # Missing one target protocol (0 correct on CAN despite >= 500 total) MUST fail!
        m_missing_proto = _synthetic_metrics(
            rules_wrong=0,
            rules_known_correct=600,
            rules_per_proto={"uart": 150, "can": 0, "i2c": 150, "spi": 150, "ws2812": 150},
            learned_wrong=20,
        )
        d_mp = rcc.evaluate_contest_decision(self.protocol, m_missing_proto)
        self.assertFalse(d_mp["qualifies"]["classify_rules"]["qualified"])
        self.assertFalse(d_mp["qualifies"]["classify_learned"]["qualified"])
        self.assertIsNone(d_mp["winner"])
        self.assertEqual(d_mp["outcome"], "neither_qualifies")


class IntersectionAndRenderTests(unittest.TestCase):
    def _make_mini_traces_and_results(self):
        """Construct a 12-trace mini dataset demonstrating why `S_both`
        eliminates easy-trace selection bias."""
        protocol = copy.deepcopy(_load_committed_protocol())
        protocol["dataset"]["total_traces"] = 12
        protocol["dataset"]["known_traces"] = 10
        protocol["dataset"]["unknown_traces"] = 2
        protocol["dataset"]["traces_per_known_protocol"] = 2
        protocol["qualification"]["wrong_name_denominator_count"] = 12
        protocol["qualification"]["max_wrong_name_count"] = 0
        protocol["qualification"]["known_recognition_denominator_count"] = 10
        protocol["qualification"]["min_known_correct_count"] = 5

        trace_list: list[traces.Trace] = []
        rules_res: list[score.Result] = []
        learned_res: list[score.Result] = []

        # 5 fast traces (first edge at 1,000 ns): rules commits at 5,000 ns (+4 us),
        # learned commits at 6,000 ns (+5 us). Both get all 5 right.
        for idx, proto in enumerate(traces.KNOWN):
            tid = f"mini-fast-{proto}-{idx}"
            tr = traces.make_trace(
                tid,
                proto,
                [(1, [(1_000, 0), (2_000, 1)])],
                duration_ns=1_000_000,
                bit_time_ns=1_000.0,
            )
            trace_list.append(tr)
            rules_res.append(score.Result(tid, proto, 5_000))
            learned_res.append(score.Result(tid, proto, 6_000))

        # 5 slow traces (first edge at 1,000 ns): rules names all 5 at 501,000 ns (+500 us),
        # while learned answers "unknown" on all 5!
        # Unconditioned median: rules = (4 + 500)/2 = 252.0 us, learned = 5.0 us!
        # Shared-correct intersection S_both (the 5 fast traces): rules = 4.0 us < learned = 5.0 us!
        for idx, proto in enumerate(traces.KNOWN):
            tid = f"mini-slow-{proto}-{idx}"
            tr = traces.make_trace(
                tid,
                proto,
                [(1, [(1_000, 0), (100_000, 1)])],
                duration_ns=1_000_000,
                bit_time_ns=50_000.0,
            )
            trace_list.append(tr)
            rules_res.append(score.Result(tid, proto, 501_000))
            learned_res.append(score.Result(tid, "unknown", 600_000))

        # 2 unknown traces: both correctly abstain ("unknown" / None).
        for idx in range(2):
            tid = f"mini-unk-{idx}"
            tr = traces.make_trace(
                tid,
                "unknown",
                [(1, [(1_000, 0), (3_000, 1)])],
                duration_ns=1_000_000,
            )
            trace_list.append(tr)
            rules_res.append(score.Result(tid, "unknown", 50_000))
            learned_res.append(score.Result(tid, None, None))

        return protocol, trace_list, rules_res, learned_res

    def test_intersection_eliminates_selection_bias_and_renders_cleanly(self) -> None:
        protocol, trace_list, rules_res, learned_res = self._make_mini_traces_and_results()
        summary = rcc.build_contest_summary(
            protocol=protocol,
            trace_set=trace_list,
            rules_results=rules_res,
            learned_results=learned_res,
            pre_registration_commit="541c344de7cd50e0d3700ea9e1aa69b31f13b0fc",
            rtl_metadata={
                "passive_bus_violations": 0,
                "cross_engine_parity_checked": True,
                "negative_controls_passed": True,
                "rules_exact_host_matches": len(trace_list),
                "learned_exact_host_matches": len(trace_list),
            },
            companion_real_captures={
                "source_issue": 878,
                "sigrok_dumps_commit": "0ad13477abc959d37fc9a5acbd23901c371c9c76",
                "set_sha256": "f40e4c9f2b24a12531669c1986483275726c12034ae84b7c9b9d0e4ad8b269aa",
                "total_traces": 76,
                "known_traces": 65,
                "unknown_traces": 11,
                "count_only_labels": ["can", "ws2812"],
                "per_label_counts": {
                    "uart": 20, "can": 6, "i2c": 31, "spi": 7, "ws2812": 1, "unknown": 11
                },
                "finalists": {
                    "classify_rules": {
                        "wrong_all_k": 0,
                        "known_correct_k": 55,
                        "known_unknown_k": 10,
                        "unknown_false_id_k": 0,
                        "unconditioned_median_us": 24.5,
                        "per_protocol": {
                            "uart": {"correct": 16, "unknown": 4, "wrong": 0, "n": 20},
                            "can": {"correct": 5, "unknown": 1, "wrong": 0, "n": 6},
                            "i2c": {"correct": 28, "unknown": 3, "wrong": 0, "n": 31},
                            "spi": {"correct": 5, "unknown": 2, "wrong": 0, "n": 7},
                            "ws2812": {"correct": 1, "unknown": 0, "wrong": 0, "n": 1},
                        },
                    },
                    "classify_learned": {
                        "wrong_all_k": 1,
                        "known_correct_k": 40,
                        "known_unknown_k": 25,
                        "unknown_false_id_k": 1,
                        "unconditioned_median_us": 85.0,
                        "per_protocol": {
                            "uart": {"correct": 12, "unknown": 8, "wrong": 0, "n": 20},
                            "can": {"correct": 3, "unknown": 3, "wrong": 0, "n": 6},
                            "i2c": {"correct": 20, "unknown": 11, "wrong": 0, "n": 31},
                            "spi": {"correct": 4, "unknown": 3, "wrong": 0, "n": 7},
                            "ws2812": {"correct": 1, "unknown": 0, "wrong": 0, "n": 1},
                        },
                    },
                },
                "intersection_n": 38,
                "rules_intersection_median_us": 22.0,
                "learned_intersection_median_us": 80.0,
                "agrees_with_primary_winner": True,
            },
        )

        # Unconditioned median has learned (5.0 us) < rules (252.0 us),
        # but shared-correct intersection S_both (n = 5) has rules (4.0 us) < learned (5.0 us)!
        self.assertAlmostEqual(
            summary["finalists"]["classify_rules"]["recognition_times"]["all_known_unconditioned"]["median_us"],
            252.0,
        )
        self.assertAlmostEqual(
            summary["finalists"]["classify_learned"]["recognition_times"]["all_known_unconditioned"]["median_us"],
            5.0,
        )
        self.assertEqual(summary["shared_correct_intersection"]["trace_count"], 5)
        self.assertAlmostEqual(
            summary["shared_correct_intersection"]["classify_rules"]["median_us"],
            4.0,
        )
        self.assertAlmostEqual(
            summary["shared_correct_intersection"]["classify_learned"]["median_us"],
            5.0,
        )
        self.assertEqual(summary["decision"]["winner"], "classify_rules")
        self.assertEqual(summary["decision"]["outcome"], "rules_faster")

        # Render SVG + Markdown into a temporary directory and test `--write` / `--check`.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rec_id = "20261225-120000-deadbee"
            rec_dir = root / "verification" / "records" / "classifier-contest"
            (rec_dir / "records").mkdir(parents=True)
            art_dir = rec_dir / "artifacts" / rec_id
            art_dir.mkdir(parents=True)
            summary_path = art_dir / "contest_summary.json"
            summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            (rec_dir / "records" / f"{rec_id}.md").write_text(
                f'<!-- record-meta\n{{"record_id": "{rec_id}", "experiment": "classifier-contest", "supersedes": null}}\n-->\n',
                encoding="utf-8",
            )

            out_md = root / "docs" / "submission" / "classifier-contest.md"
            out_svg = root / "docs" / "submission" / "classifier-accuracy-vs-time.svg"

            rc_write = rcc.main([
                "--records-dir", str(rec_dir),
                "--out-md", str(out_md),
                "--out-svg", str(out_svg),
                "--write",
            ])
            self.assertEqual(rc_write, 0)
            self.assertTrue(out_md.is_file())
            self.assertTrue(out_svg.is_file())

            # Validate SVG XML, legend, both series, and zero scripts/external assets.
            svg_text = out_svg.read_text(encoding="utf-8")
            svg_root = ET.fromstring(svg_text)
            self.assertTrue(svg_root.tag.endswith("svg"))
            self.assertIn("classify_rules.asm", svg_text)
            self.assertIn("classify_learned.asm", svg_text)
            self.assertNotIn("<script", svg_text.lower())
            self.assertNotIn("https://", svg_text)

            # Validate Markdown content, including both finalists and count-only CAN/WS2812 real-capture rows.
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("classify_rules.asm", md_text)
            self.assertIn("classify_learned.asm", md_text)
            self.assertIn(rec_id, md_text)
            self.assertIn("classifier-accuracy-vs-time.svg", md_text)
            for line in md_text.splitlines():
                if line.startswith("| `can` (count only)") or line.startswith("| `ws2812` (count only)"):
                    self.assertNotIn("%", line, f"count-only real-capture row carried percentage: {line}")

            # `--check` passes on fresh output and fails when perturbed (negative control).
            rc_check_ok = rcc.main([
                "--records-dir", str(rec_dir),
                "--out-md", str(out_md),
                "--out-svg", str(out_svg),
                "--check",
            ])
            self.assertEqual(rc_check_ok, 0)

            out_md.write_text(md_text + "\n<!-- drift -->\n", encoding="utf-8")
            rc_check_bad = rcc.main([
                "--records-dir", str(rec_dir),
                "--out-md", str(out_md),
                "--out-svg", str(out_svg),
                "--check",
            ])
            self.assertEqual(rc_check_bad, 1)

    def test_live_repo_outputs_match_when_record_present(self) -> None:
        rec_dir = REPO_ROOT / "verification" / "records" / "classifier-contest" / "records"
        if not rec_dir.is_dir() or not list(rec_dir.glob("*.md")):
            return
        self.assertEqual(rcc.main(["--check"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
