#!/usr/bin/env python3
"""Unit tests for `flow/sdc_constraints.py` and the STA runner contracts.

Covers the positive flow-of-record SDC/STA artifacts and all Judge findings
from PR #538:
  1. Exact 42-port I/O coverage (18 non-clock inputs + 24 outputs), active-only
     `set_propagated_clock`, `-setup`/`-hold` uncertainty pairs, and
     `set_max_fanout` recorded in `electrical_rules_not_applied`.
  2. Zero shell `eval` in both STA runners + hostile cell/pin rejection and
     data-only JSON request generation.
  3. Strict SPEF annotation validation (passes the three frozen responses and
     `annotation_complete: true`; fails on missing block, zero counts,
     `delay_changed: false`, reader warnings, or unannotated nets/drivers
     outside `VGND`, `VPWR`, `ena`).
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FLOW_DIR = Path(__file__).resolve().parent
REPO_ROOT = FLOW_DIR.parent
sys.path.insert(0, str(FLOW_DIR))

import sdc_constraints as sc  # noqa: E402

FROZEN_SDC_DIR = (
    REPO_ROOT
    / "verification"
    / "records"
    / "sta-corner-sweep"
    / "artifacts"
    / "20261121-021116-a9c989e"
)
FROZEN_SDC = FROZEN_SDC_DIR / "tt_um_2amlogic_protocol_emulator.sdc"
FALLBACK_SDC = (
    REPO_ROOT
    / "verification"
    / "records"
    / "post-layout-sdf-regression"
    / "artifacts"
    / "20261014-111000-25a41c3"
    / "tt_um_2amlogic_protocol_emulator.sdc"
)


def _baseline_sdc_text() -> str:
    path = FROZEN_SDC if FROZEN_SDC.is_file() else FALLBACK_SDC
    return path.read_text(encoding="utf-8")


class SdcScopeAndParsingTests(unittest.TestCase):
    def test_tile_port_constants_cover_all_42_io_ports(self) -> None:
        self.assertEqual(len(sc.NON_CLOCK_INPUT_PORTS), 18)
        self.assertEqual(len(sc.OUTPUT_PORTS), 24)
        self.assertEqual(len(sc.TILE_IO_PORTS), 42)
        self.assertNotIn("clk", sc.TILE_IO_PORTS)

    def test_frozen_sdc_parses_with_exact_scope_and_electrical_rules(self) -> None:
        derived = sc.parse_sdc_text(
            _baseline_sdc_text(),
            source_name="tt_um_2amlogic_protocol_emulator.sdc",
        )
        self.assertEqual(derived["clock_period_ns"], 20.0)
        self.assertEqual(derived["input_delay_ns"], 4.0)
        self.assertEqual(set(derived["input_delay_ports"]), sc.NON_CLOCK_INPUT_PORTS)
        self.assertEqual(derived["output_delay_ns"], 4.0)
        self.assertEqual(set(derived["output_delay_ports"]), sc.OUTPUT_PORTS)
        self.assertEqual(derived["clock_uncertainty"], 0.25)
        self.assertEqual(
            derived["driving_cell"],
            {"cell": "sg13cmos5l_buf_4", "pin": "X"},
        )
        self.assertEqual(derived["output_load_pf"], 0.006)
        self.assertEqual(set(derived["output_load_ports"]), sc.OUTPUT_PORTS)
        self.assertTrue(derived["propagated_clock"])
        self.assertEqual(
            derived["not_expressible_in_request"],
            ["set_clock_transition", "set_timing_derate"],
        )
        self.assertEqual(
            derived["electrical_rules_not_applied"],
            ["set_max_fanout"],
        )

    def test_missing_single_output_delay_port_is_rejected(self) -> None:
        # Exact mutation Judge ran: remove uio_oe[0] output delay.
        lines = [
            ln
            for ln in _baseline_sdc_text().splitlines()
            if not (ln.startswith("set_output_delay") and "{uio_oe[0]}" in ln)
        ]
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"set_output_delay.*missing 1 port.*uio_oe\[0\]"
        ):
            sc.parse_sdc_text("\n".join(lines), require_propagated_clock=False)

    def test_missing_single_input_delay_port_is_rejected(self) -> None:
        lines = [
            ln
            for ln in _baseline_sdc_text().splitlines()
            if not (ln.startswith("set_input_delay") and "{ui_in[0]}" in ln)
        ]
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"set_input_delay.*missing 1 port.*ui_in\[0\]"
        ):
            sc.parse_sdc_text("\n".join(lines), require_propagated_clock=False)

    def test_missing_single_load_or_driving_cell_port_is_rejected(self) -> None:
        no_load = [
            ln
            for ln in _baseline_sdc_text().splitlines()
            if not (ln.startswith("set_load") and "{uo_out[7]}" in ln)
        ]
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"set_load -pin_load.*missing 1 port.*uo_out\[7\]"
        ):
            sc.parse_sdc_text("\n".join(no_load))

        no_drv = [
            ln
            for ln in _baseline_sdc_text().splitlines()
            if not (ln.startswith("set_driving_cell") and "{uio_in[3]}" in ln)
        ]
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"set_driving_cell.*missing 1 port.*uio_in\[3\]"
        ):
            sc.parse_sdc_text("\n".join(no_drv))

    def test_duplicate_or_unexpected_port_is_rejected(self) -> None:
        dup = _baseline_sdc_text() + (
            "\nset_output_delay 4.0000 -clock [get_clocks {clk}] "
            "-add_delay [get_ports {uo_out[0]}]\n"
        )
        with self.assertRaisesRegex(sc.SdcConstraintError, r"duplicate set_output_delay"):
            sc.parse_sdc_text(dup)

        wrong_dir = _baseline_sdc_text().replace(
            "set_input_delay 4.0000 -clock [get_clocks {clk}] -add_delay [get_ports {ena}]",
            "set_input_delay 4.0000 -clock [get_clocks {clk}] -add_delay [get_ports {bogus_in}]",
        )
        with self.assertRaisesRegex(sc.SdcConstraintError, r"set_input_delay"):
            sc.parse_sdc_text(wrong_dir)

    def test_non_uniform_delays_loads_or_drivers_are_rejected(self) -> None:
        bad_delay = _baseline_sdc_text().replace(
            "set_output_delay 4.0000 -clock [get_clocks {clk}] -add_delay [get_ports {uo_out[0]}]",
            "set_output_delay 5.0000 -clock [get_clocks {clk}] -add_delay [get_ports {uo_out[0]}]",
        )
        with self.assertRaisesRegex(sc.SdcConstraintError, r"non-uniform set_output_delay"):
            sc.parse_sdc_text(bad_delay)

        bad_load = _baseline_sdc_text().replace(
            "set_load -pin_load 0.0060 [get_ports {uo_out[0]}]",
            "set_load -pin_load 0.0100 [get_ports {uo_out[0]}]",
        )
        with self.assertRaisesRegex(sc.SdcConstraintError, r"non-uniform set_load"):
            sc.parse_sdc_text(bad_load)

        bad_drv = _baseline_sdc_text().replace(
            "set_driving_cell -lib_cell sg13cmos5l_buf_4 -pin {X} -input_transition_rise 0.0000 -input_transition_fall 0.0000 [get_ports {ena}]",
            "set_driving_cell -lib_cell sg13cmos5l_buf_2 -pin {X} -input_transition_rise 0.0000 -input_transition_fall 0.0000 [get_ports {ena}]",
        )
        with self.assertRaisesRegex(sc.SdcConstraintError, r"non-uniform set_driving_cell"):
            sc.parse_sdc_text(bad_drv)

    def test_commented_out_set_propagated_clock_is_not_treated_as_active(self) -> None:
        # Exact mutation Judge ran: comment out set_propagated_clock.
        commented = _baseline_sdc_text().replace(
            "set_propagated_clock [get_clocks {clk}]",
            "# set_propagated_clock [get_clocks {clk}]",
        )
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"missing active set_propagated_clock"
        ):
            sc.parse_sdc_text(commented, require_propagated_clock=True)

        ideal = sc.parse_sdc_text(commented, require_propagated_clock=False)
        self.assertFalse(ideal["propagated_clock"])

    def test_setup_hold_uncertainty_pair_maps_cleanly(self) -> None:
        # Exact mutation Judge ran: replace scalar uncertainty with -setup/-hold pair.
        paired = _baseline_sdc_text().replace(
            "set_clock_uncertainty 0.2500 clk",
            "set_clock_uncertainty -setup 0.3000 [get_clocks {clk}]\n"
            "set_clock_uncertainty -hold 0.1200 [get_clocks {clk}]",
        )
        derived = sc.parse_sdc_text(paired)
        self.assertEqual(
            derived["clock_uncertainty"],
            {"setup_ns": 0.3, "hold_ns": 0.12},
        )
        req = sc.build_post_route_request_dict(
            derived,
            request_path=Path("/tmp/corners/fast/req.json"),
            corner="fast_1p32V_m40C",
            def_abs=Path("/tmp/top.def"),
            spef_abs=Path("/tmp/top.spef"),
            pdk_root="/pdk",
        )
        self.assertEqual(
            req["constraints"]["clock_uncertainty_ns"],
            {"setup_ns": 0.3, "hold_ns": 0.12},
        )

        # Value-before-flag ordering is also valid Tcl/SDC.
        val_first = _baseline_sdc_text().replace(
            "set_clock_uncertainty 0.2500 clk",
            "set_clock_uncertainty 0.2500 -setup clk\n"
            "set_clock_uncertainty 0.1000 -hold clk",
        )
        self.assertEqual(
            sc.parse_sdc_text(val_first)["clock_uncertainty"],
            {"setup_ns": 0.25, "hold_ns": 0.1},
        )

        # Mixing scalar and -setup is rejected.
        mixed = _baseline_sdc_text() + "\nset_clock_uncertainty -setup 0.2000 clk\n"
        with self.assertRaisesRegex(sc.SdcConstraintError, r"cannot mix scalar"):
            sc.parse_sdc_text(mixed)

    def test_unknown_active_directive_fails_closed(self) -> None:
        unknown = _baseline_sdc_text() + "\nset_false_path -from [get_ports {rst_n}]\n"
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"unrecognized or unsupported SDC directive 'set_false_path'"
        ):
            sc.parse_sdc_text(unknown)


class NoShellEvalAndHostileInputTests(unittest.TestCase):
    def test_runners_have_valid_syntax_and_zero_shell_eval(self) -> None:
        for script_name in ("run-sta-post-route-sweep.sh", "run-sta-corner-sweep.sh"):
            script = FLOW_DIR / script_name
            proc = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{script_name}: {proc.stderr}")
            active_lines = [
                ln
                for ln in script.read_text(encoding="utf-8").splitlines()
                if not ln.lstrip().startswith("#")
            ]
            for ln in active_lines:
                self.assertIsNone(
                    re.search(r"\beval\b", ln),
                    msg=f"{script_name} still uses shell eval: {ln!r}",
                )

    def test_hostile_cell_and_pin_names_rejected_at_parse_and_safe_as_json_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "pwned"
            for hostile_cell in (
                f"sg13cmos5l_buf_4$(touch_{sentinel.name})",
                "sg13cmos5l_buf_4';echo_bad;'",
                "sg13cmos5l_buf_4`id`",
            ):
                mutated = _baseline_sdc_text().replace(
                    "sg13cmos5l_buf_4", hostile_cell
                )
                with self.assertRaisesRegex(
                    sc.SdcConstraintError, r"invalid driving cell identifier|unsupported set_driving_cell"
                ):
                    sc.parse_sdc_text(mutated)

            hostile_pin = _baseline_sdc_text().replace(
                "-pin {X}", f"-pin {{X; touch {sentinel}}}"
            )
            with self.assertRaisesRegex(
                sc.SdcConstraintError, r"invalid driving pin identifier"
            ):
                sc.parse_sdc_text(hostile_pin)

            # Even if derived JSON is tampered with directly on disk, the CLI
            # request builder reads it purely as JSON data and never executes it.
            derived = sc.parse_sdc_text(_baseline_sdc_text())
            derived["driving_cell"] = {
                "cell": f"$(touch {sentinel})",
                "pin": f"'; touch {sentinel}; '",
            }
            derived_path = Path(tmp) / "constraints-derived.json"
            req_path = Path(tmp) / "corners" / "slow" / "req.json"
            derived_path.write_text(json.dumps(derived), encoding="utf-8")
            rc = sc.main(
                [
                    "build-post-route-request",
                    str(derived_path),
                    str(req_path),
                    "slow_1p08V_125C",
                    str(Path(tmp) / "top.def"),
                    str(Path(tmp) / "top.spef"),
                    "/pdk",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertFalse(sentinel.exists())
            built = json.loads(req_path.read_text(encoding="utf-8"))
            self.assertEqual(built["constraints"]["driving_cell"], derived["driving_cell"])


class SpefAnnotationValidationTests(unittest.TestCase):
    def _sample_response(self) -> dict:
        frozen_fast = FROZEN_SDC_DIR / "sta-post-route-output-fast_1p32V_m40C.json"
        if frozen_fast.is_file():
            return json.loads(frozen_fast.read_text(encoding="utf-8"))
        return {
            "geometry_source": "routed",
            "clock_mode": "propagated",
            "timing_status": "constrained",
            "constraint_completeness": {"status": "complete"},
            "spef_path": {"path": "flow/sta-post-route-sweep/top.spef", "scope": "repo"},
            "worst_slack_ns": 11.1059,
            "worst_hold_slack_ns": 0.10292,
            "setup_violation_count": 0,
            "hold_violation_count": 0,
            "spef_annotation": {
                "nets_annotated": 3426,
                "nets_total": 3426,
                "design_nets_annotated": 3426,
                "design_nets_total": 3429,
                "design_nets_missing_sample": ["VGND", "VPWR", "ena"],
                "reader_warning_count": 0,
                "partially_unannotated_driver_count": 0,
                "unannotated_driver_count": 20,
                "floating_driver_count": 19,
                "unannotated_driver_sample": ["ena"],
                "unannotated_driver_detail": [
                    {"pin": "ena", "net_status": "net_with_other_pins", "net": None}
                ],
                "delay_changed": True,
                "annotation_complete": False,
            },
        }

    def test_all_three_frozen_corner_responses_pass(self) -> None:
        if FROZEN_SDC_DIR.is_dir():
            entries = []
            for corner in ("slow_1p08V_125C", "typ_1p20V_25C", "fast_1p32V_m40C"):
                resp = json.loads(
                    (FROZEN_SDC_DIR / f"sta-post-route-output-{corner}.json").read_text(
                        encoding="utf-8"
                    )
                )
                entries.append({"corner": corner, "run_status": "ok", "response": resp})
            summaries, notes = sc.verify_post_route_entries(entries)
            self.assertEqual(len(summaries), 3)
            self.assertEqual(len(notes), 3)
        else:
            resp = self._sample_response()
            summaries, _ = sc.verify_post_route_entries(
                [{"corner": "fast_1p32V_m40C", "run_status": "ok", "response": resp}]
            )
            self.assertEqual(len(summaries), 1)

    def test_complete_annotation_with_zero_missing_nets_also_passes(self) -> None:
        resp = copy.deepcopy(self._sample_response())
        ann = resp["spef_annotation"]
        ann["design_nets_annotated"] = ann["design_nets_total"]
        ann["design_nets_missing_sample"] = []
        ann["unannotated_driver_count"] = ann["floating_driver_count"]
        ann["unannotated_driver_sample"] = []
        ann["unannotated_driver_detail"] = []
        ann["annotation_complete"] = True
        summaries, notes = sc.verify_post_route_entries(
            [{"corner": "fast_1p32V_m40C", "run_status": "ok", "response": resp}]
        )
        self.assertEqual(len(summaries), 1)
        self.assertEqual(notes, [])

    def test_missing_spef_annotation_block_fails(self) -> None:
        resp = copy.deepcopy(self._sample_response())
        del resp["spef_annotation"]
        with self.assertRaisesRegex(sc.SdcConstraintError, r"missing or empty spef_annotation"):
            sc.verify_post_route_entries([{"corner": "fast_1p32V_m40C", "response": resp}])

    def test_zero_annotated_design_nets_fails(self) -> None:
        resp = copy.deepcopy(self._sample_response())
        resp["spef_annotation"]["design_nets_annotated"] = 0
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"design_nets_annotated must be a positive integer"
        ):
            sc.verify_post_route_entries([{"corner": "fast_1p32V_m40C", "response": resp}])

    def test_unexpected_missing_net_or_driver_fails(self) -> None:
        bad_net = copy.deepcopy(self._sample_response())
        bad_net["spef_annotation"]["design_nets_annotated"] = 3425
        bad_net["spef_annotation"]["design_nets_missing_sample"] = [
            "VGND",
            "VPWR",
            "ena",
            "u_core.pc[0]",
        ]
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"unexpected unannotated design net.*u_core\.pc\[0\]"
        ):
            sc.verify_post_route_entries([{"corner": "fast_1p32V_m40C", "response": bad_net}])

        bad_drv = copy.deepcopy(self._sample_response())
        bad_drv["spef_annotation"]["unannotated_driver_count"] = 21
        bad_drv["spef_annotation"]["unannotated_driver_sample"] = ["ena", "_4665_/Q"]
        bad_drv["spef_annotation"]["unannotated_driver_detail"].append(
            {"pin": "_4665_/Q", "net_status": "net_with_other_pins", "net": None}
        )
        with self.assertRaisesRegex(
            sc.SdcConstraintError, r"unexpected unannotated driver.*_4665_/Q"
        ):
            sc.verify_post_route_entries([{"corner": "fast_1p32V_m40C", "response": bad_drv}])

        no_delay_change = copy.deepcopy(self._sample_response())
        no_delay_change["spef_annotation"]["delay_changed"] = False
        with self.assertRaisesRegex(sc.SdcConstraintError, r"delay_changed must be true"):
            sc.verify_post_route_entries(
                [{"corner": "fast_1p32V_m40C", "response": no_delay_change}]
            )


if __name__ == "__main__":
    unittest.main()
