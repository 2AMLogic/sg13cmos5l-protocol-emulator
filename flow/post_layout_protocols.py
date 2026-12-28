#!/usr/bin/env python3
"""Protocol inventory, per-run grading and per-corner aggregation for
`flow/run-post-layout-sdf.sh --suite protocols` (issue #217).

The runner owns acquisition, SDF normalization, the SDC-derived alignment
and the serial klt dispatch; this file owns the decisions that have to be
testable without a routed run (`flow/test_post_layout_protocols.py`):

- which protocols exist and which testbench module, bench and test names
  each one is (`PROTOCOLS`), and which subset a command line selects;
- whether one (corner, protocol) run passed: the klt envelope, the SDF
  annotation flag, every expected test passed (none skipped, none
  missing), and the wrapper's protocol report (captures made, every output
  transition before the observe point, real pin delay observed, required
  timing controls run and failed as required, and -- where the protocol
  declares them -- the wrapper's time-unit measurements present with their
  timestamped events and drift figures: the UART TX bit-period / per-frame
  drift of the committed and template-rendered images, issue #531 and
  #655, and the UART RX sample instants, issue #655);
- the per-protocol, per-corner matrix, which is complete or the suite
  fails, and the stated SRAM / pad / scope limitations.

Zero dependencies beyond the Python 3 standard library. Subcommands:

    select [--protocol NAME ...]           ordered protocol list, one per line
    module NAME                            the testbench module for NAME
    grade --protocol P --corner C --envelope F --rc N --report F
          [--elapsed S] --out F             one entry; exit 1 if it failed
    aggregate --entries-dir D --corners C... --protocols P...
          --alignment F --renames F --macro-types T...
          --normalization F... --out F      the results document; exit 1
                                            unless every cell passed

Exit codes: 0 pass, 1 a graded failure, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

#: The protocols the harness can run, in the order it runs them. Each
#: bench module is one `flow/run-firmware-gate-level.sh` also runs (the
#: zero-delay gate-level inventory; `test_firmware_i2c_sr` is its `--full`
#: addition), checked by the tests.
PROTOCOLS = {
    "uart_tx": {
        "testbench_module": "sdf_protocol_uart_tx",
        "bench_module": "test_firmware_uart",
        "expected_tests": (
            "test_committed_image_is_fresh",
            "test_uart_frames_pass_independent_reference_model",
            "test_reference_model_negative_control_still_fails",
            # the wrapper's own test (issue #531): bit period and per-frame
            # drift measured in time units from the routed pin transitions
            "test_uart_tx_bit_period_and_drift_in_time_units",
            # the constrained-random suite's rates without a committed
            # image, measured the same way (issue #655)
            "test_uart_tx_template_rates_in_time_units",
        ),
        # the bench's one capture, one per committed image, one per
        # template rate
        "min_captures": 7,
        "required_controls": {},
        # the wrapper's time-unit measurements must cover every image they
        # name (by identity, once each), each carrying both committed
        # payloads, with the timestamped edges preserved
        "required_measurements": {
            "uart_tx_drift": {
                "kind": "tx_drift",
                "images": ("uart_tx", "uart_tx_115200", "uart_tx_9600"),
                "payloads": ("0x5a", "0xa5"),
            },
            "uart_tx_template_drift": {
                "kind": "tx_drift",
                "images": ("uart_tx_template_100", "uart_tx_template_217", "uart_tx_template_250"),
                "payloads": ("0x5a", "0xa5"),
            },
        },
        "bench_controls": (
            "captured TX waveform stretched 1.025x must fail the row-10 drift bound; "
            "the wrapper's time-unit measurement re-runs that control on the "
            "timestamped routed waveform of every measured image, committed and "
            "template-rendered alike"
        ),
    },
    "uart_rx": {
        "testbench_module": "sdf_protocol_uart_rx",
        "bench_module": "test_firmware_uart_rx",
        "expected_tests": (
            "test_committed_images_are_fresh",
            "test_pin_timing_calibration",
            "test_uart_rx_1mbaud_class",
            "test_uart_rx_115200_class",
            "test_uart_rx_9600_class",
            "test_negative_control_rate_error_beyond_tolerance",
            "test_framing_error_flag_and_recovery",
            "test_ui_in0_prog_ser_has_no_effect",
            "test_negative_control_spacing_checker_can_fail",
            "test_uart_tx_9600_low_baud",
            "test_uart_tx_115200_class",
            # the wrapper's own test (issue #655): the receive side's sample
            # instants measured in time units from the routed sample marks
            "test_uart_rx_sample_timing_in_time_units",
        ),
        # the bench's twelve port captures (two in the pin-timing
        # calibration, eight receive runs, two low-baud transmit runs) plus
        # one per measured image
        "min_captures": 15,
        "required_controls": {},
        # the wrapper's time-unit measurement must cover every committed RX
        # image (by identity, once each), each carrying two nominal frames
        # and the 1.025x re-timed-sender control, with the driven stimulus
        # edges and every timestamped sample preserved
        "required_measurements": {
            "uart_rx_sample_timing": {
                "kind": "rx_samples",
                "images": ("uart_rx", "uart_rx_115200", "uart_rx_9600"),
                "frames": (
                    ("nominal", "0x5a", 1.0),
                    ("nominal", "0xa5", 1.0),
                    ("control", "0x5a", 1.025),
                ),
                "samples_per_frame": 9,
            },
        },
        "bench_controls": (
            "the receiver's sample instants re-graded against a 1.025x re-timed "
            "sender must fail the row-10 drift bound while the byte is still "
            "received; the wrapper's time-unit measurement drives that stretched "
            "stimulus on the routed netlist of every measured image"
        ),
    },
    "spi": {
        "testbench_module": "sdf_protocol_spi",
        "bench_module": "test_firmware_spi",
        "expected_tests": (
            "test_committed_images_are_fresh",
            "test_all_four_modes_pass_independent_reference_model",
            "test_reference_model_negative_controls_still_fail",
            "test_zero_setup_programs_are_rejected_negative_control",
            "test_mosi_timing_grade_on_model_waveforms",
        ),
        # one capture per mode
        "min_captures": 4,
        # two DUT bursts per mode, each re-graded at 0.9x the ceiling
        "required_controls": {"spi_ceiling_compressed": 8},
        "required_measurements": {},
        "bench_controls": "captured ceiling burst under each wrong mode must not round-trip",
    },
    "i2c_sr": {
        "testbench_module": "sdf_protocol_i2c_sr",
        "bench_module": "test_firmware_i2c_sr",
        "expected_tests": (
            "test_sr_images_fresh",
            "test_sr_exact_programs_pass_model_with_negative_controls",
            "test_sr_poll_programs_stretch",
            "test_sr_uio_od_left_at_reset_cannot_drive_the_bus",
            "test_sr_model_nominal_repeated_start_passes",
        ),
        # exact: 2 x (golden + 2 mutants); poll: 2 x (plain, stretched,
        # exact-under-stretch); UIO_OD control: 4
        "min_captures": 16,
        "required_controls": {},
        "required_measurements": {},
        "bench_controls": (
            "captured lines compressed 0.9x must fail t_LOW, f_SCL and t_SU;STA; "
            "firmware t_SU;STA WAIT 1 and SUSTA/2 cycles short must fail t_SU;STA alone"
        ),
    },
}

DEFAULT_ORDER = tuple(PROTOCOLS)

FLOW = (
    "routed netlist, SDF and SDC: Tiny Tapeout LibreLane gds workflow artifacts; "
    "simulation: Icarus + cocotb through klt functional-verification with options.sdf. "
    "No synthesis or STA number is produced by this harness."
)


class UsageError(Exception):
    pass


def _cover_images(name, required, doc) -> tuple:
    """Presence and image identity of one wrapper `measurements` entry:
    present, covering exactly the named images (each once, none
    unexpected). Returns `(reasons, images)`. The per-image content is
    graded by the kind-specific grader on top of this."""
    if not isinstance(doc, dict):
        return [f"measurement {name} missing from the protocol report"], []
    reasons = []
    images = doc.get("images") or []
    expected = tuple(required["images"])
    seen = [image.get("image") for image in images]
    missing_images = [stem for stem in expected if stem not in seen]
    duplicate_images = sorted({stem for stem in seen if seen.count(stem) > 1}, key=str)
    unexpected_images = sorted({stem for stem in seen if stem not in expected}, key=str)
    if missing_images or duplicate_images or unexpected_images or len(images) < len(expected):
        reasons.append(
            f"measurement {name} covers images {seen}, exactly {list(expected)} required "
            f"(missing {missing_images}, duplicated {duplicate_images}, "
            f"unexpected {unexpected_images})"
        )
    return reasons, images


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _grade_measurement(name, required, doc) -> list:
    """Why one wrapper `measurements` entry does not satisfy its protocol's
    requirement (issue #531): present, covering exactly the named images
    (each once, none unexpected), every image carrying a frame for each
    required payload and timestamped TX edges, and every frame carrying the
    fields the drift figures are recomputed from."""
    reasons, images = _cover_images(name, required, doc)
    for image in images:
        stem = image.get("image")
        frames = image.get("frames") or []
        payloads = [frame.get("payload_hex") for frame in frames]
        if frames and payloads != list(required["payloads"]):
            reasons.append(
                f"measurement {name}: image {stem!r} carries payload frames {payloads}, "
                f"{list(required['payloads'])} required"
            )
        if not frames or not image.get("nominal_bit_period_ps"):
            reasons.append(
                f"measurement {name}: image {stem!r} carries no timestamped TX edges"
            )
            continue
        for index, frame in enumerate(frames):
            missing = []
            edges = frame.get("edges_ps")
            if not isinstance(edges, list) or not edges:
                missing.append("edges_ps")
            for field in ("t_start_ps", "last_edge_bit_index", "mean_bit_period_ps", "drift_pct"):
                if not _is_number(frame.get(field)):
                    missing.append(field)
            if missing:
                reasons.append(
                    f"measurement {name}: image {stem!r} frame {index} is missing "
                    f"drift figures {missing}"
                )
    return reasons


def _grade_rx_measurement(name, required, doc) -> list:
    """Why the UART RX wrapper's sample-timing entry does not satisfy its
    protocol's requirement (issue #655): present, covering exactly the
    named images, every image carrying exactly the required frames (label,
    payload and sender scale, in order) and the driven stimulus edges, and
    every frame carrying the start edge, the sender's bit period, the
    required number of timestamped samples (each with its sample instant
    and its mark's pin timestamp and launching clk edge) and the drift
    figures."""
    reasons, images = _cover_images(name, required, doc)
    expected_frames = [list(frame) for frame in required["frames"]]
    for image in images:
        stem = image.get("image")
        frames = image.get("frames") or []
        got = [[frame.get("label"), frame.get("payload_hex"), frame.get("scale")]
               for frame in frames]
        if frames and got != expected_frames:
            reasons.append(
                f"measurement {name}: image {stem!r} carries frames {got}, "
                f"exactly {expected_frames} required"
            )
        if not image.get("stimulus_edges_ps"):
            reasons.append(
                f"measurement {name}: image {stem!r} carries no driven stimulus edges"
            )
        if not frames or not image.get("nominal_bit_period_ps"):
            reasons.append(
                f"measurement {name}: image {stem!r} carries no timestamped sample marks"
            )
            continue
        for index, frame in enumerate(frames):
            missing = []
            samples = frame.get("samples") or []
            if len(samples) != required["samples_per_frame"]:
                missing.append(f"{len(samples)} of {required['samples_per_frame']} samples")
            for sample in samples:
                for field in ("sample_ps", "mark_ps", "mark_edge_ps"):
                    if not _is_number(sample.get(field)):
                        missing.append(field)
            for field in ("t_start_ps", "sender_bit_period_ps", "drift_pct",
                          "schedule_drift_pct", "first_sample_offset_pct"):
                if not _is_number(frame.get(field)):
                    missing.append(field)
            if not isinstance(frame.get("within_bound"), bool):
                missing.append("within_bound")
            if missing:
                reasons.append(
                    f"measurement {name}: image {stem!r} frame {index} is missing "
                    f"sample figures {sorted(set(missing), key=str)}"
                )
    return reasons


MEASUREMENT_GRADERS = {"tx_drift": _grade_measurement, "rx_samples": _grade_rx_measurement}


def select(requested) -> list:
    """The protocols to run, in inventory order, without duplicates.
    Empty request -> all of them. Unknown name -> UsageError."""
    if not requested:
        return list(DEFAULT_ORDER)
    unknown = sorted({p for p in requested if p not in PROTOCOLS})
    if unknown:
        raise UsageError(
            f"unknown protocol(s) {unknown}; known: {', '.join(DEFAULT_ORDER)}"
        )
    wanted = set(requested)
    return [p for p in DEFAULT_ORDER if p in wanted]


def run_matrix(corners, protocols) -> list:
    """The serial dispatch order: corner-major, protocols in inventory
    order inside each corner."""
    if not corners:
        raise UsageError("no corners")
    if len(set(corners)) != len(corners):
        raise UsageError(f"duplicate corner in {list(corners)}")
    order = select(protocols)
    return [(corner, protocol) for corner in corners for protocol in order]


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def grade(protocol, corner, envelope, run_rc, report, elapsed_s=None) -> dict:
    """Grade one (corner, protocol) run. `envelope` and `report` are the
    parsed klt response and wrapper report (None when missing). Returns the
    entry; `entry["verdict"]` is "pass" only if no reason was found."""
    spec = PROTOCOLS[protocol]
    reasons = []
    entry = {
        "corner": corner,
        "protocol": protocol,
        "testbench_module": spec["testbench_module"],
        "bench_module": spec["bench_module"],
        "run_rc": run_rc,
        "elapsed_s": elapsed_s,
        "sdf_annotated": False,
        "status": None,
        "tests": None,
        "pin_delay_ps": None,
        "captures": None,
        "timing_controls": None,
        "bench_timing_controls": spec["bench_controls"],
    }

    if run_rc != 0:
        reasons.append(f"klt exited {run_rc}")

    if not isinstance(envelope, dict):
        reasons.append("missing result: no parsable klt functional-verification response")
    else:
        sdf = (envelope.get("environment") or {}).get("sdf")
        entry["sdf_annotated"] = bool(isinstance(sdf, dict) and sdf.get("annotated") is True)
        if not entry["sdf_annotated"]:
            reasons.append(
                "environment.sdf.annotated is not true (absent or false): "
                "the run may have fallen back to zero delay"
            )
        entry["status"] = envelope.get("status")
        if entry["status"] != "pass":
            reasons.append(f"klt status {entry['status']!r}, not 'pass'")
        if envelope.get("testbench") not in (None, spec["testbench_module"]):
            reasons.append(
                f"response names testbench {envelope.get('testbench')!r}, "
                f"expected {spec['testbench_module']!r}"
            )
        tests = {}
        for test in envelope.get("tests") or []:
            if isinstance(test, dict) and "name" in test:
                tests[test["name"]] = test.get("status")
        entry["tests"] = tests
        for name in spec["expected_tests"]:
            if name not in tests:
                reasons.append(f"missing result: test {name} not reported")
            elif tests[name] != "passed":
                reasons.append(f"test {name} {tests[name]}")
        extra = sorted(set(tests) - set(spec["expected_tests"]))
        if extra:
            reasons.append(f"unexpected test(s) {extra}: the protocol inventory is stale")
        for key in ("failed_count", "skipped_count"):
            if envelope.get(key) not in (0, None):
                reasons.append(f"{key} {envelope.get(key)}")

    if not isinstance(report, dict):
        reasons.append("missing result: no parsable protocol report from the testbench wrapper")
    else:
        if report.get("protocol") != protocol:
            reasons.append(f"protocol report is for {report.get('protocol')!r}, not {protocol!r}")
        if not report.get("alignment_ps"):
            reasons.append("protocol report carries no alignment: the wrapper ran unaligned")
        captures = report.get("captures") or 0
        entry["captures"] = captures
        if captures < spec["min_captures"]:
            reasons.append(f"{captures} capture(s), at least {spec['min_captures']} required")
        violations = report.get("contract_violation_count") or 0
        if violations:
            reasons.append(
                f"{violations} output transition(s) not before the observe point: "
                f"{(report.get('contract_violations') or [])[:3]}"
            )
        events = report.get("pin_events") or {}
        entry["pin_delay_ps"] = events
        total = sum((e or {}).get("count") or 0 for e in events.values())
        max_delay = max(
            [(e or {}).get("max_delay_ps") or 0 for e in events.values()] or [0]
        )
        if total == 0:
            reasons.append("no output transition observed at the pins")
        elif max_delay <= 0:
            reasons.append(
                "every observed output transition had zero delay after the clk edge: "
                "back-annotation had no effect at the pins"
            )
        controls = report.get("timing_controls") or {}
        entry["timing_controls"] = controls
        for name, minimum in spec["required_controls"].items():
            got = controls.get(name) or {}
            run, failed = got.get("run") or 0, got.get("failed_as_required") or 0
            if run < minimum:
                reasons.append(f"timing control {name} ran {run} time(s), at least {minimum} required")
            if failed != run:
                reasons.append(f"timing control {name}: {run - failed} of {run} did not fail as required")
        measurements = report.get("measurements") or {}
        entry["measurements"] = sorted(measurements)
        for name, required in spec["required_measurements"].items():
            reasons += MEASUREMENT_GRADERS[required["kind"]](name, required, measurements.get(name))

    entry["reasons"] = reasons
    entry["verdict"] = "pass" if not reasons else "fail"
    return entry


def limitations(macro_types, normalization_reports, renames) -> dict:
    """What this simulation does NOT time, stated per run set."""
    macro_blocks = []
    for path, doc in normalization_reports:
        for block in (doc or {}).get("macro_cell_blocks_dropped") or []:
            macro_blocks.append({
                "normalization_report": path,
                "cell_type": block.get("cell_type"),
                "output_delays_annotated": block.get("output_delays_annotated"),
                "iopath_entries_dropped": block.get("iopath_entries_dropped"),
                "timingcheck_entries_dropped": block.get("timingcheck_entries_dropped"),
            })
    if macro_types:
        sram = {
            "present": True,
            "macro_types": sorted(macro_types),
            "model": "FUNCTIONAL behavioural model (rtl/vendor, `define FUNCTIONAL scoped to the macro files) with the SDF clock-to-output delay on each output bit (flow/sram_output_delay.py)",
            "sdf": "clock-to-output delays annotated per instance, bit and edge; the macro timing checks are dropped",
            "dropped_per_corner": macro_blocks,
            "timing_covered_by": "clock-to-output in this simulation; setup, hold and pulse width by LibreLane post-route STA (gds workflow)",
            "macro_instance_renames": [r for r in renames if r.get("kind", "macro") == "macro"],
        }
    else:
        sram = {"present": False, "model": "no hard macro instantiated by the routed netlist"}
    return {
        "sram": sram,
        "pads": {
            "uio": "verification/uio_pads.py: zero-delay combinational pad resolution (pulls, open-drain, contention); no pad propagation delay, slew, RC rise or drive strength",
            "io_cells": (
                "inputs are driven and outputs observed at the tt_um_* macro boundary; Tiny "
                "Tapeout IO pad cells, mux and package are not in the netlist, so no pad or "
                "package delay is in any measured figure (issue #655). The PDK ships "
                "sg13cmos5l_io Liberty models (IOPadIn / IOPadOut*), but no pad-instantiated "
                "netlist or SDF exists for this design: folding pad timing in needs a "
                "pad-instantiated post-route netlist with its SDF, or an IOPadIn/IOPadOut "
                "Liberty delay estimate at the TT pad drive setting (a model, not a "
                "measurement); package timing needs a silicon measurement on the demo board"
            ),
        },
        "observe_point": "captures and reactive peripherals read at drive offset - 1 ns after each clk pin edge (earlier than the SDC sample point); every uo_out/uio_out/uio_oe transition must reach the pin strictly before it",
        "claim_scope": "standard-cell SDF annotation of the routed tt_um_* netlist only; no full-chip timing-closure claim",
    }


def aggregate(entries, corners, protocols, alignment, limits) -> dict:
    """The results document: every (corner, protocol) cell, a matrix, and
    the overall verdict (pass only if every expected cell passed exactly
    once)."""
    expected = run_matrix(corners, protocols)
    cells = {}
    problems = []
    for entry in entries:
        key = (entry.get("corner"), entry.get("protocol"))
        if key not in expected:
            problems.append(f"unexpected result for {key}")
            continue
        if key in cells:
            problems.append(f"duplicate result for {key}")
            continue
        cells[key] = entry
    matrix = {}
    for corner, protocol in expected:
        entry = cells.get((corner, protocol))
        verdict = "missing" if entry is None else entry.get("verdict", "fail")
        matrix.setdefault(protocol, {})[corner] = verdict
        if entry is None:
            problems.append(f"missing result for corner {corner}, protocol {protocol}")
    failed = [
        f"{c}/{p}: {'; '.join(cells[(c, p)].get('reasons') or ['fail'])}"
        for c, p in expected
        if (c, p) in cells and cells[(c, p)].get("verdict") != "pass"
    ]
    overall = "pass" if not problems and not failed else "fail"
    return {
        "schema": "pe.post_layout_sdf_protocols/1",
        "suite": "protocols",
        "flow": FLOW,
        "corners": list(corners),
        "protocols": select(protocols),
        "alignment": alignment,
        "limitations": limits,
        "matrix": matrix,
        "overall": overall,
        "problems": problems,
        "failures": failed,
        "runs": [cells[k] for k in expected if k in cells],
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _write(path, doc):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("select")
    p.add_argument("--protocol", action="append", default=[])

    p = sub.add_parser("module")
    p.add_argument("protocol")

    p = sub.add_parser("grade")
    p.add_argument("--protocol", required=True)
    p.add_argument("--corner", required=True)
    p.add_argument("--envelope", required=True)
    p.add_argument("--rc", type=int, required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--elapsed", type=int, default=None)
    p.add_argument("--out", required=True)

    p = sub.add_parser("aggregate")
    p.add_argument("--entries-dir", required=True)
    p.add_argument("--corners", nargs="+", required=True)
    p.add_argument("--protocols", nargs="+", required=True)
    p.add_argument("--alignment", required=True)
    p.add_argument("--renames", required=True)
    p.add_argument("--macro-types", nargs="*", default=[])
    p.add_argument("--normalization", nargs="*", default=[])
    p.add_argument("--out", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "select":
            print("\n".join(select(args.protocol)))
            return 0
        if args.cmd == "module":
            if args.protocol not in PROTOCOLS:
                raise UsageError(f"unknown protocol {args.protocol!r}")
            print(PROTOCOLS[args.protocol]["testbench_module"])
            return 0
        if args.cmd == "grade":
            if args.protocol not in PROTOCOLS:
                raise UsageError(f"unknown protocol {args.protocol!r}")
            entry = grade(
                args.protocol, args.corner, _load_json(args.envelope), args.rc,
                _load_json(args.report), args.elapsed,
            )
            _write(args.out, entry)
            for reason in entry["reasons"]:
                print(f"   FAIL {args.corner}/{args.protocol}: {reason}", file=sys.stderr)
            return 0 if entry["verdict"] == "pass" else 1
        if args.cmd == "aggregate":
            entries = []
            for path in sorted(Path(args.entries_dir).glob("*.json")):
                doc = _load_json(path)
                if isinstance(doc, dict):
                    entries.append(doc)
            alignment = _load_json(args.alignment)
            renames = (_load_json(args.renames) or {}).get("renames") or []
            norms = [(n, _load_json(n)) for n in args.normalization]
            limits = limitations([t for t in args.macro_types if t], norms, renames)
            doc = aggregate(entries, args.corners, args.protocols, alignment, limits)
            _write(args.out, doc)
            for line in doc["problems"] + doc["failures"]:
                print(f"   {line}", file=sys.stderr)
            return 0 if doc["overall"] == "pass" else 1
    except UsageError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
