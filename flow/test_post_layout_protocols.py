#!/usr/bin/env python3
"""Self-test for the post-layout protocol suite (issue #217), without a
routed run.

Two layers, both runnable on any host with Python 3 and bash:

1. `flow/post_layout_protocols.py` directly: protocol selection, the serial
   (corner, protocol) matrix, per-run grading (every way a run must fail:
   klt exit, annotation false or absent, a missing response, a missing or
   skipped test, a missing wrapper report, too few captures, an output
   transition at or after the observe point, zero pin delay, a timing
   control that did not run or did not fail, a time-unit measurement that
   is missing, does not cover its images, or lacks the events or figures it
   is recomputed from -- the UART TX drift of the committed and
   template-rendered images, issue #531 / #655, and the UART RX sample
   timing with its stretched-sender control frame, issue #655),
   per-corner aggregation (one failing protocol among passing corners fails
   the suite; a missing cell fails it), and the SRAM / pad limitation
   metadata. Plus inventory checks against the committed benches, wrappers
   and `flow/run-firmware-gate-level.sh`.

2. The *real* `flow/run-post-layout-sdf.sh` (and, for the published-report
   checks, `flow/run-post-layout-sdf-reset-offsets.sh`), copied into a
   temporary repo root with a fake `klt` (`KLT_BIN`) and a synthetic `--from`
   artifact set (netlist with one SRAM macro, two SDF corners, an SDC). The
   fake klt logs every invocation, writes a JUnit report carrying a hostname
   beside each request the way klt >= 0.9 does, and answers each (corner,
   testbench module) as a per-test plan says. Checked: the default core
   suite still runs `sdf_alignment` once per corner with the frozen request
   shape and never writes the protocol results; option validation; serial,
   corner-major dispatch; nonzero exit on each failure class while the rest
   of the matrix still runs; and, per run, the report the runner publishes
   has its `hostname` blanked with no other byte changed, next to a copy of
   the envelope whose `results_xml` digest is the published report's
   (#789) -- a run klt passed without a publishable report is fatal, a run
   klt failed without one does not stop the sweep.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 flow/test_post_layout_protocols.py
Exit codes: 0 all cases pass, 1 otherwise.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

FLOW = Path(__file__).resolve().parent
REPO = FLOW.parent
sys.path.insert(0, str(FLOW))

import post_layout_protocols as plp  # noqa: E402
import sram_output_delay  # noqa: E402

CORNERS = ("corner_a", "corner_b")
FROZEN_REQUEST = (
    REPO / "verification/records/post-layout-sdf-regression/artifacts/"
    "20261010-205119-af36071/request-nom_typ_1p20V_25C.json"
)


# ---------------------------------------------------------------------------
# Synthetic klt outputs
# ---------------------------------------------------------------------------


def good_envelope(protocol, annotated=True, status="pass"):
    spec = plp.PROTOCOLS[protocol]
    env = {"results_xml": None}
    if annotated is not None:
        env["sdf"] = {"annotated": annotated, "corner": "typ"}
    tests = [{"name": n, "status": "passed"} for n in spec["expected_tests"]]
    return {
        "schema_version": 1,
        "testbench": spec["testbench_module"],
        "status": status,
        "test_count": len(tests),
        "passed_count": len(tests),
        "failed_count": 0,
        "skipped_count": 0,
        "tests": tests,
        "environment": env,
    }


def good_tx_measurement(name="uart_tx_drift", stems=None):
    """A well-formed transmitter `measurements` entry (issue #531 / #655:
    the UART TX wrapper's time-unit bit-period / drift doc)."""
    stems = list(stems or plp.PROTOCOLS["uart_tx"]["required_measurements"][name]["images"])
    payloads = plp.PROTOCOLS["uart_tx"]["required_measurements"][name]["payloads"]

    def frame(i):
        return {
            "payload_hex": payloads[i], "decoded_hex": "0x5a", "stop_ok": True,
            "t_start_ps": 1000 + i, "edges_ps": [1000 + i, 9700 + i],
            "last_edge_bit_index": 9, "last_edge_ps": 9700 + i,
            "mean_bit_period_ps": 966.6666666666666, "drift_pct": 0.04,
            "model_drift_pct": 0.04,
        }

    return {
        "units": {"time": "ps", "drift": "percent_of_nominal_bit_period"},
        "clock_period_ps": 20000,
        "images": [
            {
                "image": stem, "cycles_per_bit": 50,
                "nominal_bit_period_ps": 1000, "nominal_baud": 1e6,
                "pin": "uo_out[0]", "frames": [frame(0), frame(1)],
                "negative_control": {
                    "scale": 1.025, "decoded": ["0x5a", "0xa5"],
                    "all_failed_check_frame": True,
                },
            }
            for stem in stems
        ],
    }


def good_rx_measurement(name="uart_rx_sample_timing", stems=None):
    """A well-formed receiver `measurements` entry (issue #655: the UART RX
    wrapper's time-unit sample-timing doc): two nominal frames and the
    1.025x re-timed-sender control per image, nine timestamped samples each."""
    required = plp.PROTOCOLS["uart_rx"]["required_measurements"][name]
    stems = list(stems or required["images"])

    def frame(label, payload, scale, control=False):
        period = 50 * 20000 * scale
        start = 1_000_003
        return {
            "label": label, "payload_hex": payload, "scale": scale,
            "received_hex": payload, "stop_read_high": True,
            "t_start_ps": start, "sender_bit_period_ps": period,
            "samples": [
                {"bit": k, "sample_ps": start + int((1.5 + k) * period) + 20_000,
                 "mark_ps": start + int((1.5 + k) * period) + 40_000 + 950,
                 "mark_edge_ps": start + int((1.5 + k) * period) + 40_000,
                 "mark_delay_ps": 950, "position_bits": 1.5 + k + 0.02,
                 "centre_offset_pct": 2.0, "inside_bit": True}
                for k in range(required["samples_per_frame"])
            ],
            "drift_ps": 0 if not control else -200_000,
            "drift_pct": 0.0 if not control else 19.5122,
            "schedule_drift_ps": 0 if not control else -200_000,
            "schedule_drift_pct": 0.0 if not control else 19.5122,
            "first_sample_offset_pct": 2.0, "within_bound": not control,
        }

    return {
        "units": {"time": "ps", "drift": "percent of the sender's bit period"},
        "clock_period_ps": 20000, "aligned": True, "rx_pin": "ui_in[1]",
        "sample_mark_pin": "uio_out[1]", "stimulus_seed": 655,
        "images": [
            {
                "image": stem, "cycles_per_bit": 50, "nominal_bit_period_ps": 1_000_000,
                "nominal_baud": 1e6, "rx_pin": "ui_in[1]", "sample_mark_pin": "uio_out[1]",
                "stimulus_edges_ps": [1_000_003, 2_000_003, 3_000_003],
                "stimulus_levels": [0, 1, 0],
                "sample_marks_ps": [frame(*f)["samples"][0]["mark_ps"] for f in required["frames"]],
                "frames": [
                    frame(*f, control=(f[2] != 1.0)) for f in required["frames"]
                ],
            }
            for stem in stems
        ],
    }


def good_measurement(name="uart_tx_drift", stems=None):
    """A well-formed `measurements` entry for the protocols that carry one,
    by the kind its requirement declares."""
    kind = plp.PROTOCOLS["uart_tx" if name.startswith("uart_tx") else "uart_rx"][
        "required_measurements"][name]["kind"]
    builder = {"tx_drift": good_tx_measurement, "rx_samples": good_rx_measurement}[kind]
    return builder(name, stems)


def good_report(protocol, max_delay=890, violations=0):
    spec = plp.PROTOCOLS[protocol]
    doc = {
        "schema": "pe.sdf_protocol_report/1",
        "protocol": protocol,
        "bench_module": spec["bench_module"],
        "alignment_ps": {"clock_period": 20000, "drive_offset": 4000,
                         "sample_offset": 16000, "observe_offset": 3000},
        "captures": spec["min_captures"],
        "captured_cycles": 1000,
        "pin_events": {
            "uo_out": {"count": 10, "zero_delay": 0 if max_delay else 10,
                       "min_delay_ps": max_delay, "max_delay_ps": max_delay},
            "uio_out": {"count": 0, "zero_delay": 0, "min_delay_ps": None, "max_delay_ps": None},
            "uio_oe": {"count": 0, "zero_delay": 0, "min_delay_ps": None, "max_delay_ps": None},
        },
        "contract_violation_count": violations,
        "contract_violations": ["uo_out changed 3500 ps after the clk edge"] * violations,
        "timing_controls": {
            name: {"run": n, "failed_as_required": n, "last": "x"}
            for name, n in spec["required_controls"].items()
        },
    }
    if spec["required_measurements"]:
        doc["measurements"] = {
            name: good_measurement(name, stems=req["images"])
            for name, req in spec["required_measurements"].items()
        }
    return doc


# ---------------------------------------------------------------------------
# Layer 1: the helper
# ---------------------------------------------------------------------------


class SelectionTests(unittest.TestCase):
    def test_default_is_every_protocol_in_inventory_order(self):
        self.assertEqual(plp.select([]), ["uart_tx", "uart_rx", "spi", "i2c_sr"])

    def test_subset_keeps_inventory_order_and_drops_duplicates(self):
        self.assertEqual(plp.select(["i2c_sr", "uart_tx", "i2c_sr"]), ["uart_tx", "i2c_sr"])
        self.assertEqual(plp.select(["uart_rx", "uart_tx"]), ["uart_tx", "uart_rx"])

    def test_unknown_protocol_is_a_usage_error(self):
        with self.assertRaises(plp.UsageError):
            plp.select(["spi", "can"])

    def test_cli_unknown_protocol_exits_2(self):
        proc = subprocess.run(
            [sys.executable, str(FLOW / "post_layout_protocols.py"), "select", "--protocol", "can"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("unknown protocol", proc.stderr)

    def test_matrix_is_corner_major(self):
        self.assertEqual(
            plp.run_matrix(["a", "b"], ["spi", "uart_tx"]),
            [("a", "uart_tx"), ("a", "spi"), ("b", "uart_tx"), ("b", "spi")],
        )

    def test_matrix_rejects_no_or_duplicate_corners(self):
        with self.assertRaises(plp.UsageError):
            plp.run_matrix([], [])
        with self.assertRaises(plp.UsageError):
            plp.run_matrix(["a", "a"], [])


class GradeTests(unittest.TestCase):
    def grade(self, protocol="spi", envelope="good", rc=0, report="good"):
        env = good_envelope(protocol) if envelope == "good" else envelope
        rep = good_report(protocol) if report == "good" else report
        return plp.grade(protocol, "corner_a", env, rc, rep, 12)

    def assertFailsWith(self, entry, fragment):
        self.assertEqual(entry["verdict"], "fail")
        self.assertTrue(
            any(fragment in r for r in entry["reasons"]),
            f"no reason containing {fragment!r} in {entry['reasons']}",
        )

    def test_every_protocol_passes_on_a_complete_run(self):
        for protocol in plp.PROTOCOLS:
            entry = self.grade(protocol)
            self.assertEqual(entry["verdict"], "pass", entry["reasons"])
            self.assertTrue(entry["sdf_annotated"])

    def test_nonzero_klt_exit(self):
        self.assertFailsWith(self.grade(rc=1), "klt exited 1")

    def test_missing_response(self):
        self.assertFailsWith(self.grade(envelope=None), "missing result")

    def test_annotation_false(self):
        self.assertFailsWith(self.grade(envelope=good_envelope("spi", annotated=False)),
                             "environment.sdf.annotated")

    def test_annotation_absent(self):
        self.assertFailsWith(self.grade(envelope=good_envelope("spi", annotated=None)),
                             "environment.sdf.annotated")

    def test_failed_status(self):
        env = good_envelope("spi", status="fail")
        env["tests"][1]["status"] = "failed"
        env["failed_count"] = 1
        entry = self.grade(envelope=env)
        self.assertFailsWith(entry, "klt status 'fail'")
        self.assertFailsWith(entry, "test_all_four_modes_pass_independent_reference_model failed")

    def test_missing_test_result(self):
        env = good_envelope("i2c_sr")
        del env["tests"][2]
        self.assertFailsWith(self.grade("i2c_sr", envelope=env), "test_sr_poll_programs_stretch not reported")

    def test_skipped_test(self):
        env = good_envelope("uart_tx")
        env["tests"][1]["status"] = "skipped"
        env["skipped_count"] = 1
        entry = self.grade("uart_tx", envelope=env)
        self.assertFailsWith(entry, "skipped")

    def test_unexpected_test_means_stale_inventory(self):
        env = good_envelope("uart_tx")
        env["tests"].append({"name": "test_new", "status": "passed"})
        self.assertFailsWith(self.grade("uart_tx", envelope=env), "inventory is stale")

    def test_missing_report(self):
        self.assertFailsWith(self.grade(report=None), "no parsable protocol report")

    def test_report_for_another_protocol(self):
        self.assertFailsWith(self.grade("spi", report=good_report("uart_tx")), "is for 'uart_tx'")

    def test_unaligned_report(self):
        rep = good_report("spi")
        rep["alignment_ps"] = None
        self.assertFailsWith(self.grade(report=rep), "ran unaligned")

    def test_too_few_captures(self):
        rep = good_report("i2c_sr")
        rep["captures"] = 6
        self.assertFailsWith(self.grade("i2c_sr", report=rep), "6 capture(s), at least 16")

    def test_observe_point_violation(self):
        self.assertFailsWith(self.grade(report=good_report("spi", violations=2)),
                             "not before the observe point")

    def test_zero_pin_delay_means_annotation_had_no_effect(self):
        self.assertFailsWith(self.grade(report=good_report("spi", max_delay=0)),
                             "back-annotation had no effect")

    def test_no_pin_events(self):
        rep = good_report("spi")
        for e in rep["pin_events"].values():
            e["count"] = 0
        self.assertFailsWith(self.grade(report=rep), "no output transition observed")

    def test_spi_timing_control_must_run_and_fail(self):
        rep = good_report("spi")
        rep["timing_controls"] = {}
        self.assertFailsWith(self.grade(report=rep), "ran 0 time(s), at least 8")
        rep = good_report("spi")
        rep["timing_controls"]["spi_ceiling_compressed"]["failed_as_required"] = 7
        self.assertFailsWith(self.grade(report=rep), "1 of 8 did not fail as required")

    def test_missing_required_measurement(self):
        rep = good_report("uart_tx")
        del rep["measurements"]
        self.assertFailsWith(self.grade("uart_tx", report=rep), "measurement uart_tx_drift missing")

    def test_measurement_with_too_few_images(self):
        rep = good_report("uart_tx")
        rep["measurements"]["uart_tx_drift"]["images"] = rep["measurements"]["uart_tx_drift"]["images"][:1]
        self.assertFailsWith(self.grade("uart_tx", report=rep), "exactly ['uart_tx', 'uart_tx_115200', 'uart_tx_9600'] required")

    def test_measurement_three_copies_of_one_image_is_not_coverage(self):
        rep = good_report("uart_tx")
        images = rep["measurements"]["uart_tx_drift"]["images"]
        rep["measurements"]["uart_tx_drift"]["images"] = [images[0]] * 3
        self.assertFailsWith(self.grade("uart_tx", report=rep), "duplicated ['uart_tx']")

    def test_measurement_wrong_image_identity(self):
        rep = good_report("uart_tx")
        rep["measurements"]["uart_tx_drift"]["images"][2]["image"] = "uart_tx_19200"
        self.assertFailsWith(self.grade("uart_tx", report=rep), "missing ['uart_tx_9600']")

    def test_measurement_image_with_one_payload_only(self):
        rep = good_report("uart_tx")
        del rep["measurements"]["uart_tx_drift"]["images"][1]["frames"][1]
        self.assertFailsWith(self.grade("uart_tx", report=rep), "payload frames ['0x5a']")

    def test_measurement_image_without_timestamped_edges(self):
        rep = good_report("uart_tx")
        rep["measurements"]["uart_tx_drift"]["images"][1]["frames"] = []
        self.assertFailsWith(self.grade("uart_tx", report=rep), "no timestamped TX edges")

    def test_measurement_frame_without_drift_figures(self):
        rep = good_report("uart_tx")
        del rep["measurements"]["uart_tx_drift"]["images"][2]["frames"][0]["drift_pct"]
        self.assertFailsWith(self.grade("uart_tx", report=rep), "missing drift figures")

    def test_template_rate_measurement_is_required_alongside_the_committed_one(self):
        rep = good_report("uart_tx")
        del rep["measurements"]["uart_tx_template_drift"]
        self.assertFailsWith(self.grade("uart_tx", report=rep), "measurement uart_tx_template_drift missing")
        rep = good_report("uart_tx")
        rep["measurements"]["uart_tx_template_drift"]["images"][1]["image"] = "uart_tx_template_300"
        self.assertFailsWith(self.grade("uart_tx", report=rep), "missing ['uart_tx_template_217']")

    def test_rx_measurement_missing(self):
        rep = good_report("uart_rx")
        del rep["measurements"]
        self.assertFailsWith(self.grade("uart_rx", report=rep), "measurement uart_rx_sample_timing missing")

    def test_rx_measurement_must_cover_every_committed_rx_image_once(self):
        rep = good_report("uart_rx")
        rep["measurements"]["uart_rx_sample_timing"]["images"] = rep["measurements"]["uart_rx_sample_timing"]["images"][1:]
        self.assertFailsWith(self.grade("uart_rx", report=rep),
                             "exactly ['uart_rx', 'uart_rx_115200', 'uart_rx_9600'] required")
        rep = good_report("uart_rx")
        images = rep["measurements"]["uart_rx_sample_timing"]["images"]
        rep["measurements"]["uart_rx_sample_timing"]["images"] = [images[2]] * 3
        self.assertFailsWith(self.grade("uart_rx", report=rep), "duplicated ['uart_rx_9600']")

    def test_rx_measurement_without_the_stretched_control_frame(self):
        rep = good_report("uart_rx")
        del rep["measurements"]["uart_rx_sample_timing"]["images"][0]["frames"][2]
        self.assertFailsWith(self.grade("uart_rx", report=rep), "['control', '0x5a', 1.025]] required")

    def test_rx_control_at_the_nominal_scale_is_not_a_control(self):
        rep = good_report("uart_rx")
        rep["measurements"]["uart_rx_sample_timing"]["images"][0]["frames"][2]["scale"] = 1.0
        self.assertFailsWith(self.grade("uart_rx", report=rep), "['control', '0x5a', 1.025]] required")

    def test_rx_frame_with_too_few_timestamped_samples(self):
        rep = good_report("uart_rx")
        frame = rep["measurements"]["uart_rx_sample_timing"]["images"][1]["frames"][0]
        del frame["samples"][8]
        self.assertFailsWith(self.grade("uart_rx", report=rep), "8 of 9 samples")

    def test_rx_sample_without_its_launching_clock_edge(self):
        rep = good_report("uart_rx")
        frame = rep["measurements"]["uart_rx_sample_timing"]["images"][0]["frames"][0]
        del frame["samples"][4]["mark_edge_ps"]
        self.assertFailsWith(self.grade("uart_rx", report=rep), "missing sample figures ['mark_edge_ps']")

    def test_rx_frame_without_drift_figures(self):
        rep = good_report("uart_rx")
        frame = rep["measurements"]["uart_rx_sample_timing"]["images"][2]["frames"][1]
        del frame["schedule_drift_pct"]
        self.assertFailsWith(self.grade("uart_rx", report=rep), "missing sample figures ['schedule_drift_pct']")

    def test_rx_image_without_the_driven_stimulus(self):
        rep = good_report("uart_rx")
        rep["measurements"]["uart_rx_sample_timing"]["images"][0]["stimulus_edges_ps"] = []
        self.assertFailsWith(self.grade("uart_rx", report=rep), "no driven stimulus edges")

    def test_rx_capture_count_counts_the_bench_captures_and_one_per_image(self):
        rep = good_report("uart_rx")
        self.assertEqual(rep["captures"], plp.PROTOCOLS["uart_rx"]["min_captures"])
        rep["captures"] = 14
        self.assertFailsWith(self.grade("uart_rx", report=rep), "14 capture(s), at least 15")


class AggregateTests(unittest.TestCase):
    ALIGN = {"clock_period_ns": 20.0, "drive_offset_ns": 4.0, "sample_offset_ns": 16.0}

    def entries(self, corners=CORNERS, bad=()):
        out = []
        for corner in corners:
            for protocol in plp.PROTOCOLS:
                rc = 1 if (corner, protocol) in bad else 0
                out.append(plp.grade(protocol, corner, good_envelope(protocol), rc,
                                     good_report(protocol)))
        return out

    def test_all_pass(self):
        doc = plp.aggregate(self.entries(), CORNERS, [], self.ALIGN, {})
        self.assertEqual(doc["overall"], "pass")
        self.assertEqual(doc["matrix"]["spi"], {"corner_a": "pass", "corner_b": "pass"})
        self.assertEqual(len(doc["runs"]), 2 * len(plp.PROTOCOLS))
        self.assertIn("LibreLane", doc["flow"])

    def test_one_failing_protocol_among_passing_corners_fails_the_suite(self):
        doc = plp.aggregate(self.entries(bad={("corner_b", "spi")}), CORNERS, [], self.ALIGN, {})
        self.assertEqual(doc["overall"], "fail")
        self.assertEqual(doc["matrix"]["spi"], {"corner_a": "pass", "corner_b": "fail"})
        self.assertEqual(doc["matrix"]["uart_tx"], {"corner_a": "pass", "corner_b": "pass"})
        self.assertTrue(any(f.startswith("corner_b/spi") for f in doc["failures"]))

    def test_missing_cell_fails(self):
        entries = [e for e in self.entries()
                   if not (e["corner"] == "corner_a" and e["protocol"] == "i2c_sr")]
        doc = plp.aggregate(entries, CORNERS, [], self.ALIGN, {})
        self.assertEqual(doc["overall"], "fail")
        self.assertEqual(doc["matrix"]["i2c_sr"]["corner_a"], "missing")

    def test_duplicate_or_unexpected_cell_fails(self):
        entries = self.entries()
        doc = plp.aggregate(entries + entries[:1], CORNERS, [], self.ALIGN, {})
        self.assertEqual(doc["overall"], "fail")
        doc = plp.aggregate(self.entries(), ["corner_a"], [], self.ALIGN, {})
        self.assertEqual(doc["overall"], "fail")


class LimitationTests(unittest.TestCase):
    NORM = {"macro_cell_blocks_dropped": [
        {"cell_type": "RM_IHPSG13_1P_1024x16_c2_bm_bist", "iopath_entries_dropped": 17,
         "timingcheck_entries_dropped": 40}]}
    RENAMES = [{"kind": "macro", "instance": "u_prog_mem.u_sram"},
               {"kind": "stdcell", "instance": "u_prog_mem.u_ren_drv"}]

    def test_sram_macro_is_stated_with_its_output_delay(self):
        lim = plp.limitations(["RM_IHPSG13_1P_1024x16_c2_bm_bist"], [("n.json", self.NORM)],
                              self.RENAMES)
        sram = lim["sram"]
        self.assertTrue(sram["present"])
        self.assertIn("clock-to-output delay on each output bit", sram["model"])
        self.assertIn("STA", sram["timing_covered_by"])
        self.assertEqual(sram["dropped_per_corner"][0]["iopath_entries_dropped"], 17)
        self.assertEqual([r["instance"] for r in sram["macro_instance_renames"]],
                         ["u_prog_mem.u_sram"])

    def test_no_macro_is_stated_too(self):
        self.assertFalse(plp.limitations([], [], [])["sram"]["present"])

    def test_pads_observe_point_and_scope(self):
        lim = plp.limitations([], [], [])
        self.assertIn("zero-delay", lim["pads"]["uio"])
        self.assertIn("not in the netlist", lim["pads"]["io_cells"])
        self.assertIn("sg13cmos5l_io", lim["pads"]["io_cells"])
        self.assertIn("silicon measurement", lim["pads"]["io_cells"])
        self.assertIn("strictly before", lim["observe_point"])
        self.assertIn("no full-chip timing-closure claim", lim["claim_scope"])


class InventoryTests(unittest.TestCase):
    def cocotb_tests(self, path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = []
        for node in tree.body:
            if isinstance(node, ast.AsyncFunctionDef):
                for deco in node.decorator_list:
                    if "cocotb.test" in ast.unparse(deco):
                        names.append(node.name)
        return names

    def test_expected_tests_are_exactly_the_benches_tests(self):
        for protocol, spec in plp.PROTOCOLS.items():
            bench = REPO / "verification" / f"{spec['bench_module']}.py"
            wrapper = REPO / "verification" / f"{spec['testbench_module']}.py"
            # the wrapper registers the bench's tests (register()) and may
            # define its own (issue #531's time-unit UART measurement is
            # one): the inventory is both, bench order first.
            self.assertEqual(sorted(self.cocotb_tests(bench) + self.cocotb_tests(wrapper)),
                             sorted(spec["expected_tests"]),
                             protocol)

    def test_wrappers_name_their_bench_and_protocol(self):
        for protocol, spec in plp.PROTOCOLS.items():
            text = (REPO / "verification" / f"{spec['testbench_module']}.py").read_text(encoding="utf-8")
            self.assertIn(f"import {spec['bench_module']} as bench", text)
            self.assertIn(f'PROTOCOL = "{protocol}"', text)

    def test_benches_are_in_the_gate_level_inventory(self):
        text = (FLOW / "run-firmware-gate-level.sh").read_text(encoding="utf-8")
        modules = set(re.search(r"^MODULES=\(([^)]*)\)", text, re.M).group(1).split())
        modules |= set(re.findall(r"--full\) MODULES\+=\((\w+)\)", text))
        for spec in plp.PROTOCOLS.values():
            self.assertIn(spec["bench_module"], modules)

    def test_protocol_results_file_is_gitignored(self):
        self.assertIn("flow/post-layout-sdf-protocol-results.json",
                      (REPO / ".gitignore").read_text(encoding="utf-8").split())


# ---------------------------------------------------------------------------
# Layer 2: the real runner, fake klt, synthetic artifacts
# ---------------------------------------------------------------------------

TOP = "tt_um_2amlogic_protocol_emulator"
MACRO = "RM_FAKEMACRO_1"
OFFSET_MODULE = "sdf_reset_release_offsets"
# The run-host name the fake klt's JUnit reports carry until the runner
# blanks them (#789).
HOSTNAME = "fake-worker-7"

FAKE_KLT = r'''#!/usr/bin/env python3
import hashlib, json, os, sys, time
root = os.environ["FAKE_KLT_ROOT"]
args = sys.argv[1:]
if args[:1] == ["--help"]:
    print("commands: functional-verification pdk")
    sys.exit(0)
if args[:2] == ["pdk", "find"]:
    print(json.dumps({"root": os.path.join(root, "pdk")}))
    sys.exit(0)
assert args[0] == "functional-verification", args
req_path = args[1]
req = json.load(open(req_path))
module = req["testbench"]["module"]
sdf = os.path.basename(req["options"]["sdf"]["file"])
corner = sdf.split(".")[0]
plan = json.load(open(os.path.join(root, "plan.json")))
action = plan.get(f"{corner}/{module}", "pass")
log = os.path.join(root, "klt.log")
with open(log, "a") as h:
    h.write(json.dumps({"event": "start", "t": time.time(), "corner": corner, "module": module,
                        "report": os.environ.get("PE_SDF_PROTOCOL_REPORT"),
                        "align": [os.environ.get(k) for k in ("PE_ALIGN_CLK_PERIOD_NS",
                                  "PE_ALIGN_DRIVE_OFFSET_NS", "PE_ALIGN_SAMPLE_OFFSET_NS")],
                        "request": req}) + "\n")
time.sleep(0.05)
answers = json.load(open(os.path.join(root, "answers.json")))
envelope, report = answers[module]["envelope"], answers[module]["report"]
rc = 0
if action == "fail_status":
    envelope["status"] = "fail"; envelope["tests"][-1]["status"] = "failed"; envelope["failed_count"] = 1
elif action == "not_annotated":
    envelope["environment"]["sdf"]["annotated"] = False
elif action == "rc1":
    rc = 1
# One JUnit report per run, beside the request, named in the envelope as
# klt >= 0.9 names it: a repo-scoped document with the raw file's digest.
hostname = os.environ["FAKE_KLT_HOSTNAME"]
raw = (
    "<?xml version='1.0' encoding='utf-8'?>\n"
    f'<testsuites name="cocotb tests"><testsuite name="{module}" errors="0" failures="0" '
    f'skipped="0" tests="1" time="0.012" timestamp="2026-12-08T00:00:00.000000+00:00" '
    f'hostname="{hostname}"><testcase classname="{module}" name="t" time="0.012">'
    '<properties><property name="random_seed" value="1" /></properties></testcase>'
    "</testsuite></testsuites>\n"
)
xml_path = os.path.join(os.path.dirname(req_path), ".klt", "functional-verification", "results_icarus.xml")
os.makedirs(os.path.join(root, "raw"), exist_ok=True)
with open(os.path.join(root, "raw", f"{corner}__{module}.xml"), "w") as h:
    h.write(raw)
if action != "no_xml":
    os.makedirs(os.path.dirname(xml_path), exist_ok=True)
    with open(xml_path, "w") as h:
        h.write(raw)
rel = os.path.relpath(xml_path, os.path.join(root, "repo"))
envelope["environment"]["results_xml"] = (
    xml_path if os.environ.get("FAKE_KLT_XML_SHAPE") == "string" else
    {"path": rel, "scope": "repo", "sha256": "sha256:" + hashlib.sha256(raw.encode()).hexdigest()})
if action == "no_output":
    rc = 1
else:
    print(json.dumps(envelope))
if report is not None and action != "no_report" and os.environ.get("PE_SDF_PROTOCOL_REPORT"):
    with open(os.environ["PE_SDF_PROTOCOL_REPORT"], "w") as h:
        json.dump(report, h)
with open(log, "a") as h:
    h.write(json.dumps({"event": "end", "t": time.time(), "corner": corner, "module": module}) + "\n")
sys.exit(rc)
'''


def sdf_text(corner):
    return textwrap.dedent(f"""\
        (DELAYFILE
         (SDFVERSION "3.0")
         (DESIGN "{TOP}")
         (VOLTAGE 1.200::1.200)
         (PROCESS "typ")
         (TEMPERATURE 25.000::25.000)
         (TIMESCALE 1ns)
         (CELL
          (CELLTYPE "{TOP}")
          (INSTANCE)
          (DELAY
           (ABSOLUTE
            (INTERCONNECT clk _1_/CLK (0.100:0.120:0.140) (0.100:0.120:0.140))
            (INTERCONNECT _2_/X uo_out[0] (0.000:0.000:0.000) (0.000:0.000:0.000))
            (INTERCONNECT _1_/Q u_prog_mem\\.u_sram/A_CLK (0.050:0.060:0.070) (0.050:0.060:0.070))
           )
          )
         )
         (CELL
          (CELLTYPE "{MACRO}")
          (INSTANCE u_prog_mem\\.u_sram)
          (DELAY
           (ABSOLUTE
            @IOPATHS@
           )
          )
         )
        )
        """).replace("@IOPATHS@", "\n    ".join(
        f"(IOPATH A_CLK A_DOUT[{b}] (2.{b:02d}0:2.{b:02d}1:2.{b:02d}2) (2.5:2.6:2.7))" for b in range(16)))


class SramOutputDelayTests(unittest.TestCase):
    BLOCK = sdf_text("c").split("(CELL\n")[2].split("\n")

    def test_every_bit_keeps_its_own_delays(self):
        cells = "\n".join(sram_output_delay.sdf_cells(self.BLOCK, "u_x"))
        for b in range(16):
            self.assertIn(f"(INSTANCE u_x.i_SRAM_1P_behavioral_bm_bist.b{b})\n  (DELAY\n   (ABSOLUTE\n"
                          f"    (IOPATH A X (2.{b:02d}0:2.{b:02d}1:2.{b:02d}2) (2.5:2.6:2.7))", cells)

    def test_a_missing_bit_is_refused(self):
        with self.assertRaises(ValueError):
            sram_output_delay.sdf_cells([x for x in self.BLOCK if "[7]" not in x], "u_x")

    def test_the_core_model_changes_only_the_output_assignment(self):
        vendor = FLOW.parent / "rtl" / "vendor" / sram_output_delay.CORE_FILE
        before, after = vendor.read_text().splitlines(), sram_output_delay.core_model(vendor).splitlines()
        lost = [x for x in before if x not in after]
        self.assertEqual([x.replace(" ", "") for x in lost], ["assignA_DOUT=dr_r;"])

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus")
    def test_the_annotated_model_answers_after_the_sdf_delay(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cells = "\n".join(sram_output_delay.sdf_cells(self.BLOCK, "u_x"))
            (d / "x.sdf").write_text('(DELAYFILE (SDFVERSION "3.0") (DESIGN "tb") (DIVIDER .) (TIMESCALE 1ns)\n' + cells + "\n)\n")
            (d / "core.v").write_text(sram_output_delay.core_model(FLOW.parent / "rtl" / "vendor" / sram_output_delay.CORE_FILE))
            (d / "tb.v").write_text(textwrap.dedent("""\
                `timescale 1ns/1ps
                module holder(input clk, input [15:0] din, output [15:0] q);
                  SRAM_1P_behavioral_bm_bist #(.P_DATA_WIDTH(16), .P_ADDR_WIDTH(4)) i_SRAM_1P_behavioral_bm_bist (
                    .A_CLK(clk), .A_MEN(1'b1), .A_WEN(1'b1), .A_REN(1'b1), .A_ADDR(4'd0), .A_DLY(1'b1), .A_DIN(din),
                    .A_DOUT(q), .A_BM(16'hffff), .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
                    .A_BIST_REN(1'b0), .A_BIST_ADDR(4'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
                endmodule
                module tb; reg clk = 0; reg [15:0] din = 0; wire [15:0] q; holder u_x(clk, din, q);
                  initial begin $sdf_annotate("x.sdf"); #10 clk = 1; #5 clk = 0; din = 16'hffff; #5 clk = 1; end
                  always @(q) if ($realtime > 20) $display("%0t %h", $realtime, q);
                endmodule
                """))
            subprocess.run(["iverilog", "-g2012", "-gspecify", "-Ttyp", "-s", "tb", "-o", "s.vvp", "tb.v", "core.v"], cwd=d, check=True)
            out = subprocess.run(["vvp", "s.vvp"], cwd=d, check=True, capture_output=True, text=True).stdout
            self.assertIn("22001 0001", out)      # bit 0: 2.001 ns after the edge at 20 ns
            self.assertIn("22151 ffff", out)      # bit 15: 2.151 ns


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pe217-"))
        self.root = self.tmp / "repo"
        (self.root / "flow").mkdir(parents=True)
        for name in ("run-post-layout-sdf.sh", "sram_output_delay.py", "_klt.sh", "post_layout_protocols.py",
                     "run-post-layout-sdf-reset-offsets.sh"):
            shutil.copy2(FLOW / name, self.root / "flow" / name)
        (self.root / "verification").mkdir()
        for name in ("results_report.py", "_repo_utils.py"):
            shutil.copy2(FLOW.parent / "verification" / name, self.root / "verification" / name)
        # The runner reads the sdf_* benches and what they import for instance names.
        (self.root / "verification" / "sdf_alignment.py").write_text("import test_bench\n")
        (self.root / "verification" / "test_bench.py").write_text("# fake\n")
        (self.root / "rtl" / "vendor").mkdir(parents=True)
        (self.root / "rtl" / "vendor" / f"{MACRO}.v").write_text(f"module {MACRO}(); endmodule\n")
        cells = self.tmp / "pdk" / "ihp-sg13cmos5l" / "libs.ref" / "sg13cmos5l_stdcell" / "verilog"
        cells.mkdir(parents=True)
        for name in ("sg13cmos5l_stdcell.v", "sg13cmos5l_udp.v"):
            (cells / name).write_text("// fake\n")
        art = self.tmp / "art"
        (art / "tt_submission").mkdir(parents=True)
        (art / "tt_submission" / f"{TOP}.v").write_text(textwrap.dedent(f"""\
            module {TOP}(input clk, output [7:0] uo_out);
              {MACRO} \\u_prog_mem.u_sram  (.A_CLK(clk));
            endmodule
            """))
        final = art / "GDS_logs" / "runs" / "r" / "final"
        for corner in CORNERS:
            (final / "sdf" / corner).mkdir(parents=True)
            (final / "sdf" / corner / f"{TOP}__{corner}.sdf").write_text(sdf_text(corner))
        (final / "sdc").mkdir(parents=True)
        (final / "sdc" / f"{TOP}.sdc").write_text(
            "create_clock -name clk -period 20.0 [get_ports {clk}]\n"
            "set_input_delay 4.0 -clock [get_clocks {clk}] -add_delay [get_ports {ui_in[0]}]\n"
            "set_output_delay 4.0 -clock [get_clocks {clk}] -add_delay [get_ports {uo_out[0]}]\n"
        )
        self.art = art
        klt = self.tmp / "klt"
        klt.write_text(FAKE_KLT)
        klt.chmod(klt.stat().st_mode | stat.S_IEXEC)
        self.klt = klt
        answers = {}
        answers["sdf_alignment"] = {"envelope": {
            "status": "pass", "testbench": "sdf_alignment", "test_count": 1, "passed_count": 1,
            "failed_count": 0, "skipped_count": 0, "tests": [{"name": "t", "status": "passed"}],
            "environment": {"sdf": {"annotated": True}}}, "report": None}
        answers[OFFSET_MODULE] = {"envelope": {
            "status": "pass", "testbench": OFFSET_MODULE, "test_count": 1, "passed_count": 1,
            "failed_count": 0, "skipped_count": 0,
            "tests": [{"name": "test_reset_release_offsets", "status": "passed"}],
            "environment": {"sdf": {"annotated": True}}}, "report": None}
        for protocol, spec in plp.PROTOCOLS.items():
            answers[spec["testbench_module"]] = {"envelope": good_envelope(protocol),
                                                 "report": good_report(protocol)}
        (self.tmp / "answers.json").write_text(json.dumps(answers))
        self.plan({})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan(self, plan):
        (self.tmp / "plan.json").write_text(json.dumps(plan))

    def run_runner(self, *args, script="run-post-layout-sdf.sh", **extra_env):
        env = dict(os.environ, KLT_BIN=str(self.klt), FAKE_KLT_ROOT=str(self.tmp),
                   FAKE_KLT_HOSTNAME=HOSTNAME, **extra_env)
        for key in ("PE_ALIGN_CLK_PERIOD_NS", "PE_ALIGN_DRIVE_OFFSET_NS",
                    "PE_ALIGN_SAMPLE_OFFSET_NS", "PE_SDF_PROTOCOL_REPORT"):
            env.pop(key, None)
        return subprocess.run(
            ["bash", str(self.root / "flow" / script), "--from", str(self.art), *args],
            capture_output=True, text=True, env=env, timeout=300,
        )

    def calls(self):
        path = self.tmp / "klt.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def starts(self):
        return [(c["corner"], c["module"]) for c in self.calls() if c["event"] == "start"]

    def protocol_results(self):
        return json.loads((self.root / "flow" / "post-layout-sdf-protocol-results.json").read_text())

    # -- default suite ------------------------------------------------------

    def test_default_core_suite_is_unchanged(self):
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.starts(), [(c, "sdf_alignment") for c in CORNERS])
        results = json.loads((self.root / "flow" / "post-layout-sdf-results.json").read_text())
        self.assertEqual([r["corner"] for r in results], list(CORNERS))
        self.assertFalse((self.root / "flow" / "post-layout-sdf-protocol-results.json").exists())
        start = [c for c in self.calls() if c["event"] == "start"][0]
        self.assertIsNone(start["report"])
        self.assertEqual(start["align"], ["20.0", "4.0", "16.0"])
        # same request shape as the frozen core-suite request of the live record
        frozen = json.loads(FROZEN_REQUEST.read_text())
        request = start["request"]
        self.assertEqual(set(request), set(frozen))
        self.assertEqual(request["testbench"]["module"], frozen["testbench"]["module"])
        self.assertEqual(set(request["testbench"]), set(frozen["testbench"]))
        self.assertEqual({k: v for k, v in request["options"].items() if k != "sdf"},
                         {k: v for k, v in frozen["options"].items() if k != "sdf"})
        self.assertEqual(request["options"]["sdf"]["corner"], frozen["options"]["sdf"]["corner"])
        self.assertTrue(request["options"]["sdf"]["file"].endswith(".normalized.sdf"))
        self.assertEqual(len(request["sources"]), len(frozen["sources"]))
        self.assertTrue(request["sources"][-1].endswith("macro-models.sim.v"))

    def test_the_clock_to_simulate_scales_the_sdcs_delays(self):
        sdc = self.art / "GDS_logs" / "runs" / "r" / "final" / "sdc" / f"{TOP}.sdc"
        sdc.write_text(sdc.read_text().replace("20.0", "16.6667").replace(" 4.0 ", " 3.3333 "))
        for clock, want in (("", ["16.666", "3.333", "13.333"]), ("20", ["20.0", "4.0", "16.0"])):
            (self.tmp / "klt.log").unlink(missing_ok=True)
            proc = self.run_runner(PE_SDF_CLOCK_NS=clock)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual([c for c in self.calls() if c["event"] == "start"][0]["align"], want)

    def test_inputs_may_be_driven_later_than_the_sdc_never_earlier(self):
        proc = self.run_runner(PE_SDF_DRIVE_NS="6")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([c for c in self.calls() if c["event"] == "start"][0]["align"], ["20.0", "6.0", "16.0"])
        proc = self.run_runner(PE_SDF_DRIVE_NS="3")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("earlier than the SDC's input delay", proc.stderr)

    def test_protocol_option_requires_protocol_suite(self):
        proc = self.run_runner("--protocol", "spi")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--protocol needs --suite protocols", proc.stderr)
        self.assertEqual(self.starts(), [])

    def test_unknown_suite_and_unknown_protocol_are_rejected_before_any_run(self):
        proc = self.run_runner("--suite", "everything")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--suite must be", proc.stderr)
        proc = self.run_runner("--suite", "protocols", "--protocol", "usb")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("unknown protocol", proc.stderr)
        self.assertEqual(self.starts(), [])

    def test_unemitted_corner_is_fatal_before_any_run(self):
        proc = self.run_runner("--suite", "protocols", "corner_z")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no SDF for corner 'corner_z'", proc.stderr)
        self.assertEqual(self.starts(), [])

    # -- protocol suite -----------------------------------------------------

    def test_protocol_suite_runs_serially_corner_major_and_passes(self):
        proc = self.run_runner("--suite", "protocols")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        modules = [plp.PROTOCOLS[p]["testbench_module"] for p in plp.DEFAULT_ORDER]
        self.assertEqual(self.starts(), [(c, m) for c in CORNERS for m in modules])
        events = self.calls()
        cells = len(CORNERS) * len(plp.DEFAULT_ORDER)
        # strictly one at a time: start, end, start, end, ...
        self.assertEqual([e["event"] for e in events], ["start", "end"] * cells)
        for a, b in zip(events[1::2], events[2::2]):
            self.assertLessEqual(a["t"], b["t"])
        reports = [e["report"] for e in events if e["event"] == "start"]
        self.assertEqual(len(set(reports)), cells)
        self.assertTrue(all(e["align"] == ["20.0", "4.0", "16.0"] for e in events if e["event"] == "start"))
        doc = self.protocol_results()
        self.assertEqual(doc["overall"], "pass")
        self.assertEqual(doc["matrix"], {p: {c: "pass" for c in CORNERS} for p in plp.DEFAULT_ORDER})
        self.assertTrue(doc["limitations"]["sram"]["present"])
        self.assertEqual(doc["limitations"]["sram"]["macro_types"], [MACRO])
        self.assertEqual(len(doc["limitations"]["sram"]["dropped_per_corner"]), 2)
        self.assertEqual(doc["alignment"]["drive_offset_ns"], 4.0)
        self.assertFalse((self.root / "flow" / "post-layout-sdf-results.json").exists())

    def test_protocol_subset_keeps_inventory_order(self):
        proc = self.run_runner("--suite", "protocols", "--protocol", "spi",
                               "--protocol", "uart_tx", "corner_b")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.starts(), [("corner_b", "sdf_protocol_uart_tx"),
                                         ("corner_b", "sdf_protocol_spi")])
        self.assertEqual(self.protocol_results()["matrix"],
                         {"uart_tx": {"corner_b": "pass"}, "spi": {"corner_b": "pass"}})

    def check_failure(self, action, corner, protocol, fragment):
        module = plp.PROTOCOLS[protocol]["testbench_module"]
        self.plan({f"{corner}/{module}": action})
        proc = self.run_runner("--suite", "protocols")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("FATAL: the protocol suite is not a pass", proc.stderr)
        self.assertEqual(len(self.starts()), len(CORNERS) * len(plp.DEFAULT_ORDER),
                         "every cell still runs after a failure")
        doc = self.protocol_results()
        self.assertEqual(doc["overall"], "fail")
        for p in plp.DEFAULT_ORDER:
            for c in CORNERS:
                want = "fail" if (c, p) == (corner, protocol) else "pass"
                self.assertEqual(doc["matrix"][p][c], want, (p, c))
        bad = [r for r in doc["runs"] if r["verdict"] == "fail"]
        self.assertTrue(any(fragment in reason for reason in bad[0]["reasons"]), bad[0]["reasons"])

    def test_failed_protocol_verdict_propagates(self):
        self.check_failure("fail_status", "corner_b", "spi", "klt status 'fail'")

    def test_annotation_false_propagates(self):
        self.check_failure("not_annotated", "corner_a", "uart_tx", "environment.sdf.annotated")

    def test_missing_response_propagates(self):
        self.check_failure("no_output", "corner_a", "i2c_sr", "missing result")

    def test_missing_report_propagates(self):
        self.check_failure("no_report", "corner_b", "uart_tx", "no parsable protocol report")

    def test_klt_error_exit_propagates(self):
        self.check_failure("rc1", "corner_a", "spi", "klt exited 1")

    def test_rx_wrapper_runs_second_in_each_corner(self):
        proc = self.run_runner("--suite", "protocols")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.starts()[1:2], [("corner_a", "sdf_protocol_uart_rx")])
        self.assertEqual(self.protocol_results()["matrix"]["uart_rx"], {c: "pass" for c in CORNERS})

    def test_rx_report_is_graded(self):
        self.check_failure("no_report", "corner_b", "uart_rx", "no parsable protocol report")

    # -- the published JUnit report (#789) ----------------------------------

    def scratch(self, *parts):
        return self.root.joinpath("flow", "post-layout-sdf", *parts)

    def assert_published_blanked(self, corner, module, *run_dir):
        """`run_dir` holds klt's raw report of (corner, module) published as
        results_icarus.xml: parseable, its `hostname` attribute emptied, no
        other byte changed, beside a copy of klt's envelope whose
        `results_xml` names that file and its digest; klt's own envelope is
        as klt wrote it (#789)."""
        published = self.scratch(*run_dir, "results_icarus.xml")
        self.assertTrue(published.is_file(), f"{'/'.join(run_dir)}: results_icarus.xml was not published")
        raw = (self.tmp / "raw" / f"{corner}__{module}.xml").read_text()
        carrying = f'hostname="{HOSTNAME}"'
        self.assertIn(carrying, raw)
        text = published.read_text()
        self.assertEqual(text, raw.replace(carrying, 'hostname=""'))
        for element in ET.fromstring(text).iter():
            self.assertIn(element.get("hostname"), (None, ""))
        published_envelope = self.scratch(*run_dir, "klt-functional-verification.published.json")
        results_xml = json.loads(published_envelope.read_text())["environment"]["results_xml"]
        self.assertEqual(results_xml["path"], published.relative_to(self.root).as_posix())
        self.assertEqual(results_xml["scope"], "repo")
        self.assertEqual(results_xml["sha256"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
        klt_results_xml = json.loads(self.scratch(*run_dir, "klt-functional-verification.json")
                                     .read_text())["environment"]["results_xml"]
        if isinstance(klt_results_xml, dict):
            self.assertEqual(klt_results_xml["sha256"],
                             "sha256:" + hashlib.sha256(raw.encode()).hexdigest())

    def test_core_suite_publishes_each_report_with_the_hostname_blanked(self):
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for corner in CORNERS:
            self.assert_published_blanked(corner, "sdf_alignment", corner)

    def test_core_suite_publishes_from_a_legacy_string_results_xml(self):
        proc = self.run_runner(FAKE_KLT_XML_SHAPE="string")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for corner in CORNERS:
            self.assert_published_blanked(corner, "sdf_alignment", corner)

    def test_protocol_suite_publishes_each_report_with_the_hostname_blanked(self):
        proc = self.run_runner("--suite", "protocols")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for corner in CORNERS:
            for protocol in plp.DEFAULT_ORDER:
                self.assert_published_blanked(corner, plp.PROTOCOLS[protocol]["testbench_module"],
                                              "protocols", corner, protocol)

    def test_reset_offsets_publish_each_report_with_the_hostname_blanked(self):
        proc = self.run_runner(script="run-post-layout-sdf-reset-offsets.sh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for corner in CORNERS:
            self.assert_published_blanked(corner, "sdf_alignment", corner)
            self.assert_published_blanked(corner, OFFSET_MODULE, f"{corner}-reset-offsets")
        results = json.loads((self.root / "flow" / "post-layout-sdf-reset-offsets-results.json").read_text())
        self.assertEqual([r["corner"] for r in results], list(CORNERS))
        self.assertTrue(all(r["status"] == "pass" and r["sdf_annotated"] for r in results))

    def test_passed_run_whose_report_is_not_published_is_fatal(self):
        # (runner, runner arguments, the cell klt answers without a report,
        # the cells klt started when the sweep stopped: the failing cell's
        # own start included, no cell after it)
        cases = (("run-post-layout-sdf.sh", [], "corner_b/sdf_alignment", 2),
                 ("run-post-layout-sdf.sh", ["--suite", "protocols"], "corner_a/sdf_protocol_spi",
                  plp.DEFAULT_ORDER.index("spi") + 1),
                 ("run-post-layout-sdf-reset-offsets.sh", [], f"corner_a/{OFFSET_MODULE}", 3))
        for script, args, cell, started in cases:
            with self.subTest(script=script, cell=cell):
                (self.tmp / "klt.log").unlink(missing_ok=True)
                self.plan({cell: "no_xml"})
                proc = self.run_runner(*args, script=script)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("FATAL: klt exited 0 but its results XML was not published", proc.stderr)
                self.assertEqual(len(self.starts()), started)

    def test_failed_run_without_a_report_does_not_stop_the_sweep(self):
        self.plan({f"corner_a/{plp.PROTOCOLS['spi']['testbench_module']}": "no_output"})
        proc = self.run_runner("--suite", "protocols")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(len(self.starts()), len(CORNERS) * len(plp.DEFAULT_ORDER),
                         "every cell still runs after a failure")
        self.assertNotIn("was not published", proc.stderr)
        self.assertFalse(self.scratch("protocols", "corner_a", "spi", "results_icarus.xml").exists())
        for corner in CORNERS:
            for protocol in plp.DEFAULT_ORDER:
                if (corner, protocol) != ("corner_a", "spi"):
                    self.assert_published_blanked(corner, plp.PROTOCOLS[protocol]["testbench_module"],
                                                  "protocols", corner, protocol)


class SpiCeilingControlGateTests(unittest.TestCase):
    """Issue #686: `spi_ceiling_compressed` must gate on captured Signal
    identity with those signals kept alive, never on recycled `id()` values.

    Issue #690: both guards are constructed, not sampled. Retention is
    observed through `weakref`, which involves no allocator, and the address
    reuse behind the original defect is produced by a pool of `Signal`s
    held alive together (a freed capture slot cannot be stepped over the way
    the old allocate-and-free loop stepped over it)."""

    #: `Signal` candidates per half of the retained pool. On CPython 3.12.3
    #: the first half recovered all four freed capture addresses in 20/20
    #: fresh processes on an unretaining wrapper; the `weakref` test, not
    #: this count, is the allocator-independent guard.
    POOL_SIZE = 64

    def load_alignment_module(self):
        import importlib.util
        import types
        from unittest.mock import patch

        cocotb_mod = types.ModuleType("cocotb")
        cocotb_mod.start_soon = lambda coro: coro.close()
        deco_mod = types.ModuleType("cocotb._decorators")
        deco_mod.Test = type("Test", (), {})
        deco_mod.TestGenerator = type("TestGenerator", (), {})
        simtime_mod = types.ModuleType("cocotb.simtime")
        simtime_mod.get_sim_time = lambda unit="ps": 0
        trig_mod = types.ModuleType("cocotb.triggers")
        for name in ("First", "ReadOnly", "Timer", "ValueChange", "RisingEdge"):
            setattr(trig_mod, name, lambda *a, **kw: None)
        sdf_align_mod = types.ModuleType("sdf_alignment")
        sdf_align_mod.ALIGNMENT = (20000, 4000, 16000)

        spec = importlib.util.spec_from_file_location(
            "_sdf_protocol_alignment_under_test",
            REPO / "verification" / "sdf_protocol_alignment.py",
        )
        mod = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                "cocotb": cocotb_mod,
                "cocotb._decorators": deco_mod,
                "cocotb.simtime": simtime_mod,
                "cocotb.triggers": trig_mod,
                "sdf_alignment": sdf_align_mod,
            },
        ):
            spec.loader.exec_module(mod)
        return mod

    def install_gate(self):
        """Wire the real wrapper (`install(..., spi_check_burst=True)`) over the
        real SPI model with a model-waveform `fake_capture`, and return the
        pieces both tests drive. Fresh on every call: `install` patches
        `bench` in place, so a shared bench would nest wrappers."""
        from types import SimpleNamespace
        from unittest.mock import patch

        verif_dir = str(REPO / "verification")
        if verif_dir not in sys.path:
            sys.path.insert(0, verif_dir)
            self.addCleanup(sys.path.remove, verif_dir)
        from reference_models.spi import MODES, check_burst, encode_burst
        from reference_models.waveform import Signal

        align = self.load_alignment_module()
        mode = MODES[0]
        f_clk_hz = 50_000_000.0

        def burst_on(sclk, tx=0xA5, rx=0x5A):
            mosi = Signal(0, "mosi")
            miso = Signal(0, "miso")
            cs = Signal(1, "cs")
            encode_burst([tx], [rx], mode, 80.0, sclk, mosi, miso, cs, t0=20.0)
            return sclk, mosi, miso, cs

        def make_burst(tx=0xA5, rx=0x5A):
            return burst_on(Signal(mode.idle, "sclk"), tx, rx)

        async def fake_capture(_dut, _specs, _cycles):
            sclk, mosi, miso, cs = make_burst()
            return {
                "sclk": SimpleNamespace(signal=sclk),
                "mosi": SimpleNamespace(signal=mosi),
                "miso": SimpleNamespace(signal=miso),
                "cs": SimpleNamespace(signal=cs),
            }

        capture_source = SimpleNamespace(capture_pin_bits=fake_capture)
        bench = SimpleNamespace(
            __name__="test_firmware_spi",
            CLK_PERIOD_NS=20.0,
            capture_pin_bits=fake_capture,
            check_burst=check_burst,
        )
        with patch.dict(os.environ, {align.ENV_REPORT: ""}, clear=False):
            report = align.install(
                "spi",
                bench,
                edge_modules=(),
                capture_modules=(bench,),
                capture_source=capture_source,
                period_modules=(bench,),
                spi_check_burst=True,
            )
        dut = SimpleNamespace(
            clk=object(),
            uo_out=SimpleNamespace(value="00000000"),
            uio_out=SimpleNamespace(value="00000000"),
            uio_oe=SimpleNamespace(value="00000000"),
        )
        return SimpleNamespace(
            align=align, bench=bench, report=report, dut=dut, mode=mode,
            f_clk_hz=f_clk_hz, make_burst=make_burst, burst_on=burst_on,
            Signal=Signal,
        )

    def control_runs(self, gate):
        return gate.report.doc["timing_controls"][gate.align.SPI_CEILING_CONTROL]["run"]

    def capture_dut_burst(self, gate):
        """One DUT capture graded by the wrapped `check_burst`, as the SPI
        bench does. Returns only the captured Signals' `id()` values and
        `weakref`s -- nothing that keeps a `Signal` alive -- so once this
        returns the wrapper's own retention is the sole owner."""
        import asyncio
        import weakref
        from unittest.mock import patch

        with patch.object(gate.align.PinDelayMonitor, "start", lambda self: self):
            caps = asyncio.run(gate.bench.capture_pin_bits(gate.dut, (), 10))
            res = gate.bench.check_burst(
                caps["sclk"].signal,
                caps["mosi"].signal,
                caps["miso"].signal,
                caps["cs"].signal,
                gate.mode,
                gate.f_clk_hz,
            )
            self.assertTrue(res.ok)
            captured_ids = {id(pin.signal) for pin in caps.values()}
            captured_refs = [weakref.ref(pin.signal) for pin in caps.values()]
        self.assertEqual(self.control_runs(gate), 1)
        return captured_ids, captured_refs

    def test_captured_signals_are_retained_after_caller_references_drop(self):
        """The wrapper keeps every captured `Signal` strongly, observed
        through `weakref` after the caller's `caps` are gone: this holds on
        any runtime, whether or not the allocator ever recycles an address."""
        import gc

        gate = self.install_gate()
        _captured_ids, captured_refs = self.capture_dut_burst(gate)
        gc.collect()
        self.assertEqual(len(captured_refs), 4)
        dead = sum(ref() is None for ref in captured_refs)
        self.assertEqual(
            dead,
            0,
            f"{dead} of {len(captured_refs)} captured Signal objects were freed once the "
            "caller dropped them: install() is not retaining its captures, so a later "
            "model-only Signal can land on a recycled id() and fire spi_ceiling_compressed",
        )

    def test_freed_capture_address_reuse_never_triggers_control_on_model_waveform(self):
        """Construct the #686 collision instead of sampling for it: a pool
        of `Signal`s held at once recovers any freed capture slot, and a
        wrapper that keeps its captures makes the pool provably disjoint
        from them."""
        import gc

        gate = self.install_gate()
        captured_ids, _captured_refs = self.capture_dut_burst(gate)
        # Two halves around gc.collect(): the first takes the blocks released
        # by refcount when `caps` dropped, the second those a cycle released;
        # gc.collect() itself would otherwise consume the former first.
        pool = [gate.Signal(gate.mode.idle, "sclk") for _ in range(self.POOL_SIZE)]
        gc.collect()
        pool += [gate.Signal(gate.mode.idle, "sclk") for _ in range(self.POOL_SIZE)]
        reused = [s for s in pool if id(s) in captured_ids]
        for sclk in reused:
            # The historical defect on demand: a model-only waveform that
            # merely landed on a freed capture's address.
            m_sclk, m_mosi, m_miso, m_cs = gate.burst_on(sclk)
            m_res = gate.bench.check_burst(
                m_sclk, m_mosi, m_miso, m_cs, gate.mode, gate.f_clk_hz
            )
            self.assertTrue(m_res.ok)
            self.assertEqual(
                self.control_runs(gate),
                1,
                "a model-only waveform on a recycled capture address fired "
                "spi_ceiling_compressed: the gate keys on id(), not on a retained Signal",
            )
        self.assertTrue(
            captured_ids.isdisjoint(id(s) for s in pool),
            f"{len(reused)} of {len(pool)} freshly allocated Signals took the id() of a "
            "captured Signal: the wrapper is not keeping its captures alive",
        )
        # Identical transitions on fresh objects: the gate is identity
        # (`is`), not waveform equality, so a same-payload burst stays silent.
        m_sclk, m_mosi, m_miso, m_cs = gate.make_burst()
        m_res = gate.bench.check_burst(m_sclk, m_mosi, m_miso, m_cs, gate.mode, gate.f_clk_hz)
        self.assertTrue(m_res.ok)
        self.assertEqual(
            self.control_runs(gate),
            1,
            "model-only waveforms must never fire spi_ceiling_compressed",
        )


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
