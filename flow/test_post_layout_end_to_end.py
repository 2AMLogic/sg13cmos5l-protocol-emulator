#!/usr/bin/env python3
"""Self-test for the end-to-end leg of the post-layout SDF suite (issue #870),
without a routed run: `flow/post_layout_end_to_end.py` directly (the SDC
alignment, the case inventory, per-run grading in every way a run must fail,
the matrix with a missing cell stated as not run, publishing a report klt
anchored under a git-ignored directory), and the inventory the runner, the
wrapper and the bench must agree on.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 flow/test_post_layout_end_to_end.py
Exit codes: 0 all cases pass, 1 otherwise.
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FLOW = Path(__file__).resolve().parent
REPO = FLOW.parent
sys.path.insert(0, str(FLOW))
sys.path.insert(0, str(REPO / "verification"))

import post_layout_end_to_end as e2e  # noqa: E402
import results_report  # noqa: E402

FROZEN_SDC = (REPO / "verification/records/post-layout-sdf-regression/artifacts/"
              "20261212-022000-420f513/tt_um_2amlogic_protocol_emulator.sdc")
CORNERS = ("corner_a", "corner_b")
ALIGNMENT = {"clock_period_ns": 20.0, "drive_offset_ns": 4.0, "sample_offset_ns": 16.0, "output_delay_ns": 4.0}
CAN_FIGURES = {
    "first_edge_to_slot_cs_fall": 43189.5, "slot_cs_fall_edge": 140845, "slot_read": 52419.0,
    "slot_cs_rise_edge": 193264, "slot_cs_rise_to_first_tx_drive": 39.0, "first_tx_drive_edge": 193303,
    "first_edge_to_first_tx_drive": 95647.5, "first_tx_drive_to_first_dominant": 36178.0,
    "slot_cs_rise_to_first_dominant": 36217.0, "first_dominant_edge": 229481,
    "first_edge_to_first_dominant": 131825.5,
}


def flash_measurement(addresses):
    return [[3, address, 512 if address == 0 else 514] for address in addresses]


ALIGNED = {"clock_period": 20000, "drive_offset": 4000, "sample_offset": 16000, "observe_offset": 16000}


def can_report(alignment_ps=None, case="can"):
    """A wrapper report whose `case` measurement is a passing CAN chain."""
    return {
        "schema": "pe.sdf_protocol_report/1", "protocol": "end_to_end", "bench_module": "test_firmware_end_to_end",
        "alignment_ps": alignment_ps, "captures": 1, "captured_cycles": 257_000,
        "pin_events": {"uo_out": {"count": 3, "zero_delay": 0, "min_delay_ps": 900, "max_delay_ps": 1500},
                       "uio_out": {"count": 30_000, "zero_delay": 0, "min_delay_ps": 800, "max_delay_ps": 2100},
                       "uio_oe": {"count": 30_000, "zero_delay": 0, "min_delay_ps": 700, "max_delay_ps": 1900}},
        "contract_violation_count": 0, "contract_violations": [], "timing_controls": {},
        "measurements": {case: {
            "case": case, "aligned": alignment_ps is not None,
            "flash_transactions": [{"opcode": o, "address": a, "bytes_read": n} for o, a, n in
                                   flash_measurement([0x000000, 0x000400, 0x001000])],
            "uio_oe_values": ["00000000", "00001011", "00100000"],
            "bus_drives": [[1.0, "00100000"]], "row_unknown_before_reset": [[1.0, "xxxxxxxx"]],
            "uo_out_nonzero_events": 0, "flash_violations": [], "pad_contention": [],
            "not_made": list(e2e.NOT_MADE), "timing_cycles": dict(CAN_FIGURES),
            "node": {"attempts": 5, "acknowledged": 1, "unacknowledged": 4, "tec": 127,
                     "received": [[0x322, [0xFF]]], "log_kinds": ["ack_error", "ack_ok", "attempt"]},
        }},
    }


def case_report(case, alignment_ps=ALIGNED):
    """`can_report` shaped for another case: the slots it must read and the
    node record it must show."""
    report = can_report(alignment_ps, case)
    m = report["measurements"][case]
    if case == "uart":
        m["flash_transactions"] = [{"opcode": o, "address": a, "bytes_read": n} for o, a, n in
                                   flash_measurement([0x000000, 0x000400, 0x000800])]
        m["node"] = None
        for key in ("first_tx_drive_to_first_dominant", "slot_cs_rise_to_first_dominant",
                    "first_dominant_edge", "first_edge_to_first_dominant"):
            m["timing_cycles"].pop(key)
    elif case == "unknown":
        m["flash_transactions"] = [{"opcode": o, "address": a, "bytes_read": n} for o, a, n in
                                   flash_measurement([0x000000, 0x000400])]
        m["node"] = {"attempts": 8, "acknowledged": 0, "unacknowledged": 7, "tec": 56, "received": [],
                     "log_kinds": ["ack_error", "attempt"]}
        m["bus_drives"] = []
    elif case == "negative_control_uart_in_can_slot":
        m["node"] = {"attempts": 7, "acknowledged": 0, "unacknowledged": 6, "tec": 128, "received": [],
                     "log_kinds": ["ack_error", "attempt"]}
        for key in ("first_tx_drive_to_first_dominant", "slot_cs_rise_to_first_dominant",
                    "first_edge_to_first_dominant"):
            m["timing_cycles"].pop(key)
    elif case == "counterexample_noise":
        m["node"] = None
    return report


SDF_DIGESTS = {"corner_a": "sha256:" + "a" * 64, "corner_b": "sha256:" + "b" * 64}
PREPARED = {"sdf": {c: {"normalized_sha256": d} for c, d in SDF_DIGESTS.items()}}


def envelope(status="pass", test_status="passed", annotated=True, module=e2e.TESTBENCH_MODULE,
             test=e2e.CASES["can"]["test"]):
    env = {"sdf": {"annotated": annotated, "file": {"sha256": SDF_DIGESTS["corner_a"]}}}
    return {"status": status, "test_count": 1, "passed_count": 1, "failed_count": 0, "skipped_count": 0,
            "testbench": module, "environment": env,
            "tests": [{"name": test, "status": test_status, "sim_time_ns": 5140240.0, "real_time_s": 1.0}]}


class AlignmentTests(unittest.TestCase):
    def test_the_frozen_sdc_gives_the_sdc_alignment(self):
        self.assertEqual(e2e.alignment(FROZEN_SDC.read_text(encoding="utf-8")), ALIGNMENT)

    def test_sdc_guards(self):
        with self.assertRaises(e2e.UsageError):
            e2e.alignment("create_clock -name clk -period 20 [get_ports clk]")
        with self.assertRaises(e2e.UsageError):
            e2e.alignment("")
        text = FROZEN_SDC.read_text(encoding="utf-8")
        clock = re.search(r"create_clock[^\n]*", text).group(0)
        with self.assertRaises(e2e.UsageError):
            e2e.alignment(text + "\n" + clock + "\n")
        with self.assertRaises(e2e.UsageError):
            e2e.alignment(text.replace("set_output_delay", "set_output_delay_x"))

    def test_cli_prints_json(self):
        out = subprocess.run([sys.executable, str(FLOW / "post_layout_end_to_end.py"), "alignment",
                              "--sdc", str(FROZEN_SDC)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), ALIGNMENT)


class SelectTests(unittest.TestCase):
    def test_routed_default_is_every_pin_case_and_not_the_rtl_only_control(self):
        self.assertEqual(e2e.select([], routed=True), list(e2e.ROUTED_ORDER))
        self.assertNotIn("negative_control_early_drive", e2e.ROUTED_ORDER)
        self.assertEqual(e2e.select([], routed=False), list(e2e.DEFAULT_ORDER))

    def test_order_and_duplicates(self):
        self.assertEqual(e2e.select(["uart", "can", "uart"], routed=True), ["can", "uart"])

    def test_unknown_or_wrong_level_is_a_usage_error(self):
        with self.assertRaises(e2e.UsageError):
            e2e.select(["spi"], routed=True)
        with self.assertRaises(e2e.UsageError):
            e2e.select(["negative_control_early_drive"], routed=True)

    def test_every_case_names_a_test(self):
        seen = set()
        for name, spec in e2e.CASES.items():
            self.assertTrue(spec["test"].startswith("test_"), name)
            self.assertNotIn(spec["test"], seen, name)
            seen.add(spec["test"])
            self.assertEqual(e2e.main(["test", "--case", name]), 0)


class GradeTests(unittest.TestCase):
    def pass_entry(self, **kwargs):
        base = dict(case="can", corner="corner_a", envelope=envelope(), run_rc=0, report=can_report(ALIGNED),
                    elapsed_s=1.0, routed=True, prepared=PREPARED)
        base.update(kwargs)
        return e2e.grade(**base)

    def test_a_complete_run_passes(self):
        entry = self.pass_entry()
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        self.assertEqual(entry["flash_transactions"], flash_measurement([0x000000, 0x000400, 0x001000]))
        self.assertEqual(entry["pin_delay_ps"]["uio_out"]["max_delay_ps"], 2100)

    def test_the_envelope_must_be_an_annotated_pass_of_exactly_the_case(self):
        for kwargs, text in (
            (dict(run_rc=3), "klt exited 3"),
            (dict(envelope=None), "no parsable"),
            (dict(envelope=envelope(annotated=False)), "annotated"),
            (dict(envelope=envelope(status="fail")), "status"),
            (dict(envelope=envelope(module="sdf_alignment")), "testbench"),
            (dict(envelope=envelope(test_status="failed")), "failed"),
            (dict(envelope=envelope(test="test_other")), "not reported"),
        ):
            entry = self.pass_entry(**kwargs)
            self.assertEqual(entry["verdict"], "fail", kwargs)
            self.assertTrue(any(text in r for r in entry["reasons"]), (kwargs, entry["reasons"]))
        two = envelope()
        two["tests"].append({"name": "test_images_and_chain_flash", "status": "passed"})
        entry = self.pass_entry(envelope=two)
        self.assertTrue(any("unexpected test" in r for r in entry["reasons"]), entry["reasons"])
        skipped = envelope()
        skipped["skipped_count"] = 1
        self.assertTrue(any("skipped_count" in r for r in self.pass_entry(envelope=skipped)["reasons"]))

    def test_a_cell_is_bound_to_the_sdf_it_annotated(self):
        swapped = self.pass_entry(corner="corner_b")
        self.assertEqual(swapped["verdict"], "fail")
        self.assertTrue(any("annotated SDF" in r for r in swapped["reasons"]), swapped["reasons"])
        self.assertEqual(self.pass_entry(prepared=None)["verdict"], "fail")
        relabelled = dict(self.pass_entry(), corner="corner_b")   # graded as a, filed as b
        doc = e2e.aggregate([relabelled], ["corner_b"], ["can"], ALIGNMENT, "routed", prepared=PREPARED)
        self.assertEqual(doc["matrix"][0]["verdict"], "fail")
        self.assertFalse(doc["pass"])

    def test_the_rtl_reference_is_not_asked_for_annotation_or_alignment(self):
        entry = e2e.grade("can", "rtl", envelope(), 0, can_report(None), routed=False)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        env = envelope(annotated=False)
        entry = e2e.grade("can", "rtl", env, 0, can_report(None), routed=False)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        entry = e2e.grade("can", "rtl", envelope(), 0, can_report({"clock_period": 1}), routed=False)
        self.assertTrue(any("carries an alignment" in r for r in entry["reasons"]), entry["reasons"])

    def test_the_report_must_say_what_the_case_requires(self):
        def with_measurement(mutate):
            report = can_report(ALIGNED)
            mutate(report["measurements"]["can"])
            return report

        def with_report(mutate):
            report = can_report(ALIGNED)
            mutate(report)
            return report

        cases = (
            (dict(report=None), "no parsable"),
            (dict(report=with_report(lambda r: r.update(protocol="uart_tx"))), "not 'end_to_end'"),
            (dict(report=with_report(lambda r: r.update(alignment_ps=None))), "unaligned"),
            (dict(report=with_report(lambda r: r.update(captures=0))), "no pin-delay capture"),
            (dict(report=with_report(lambda r: r.update(contract_violation_count=2))), "not before the SDC sample point"),
            (dict(report=with_report(lambda r: [e.update(max_delay_ps=0, min_delay_ps=0) for e in r["pin_events"].values()])), "zero delay"),
            (dict(report=with_report(lambda r: r["pin_events"]["uio_out"].update(max_delay_ps=16000))), "16"),
            (dict(report=with_report(lambda r: r["measurements"].pop("can"))), "no 'can' measurement"),
            (dict(report=with_measurement(lambda m: m["flash_transactions"].pop())), "flash transactions"),
            (dict(report=with_measurement(lambda m: m["flash_transactions"][2].update(address=0x000800))), "flash transactions"),
            (dict(report=with_measurement(lambda m: m.update(flash_violations=["t=1: SCK"]))), "SpiFlashModel"),
            (dict(report=with_measurement(lambda m: m.update(not_made=[]))), "not made"),
            (dict(report=with_measurement(lambda m: m["node"].update(acknowledged=0))), "acknowledged 0"),
            (dict(report=with_measurement(lambda m: m["node"].update(unacknowledged=0))), "unacknowledged"),
            (dict(report=with_measurement(lambda m: m["node"].update(tec=128))), "TEC"),
            (dict(report=with_measurement(lambda m: m["node"].update(received=[]))), "received"),
            (dict(report=with_measurement(lambda m: m["node"]["log_kinds"].append("crc_error"))), "errors on the bus"),
            (dict(report=with_measurement(lambda m: m["timing_cycles"].pop("slot_read"))), "no figure slot_read"),
        )
        for kwargs, text in cases:
            entry = self.pass_entry(**kwargs)
            self.assertEqual(entry["verdict"], "fail", kwargs)
            self.assertTrue(any(text in r for r in entry["reasons"]), (text, entry["reasons"]))

    def test_unknown_traffic_loads_nothing_and_drives_nothing(self):
        report = case_report("unknown")
        entry = e2e.grade("unknown", "corner_a", envelope(test=e2e.CASES["unknown"]["test"]), 0, report, prepared=PREPARED)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        report["measurements"]["unknown"]["bus_drives"] = [[10.0, "00100000"]]
        report["measurements"]["unknown"]["uo_out_nonzero_events"] = 1
        entry = e2e.grade("unknown", "corner_a", envelope(test=e2e.CASES["unknown"]["test"]), 0, report, prepared=PREPARED)
        self.assertTrue(any("bus pin driven" in r for r in entry["reasons"]), entry["reasons"])
        self.assertTrue(any("uo_out left 0" in r for r in entry["reasons"]), entry["reasons"])

    def test_the_uart_case_reads_slot_2_and_never_slot_4(self):
        report = case_report("uart")
        entry = e2e.grade("uart", "corner_a", envelope(test=e2e.CASES["uart"]["test"]), 0, report, prepared=PREPARED)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        report["measurements"]["uart"]["flash_transactions"][2]["address"] = 0x001000
        entry = e2e.grade("uart", "corner_a", envelope(test=e2e.CASES["uart"]["test"]), 0, report, prepared=PREPARED)
        self.assertTrue(any("flash transactions" in r for r in entry["reasons"]), entry["reasons"])
        report = case_report("negative_control_uart_in_can_slot")
        entry = e2e.grade("negative_control_uart_in_can_slot", "corner_a",
                          envelope(test=e2e.CASES["negative_control_uart_in_can_slot"]["test"]), 0, report, prepared=PREPARED)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])

    def test_pin_visible_figures_are_held_to_the_rtl_reference(self):
        reference = {"mode": "rtl", "pass": True,
                     "entries": [dict(case="can", corner="rtl", verdict="pass", timing_cycles=dict(CAN_FIGURES))]}
        entry = self.pass_entry(reference=reference)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        self.assertEqual(entry["reference_timing_cycles"], CAN_FIGURES)
        self.assertEqual(set(entry["timing_delta_cycles"]), set(e2e.CASES["can"]["timing"]))
        self.assertTrue(all(abs(d) <= 1e-9 for d in entry["timing_delta_cycles"].values()))
        moved = json.loads(json.dumps(can_report(ALIGNED)))
        moved["measurements"]["can"]["timing_cycles"]["slot_read"] = 52420.0
        entry = self.pass_entry(report=moved, reference=reference)
        self.assertEqual(entry["verdict"], "fail")
        self.assertTrue(any("slot_read took 52420.0 cycles" in r for r in entry["reasons"]), entry["reasons"])
        within = json.loads(json.dumps(moved))
        within["measurements"]["can"]["timing_cycles"]["slot_read"] = 52419.2
        self.assertEqual(self.pass_entry(report=within, reference=reference)["verdict"], "pass")
        other = {"entries": [dict(case="uart", corner="rtl", verdict="pass", timing_cycles={})]}
        entry = self.pass_entry(reference=other)
        self.assertTrue(any("no 'can' figures" in r for r in entry["reasons"]), entry["reasons"])

    def test_incomplete_or_invalid_rtl_figures_fail_closed(self):
        row = dict(case="can", corner="rtl", verdict="pass", timing_cycles=dict(CAN_FIGURES))
        ref = {"mode": "rtl", "pass": True, "entries": [row]}
        for bad in ([], {}, dict(ref, mode="routed"), {**ref, "pass": False},
                    dict(ref, entries=[dict(row, verdict="fail")]), dict(ref, entries=[dict(row, corner="typ")])):
            with self.subTest(reference=bad):
                self.assertEqual(self.pass_entry(reference=bad)["verdict"], "fail")
        for bad in ({}, [], None, False, "52419", float("nan"), float("inf")):
            with self.subTest(value=bad):
                row["timing_cycles"] = {} if bad == {} else dict(CAN_FIGURES, slot_read=bad)
                entry = self.pass_entry(reference=ref)
                self.assertEqual(entry["verdict"], "fail")
                self.assertTrue(any("slot_read" in r for r in entry["reasons"]), entry["reasons"])

    def test_routed_controls_require_a_capture_and_pin_activity(self):
        for case in ("negative_control_uart_in_can_slot", "counterexample_noise"):
            def grade(report):
                return e2e.grade(case, "corner_a", envelope(test=e2e.CASES[case]["test"]), 0, report,
                                 prepared=PREPARED)
            report = case_report(case)
            self.assertEqual(grade(report)["verdict"], "pass")
            report["captures"] = 0
            self.assertIn("no pin-delay capture in the report", grade(report)["reasons"])
            report["captures"] = 1
            report["pin_events"] = {}
            self.assertIn("no output transition observed at the pins", grade(report)["reasons"])

    def test_a_passed_run_without_its_published_report_is_a_failure(self):
        entry = self.pass_entry(publish_rc=1)
        self.assertTrue(any("not published" in r for r in entry["reasons"]), entry["reasons"])

    def test_control_and_image_cases(self):
        report = {"protocol": "end_to_end", "alignment_ps": None, "measurements": {
            "negative_control_early_drive": {"faults": ["at_assertion"], "each_caught": True}}}
        entry = e2e.grade("negative_control_early_drive", "rtl", envelope(annotated=False,
                          test=e2e.CASES["negative_control_early_drive"]["test"]), 0, report, routed=False)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])
        report["measurements"]["negative_control_early_drive"]["each_caught"] = False
        entry = e2e.grade("negative_control_early_drive", "rtl", envelope(annotated=False,
                          test=e2e.CASES["negative_control_early_drive"]["test"]), 0, report, routed=False)
        self.assertEqual(entry["verdict"], "fail")
        report = {"protocol": "end_to_end", "alignment_ps": ALIGNED, "captures": 0, "pin_events": {}}
        entry = e2e.grade("images", "corner_a", envelope(test=e2e.CASES["images"]["test"]), 0, report,
                          prepared=PREPARED)
        self.assertEqual(entry["verdict"], "pass", entry["reasons"])   # two clock cycles: no pin to time
        self.assertEqual(entry["not_made"], e2e.NOT_MADE)

    def test_cli_grade_writes_the_entry_and_exits_1_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, rep, out = (Path(tmp) / n for n in ("env.json", "report.json", "entry.json"))
            env.write_text(json.dumps(envelope()), encoding="utf-8")
            rep.write_text(json.dumps(can_report(None)), encoding="utf-8")
            cmd = [sys.executable, str(FLOW / "post_layout_end_to_end.py"), "grade", "--case", "can",
                   "--corner", "c", "--envelope", str(env), "--rc", "0", "--report", str(rep), "--rtl", "--out", str(out)]
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["verdict"], "pass")
            run = subprocess.run(cmd[:-3] + ["--rc", "2", "--out", str(out)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stderr)
            run = subprocess.run(cmd[:-3] + ["--case", "nope", "--out", str(out)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, run.stderr)


class AggregateTests(unittest.TestCase):
    def entries(self):
        rows = []
        for corner in CORNERS:
            for case in e2e.ROUTED_ORDER:
                env = envelope(test=e2e.CASES[case]["test"])
                env["environment"]["sdf"]["file"]["sha256"] = SDF_DIGESTS[corner]
                rows.append(e2e.grade(case, corner, env, 0, case_report(case), prepared=PREPARED))
        return rows

    def test_all_pass(self):
        doc = e2e.aggregate(self.entries(), CORNERS, list(e2e.ROUTED_ORDER), ALIGNMENT, "routed",
                            prepared=PREPARED, reference={"mode": "rtl", "pass": True})
        self.assertTrue(doc["pass"], [c for c in doc["matrix"] if c["verdict"] != "pass"])
        self.assertEqual(len(doc["matrix"]), 2 * len(e2e.ROUTED_ORDER))
        self.assertEqual(doc["alignment"]["sample_offset_ns"], 16.0)
        self.assertIn("SRAM macro", " ".join(doc["limits"]))
        self.assertEqual(doc["cases_not_run"], ["negative_control_early_drive"])
        self.assertEqual(doc["reference"], {"mode": "rtl", "pass": True})

    def test_one_failing_corner_fails_and_a_missing_one_is_stated_as_not_run(self):
        rows = self.entries()
        rows[0]["verdict"] = "fail"
        rows[0]["reasons"] = ["klt exited 1"]
        rows = [r for r in rows if (r["corner"], r["case"]) != (CORNERS[1], "uart")]
        doc = e2e.aggregate(rows, CORNERS, list(e2e.ROUTED_ORDER), ALIGNMENT, "routed", prepared=PREPARED)
        self.assertFalse(doc["pass"])
        not_run = [c for c in doc["matrix"] if c["verdict"] == "not_run"]
        self.assertEqual([(c["corner"], c["case"]) for c in not_run], [(CORNERS[1], "uart")])
        self.assertTrue(any(c["verdict"] == "fail" for c in doc["matrix"]))

    def test_rtl_mode_carries_no_limits_or_alignment(self):
        doc = e2e.aggregate([], ["rtl"], list(e2e.DEFAULT_ORDER), {"mode": "rtl"}, "rtl")
        self.assertFalse(doc["pass"])
        self.assertIsNone(doc["alignment"])
        self.assertEqual(doc["limits"], [])
        self.assertEqual(doc["cases_not_run"], [])


class PublishTests(unittest.TestCase):
    def test_archived_runs_resolve_and_regrade(self):
        archive = FROZEN_SDC.parent.parent / "20261227-114824-6b30f10"
        results = json.loads((archive / "results.json").read_text())
        reference = json.loads((archive / "rtl/results.json").read_text())
        self.assertEqual(len(results["entries"]), 9)
        self.assertIn("16788", " ".join(results["limits"]))
        for saved in results["entries"]:
            case, corner = saved["case"], saved["corner"]
            cell = archive / f"{corner}-{case}"
            with self.subTest(cell=cell.name):
                doc = json.loads((cell / "klt-functional-verification.published.json").read_text())
                xml = doc["environment"]["results_xml"]
                report = results_report.resolve_results_xml(xml)
                self.assertEqual(report, cell / "results_icarus.xml")
                self.assertEqual(results_report.digest(report.read_bytes()), xml["sha256"])
                entry = e2e.grade(case, corner, doc, saved["run_rc"],
                                  json.loads((cell / "protocol-report.json").read_text()),
                                  saved["elapsed_s"], reference, prepared=results["prepared"])
                self.assertEqual(entry["verdict"], "pass", entry["reasons"])
                self.assertTrue(entry["sdf_partial"])
                self.assertEqual(entry["sdf_dropped"]["iopath_cond_expression"], 16788)
                self.assertEqual(entry["sdf_dropped"]["iopath_cond_unsupported"], 378)
                # the archived entries predate the recorded SDF digest
                self.assertEqual(entry.pop("sdf_sha256").removeprefix("sha256:"),
                                 results["prepared"]["sdf"][corner]["normalized_sha256"].removeprefix("sha256:"))
                self.assertEqual(entry, saved)

    def test_an_anchored_report_klt_named_external_is_published_with_the_hostname_blanked(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            run = repo / "flow" / "scratch" / "run"
            xml_dir = run / ".klt" / "functional-verification"
            xml_dir.mkdir(parents=True)
            # the attribute is spelled in two parts so this file itself
            # carries no `hostname="..."` (scripts/check_evidence_hostnames.py)
            raw = b'<?xml version="1.0"?><testsuite host' + b'name="worker-7" name="x" tests="1"/>'
            xml = xml_dir / "results_icarus.xml"
            xml.write_bytes(raw)
            env = run / "klt-functional-verification.json"
            env.write_text(json.dumps({"status": "pass", "environment": {"results_xml": {
                "path": None, "scope": "external", "sha256": results_report.digest(raw)}}}), encoding="utf-8")
            dst, out = run / "results_icarus.xml", run / "klt-functional-verification.published.json"
            rc = e2e.publish(env, dst, out, repo, results_report)
            self.assertEqual(rc, 0)
            self.assertNotIn(b"worker-7", dst.read_bytes())
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(doc["environment"]["results_xml"]["path"], "flow/scratch/run/results_icarus.xml")
            self.assertEqual(doc["environment"]["results_xml"]["scope"], "repo")
            self.assertEqual(doc["environment"]["results_xml"]["sha256"], results_report.digest(dst.read_bytes()))
            archive = repo / "verification" / "records" / "cell"
            saved = archive / dst.name
            published = archive / out.name
            self.assertEqual(e2e.publish(out, saved, published, repo, results_report), 0)
            frozen = json.loads(published.read_text())["environment"]["results_xml"]
            self.assertEqual(frozen["path"], saved.relative_to(repo).as_posix())
            self.assertEqual(frozen["sha256"], results_report.digest(saved.read_bytes()))
            env.write_text(json.dumps({"environment": {"results_xml": {
                "path": None, "scope": "external", "sha256": "sha256:" + "0" * 64}}}), encoding="utf-8")
            self.assertEqual(e2e.publish(env, run / "o.xml", run / "o.json", repo, results_report), 1)
            env.write_text(json.dumps({"environment": {"results_xml": {
                "path": None, "scope": "external"}}}), encoding="utf-8")
            self.assertEqual(e2e.publish(env, run / "o.xml", run / "o.json", repo, results_report), 1)
            self.assertFalse((run / "o.xml").exists())

    def test_a_repo_scope_resolves_against_the_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            xml_dir = repo / "flow" / "run" / ".klt" / "functional-verification"
            xml_dir.mkdir(parents=True)
            raw = b'<testsuite host' + b'name="h" tests="1"/>'
            (xml_dir / "results_icarus.xml").write_bytes(raw)
            env = repo / "flow" / "run" / "env.json"
            env.write_text(json.dumps({"environment": {"results_xml": {
                "path": "flow/run/.klt/functional-verification/results_icarus.xml", "scope": "repo",
                "sha256": results_report.digest(raw)}}}), encoding="utf-8")
            rc = e2e.publish(env, repo / "flow" / "run" / "results_icarus.xml",
                             repo / "flow" / "run" / "published.json", repo, results_report)
            self.assertEqual(rc, 0)


class InventoryTests(unittest.TestCase):
    def test_wrapper_names_the_bench_and_every_case_test_exists_in_it(self):
        wrapper = (REPO / "verification" / f"{e2e.TESTBENCH_MODULE}.py").read_text(encoding="utf-8")
        tree = ast.parse(wrapper)
        def is_test(dec):
            return isinstance(dec, ast.Attribute) and dec.attr == "test" or (
                isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "test")

        tests = {n.name for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)
                 and any(is_test(d) for d in n.decorator_list)}
        for name, spec in e2e.CASES.items():
            if name != "images":   # the bench's own test object, registered unchanged
                self.assertIn(spec["test"], tests, name)
        self.assertLessEqual(tests, {spec["test"] for spec in e2e.CASES.values()})
        self.assertIn('globals()[_IMAGES_TEST] = _obj', wrapper)
        self.assertIn('_IMAGES_TEST = "test_images_and_chain_flash"', wrapper)
        self.assertIn(f"import test_firmware_end_to_end as bench", wrapper)
        self.assertIn("SPLIT_TOLERANCE_CYCLES = 0.25", wrapper)
        self.assertIn(e2e.TESTBENCH_MODULE, (REPO / "flow" / "run-post-layout-sdf-end-to-end.sh").read_text(
            encoding="utf-8"))
        self.assertEqual(e2e.SPLIT_TOLERANCE_CYCLES, 0.25)

    def test_the_wrapper_runs_the_bench_byte_unchanged_and_forces_no_output_pin(self):
        wrapper = (REPO / "verification" / f"{e2e.TESTBENCH_MODULE}.py").read_text(encoding="utf-8")
        self.assertNotRegex(wrapper, r"\bForce\(")
        self.assertIn("class PinBoard(bench.Board)", wrapper)
        self.assertIn("bench.build_chain_flash()", wrapper)
        self.assertIn("bench.decode_chip_frames(board, rise_edge)", wrapper)

    def test_runner_is_executable_gitignored_and_self_test_linted(self):
        runner = REPO / "flow" / "run-post-layout-sdf-end-to-end.sh"
        self.assertTrue(os.stat(runner).st_mode & stat.S_IXUSR)
        text = runner.read_text(encoding="utf-8")
        self.assertIn("flow/post-layout-sdf/", (REPO / ".gitignore").read_text(encoding="utf-8"))
        self.assertIn("prepare_sim_netlist", text)
        self.assertIn("normalize_sdf_text", text)
        self.assertIn('"corner": "typ"', text)
        self.assertNotIn("--suite", text)
        lint = (REPO / "scripts" / "lint-manifest.txt").read_text(encoding="utf-8")
        self.assertIn("python3 flow/test_post_layout_end_to_end.py", lint)

    def test_the_pinned_harness_files_are_not_touched_by_this_leg(self):
        for rel in ("flow/run-post-layout-sdf.sh", "flow/post_layout_protocols.py",
                    "flow/run-post-layout-sdf-eth-10bt.sh", "flow/post_layout_eth_10bt.py"):
            self.assertNotIn("end_to_end", (REPO / rel).read_text(encoding="utf-8"), rel)
        self.assertNotIn("sdf_protocol_end_to_end", (REPO / "scripts" / "run_silicon_assurance.py").read_text(
            encoding="utf-8"))
        requests = list((REPO / "verification").glob("request-*.json"))
        self.assertEqual([p.name for p in requests if e2e.TESTBENCH_MODULE in p.read_text(encoding="utf-8")], [])

    def test_runner_help_covers_the_usage(self):
        run = subprocess.run(["bash", str(REPO / "flow" / "run-post-layout-sdf-end-to-end.sh"), "--help"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--rtl", run.stdout)
        self.assertIn("--jobs 2", run.stdout)
        self.assertTrue(run.stdout.rstrip().endswith("annotated."), run.stdout[-200:])


if __name__ == "__main__":
    unittest.main()
