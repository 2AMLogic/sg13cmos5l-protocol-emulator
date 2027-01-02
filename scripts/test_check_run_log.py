#!/usr/bin/env python3
"""Unit tests for the unified run-log format, exporters, trimmer, and checker (#896).

Standard library only; wired into `scripts/lint-manifest.txt` (`npm run lint`).
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import check_run_log  # noqa: E402
import run_log  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402


SAMPLE_LOG_PATH = REPO_ROOT / "docs" / "data" / "run_log_sample.jsonl"


@dataclass
class _StubRleRecord:
    """Duck-typed match for `fpga/icepi_zero/run_icepi_zero.py`'s `RleRecord`."""

    run_cycles: int
    uio_oe: int
    uio_out: int
    uo_out: int

    @property
    def resolved_uio(self) -> int:
        return (self.uio_out & self.uio_oe) | (~self.uio_oe & 0xFF)


@dataclass(frozen=True)
class _StubPinEvent:
    """Duck-typed match for `scripts/run_digital_twin_hil.py`'s `PinEvent`."""

    phase_edge: int
    ui_in: int
    uo_out: int
    uio_bin: int
    uio_oe: int = 0
    uio_out: int = 0

    @property
    def t_ns(self) -> float:
        return self.phase_edge * 20.0


def _standard_lanes() -> list[dict[str, object]]:
    return [
        {
            "id": "a_to_b_0",
            "direction": "a_to_b",
            "idle_level": 1,
            "description": "Board A -> Board B primary stimulus lane",
        },
        {
            "id": "b_to_a_0",
            "direction": "b_to_a",
            "idle_level": 1,
            "description": "Board B -> Board A reply lane",
        },
        {
            "id": "sw_marker",
            "direction": "marker",
            "idle_level": 0,
            "description": "Board A protocol-switch pulse to logic analyser only",
        },
        {
            "id": "b_status_0",
            "direction": "status",
            "idle_level": 0,
            "description": "Board B status output pin",
        },
    ]


def _build_known_answer_fixture(*, include_summaries: bool = True) -> list[dict[str, object]]:
    """Build a six-window fixture with exact hand-calculated demo times."""
    b = run_log.RunLogBuilder(
        source_kind="simulation",
        seed=896001,
        git_commit="7a106c475",
        date_utc="2026-12-24T08:55:00Z",
        lanes=_standard_lanes(),
        clock_hz=50_000_000,
        notes="Known-answer verification fixture for check_run_log.py",
    )

    # Window 0: Cold start into UART (round_trip).
    # Switch logged at 1000, marker at 1000, stray B->A edge at 1100 (ignored for start),
    # first A->B stimulus edge at 1500 -> reference t0 = 1500.
    b.add_protocol_switch(1000, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
    b.add_marker_pulse(1000, slot=0, lane="sw_marker")
    b.add_wire_edge(1000, lane="sw_marker", level=1)
    b.add_wire_edge(1040, lane="sw_marker", level=0)
    b.add_wire_edge(1100, lane="b_to_a_0", level=0)
    b.add_wire_edge(1140, lane="b_to_a_0", level=1)
    b.add_wire_edge(1500, lane="a_to_b_0", level=0)  # first_edge_t_ns = 1500
    b.add_wire_edge(2500, lane="a_to_b_0", level=1)
    b.add_classifier_score(3000, scores={"uart": 0.72, "can_2a": 0.15}, candidate="uart", engine=1)
    b.add_classifier_score(4200, scores={"uart": 0.98, "can_2a": 0.04}, candidate="uart", engine=1)
    b.add_status_accepted(4500, protocol="uart")  # acceptance_ns = 4500 - 1500 = 3000
    b.add_engine_load(4520, board="b", engine=2, phase="start", protocol="uart", word_count=128, pm_crc=0x1A2B)
    b.add_engine_load(5200, board="b", engine=2, phase="end", protocol="uart", word_count=128, pm_crc="0x1a2b")
    b.add_byte_transfer(5500, board="a", direction="tx", protocol="uart", data=[0x5A])
    # First reply is wrong -> must NOT freeze conversation_ns!
    b.add_round_trip(
        6000,
        protocol="uart",
        sent_bytes=[0x5A],
        reply_bytes=[0x00],
        verdict="wrong_reply",
        sent_t_ns=5500,
    )
    b.add_byte_transfer(6800, board="a", direction="tx", protocol="uart", data=[0xA5])
    b.add_wire_edge(7100, lane="b_to_a_0", level=0)
    b.add_wire_edge(7400, lane="b_to_a_0", level=1)
    b.add_byte_transfer(7500, board="b", direction="tx", protocol="uart", data=[0x5A], observed_by="sim_internal")
    b.add_round_trip(
        7500,
        protocol="uart",
        sent_bytes=[0xA5],
        reply_bytes=[0x5A],
        verdict="ok",
        sent_t_ns=6800,
    )  # conversation_ns = 7500 - 1500 = 6000

    # Window 1: Silence slot. Silence is NOT a rejection (#886); B retains "uart".
    b.add_protocol_switch(10_000, slot=1, slot_kind="silence", protocol=None, interaction="none")
    b.add_marker_pulse(10_000, slot=1, lane="sw_marker")

    # Window 2: Switch from retained "uart" -> "can_2a" (round_trip).
    b.add_protocol_switch(20_000, slot=2, slot_kind="protocol", protocol="can_2a", interaction="round_trip")
    b.add_marker_pulse(20_000, slot=2, lane="sw_marker")
    b.add_engine_load(20_040, board="a", engine=2, phase="start", protocol="can_2a", word_count=200)
    b.add_engine_load(20_360, board="a", engine=2, phase="end", protocol="can_2a", word_count=200)
    b.add_wire_edge(20_400, lane="a_to_b_0", level=0)  # first_edge_t_ns = 20_400
    b.add_wire_edge(20_600, lane="a_to_b_0", level=1)
    b.add_status_rejected(21_000, rejected_protocol="uart")  # rejection_ns = 21_000 - 20_400 = 600
    b.add_status_accepted(24_400, protocol="can_2a")  # acceptance_ns = 24_400 - 20_400 = 4000
    b.add_engine_load(24_420, board="b", engine=2, phase="start", protocol="can_2a", word_count=200)
    b.add_engine_load(25_500, board="b", engine=2, phase="end", protocol="can_2a", word_count=200)
    b.add_wire_edge(27_000, lane="b_to_a_0", level=0)
    b.add_wire_edge(28_000, lane="b_to_a_0", level=1)
    b.add_round_trip(
        28_900,
        protocol="can_2a",
        sent_bytes=[0x12, 0x34],
        reply_bytes=[0xED, 0xCB],
        verdict="ok",
        sent_t_ns=26_000,
    )  # conversation_ns = 28_900 - 20_400 = 8500

    # Window 3: Switch from "can_2a" -> one-way "ws2812" (no scores, no engine_load).
    b.add_protocol_switch(40_000, slot=3, slot_kind="protocol", protocol="ws2812", interaction="one_way")
    b.add_wire_edge(40_200, lane="a_to_b_0", level=1)  # first_edge_t_ns = 40_200
    b.add_wire_edge(40_600, lane="a_to_b_0", level=0)
    b.add_status_rejected(40_700)  # rejection_ns = 40_700 - 40_200 = 500
    b.add_status_accepted(43_200, protocol="ws2812")  # acceptance_ns = 43_200 - 40_200 = 3000
    b.add_one_way_decode(46_000, protocol="ws2812", decoded_bytes=[0x00, 0xFF, 0x80], verdict="ok")
    # conversation_ns must be None (missing: one_way_protocol), NEVER 0!

    # Window 4: Noise slot. B legitimately rejects "ws2812", then wrongly names "spi_mode0".
    b.add_protocol_switch(60_000, slot=4, slot_kind="noise", protocol=None, interaction="none")
    b.add_wire_edge(60_100, lane="a_to_b_0", level=1)  # first_edge_t_ns = 60_100
    b.add_wire_edge(60_180, lane="a_to_b_0", level=0)
    b.add_status_rejected(60_900)  # rejection_ns = 60_900 - 60_100 = 800
    b.add_status_accepted(62_000, protocol="spi_mode0")  # wrong name during noise!

    # Window 5: Switch from wrongly-held "spi_mode0" -> "i2c_fast" (missed switch + timeout).
    b.add_protocol_switch(70_000, slot=5, slot_kind="protocol", protocol="i2c_fast", interaction="round_trip")
    b.add_wire_edge(70_500, lane="a_to_b_0", level=0)  # first_edge_t_ns = 70_500
    b.add_wire_edge(71_200, lane="a_to_b_0", level=1)
    b.add_round_trip(
        75_000,
        protocol="i2c_fast",
        sent_bytes=[0x50, 0xB4],
        reply_bytes=None,
        verdict="timeout",
        sent_t_ns=70_500,
    )

    return b.build_records(include_summaries=include_summaries)


class CheckRunLogTests(unittest.TestCase):
    def test_known_answer_three_times_and_missing_counts(self) -> None:
        records = _build_known_answer_fixture(include_summaries=True)
        res = check_run_log.check_log(records, publish=True)
        self.assertTrue(res.ok, msg=f"unexpected errors: {res.errors}")
        self.assertEqual(len(res.windows), 6)

        w0, w1, w2, w3, w4, w5 = res.windows

        # Window 0: cold-start UART
        self.assertEqual(w0.first_edge_t_ns, 1500)
        self.assertIsNone(w0.rejection_ns)
        self.assertEqual(w0.rejection_missing_reason, "no_prior_protocol")
        self.assertEqual(w0.acceptance_ns, 3000)
        self.assertEqual(w0.conversation_ns, 6000)
        self.assertEqual(w0.round_trips_ok, 1)
        self.assertEqual(w0.round_trips_failed, 1)
        self.assertFalse(w0.missed_switch)

        # Window 1: silence
        self.assertIsNone(w1.first_edge_t_ns)
        self.assertIsNone(w1.rejection_ns)
        self.assertIsNone(w1.acceptance_ns)
        self.assertIsNone(w1.conversation_ns)

        # Window 2: UART -> CAN 2.0A across silence
        self.assertEqual(w2.first_edge_t_ns, 20_400)
        self.assertEqual(w2.rejection_ns, 600)
        self.assertEqual(w2.acceptance_ns, 4000)
        self.assertEqual(w2.conversation_ns, 8500)
        self.assertFalse(w2.missed_switch)

        # Window 3: CAN 2.0A -> one-way WS2812
        self.assertEqual(w3.first_edge_t_ns, 40_200)
        self.assertEqual(w3.rejection_ns, 500)
        self.assertEqual(w3.acceptance_ns, 3000)
        self.assertIsNone(w3.conversation_ns)
        self.assertEqual(w3.conversation_missing_reason, "one_way_protocol")
        self.assertEqual(w3.one_way_decodes_ok, 1)

        # Window 4: Noise slot with legitimate rejection + wrong protocol name
        self.assertEqual(w4.first_edge_t_ns, 60_100)
        self.assertEqual(w4.rejection_ns, 800)
        self.assertIsNone(w4.acceptance_ns)
        self.assertIsNone(w4.conversation_ns)
        self.assertEqual(w4.wrong_name_count, 1)

        # Window 5: Missed switch to I2C
        self.assertEqual(w5.first_edge_t_ns, 70_500)
        self.assertIsNone(w5.rejection_ns)
        self.assertEqual(w5.rejection_missing_reason, "missed_rejection")
        self.assertIsNone(w5.acceptance_ns)
        self.assertIsNone(w5.conversation_ns)
        self.assertTrue(w5.missed_switch)
        self.assertEqual(w5.round_trips_failed, 1)

        # Run-wide counts: missing times are never zero, always counted
        s = res.summary
        self.assertEqual(s.window_count, 6)
        self.assertEqual(s.protocol_window_count, 4)
        self.assertEqual(s.silence_window_count, 1)
        self.assertEqual(s.noise_window_count, 1)
        self.assertEqual(s.missing_rejection_count, 3)  # w0, w1, w5
        self.assertEqual(s.missing_acceptance_count, 3)  # w1, w4, w5
        self.assertEqual(s.missing_conversation_count, 4)  # w1, w3, w4, w5
        self.assertEqual(s.wrong_name_count, 1)
        self.assertEqual(s.missed_switch_count, 1)
        self.assertEqual(s.false_rejection_count, 0)
        self.assertEqual(s.round_trips_ok, 2)
        self.assertEqual(s.round_trips_failed, 2)
        self.assertEqual(s.one_way_decodes_ok, 1)

    def test_false_rejections_counted_in_steady_traffic_and_silence(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="fpga_hardware",
            seed=42,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:00:00Z",
            lanes=_standard_lanes(),
        )
        b.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        b.add_wire_edge(100, lane="a_to_b_0", level=0, observed_by="wire")
        b.add_status_accepted(500, protocol="uart", observed_by="board_b_pins")
        # False rejection #1 during steady UART traffic after B already accepted UART
        b.add_status_rejected(900, observed_by="board_b_pins")
        b.add_status_accepted(1400, protocol="uart", observed_by="board_b_pins")
        # Window 1: Silence — dropping UART during silence is false rejection #2 (#886)
        b.add_protocol_switch(2000, slot=1, slot_kind="silence", protocol=None, interaction="none")
        b.add_status_rejected(2500, observed_by="board_b_pins")

        res = check_run_log.check_log(b.build_records(include_summaries=True), publish=True)
        self.assertTrue(res.ok, msg=f"unexpected errors: {res.errors}")
        self.assertEqual(res.windows[0].false_rejection_count, 1)
        self.assertEqual(res.windows[1].false_rejection_count, 1)
        self.assertEqual(res.summary.false_rejection_count, 2)

    def test_trimming_preserves_exact_times_and_non_edge_events(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=777,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:05:00Z",
            lanes=_standard_lanes(),
        )
        # Window 0: precede first stimulus edge with marker + B->A edges to stress max_edges_per_window=1!
        b.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        b.add_wire_edge(10, lane="sw_marker", level=1)
        b.add_wire_edge(20, lane="b_to_a_0", level=0)
        b.add_wire_edge(100, lane="a_to_b_0", level=0)  # pinned anchor stimulus edge
        lvl = 0
        for step in range(1, 600):
            lvl ^= 1
            b.add_wire_edge(100 + step * 20, lane="a_to_b_0", level=lvl)
        b.add_status_accepted(2500, protocol="uart")
        b.add_round_trip(5000, protocol="uart", sent_bytes=[0x41], reply_bytes=[0x42], verdict="ok")

        # Window 1: switch to CAN with another 600 edges
        b.add_protocol_switch(20_000, slot=1, slot_kind="protocol", protocol="can_2a", interaction="round_trip")
        b.add_wire_edge(20_010, lane="b_to_a_0", level=1)
        b.add_wire_edge(20_300, lane="a_to_b_0", level=0)  # pinned anchor stimulus edge
        lvl = 0
        for step in range(1, 600):
            lvl ^= 1
            b.add_wire_edge(20_300 + step * 20, lane="a_to_b_0", level=lvl)
        b.add_status_rejected(21_100)
        b.add_status_accepted(24_300, protocol="can_2a")
        b.add_round_trip(27_300, protocol="can_2a", sent_bytes=[0x01], reply_bytes=[0xFE], verdict="ok")

        full_records = b.build_records(include_summaries=True)
        full_res = check_run_log.check_log(full_records, publish=True)
        self.assertTrue(full_res.ok, msg=full_res.errors)

        full_non_edges = [r for r in full_records if r["type"] not in ("wire_edge", "dropped_edge_span", "header")]
        full_edge_count = sum(1 for r in full_records if r["type"] == "wire_edge")

        # Trim moderately, then re-trim down to extreme max_edges_per_window=1
        trimmed_16 = run_log.trim_run_log(full_records, max_edges_per_window=16, tail_edges_per_window=4)
        self.assertTrue(trimmed_16[0].get("trimmed"))
        res_16 = check_run_log.check_log(trimmed_16, publish=True)
        self.assertTrue(res_16.ok, msg=res_16.errors)
        self.assertEqual(res_16.windows, full_res.windows)
        self.assertEqual(res_16.summary, full_res.summary)

        trimmed_1 = run_log.trim_run_log(trimmed_16, max_edges_per_window=1, tail_edges_per_window=0)
        res_1 = check_run_log.check_log(trimmed_1, publish=True)
        self.assertTrue(res_1.ok, msg=res_1.errors)
        self.assertEqual(res_1.windows, full_res.windows)
        self.assertEqual(res_1.summary, full_res.summary)

        # Every non-edge event survived intact, and kept + dropped == original edge count
        trimmed_non_edges = [r for r in trimmed_1 if r["type"] not in ("wire_edge", "dropped_edge_span", "header")]
        self.assertEqual(trimmed_non_edges, full_non_edges)
        kept_edges = sum(1 for r in trimmed_1 if r["type"] == "wire_edge")
        dropped_edges = sum(int(r["dropped_edges"]) for r in trimmed_1 if r["type"] == "dropped_edge_span")
        self.assertEqual(kept_edges + dropped_edges, full_edge_count)

        # Byte-budget trimming also converges below budget while keeping times identical
        full_bytes = len(run_log.format_jsonl(full_records).encode("utf-8"))
        budget = full_bytes // 4
        trimmed_budget = run_log.trim_run_log(full_records, max_bytes=budget)
        self.assertLessEqual(len(run_log.format_jsonl(trimmed_budget).encode("utf-8")), budget)
        res_budget = check_run_log.check_log(trimmed_budget, publish=True)
        self.assertTrue(res_budget.ok, msg=res_budget.errors)
        self.assertEqual(res_budget.windows, full_res.windows)

    def test_trimming_returns_independent_records(self) -> None:
        records = _build_known_answer_fixture()
        original = copy.deepcopy(records)
        trimmed = run_log.trim_run_log(records, max_edges_per_window=1)
        self.assertEqual(records, original)
        self.assertTrue(trimmed[0]["trimmed"])
        self.assertTrue(any(r["type"] == "dropped_edge_span" for r in trimmed))

        # A second pass keeps the header, standalone spans, anchors and non-edge events.
        retrimmed = run_log.trim_run_log(trimmed)
        self.assertEqual(retrimmed, trimmed)
        for record in retrimmed:
            record["edited"] = True
        self.assertFalse(any("edited" in record for record in trimmed))

    def test_trimming_exact_utf8_budget(self) -> None:
        records = _build_known_answer_fixture()
        records[0]["notes"] = "Δt in µs"
        expected = run_log.trim_run_log(records, max_edges_per_window=1)
        size = len(run_log.format_jsonl(expected).encode("utf-8"))
        self.assertEqual(run_log.trim_run_log(records, max_edges_per_window=1, max_bytes=size), expected)
        with self.assertRaises(run_log.RunLogFormatError) as err:
            run_log.trim_run_log(records, max_edges_per_window=1, max_bytes=size - 1)
        self.assertEqual(
            str(err.exception),
            f"non-droppable events and anchor edges require {size} B, exceeding max_bytes={size - 1}",
        )

    def test_trimming_measures_once_per_budgeted_attempt(self) -> None:
        records = _build_known_answer_fixture()
        with patch.object(run_log, "format_jsonl", wraps=run_log.format_jsonl) as serialize:
            run_log.trim_run_log(records)
            self.assertEqual(serialize.call_count, 0)
            run_log.trim_run_log(records, max_bytes=run_log.DEFAULT_BROWSER_MAX_BYTES)
            self.assertEqual(serialize.call_count, 1)
            serialize.reset_mock()
            with self.assertRaises(run_log.RunLogFormatError):
                run_log.trim_run_log(records, max_edges_per_window=4, max_bytes=0)
            self.assertEqual(serialize.call_count, 3)  # caps 4, 2, 1

    def test_builder_sorts_by_timestamp_alone_keeping_insertion_order_on_ties(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=896001,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:15:00Z",
            lanes=_standard_lanes(),
        )
        # A later event is buffered first; the switch and its first stimulus edge
        # share one timestamp and are inserted afterwards. A stable sort on the
        # captured timestamp must still emit switch -> edge -> later event.
        b.add_wire_edge(5000, lane="sw_marker", level=1)
        b.add_protocol_switch(2000, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        b.add_wire_edge(2000, lane="a_to_b_0", level=0)
        # Ties whose insertion order contradicts natural secondary keys (level,
        # lane, type): floats rounding to the same nanosecond with the high level
        # first, then at 5000 a marker-lane edge before an a_to_b edge and a pulse.
        b.add_wire_edge(1999.6, lane="b_to_a_0", level=1)
        b.add_wire_edge(2000.4, lane="b_to_a_0", level=0)
        b.add_wire_edge(5000, lane="a_to_b_0", level=1)
        b.add_marker_pulse(5000, slot=0, lane="sw_marker")

        records = b.build_records(include_summaries=True)
        self.assertEqual(
            [(r["type"], r["t_ns"], r.get("lane"), r.get("level")) for r in records[1:]],
            [
                ("protocol_switch", 2000, None, None),
                ("wire_edge", 2000, "a_to_b_0", 0),
                ("wire_edge", 2000, "b_to_a_0", 1),
                ("wire_edge", 2000, "b_to_a_0", 0),
                ("wire_edge", 5000, "sw_marker", 1),
                ("wire_edge", 5000, "a_to_b_0", 1),
                ("marker_pulse", 5000, "sw_marker", None),
                ("window_summary", 5000, None, None),
                ("run_summary", 5000, None, None),
            ],
        )
        res = check_run_log.check_log(records, publish=True)
        self.assertTrue(res.ok, msg=res.errors)
        self.assertEqual(res.windows[0].first_edge_t_ns, 2000)

    def test_engine_load_word_count_covers_the_whole_four_page_image(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=896001,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:15:00Z",
            lanes=_standard_lanes(),
        )
        load = b.add_engine_load(40, board="a", engine=2, phase="start", protocol="classifier", word_count=1024)
        records = b.build_records()
        self.assertEqual(records[1]["word_count"], 1024)
        res = check_run_log.check_log(records)
        self.assertTrue(res.ok, msg=f"unexpected errors: {res.errors}")

        with self.assertRaises(run_log.RunLogFormatError):
            b.add_engine_load(50, board="a", engine=2, phase="end", protocol="classifier", word_count=1025)
        load["word_count"] = 1025
        res = check_run_log.check_log([records[0], load])
        self.assertTrue(any("word_count must be 1..1024" in e for e in res.errors), msg=res.errors)

    def test_builder_sort_key_is_captured_at_insertion(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=896001,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:15:00Z",
            lanes=_standard_lanes(),
        )
        b.add_wire_edge(1000, lane="a_to_b_0", level=0)
        returned = b.add_wire_edge(3000, lane="a_to_b_0", level=1)
        b.add_wire_edge(5000, lane="a_to_b_0", level=0)
        returned["t_ns"] = 0  # mutating the returned dictionary must not move the record

        body = b.build_records()[1:]
        self.assertEqual([r["level"] for r in body], [0, 1, 0])
        self.assertEqual([r["t_ns"] for r in body], [1000, 0, 5000])

    def test_builder_drain_keeps_tie_order_live_records_and_empties_buffer(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=896001,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:15:00Z",
            lanes=_standard_lanes(),
        )
        later = b.add_wire_edge(5000, lane="a_to_b_0", level=1)
        first = b.add_wire_edge(2000, lane="b_to_a_0", level=1)
        second = b.add_wire_edge(2000, lane="a_to_b_0", level=0)
        first["t_ns"] = 9999  # order was captured at insertion; the edit must still be exported

        drained = b.drain_events()
        self.assertEqual([id(r) for r in drained], [id(first), id(second), id(later)])
        self.assertEqual(drained[0]["t_ns"], 9999)
        self.assertEqual(b.drain_events(), [])

        only = b.add_wire_edge(7000, lane="a_to_b_0", level=0)
        self.assertEqual(b.drain_events(), [only])

    def test_simulator_exporters_waveform_signal_rle_and_csv(self) -> None:
        # 1. Export from verification/reference_models/waveform.Signal
        sig_ab = Signal(1, name="uart_tx")
        sig_ab.add(250.4, 0)
        sig_ab.add(1250.2, 1)
        sig_ab.add(2250.0, 0)

        sig_ba = Signal(1, name="uart_rx_reply")
        sig_ba.add(4000.0, 0)
        sig_ba.add(5000.0, 1)

        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=1234,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:10:00Z",
        )
        b.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        added = b.add_waveform_signals(
            {"a_to_b_0": sig_ab, "b_to_a_0": sig_ba},
            lane_directions={"a_to_b_0": "a_to_b", "b_to_a_0": "b_to_a"},
            observed_by="sim_internal",
        )
        self.assertEqual(added, 5)
        b.add_status_accepted(2000, protocol="uart", observed_by="sim_internal")
        b.add_round_trip(5000, protocol="uart", sent_bytes=[0x55], reply_bytes=[0xAA], verdict="ok", observed_by="sim_internal")

        recs = b.build_records(include_summaries=True)
        res = check_run_log.check_log(recs, publish=True)
        self.assertTrue(res.ok, msg=res.errors)
        self.assertEqual(res.windows[0].first_edge_t_ns, 250)
        self.assertEqual(res.windows[0].acceptance_ns, 1750)
        self.assertEqual(res.windows[0].conversation_ns, 4750)

        # 2. Export from Icepi Zero RleRecord trace + Logic-Analyzer CSV
        rle = [
            _StubRleRecord(run_cycles=10, uio_oe=0x00, uio_out=0x00, uo_out=0x01),  # idle high on uo0
            _StubRleRecord(run_cycles=25, uio_oe=0x00, uio_out=0x00, uo_out=0x00),  # edge @ cycle 10 -> 200 ns
            _StubRleRecord(run_cycles=25, uio_oe=0x01, uio_out=0x00, uo_out=0x01),  # uo0->1, uio0->0 @ cycle 35 -> 700 ns
        ]
        b2 = run_log.RunLogBuilder(
            source_kind="fpga_hardware",
            seed=5678,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:12:00Z",
        )
        b2.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        rle_edges = b2.add_rle_trace(
            rle,
            pin_map={
                "a_to_b_0": ("uo", 0, "a_to_b"),
                "b_to_a_0": ("uio", 0, "b_to_a"),
            },
            clk_period_ns=20,
            observed_by="wire",
        )
        self.assertEqual(rle_edges, 3)

        csv_text = "t_ns,sw_marker\n0,0\n0,1\n40,0\n"
        csv_edges = b2.add_logic_analyzer_csv(
            csv_text,
            channel_map={"sw_marker": ("sw_marker", "marker")},
            observed_by="wire",
        )
        self.assertEqual(csv_edges, 2)
        b2.add_status_accepted(600, protocol="uart", observed_by="board_b_pins")
        res2 = check_run_log.check_log(b2.build_records(include_summaries=True), publish=True)
        self.assertTrue(res2.ok, msg=res2.errors)
        self.assertEqual(res2.windows[0].first_edge_t_ns, 200)
        self.assertEqual(res2.windows[0].acceptance_ns, 400)

        # 3. Export from Digital Twin HIL PinEvent trace
        pin_events = [
            _StubPinEvent(phase_edge=0, ui_in=0x02, uo_out=0x01, uio_bin=0xFF),
            _StubPinEvent(phase_edge=15, ui_in=0x00, uo_out=0x01, uio_bin=0xFF),  # ui[1] falls @ 300 ns
            _StubPinEvent(phase_edge=65, ui_in=0x02, uo_out=0x00, uio_bin=0xFF),  # ui[1]->1, uo[0]->0 @ 1300 ns
        ]
        b3 = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=9012,
            git_commit="7a106c475",
            date_utc="2026-12-24T09:15:00Z",
        )
        b3.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        pe_edges = b3.add_pin_events(
            pin_events,
            pin_map={"a_to_b_0": ("ui", 1, "a_to_b"), "b_to_a_0": ("uo", 0, "b_to_a")},
            observed_by="sim_internal",
        )
        self.assertEqual(pe_edges, 3)
        b3.add_status_accepted(900, protocol="uart", observed_by="sim_internal")
        res3 = check_run_log.check_log(b3.build_records(include_summaries=True), publish=True)
        self.assertTrue(res3.ok, msg=res3.errors)
        self.assertEqual(res3.windows[0].first_edge_t_ns, 300)
        self.assertEqual(res3.windows[0].acceptance_ns, 600)

    def test_pin_trace_exporters_edge_order_repeats_and_timing(self) -> None:
        def _sample(uo: int, **extra: object) -> SimpleNamespace:
            return SimpleNamespace(uo_out=uo, **extra)

        # Lane ids sort opposite to pin-map order, so only map order explains the result.
        pin_map = {"z_lane": ("uo", 1, "a_to_b"), "a_lane": ("uo", 0, "b_to_a")}
        cases = (
            (
                "add_rle_trace",
                [_sample(0, run_cycles=3), _sample(0, run_cycles=5), _sample(3, run_cycles=1)],
                111,
            ),
            ("add_pin_events", [_sample(0), _sample(0, phase_edge=3), _sample(3, phase_edge=8)], 111),
            (
                "add_pin_events",
                [_sample(0), _sample(0, t_ns=60.0), _sample(3, t_ns=160.0, phase_edge=8)],
                167,
            ),
        )
        for method, trace, expected_t_ns in cases:
            with self.subTest(method=method, expected_t_ns=expected_t_ns):
                b = run_log.RunLogBuilder(
                    source_kind="simulation",
                    seed=1,
                    git_commit="7a106c475",
                    date_utc="2026-12-30T00:00:00Z",
                )
                added = getattr(b, method)(trace, pin_map=pin_map, clk_period_ns=13, t_offset_ns=7)
                self.assertEqual(added, 2)
                edges = [r for r in b.build_records() if r["type"] == "wire_edge"]
                self.assertEqual(
                    [(r["t_ns"], r["lane"], r["level"]) for r in edges],
                    [(expected_t_ns, "z_lane", 1), (expected_t_ns, "a_lane", 1)],
                )

    def test_negative_controls_all_rejected(self) -> None:
        base = _build_known_answer_fixture(include_summaries=True)

        # 1. Claimed time measured from protocol_switch (1000) instead of first_edge (1500)
        bad_switch_origin = copy.deepcopy(base)
        win0_sum = next(r for r in bad_switch_origin if r["type"] == "window_summary" and r["slot"] == 0)
        win0_sum["acceptance_ns"] = 3500  # 4500 - 1000 instead of 4500 - 1500 = 3000
        res = check_run_log.check_log(bad_switch_origin)
        self.assertFalse(res.ok)
        self.assertTrue(any("acceptance_ns" in e for e in res.errors), msg=res.errors)

        # 2. Claimed 0 instead of null for a missing time (one-way WS2812 conversation_ns)
        bad_zero_for_missing = copy.deepcopy(base)
        win3_sum = next(r for r in bad_zero_for_missing if r["type"] == "window_summary" and r["slot"] == 3)
        win3_sum["conversation_ns"] = 0
        res = check_run_log.check_log(bad_zero_for_missing)
        self.assertFalse(res.ok)
        self.assertTrue(any("conversation_ns" in e for e in res.errors), msg=res.errors)

        # 3. Disagreement in run_summary count
        bad_run_sum = copy.deepcopy(base)
        run_sum = next(r for r in bad_run_sum if r["type"] == "run_summary")
        run_sum["missed_switch_count"] = 0
        res = check_run_log.check_log(bad_run_sum)
        self.assertFalse(res.ok)
        self.assertTrue(any("missed_switch_count" in e for e in res.errors), msg=res.errors)

        # 4. Missing or invalid source_kind, seed, git_commit, date_utc
        for field, bad_value in (
            ("source_kind", None),
            ("source_kind", "silicon"),
            ("seed", None),
            ("seed", True),  # bool must not pass as int!
            ("seed", -1),
            ("git_commit", ""),
            ("git_commit", "NOT_A_HEX_SHA"),
            ("date_utc", ""),
            ("date_utc", "2026-02-30T00:00:00Z"),
            ("date_utc", "2026-12-24 08:55:00"),
        ):
            mutated = copy.deepcopy(base)
            if bad_value is None:
                mutated[0].pop(field, None)
            else:
                mutated[0][field] = bad_value
            res = check_run_log.check_log(mutated)
            self.assertFalse(res.ok, msg=f"expected failure for header.{field}={bad_value!r}")
            self.assertTrue(any(field in e for e in res.errors), msg=res.errors)

        # 5. Unknown schema_version
        for bad_ver in (0, 2, "1", True):
            mutated = copy.deepcopy(base)
            mutated[0]["schema_version"] = bad_ver
            res = check_run_log.check_log(mutated)
            self.assertFalse(res.ok, msg=f"expected failure for schema_version={bad_ver!r}")
            self.assertTrue(any("schema_version" in e for e in res.errors), msg=res.errors)

        # 6. Out-of-order timestamps
        bad_order = copy.deepcopy(base)
        edge_indices = [i for i, r in enumerate(bad_order) if r["type"] == "wire_edge"]
        bad_order[edge_indices[3]]["t_ns"] = int(bad_order[edge_indices[2]]["t_ns"]) - 1
        res = check_run_log.check_log(bad_order)
        self.assertFalse(res.ok)
        self.assertTrue(any("out of order" in e or "t_ns" in e for e in res.errors), msg=res.errors)

        # 7. Publishing mode refuses "synthetic" while non-publishing mode accepts it
        synth = copy.deepcopy(base)
        synth[0]["source_kind"] = "synthetic"
        self.assertTrue(check_run_log.check_log(synth, publish=False).ok)
        pub_res = check_run_log.check_log(synth, publish=True)
        self.assertFalse(pub_res.ok)
        self.assertTrue(any("synthetic" in e for e in pub_res.errors), msg=pub_res.errors)

        # 8. Missing or unknown board on engine_load is rejected by checker
        load_idx = next(i for i, r in enumerate(base) if r["type"] == "engine_load")
        missing_board = copy.deepcopy(base)
        missing_board[load_idx].pop("board", None)
        res = check_run_log.check_log(missing_board)
        self.assertFalse(res.ok, msg="expected failure when engine_load omits board")
        self.assertTrue(any("engine_load" in e and "board" in e for e in res.errors), msg=res.errors)

        for bad_board in (None, "", "c", "A", "B", "board_a", 0, True):
            mutated = copy.deepcopy(base)
            mutated[load_idx]["board"] = bad_board
            res = check_run_log.check_log(mutated)
            self.assertFalse(res.ok, msg=f"expected failure for engine_load.board={bad_board!r}")
            self.assertTrue(any("engine_load" in e and "board" in e for e in res.errors), msg=res.errors)

    def test_board_a_and_board_b_same_engine_load_attribution(self) -> None:
        b = run_log.RunLogBuilder(
            source_kind="simulation",
            seed=896002,
            git_commit="7a106c475",
            date_utc="2026-12-24T15:30:00Z",
            lanes=_standard_lanes(),
        )
        # Missing or invalid board rejected by RunLogBuilder.add_engine_load
        with self.assertRaises(TypeError):
            b.add_engine_load(100, engine=2, phase="start", protocol="uart")  # type: ignore[call-arg]
        for bad_board in ("", "c", "A", "B", None, 2, True):
            with self.assertRaises(run_log.RunLogFormatError):
                b.add_engine_load(
                    100,
                    board=bad_board,  # type: ignore[arg-type]
                    engine=2,
                    phase="start",
                    protocol="uart",
                )

        # Window 0: Board A and Board B both load Engine 2 for UART (sequentially).
        b.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
        b.add_engine_load(40, board="a", engine=2, phase="start", protocol="uart", word_count=96, pm_crc=0x4E21)
        b.add_engine_load(280, board="a", engine=2, phase="end", protocol="uart", word_count=96, pm_crc=0x4E21)
        b.add_wire_edge(400, lane="a_to_b_0", level=0)
        b.add_wire_edge(1400, lane="a_to_b_0", level=1)
        b.add_wire_edge(2400, lane="a_to_b_0", level=0)
        b.add_status_accepted(3400, protocol="uart")
        b.add_engine_load(3440, board="b", engine=2, phase="start", protocol="uart", word_count=96, pm_crc=0x4E21)
        b.add_engine_load(4200, board="b", engine=2, phase="end", protocol="uart", word_count=96, pm_crc=0x4E21)
        b.add_round_trip(5400, protocol="uart", sent_bytes=[0x55], reply_bytes=[0xAA], verdict="ok", sent_t_ns=2400)

        # Window 1: Switch UART -> CAN 2.0A where Board A and Board B both reload Engine 2
        # (including overlapping timestamps across the two boards on Engine 2).
        b.add_protocol_switch(10_000, slot=1, slot_kind="protocol", protocol="can_2a", interaction="round_trip")
        b.add_engine_load(10_020, board="a", engine=2, phase="start", protocol="can_2a", word_count=188, pm_crc=0x9C04)
        b.add_wire_edge(10_500, lane="a_to_b_0", level=0)
        b.add_wire_edge(11_500, lane="a_to_b_0", level=1)
        b.add_status_rejected(11_600, rejected_protocol="uart")
        b.add_status_accepted(13_500, protocol="can_2a")
        b.add_engine_load(13_520, board="b", engine=2, phase="start", protocol="can_2a", word_count=188, pm_crc=0x9C04)
        b.add_engine_load(13_800, board="a", engine=2, phase="end", protocol="can_2a", word_count=188, pm_crc=0x9C04)
        b.add_engine_load(14_600, board="b", engine=2, phase="end", protocol="can_2a", word_count=188, pm_crc=0x9C04)
        b.add_round_trip(16_500, protocol="can_2a", sent_bytes=[0xCA], reply_bytes=[0x35], verdict="ok", sent_t_ns=14_800)

        serialized = run_log.format_jsonl(b.build_records(include_summaries=True))
        parsed = run_log.parse_jsonl(serialized)
        trimmed = run_log.trim_run_log(parsed, max_edges_per_window=1, tail_edges_per_window=0)
        res = check_run_log.check_log(trimmed, publish=True)
        self.assertTrue(res.ok, msg=f"unexpected checker errors: {res.errors}")

        loads = [
            (r["board"], r["engine"], r["phase"], r["protocol"], r["t_ns"])
            for r in trimmed
            if r["type"] == "engine_load"
        ]
        self.assertEqual(
            loads,
            [
                ("a", 2, "start", "uart", 40),
                ("a", 2, "end", "uart", 280),
                ("b", 2, "start", "uart", 3440),
                ("b", 2, "end", "uart", 4200),
                ("a", 2, "start", "can_2a", 10_020),
                ("b", 2, "start", "can_2a", 13_520),
                ("a", 2, "end", "can_2a", 13_800),
                ("b", 2, "end", "can_2a", 14_600),
            ],
        )
        loads_a = [(eng, phase, proto, t) for brd, eng, phase, proto, t in loads if brd == "a"]
        loads_b = [(eng, phase, proto, t) for brd, eng, phase, proto, t in loads if brd == "b"]
        self.assertEqual(
            loads_a,
            [
                (2, "start", "uart", 40),
                (2, "end", "uart", 280),
                (2, "start", "can_2a", 10_020),
                (2, "end", "can_2a", 13_800),
            ],
        )
        self.assertEqual(
            loads_b,
            [
                (2, "start", "uart", 3440),
                (2, "end", "uart", 4200),
                (2, "start", "can_2a", 13_520),
                (2, "end", "can_2a", 14_600),
            ],
        )

    def test_independent_handwritten_raw_jsonl_without_builder(self) -> None:
        raw_lines = [
            '{"type":"header","format":"2am-protocol-run-log","schema_version":1,'
            '"source_kind":"fpga_hardware","seed":99,"git_commit":"7a106c475",'
            '"date_utc":"2026-12-24T09:30:00Z","time_unit":"ns","origin_t_ns":0,'
            '"lanes":[{"id":"ab0","direction":"a_to_b","idle_level":1},'
            '{"id":"ba0","direction":"b_to_a","idle_level":1},'
            '{"id":"mk","direction":"marker","idle_level":0}]}',
            '{"type":"protocol_switch","t_ns":500,"observed_by":"board_a_log","slot":0,'
            '"slot_kind":"protocol","protocol":"uart","interaction":"round_trip"}',
            '{"type":"marker_pulse","t_ns":500,"observed_by":"wire","slot":0,"lane":"mk"}',
            '{"type":"wire_edge","t_ns":800,"observed_by":"wire","lane":"ab0","level":0}',
            '{"type":"status_accepted","t_ns":2800,"observed_by":"board_b_pins","protocol":"uart"}',
            '{"type":"round_trip","t_ns":4800,"observed_by":"board_a_log","protocol":"uart",'
            '"sent_bytes":[85],"reply_bytes":[170],"verdict":"ok"}',
            '{"type":"protocol_switch","t_ns":10000,"observed_by":"board_a_log","slot":1,'
            '"slot_kind":"protocol","protocol":"can_2a","interaction":"round_trip"}',
            '{"type":"engine_load","t_ns":10040,"observed_by":"sim_internal","board":"a",'
            '"engine":2,"phase":"start","protocol":"can_2a"}',
            '{"type":"engine_load","t_ns":10200,"observed_by":"sim_internal","board":"a",'
            '"engine":2,"phase":"end","protocol":"can_2a"}',
            '{"type":"wire_edge","t_ns":10250,"observed_by":"wire","lane":"ab0","level":0}',
            '{"type":"status_rejected","t_ns":10750,"observed_by":"board_b_pins"}',
            '{"type":"status_accepted","t_ns":13250,"observed_by":"board_b_pins","protocol":"can_2a"}',
            '{"type":"engine_load","t_ns":13300,"observed_by":"sim_internal","board":"b",'
            '"engine":2,"phase":"start","protocol":"can_2a"}',
            '{"type":"engine_load","t_ns":14100,"observed_by":"sim_internal","board":"b",'
            '"engine":2,"phase":"end","protocol":"can_2a"}',
            '{"type":"round_trip","t_ns":16250,"observed_by":"board_a_log","protocol":"can_2a",'
            '"sent_bytes":[1,2],"reply_bytes":[254,253],"verdict":"ok"}',
            '{"type":"window_summary","t_ns":16250,"slot":1,"slot_kind":"protocol","protocol":"can_2a",'
            '"first_edge_t_ns":10250,"rejection_ns":500,"acceptance_ns":3000,"conversation_ns":6000}',
        ]
        res = check_run_log.check_log("\n".join(raw_lines) + "\n", publish=True)
        self.assertTrue(res.ok, msg=res.errors)
        self.assertEqual(res.windows[0].first_edge_t_ns, 800)
        self.assertIsNone(res.windows[0].rejection_ns)
        self.assertEqual(res.windows[0].acceptance_ns, 2000)
        self.assertEqual(res.windows[0].conversation_ns, 4000)
        self.assertEqual(res.windows[1].first_edge_t_ns, 10_250)
        self.assertEqual(res.windows[1].rejection_ns, 500)
        self.assertEqual(res.windows[1].acceptance_ns, 3000)
        self.assertEqual(res.windows[1].conversation_ns, 6000)

    def test_streaming_helper_and_cli_exit_codes(self) -> None:
        records = _build_known_answer_fixture(include_summaries=True)
        buf = io.StringIO()
        for rec in records:
            run_log.stream_record(buf, rec)
        parsed = run_log.parse_jsonl(buf.getvalue())
        self.assertEqual(parsed, records)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "run.jsonl"
            trimmed_p = Path(tmp) / "run_trimmed.jsonl"
            run_log.write_run_log(p, records)
            out_json = io.StringIO()
            with contextlib.redirect_stdout(out_json):
                self.assertEqual(check_run_log.main([str(p), "--publish", "--format", "json"]), 0)
            parsed_report = json.loads(out_json.getvalue())
            self.assertTrue(parsed_report["ok"])

            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    run_log.main(["trim", str(p), "-o", str(trimmed_p), "--max-edges-per-window", "2"]),
                    0,
                )
                self.assertEqual(check_run_log.main([str(trimmed_p), "--publish"]), 0)

            records[0]["source_kind"] = "synthetic"
            run_log.write_run_log(p, records)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(check_run_log.main([str(p)]), 0)
                self.assertEqual(check_run_log.main([str(p), "--publish"]), 1)

    def test_committed_sample_log_valid_and_within_size_limit(self) -> None:
        self.assertTrue(SAMPLE_LOG_PATH.is_file(), msg=f"missing {SAMPLE_LOG_PATH}")
        raw_bytes = SAMPLE_LOG_PATH.read_bytes()
        self.assertLessEqual(
            len(raw_bytes),
            run_log.SAMPLE_MAX_BYTES,
            msg=f"sample log ({len(raw_bytes)} B) exceeds {run_log.SAMPLE_MAX_BYTES} B limit",
        )
        text = raw_bytes.decode("utf-8")
        res = check_run_log.check_log(text, publish=False, max_bytes=run_log.SAMPLE_MAX_BYTES)
        self.assertTrue(res.ok, msg=f"sample log failed check_run_log: {res.errors}")
        self.assertGreaterEqual(res.summary.window_count, 3)

        sample_records = run_log.parse_jsonl(text)
        sample_loads = [r for r in sample_records if r["type"] == "engine_load"]
        self.assertGreaterEqual(len(sample_loads), 4)
        for rec in sample_loads:
            self.assertIn(rec.get("board"), run_log.BOARDS)
        self.assertEqual({r["board"] for r in sample_loads if r["engine"] == 2}, {"a", "b"})

        # Exact three demo times across all four sample windows must remain unchanged.
        self.assertEqual(
            [
                (w.slot, w.first_edge_t_ns, w.rejection_ns, w.acceptance_ns, w.conversation_ns)
                for w in res.windows
            ],
            [
                (0, 400, None, 10_200, 35_200),
                (1, 50_600, 6_000, 91_400, 252_000),
                (2, None, None, None, None),
                (3, 343_100, 2_900, 18_000, None),
            ],
        )

        # If synthetic, publishing mode must refuse it; if simulation/fpga_hardware, publishing mode must pass.
        assert res.header is not None
        if res.header["source_kind"] == "synthetic":
            pub = check_run_log.check_log(text, publish=True)
            self.assertFalse(pub.ok)
        else:
            pub = check_run_log.check_log(text, publish=True)
            self.assertTrue(pub.ok, msg=pub.errors)


if __name__ == "__main__":
    unittest.main()
