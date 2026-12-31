"""Regression tests for the USB receive evidence grader and publisher."""

import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

import usb_ls_rx_netlist as runner


# Replay the route-matched simulation results through the same grader as a new run.
ARTIFACTS = (runner.REPO / "verification/records/firmware-usb-ls-rx"
             / "artifacts/20261229-021946-583fbf8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ReceiveGrading(unittest.TestCase):
    def test_clock_and_pin_offsets_are_fixed_by_the_receive_program(self):
        sdc = (runner.FROZEN / f"{runner.TOP}.sdc").read_text()
        with mock.patch.dict(os.environ, PE_SDF_CLOCK_NS="16.6667"):
            self.assertEqual(runner.usb_alignment(sdc), {
                "clock_period_ns": 20.0, "drive_offset_ns": 4.0,
                "sample_offset_ns": 16.0, "output_delay_ns": 4.0,
            })
            self.assertEqual(os.environ["PE_SDF_CLOCK_NS"], "16.6667")

    def test_routed_corners_and_early_enable_pulse(self):
        for label, corner in zip(("typ", "slow", "fast"), runner.CORNERS):
            with self.subTest(corner=corner):
                cell = ARTIFACTS / label / corner
                env = read(cell / "klt-functional-verification.json")
                report = read(cell / "protocol-report.json")
                prep = read(cell.parent / "results.json")["prepare"]
                sdf = prep["sdf"][corner]["normalized_sha256"]
                self.assertEqual(runner.grade("sdf", env, 0, report, sdf), [])

                # D+ enabled at 1 ns, disabled at 2 ns. The 3 ns mask and
                # all packet/delay checks still pass.
                report["pin_events"]["uio_oe"].update(count=2, min_delay_ps=1000, max_delay_ps=2000)
                self.assertTrue(any("uio_oe" in reason for reason in
                                    runner.grade("sdf", env, 0, report, sdf)))
                del report["pin_events"]["uio_oe"]
                self.assertTrue(runner.grade("sdf", env, 0, report, sdf))

    def test_last_transition_must_precede_the_sample_even_if_count_is_zero(self):
        corner = runner.CORNERS[0]
        cell = ARTIFACTS / "typ" / corner
        env = read(cell / "klt-functional-verification.json")
        report = read(cell / "protocol-report.json")
        sdf = read(cell.parent / "results.json")["prepare"]["sdf"][corner]["normalized_sha256"]
        report["alignment_ps"]["observe_offset"] = 16000
        report["pin_events"]["uio_out"]["max_delay_ps"] = 15999
        self.assertEqual(runner.grade("sdf", env, 0, report, sdf), [])
        report["pin_events"]["uio_out"]["max_delay_ps"] = 16000
        self.assertTrue(runner.grade("sdf", env, 0, report, sdf))
        report["alignment_ps"]["observe_offset"] = 16001
        self.assertTrue(runner.grade("sdf", env, 0, report, sdf))

    def test_each_control_requires_its_receive_assertion(self):
        gates = ARTIFACTS / "gates"
        names = ("mutant-eng1-wait_cnt0-stuck0", "mutant-uio_oe3-stuck0")
        for name, other in (names, names[::-1]):
            with self.subTest(mutant=name):
                env = read(gates / name / "klt-functional-verification.json")
                self.assertEqual(runner.grade("control", env, 3, None, None, name=name), [])
                self.assertTrue(runner.grade("control", env, 3, None, None, name=other))
                env["tests"][0]["error_message"] = "bank 0 PM_CRC 0x0000 != 0x1315"
                self.assertTrue(runner.grade("control", env, 3, None, None, name=name))

    def test_cited_rtl_envelope_resolves_published_junit(self):
        decision = runner.REPO / "spec/decision-records/0035-low-speed-usb-receive-only.md"
        rtl_row = next(line for line in decision.read_text().splitlines() if line.startswith("| RTL |"))
        record = decision.parent / re.search(r"\]\(([^)]+\.md)\)", rtl_row)[1]
        link = re.search(r"\]\(([^)]+/klt-functional-verification\.json)\)", record.read_text())
        envelope = (record.parent / link[1]).resolve()
        results = read(envelope)["environment"]["results_xml"]
        xml = runner.results_report.resolve_results_xml(results)
        self.assertEqual(xml, envelope.parent / "results_icarus.xml")
        self.assertEqual(runner.sha(xml), results["sha256"])

    def test_publication_preserves_previous_run(self):
        with tempfile.TemporaryDirectory(dir=runner.REPO) as tmp:
            out = Path(tmp)
            previous = out / "prior" / "klt-functional-verification.json"
            previous.parent.mkdir()
            original = json.dumps({"engine": "verilator", "note": str(runner.REPO)})
            previous.write_text(original)
            with mock.patch.object(runner, "prepare") as prepare:
                with self.assertRaises(SystemExit) as refused, contextlib.redirect_stderr(io.StringIO()):
                    runner.main(["gates", "--out", str(out)])
                self.assertEqual(refused.exception.code, 2)
                prepare.assert_not_called()
            self.assertEqual(previous.read_text(), original)
            self.assertEqual(list(out.iterdir()), [previous.parent])


@unittest.skipUnless(os.environ.get("USB_LS_RX_ROUTED_TEST") == "1",
                     "set USB_LS_RX_ROUTED_TEST=1 with the route-matched PDK to simulate the pulse")
class RoutedEnablePulse(unittest.TestCase):
    def test_d_plus_pulse_between_edge_and_sample(self):
        corner = runner.CORNERS[0]
        pdk = Path(os.environ.get("PDK_ROOT") or Path.home() / "share/pdk")
        runner.SCRATCH.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=runner.SCRATCH) as tmp:
            run = Path(tmp)
            prep = runner.prepare(run, pdk, [corner])
            # Wait for a report strobe after handoff so the pulse falls
            # inside a receive capture, independent of serial load length.
            fault = """
 initial begin
   wait (uio_oe === 8'h18);
   @(posedge uio_out[4]);
   @(posedge clk);
   #1 force uio_oe[0] = 1'b1;
   #1 release uio_oe[0];
 end
"""
            text = prep["sim"].read_text()
            mutant = run / "pulse.v"
            mutant.write_text("`timescale 1ns/1ps\n" + text.replace("endmodule", fault + "endmodule", 1))
            result = runner.run_one("pulse", "sdf", run, mutant, prep, corner, None)
            self.assertFalse(result["as_required"])
            self.assertEqual(result["rc"], 3)
            env = read(run / "pulse/klt.json")
            failure, = env["tests"]
            self.assertEqual(failure["name"], "test_receive_envelope")
            self.assertEqual(failure["error_type"], "AssertionError")
            self.assertEqual(failure["error_message"].splitlines()[0],
                             "uio_oe changed 2 time(s) during receive capture")
            report = read(run / "pulse/protocol-report.json")
            self.assertEqual(report["contract_violation_count"], 0)
            self.assertEqual(report["pin_events"]["uio_oe"],
                             dict(count=2, zero_delay=0, min_delay_ps=1000, max_delay_ps=2000))


if __name__ == "__main__":
    unittest.main()
