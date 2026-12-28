#!/usr/bin/env python3
"""Grading and aggregation for `flow/run-post-layout-sdf-end-to-end.sh`
(issue #870): the cold power-up end-to-end chain on the routed netlist.

The runner owns the netlist and SDF preparation (the transforms of
`scripts/run_silicon_assurance.py`, which mirror `flow/run-post-layout-sdf.sh`),
the klt dispatch and the SDC alignment; this file owns the decisions that have
to be testable without a routed run (`flow/test_post_layout_end_to_end.py`):

- which cases exist and which cocotb test each one is (`CASES`), which are
  run on the routed netlist, and what each one must show at the pins;
- the SDC alignment (`alignment`), read with the pinned runner's own rules;
- whether one (corner, case) run passed (`grade`): the klt envelope, the SDF
  annotation flag, the one expected test passed and nothing else run, the
  wrapper's report saying what the case requires (the slots read, the bus row,
  the node's own record, the pin delays against the SDC sample point, the
  checks that are not made at pins) and, with an RTL reference, every
  pin-visible cycle figure within `SPLIT_TOLERANCE_CYCLES` of the RTL's;
- the per-case, per-corner matrix, which is complete or the suite fails
  (`aggregate`): a cell that was not run is stated as such, never skipped.

The checks the bench makes on internal RTL signals (the mailbox verdict,
Engine 2's first fetch, `eng_run_mask`, `serial_loaded`, the `rules.classify`
cross-check) are not made here; the wrapper lists them in every case's report
(`not_made`) and the aggregate carries them as the experiment's limits.

Zero dependencies beyond the Python 3 standard library (`publish` imports
`verification/results_report.py` for the hostname blanking and the digest).
Subcommands:

    alignment --sdc F                        (period, drive, sample) ns as JSON
    test --case C                             the cocotb test of case C, one line
    select [--case NAME ...] [--rtl]         ordered case list, one per line
    grade --case C --corner K --envelope F --rc N --report F [--elapsed S]
          [--reference F] [--prepare F] [--rtl] [--publish-rc N] --out F
                                             one entry; exit 1 if it failed
    publish --envelope F --dst DST.xml --output-envelope F --repo-root R
                                             the JUnit report, hostname blanked
    aggregate --entries-dir D --corners K... [--cases C...] --alignment F
          --mode routed|rtl [--prepare F] [--reference F] --out F
                                             the results document; exit 1
                                             unless every cell passed

Exit codes: 0 pass, 1 a graded failure, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import math
import re
import sys
from pathlib import Path

TESTBENCH_MODULE = "sdf_protocol_end_to_end"
BENCH_MODULE = "test_firmware_end_to_end"
PROTOCOL = "end_to_end"

#: A routed output reaches its pin a few ns after the clk edge that launched
#: it; the pin-visible cycle figures are held to the RTL ones within this
#: fraction of a cycle (one moved boundary is a whole cycle).
SPLIT_TOLERANCE_CYCLES = 0.25

BOOT = (0x03, 0x000000, 512)
CLASSIFIER = (0x03, 0x000400, 514)
CAN_SLOT = (0x03, 0x001000, 514)
UART_SLOT = (0x03, 0x000800, 514)

NOT_MADE = [
    "the classifier's verdict byte (mailbox)",
    "Engine 1's start edge and Engine 2's first valid fetch",
    "eng_run_mask and the uio_mask registers",
    "serial_loaded == 0 on the four program memories",
    "the rules.classify cross-check",
]

BAD_NODE_KINDS = ("bit_error", "form_error", "stuff_error", "crc_error", "overload_flag",
                  "remote_received", "unsupported_format")

#: The cases, in the order the runner runs them. `test` is the wrapper's
#: cocotb test; `measurement` what the wrapper's report must hold under the
#: case's name (`chain`: the pin-only record of the chain, graded by the other
#: keys; `control`: `each_caught`; `none`: nothing); `flash` the transactions
#: the pins must show, in order (opcode, 24-bit address, bytes); `node` what
#: the CAN node's own record must say (None: no node in the case); `timing`
#: the pin-visible figures (`timing_cycles` keys) held to the RTL reference;
#: `routed`: run on the routed netlist. `negative_control_early_drive` forces
#: the bench's internal `uio_dir` and is RTL only.
CASES = {
    "images": {
        "test": "test_images_and_chain_flash",
        "measurement": "none",
        "flash": None,
        "node": None,
        "timing": (),
        "routed": True,
    },
    "can": {
        "measurement": "chain",
        "test": "test_can_retried_frame_is_acknowledged_at_the_pins",
        "flash": [BOOT, CLASSIFIER, CAN_SLOT],
        "node": {"acknowledged": 1, "unacknowledged_min": 1, "tec": 127, "received": [[0x322, [0xFF]]]},
        "timing": ("first_edge_to_slot_cs_fall", "slot_read", "slot_cs_rise_to_first_tx_drive",
                   "first_tx_drive_to_first_dominant", "first_edge_to_first_dominant"),
        "routed": True,
    },
    "uart": {
        "measurement": "chain",
        "test": "test_uart_traffic_loads_the_uart_slot_at_the_pins",
        "flash": [BOOT, CLASSIFIER, UART_SLOT],
        "node": None,
        "timing": ("first_edge_to_slot_cs_fall", "slot_read", "slot_cs_rise_to_first_tx_drive",
                   "first_edge_to_first_tx_drive"),
        "routed": True,
    },
    "unknown": {
        "measurement": "chain",
        "test": "test_unknown_retry_traffic_loads_nothing_at_the_pins",
        "flash": [BOOT, CLASSIFIER],
        "node": {"acknowledged": 0},
        "timing": (),
        "routed": True,
    },
    "negative_control_uart_in_can_slot": {
        "measurement": "chain",
        "test": "test_negative_control_uart_image_in_the_can_slot_is_never_acknowledged",
        "flash": [BOOT, CLASSIFIER, CAN_SLOT],
        "node": {"acknowledged": 0},
        "timing": ("first_edge_to_slot_cs_fall", "slot_read", "slot_cs_rise_to_first_tx_drive"),
        "routed": True,
    },
    "counterexample_noise": {
        "measurement": "chain",
        "test": "test_counterexample_unknown_noise_drives_w1_at_the_pins",
        "flash": [BOOT, CLASSIFIER, CAN_SLOT],
        "node": None,
        "timing": (),
        "routed": True,
    },
    "negative_control_early_drive": {
        "measurement": "control",
        "test": "test_negative_control_an_early_bus_drive_is_caught",
        "flash": None,
        "node": None,
        "timing": (),
        "routed": False,
    },
}

DEFAULT_ORDER = tuple(CASES)
ROUTED_ORDER = tuple(name for name, spec in CASES.items() if spec["routed"])

FLOW = (
    "routed netlist, SDF and SDC: the frozen copies of Tiny Tapeout LibreLane gds run "
    "48902157729 (post-layout-sdf-regression record 20261212-022000-420f513), prepared by "
    "scripts/run_silicon_assurance.py's prepare_sim_netlist / normalize_sdf_text (the "
    "transforms flow/run-post-layout-sdf.sh documents); simulation: Icarus + cocotb through "
    "klt functional-verification with options.sdf. No synthesis or STA number is produced "
    "by this harness."
)

LIMITS = [
    "The SRAM macro runs as the FUNCTIONAL vendor model with the SDF's clock-to-output delay "
    "on each output bit (flow/sram_output_delay.py); its setup, hold and pulse-width checks "
    "are not simulated and stay with static timing.",
    "The uio pad model (verification/uio_pads.py) is zero-delay; the stop is the tt_um_* "
    "boundary (no Tiny Tapeout mux, pads, package or board).",
    "Icarus implements SDF IOPATH/INTERCONNECT and drops TIMINGCHECK sections: a setup or "
    "hold violation is not reported, it can only appear as a changed pin behaviour.",
    "Claims are made at the pins only. Not made on the routed netlist: the classifier's "
    "verdict byte (mailbox), Engine 1's start edge, Engine 2's first fetch, eng_run_mask, "
    "the pin masks, serial_loaded == 0, and the rules.classify cross-check. The RTL record's "
    "identifying / loading / joining split is therefore not reproduced; the pin-visible "
    "split (first edge -> the named slot's CS fall -> its CS rise -> the peer's first W1 "
    "drive -> its first dominant level) is held to the RTL figures of the same wrapper.",
    "The forced-drive control of the undriven-pins monitor forces the internal uio_dir and "
    "is RTL only: forcing uio_oe at the pin under the monitor's value-change callback "
    "crashes Icarus 13.0 (vvp -11, cocotb 2.1.0).",
    "The CAN result covers one node, one frame shape and one clock offset (+0.2 %); the "
    "UART leg shows the right program is loaded and holds the line at its idle mark, not a "
    "conversation at one rate.",
    "Unknown traffic: a 0xC0 verdict loads nothing and drives nothing; the ground-truth "
    "unknown trace test-noise-ind-00065 is named CAN and drives W1 (pinned, not accepted). "
    "'Unknown traffic loads nothing' is not claimed.",
]


class UsageError(Exception):
    pass


def alignment(sdc_text: str) -> dict:
    """(period, drive, sample) in ns from the gds run's final SDC, by the
    pinned runner's rules: one clock on `clk`, uniform input and output
    delays, drive = input delay, sample = period - output delay."""
    clocks = re.findall(r"create_clock\s+-name\s+(\S+)\s+-period\s+([0-9.]+)\s+\[get_ports\s+\{?clk\}?\]", sdc_text)
    if len(clocks) != 1:
        raise UsageError(f"expected exactly one create_clock on port clk, found {clocks}")
    period = float(clocks[0][1])
    ins = re.findall(r"set_input_delay\s+([0-9.]+)\s+-clock\s+\[get_clocks\s+\{?clk\}?\]\s+-add_delay\s+\[get_ports\s+\{([^}]+)\}\]", sdc_text)
    outs = re.findall(r"set_output_delay\s+([0-9.]+)\s+-clock\s+\[get_clocks\s+\{?clk\}?\]\s+-add_delay\s+\[get_ports\s+\{([^}]+)\}\]", sdc_text)
    if not ins or not outs:
        raise UsageError("the SDC has no set_input_delay or no set_output_delay on clk")
    in_vals = sorted({float(v) for v, _ in ins})
    out_vals = sorted({float(v) for v, _ in outs})
    if len(in_vals) != 1 or len(out_vals) != 1:
        raise UsageError(f"non-uniform IO delays: inputs {in_vals}, outputs {out_vals}")
    # PE_SDF_CLOCK_NS: as in flow/run-post-layout-sdf.sh, the clock to simulate,
    # with the SDC's delays as the same share of the period.
    clock = int(float(os.environ.get("PE_SDF_CLOCK_NS") or period) * 500 + 1e-6) * 2 / 1000
    if clock != period:
        in_vals = [round(in_vals[0] * clock / period, 3)]
        out_vals = [round(out_vals[0] * clock / period, 3)]
        period = clock
    drive, sample = in_vals[0], round(period - out_vals[0], 3)
    if not 0 <= drive < sample < period:
        raise UsageError(f"derived alignment drive={drive}, sample={sample}, period={period} is not 0 <= drive < sample < period")
    return {"clock_period_ns": period, "drive_offset_ns": drive, "sample_offset_ns": sample,
            "output_delay_ns": out_vals[0]}


def select(requested, routed: bool) -> list:
    """The cases to run, in inventory order, without duplicates. Empty
    request -> every case of the level. Unknown name -> UsageError."""
    order = ROUTED_ORDER if routed else DEFAULT_ORDER
    if not requested:
        return list(order)
    unknown = sorted({c for c in requested if c not in CASES})
    if unknown:
        raise UsageError(f"unknown case(s) {unknown}; known: {', '.join(DEFAULT_ORDER)}")
    not_run = sorted({c for c in requested if c not in order})
    if not_run:
        raise UsageError(f"case(s) {not_run} are not run on the {'routed netlist' if routed else 'RTL'}")
    wanted = set(requested)
    return [c for c in order if c in wanted]


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _tx_list(measurement) -> list:
    return [(tx.get("opcode"), tx.get("address"), tx.get("bytes_read"))
            for tx in measurement.get("flash_transactions") or []]


def _grade_case(name: str, spec: dict, measurement, reasons: list, routed: bool) -> None:
    """Why the wrapper's case measurement does not show what the case requires."""
    tag = f"case {name}"
    expected_flash = spec["flash"]
    if expected_flash is not None:
        got = [list(tx) for tx in _tx_list(measurement)]
        if got != [list(tx) for tx in expected_flash]:
            reasons.append(f"{tag}: flash transactions {got}, exactly {[list(tx) for tx in expected_flash]} required")
    for key, text in (("flash_violations", "SpiFlashModel violations"),
                      ("pad_contention", "pad contention")):
        if measurement.get(key):
            reasons.append(f"{tag}: {text}: {measurement[key][:3]}")
    if not measurement.get("not_made"):
        reasons.append(f"{tag}: the report does not state which bench checks are not made at the pins")
    node = spec["node"]
    got_node = measurement.get("node")
    if node is None:
        if got_node is not None:
            reasons.append(f"{tag}: a node record where none is expected")
    else:
        if not isinstance(got_node, dict):
            reasons.append(f"{tag}: no node record in the report")
        else:
            for key in ("attempts", "acknowledged", "unacknowledged", "tec", "log_kinds"):
                if key not in got_node:
                    reasons.append(f"{tag}: node record lacks {key}")
            if got_node.get("acknowledged") != node["acknowledged"]:
                reasons.append(f"{tag}: the node acknowledged {got_node.get('acknowledged')} frame(s), "
                               f"exactly {node['acknowledged']} required")
            if "unacknowledged_min" in node and (got_node.get("unacknowledged") or 0) < node["unacknowledged_min"]:
                reasons.append(f"{tag}: the node sent {got_node.get('unacknowledged')} frame(s) unacknowledged, "
                               f"at least {node['unacknowledged_min']} required (a retried frame)")
            if "tec" in node and got_node.get("tec") != node["tec"]:
                reasons.append(f"{tag}: TEC {got_node.get('tec')} after the run, {node['tec']} required")
            if "received" in node and got_node.get("received") != node["received"]:
                reasons.append(f"{tag}: the node received {got_node.get('received')}, exactly "
                               f"{node['received']} required (the chip's reply)")
            if "attempts_min" in node and (got_node.get("attempts") or 0) < node["attempts_min"]:
                reasons.append(f"{tag}: the node made {got_node.get('attempts')} attempts, at least "
                               f"{node['attempts_min']} required")
            if node["acknowledged"] == 0 and "unacknowledged_min" not in node:
                att, unk = got_node.get("attempts") or 0, got_node.get("unacknowledged") or 0
                if unk < att - 1:
                    reasons.append(f"{tag}: {unk} of {att} attempts unacknowledged: the node saw something else")
            bad = sorted(set(got_node.get("log_kinds") or []) & set(BAD_NODE_KINDS))
            if bad:
                reasons.append(f"{tag}: the node saw errors on the bus: {bad}")
    drives = measurement.get("bus_drives")
    if drives is None:
        reasons.append(f"{tag}: the report does not list the bus drives")
    elif name == "unknown" and drives:
        reasons.append(f"{tag}: bus pin driven (time ns, uio_oe): {drives[:3]}")
    if name == "unknown" and measurement.get("uo_out_nonzero_events"):
        reasons.append(f"{tag}: uo_out left 0 in {measurement['uo_out_nonzero_events']} event(s)")
    values = measurement.get("uio_oe_values")
    if values is not None:
        late = [v for v in values if "1" in v[:4] and v[4:] != "0000"]
        if name != "unknown" and late:
            reasons.append(f"{tag}: a bus pin driven together with a flash pin: {sorted(set(late))}")
    timing = measurement.get("timing_cycles")
    if not isinstance(timing, dict):
        timing = {}
    for key in spec["timing"]:
        if not _is_number(timing.get(key)):
            reasons.append(f"{tag}: no figure {key}")
    if routed:
        for key in ("slot_cs_fall_edge", "first_tx_drive_edge"):
            if key in timing and not isinstance(timing.get(key), int):
                reasons.append(f"{tag}: {key} is not an edge")


def grade(case: str, corner: str, envelope, run_rc: int, report, elapsed_s=None,
          reference=None, routed: bool = True, publish_rc: int = 0, prepared=None) -> dict:
    """Grade one (corner, case) run. `envelope` and `report` are the parsed
    klt response and wrapper report (None when missing), `reference` the
    parsed RTL results document (None when none). Returns the entry;
    `entry["verdict"]` is "pass" only if no reason was found."""
    if case not in CASES:
        raise UsageError(f"unknown case {case!r}; known: {', '.join(DEFAULT_ORDER)}")
    spec = CASES[case]
    expected_tests = [spec["test"]]
    reasons = []
    entry = {
        "corner": corner,
        "case": case,
        "test": spec["test"],
        "testbench_module": TESTBENCH_MODULE,
        "bench_module": BENCH_MODULE,
        "run_rc": run_rc,
        "elapsed_s": elapsed_s,
        "sdf_annotated": False,
        "status": None,
        "tests": None,
        "sim_time_ns": None,
        "sdf_sha256": None,
        "flash_transactions": None,
        "node": None,
        "timing_cycles": None,
        "reference_timing_cycles": None,
        "timing_delta_cycles": None,
        "uio_oe_values": None,
        "not_made": None,
        "pin_delay_ps": None,
        "captures": None,
        "not_run": None,
    }

    if run_rc != 0:
        reasons.append(f"klt exited {run_rc}")
    if publish_rc != 0:
        reasons.append(f"the JUnit report was not published (verification/results_report.py exit {publish_rc})")
    if not isinstance(envelope, dict):
        reasons.append("missing result: no parsable klt functional-verification response")
    else:
        sdf = (envelope.get("environment") or {}).get("sdf")
        if routed and isinstance(sdf, dict) and sdf.get("partial") is True:
            entry["sdf_partial"] = True
            dropped = sdf.get("dropped")
            if isinstance(dropped, dict):
                entry["sdf_dropped"] = {name: info.get("count") for name, info in dropped.items()
                                        if isinstance(info, dict)}
        entry["sdf_annotated"] = bool(isinstance(sdf, dict) and sdf.get("annotated") is True)
        if routed and not entry["sdf_annotated"]:
            reasons.append("environment.sdf.annotated is not true (absent or false): the run may have fallen back to zero delay")
        if routed:
            annotated_file = sdf.get("file") if isinstance(sdf, dict) else None
            entry["sdf_sha256"] = annotated_file.get("sha256") if isinstance(annotated_file, dict) else None
            binding = _sdf_binding_reason(corner, entry["sdf_sha256"], prepared)
            if binding:
                reasons.append(binding)
        entry["status"] = envelope.get("status")
        if entry["status"] != "pass":
            reasons.append(f"klt status {entry['status']!r}, not 'pass'")
        if envelope.get("testbench") not in (None, TESTBENCH_MODULE):
            reasons.append(f"response names testbench {envelope.get('testbench')!r}, expected {TESTBENCH_MODULE!r}")
        tests = {}
        for test in envelope.get("tests") or []:
            if isinstance(test, dict) and "name" in test:
                tests[test["name"]] = test.get("status")
                if _is_number(test.get("sim_time_ns")):
                    entry["sim_time_ns"] = test["sim_time_ns"]
        entry["tests"] = tests
        for name in expected_tests:
            if name not in tests:
                reasons.append(f"missing result: test {name} not reported")
            elif tests[name] != "passed":
                reasons.append(f"test {name} {tests[name]}")
        extra = sorted(set(tests) - set(expected_tests))
        if extra:
            reasons.append(f"unexpected test(s) {extra}: this case runs exactly {expected_tests}")
        for key in ("failed_count", "skipped_count"):
            if envelope.get(key) not in (0, None):
                reasons.append(f"{key} {envelope.get(key)}")

    if not isinstance(report, dict):
        reasons.append("missing result: no parsable protocol report from the testbench wrapper")
    else:
        if report.get("protocol") != PROTOCOL:
            reasons.append(f"protocol report is for {report.get('protocol')!r}, not {PROTOCOL!r}")
        alignment_ps = report.get("alignment_ps")
        if routed and not alignment_ps:
            reasons.append("protocol report carries no alignment: the wrapper ran unaligned")
        if not routed and alignment_ps:
            reasons.append("protocol report carries an alignment: the RTL reference ran aligned")
        entry["captures"] = report.get("captures")
        if routed and spec["measurement"] != "none" and (entry["captures"] or 0) < 1:
            reasons.append("no pin-delay capture in the report")
        violations = report.get("contract_violation_count") or 0
        if violations:
            reasons.append(f"{violations} output transition(s) not before the SDC sample point: "
                           f"{(report.get('contract_violations') or [])[:3]}")
        events = report.get("pin_events") or {}
        entry["pin_delay_ps"] = events
        total = sum((e or {}).get("count") or 0 for e in events.values())
        max_delay = max([(e or {}).get("max_delay_ps") or 0 for e in events.values()] or [0])
        if routed and spec["measurement"] != "none":
            if total == 0:
                reasons.append("no output transition observed at the pins")
            elif max_delay <= 0:
                reasons.append("every observed output transition had zero delay after the clk edge: "
                               "back-annotation had no effect at the pins")
            if alignment_ps:
                sample = alignment_ps.get("sample_offset")
                if _is_number(sample) and max_delay >= sample:
                    reasons.append(f"an output transition reached its pin {max_delay} ps after the clk edge, "
                                   f"not before the SDC sample point ({sample} ps)")
        measurements = report.get("measurements") or {}
        measurement = measurements.get(case)
        if spec["measurement"] == "none":
            entry["not_made"] = list(NOT_MADE)
        elif not isinstance(measurement, dict):
            reasons.append(f"missing result: no {case!r} measurement in the report"
                           f" (has {sorted(measurements)})")
        elif spec["measurement"] == "control":
            if measurement.get("each_caught") is not True:
                reasons.append(f"case {case}: the forced drives were not each caught: {measurement}")
        else:
            _grade_case(case, spec, measurement, reasons, routed)
            entry["flash_transactions"] = [list(tx) for tx in _tx_list(measurement)]
            entry["node"] = measurement.get("node")
            entry["uio_oe_values"] = measurement.get("uio_oe_values")
            entry["not_made"] = measurement.get("not_made")
            entry["timing_cycles"] = measurement.get("timing_cycles")
            entry["row_unknown_before_reset"] = len(measurement.get("row_unknown_before_reset") or [])
            if reference is not None and spec["timing"]:
                ref = _reference_figure(reference, case)
                if ref is None:
                    reasons.append(f"the RTL reference has no {case!r} figures from a passing RTL run")
                else:
                    deltas = {}
                    timing = entry["timing_cycles"]
                    if not isinstance(timing, dict):
                        timing = {}
                    for key in spec["timing"]:
                        got = timing.get(key)
                        want = ref.get(key)
                        if not _is_number(want):
                            reasons.append(f"{case}: missing or invalid RTL reference figure {key}")
                        elif _is_number(got):
                            deltas[key] = got - want
                            if abs(got - want) > SPLIT_TOLERANCE_CYCLES:
                                reasons.append(f"{case}: {key} took {got} cycles; the RTL run of this "
                                               f"wrapper measured {want}")
                    entry["reference_timing_cycles"] = ref
                    entry["timing_delta_cycles"] = deltas

    entry["reasons"] = reasons
    entry["verdict"] = "pass" if not reasons else "fail"
    return entry


def _reference_figure(reference: dict, case: str):
    if (not isinstance(reference, dict) or reference.get("mode") != "rtl"
            or reference.get("pass") is not True):
        return None
    entries = reference.get("entries")
    if not isinstance(entries, list):
        return None
    matches = [entry for entry in entries if isinstance(entry, dict) and entry.get("case") == case]
    if len(matches) != 1:
        return None
    entry = matches[0]
    if entry.get("corner") != "rtl" or entry.get("verdict") != "pass":
        return None
    figures = entry.get("timing_cycles")
    return figures if isinstance(figures, dict) else None


def _bare_digest(value):
    return value.removeprefix("sha256:") if isinstance(value, str) and value else None


def _sdf_binding_reason(corner: str, annotated_sha256, prepared):
    """Why a routed cell is not bound to its corner's prepared SDF, or None."""
    try:
        expected = _bare_digest(prepared["sdf"][corner]["normalized_sha256"])
    except (KeyError, TypeError):
        expected = None
    if expected is None:
        return f"no prepared SDF digest for corner {corner!r} to bind the run to"
    if _bare_digest(annotated_sha256) != expected:
        return (f"the run annotated SDF {annotated_sha256!r} (environment.sdf.file.sha256), "
                f"not corner {corner!r}'s prepared sha256:{expected}")
    return None


def aggregate(entries, corners, cases, sdc_alignment, mode: str, prepared=None, reference=None) -> dict:
    """The results document: the per-case, per-corner matrix (complete or
    the suite fails), the preparation and alignment, the limits, and every
    entry. `pass` is true only when every cell passed."""
    routed = mode == "routed"
    by_cell = {}
    for entry in entries:
        by_cell[(entry.get("corner"), entry.get("case"))] = entry
    matrix = []
    passed = True
    for corner in corners:
        for case in cases:
            entry = by_cell.get((corner, case))
            if entry is None:
                matrix.append({"corner": corner, "case": case, "verdict": "not_run",
                               "reasons": ["not run"]})
                passed = False
            else:
                verdict, reasons = entry["verdict"], entry["reasons"]
                binding = _sdf_binding_reason(corner, entry.get("sdf_sha256"), prepared) if routed else None
                if binding and binding not in reasons:
                    verdict, reasons = "fail", [*reasons, binding]
                matrix.append({"corner": corner, "case": case, "verdict": verdict,
                               "elapsed_s": entry.get("elapsed_s"), "reasons": reasons})
                passed = passed and verdict == "pass"
    doc = {
        "schema": "pe.post_layout_end_to_end/1",
        "protocol": PROTOCOL,
        "mode": mode,
        "flow": FLOW if routed else "RTL (zero delay) through klt functional-verification: the reference figures",
        "testbench_module": TESTBENCH_MODULE,
        "bench_module": BENCH_MODULE,
        "cases": {name: {"test": spec["test"], "routed": spec["routed"]} for name, spec in CASES.items()
                  if name in cases},
        "cases_not_run": [name for name, spec in CASES.items() if name not in cases],
        "corners": list(corners),
        "alignment": None if not routed else {k: sdc_alignment.get(k) for k in
                                              ("clock_period_ns", "drive_offset_ns", "sample_offset_ns",
                                               "output_delay_ns")},
        "split_tolerance_cycles": SPLIT_TOLERANCE_CYCLES,
        "prepared": prepared,
        "limits": list(LIMITS) if routed else [],
        "matrix": matrix,
        "entries": entries,
        "pass": passed,
    }
    partial = [entry for entry in entries if entry.get("sdf_partial")]
    if routed and partial:
        doc["limits"].append(
            f"Partial SDF annotation in {len(partial)} cells. Icarus uses unconditional "
            "delays on affected standard-cell arcs. Conditional IOPATH expressions removed before "
            "annotation and unsupported conditional entries left unapplied lose state-dependent timing.")
        counts = [entry.get("sdf_dropped", {}) for entry in partial]
        if counts[0] and all(value == counts[0] for value in counts):
            doc["limits"].append("Dropped per partially annotated cell: " +
                                 ", ".join(f"{key}={value}" for key, value in counts[0].items()))
    if isinstance(reference, dict):
        doc["reference"] = {"mode": reference.get("mode"), "pass": reference.get("pass")}
    return doc


def publish(envelope_path: Path, dst: Path, output_envelope: Path, repo_root: Path,
            publisher) -> int:
    """Publish the JUnit report klt's envelope names, with the run host's
    `hostname` blanked, through `verification/results_report.py`'s own
    functions (`publisher` = that module), and write a copy of the envelope
    carrying the published report's path and digest (#789). Returns the
    publisher's exit status (0 published).

    klt 0.10.14 reports `{"path": null, "scope": "external"}` for the outputs
    of a request anchored under a git-ignored directory (every post-layout
    SDF runner's scratch is), which `results_report.py copy --envelope`
    refuses; the report is then the one klt wrote beside the request
    (`.klt/functional-verification/results_icarus.xml`), accepted only if it
    hashes to the envelope's `sha256`. A `repo` scope is resolved against
    `repo_root` exactly as `results_report.py` does."""
    try:
        doc = json.loads(Path(envelope_path).read_text(encoding="utf-8"))
        results = doc["environment"]["results_xml"]
        scope, rel = results.get("scope"), results.get("path")
        if scope == "repo":
            if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
                raise RuntimeError(f"results_xml: 'repo' scope without a usable path: {results!r}")
            src = (Path(repo_root) / rel).resolve()
            if not src.is_relative_to(Path(repo_root).resolve()):
                raise RuntimeError(f"results_xml: 'repo' scope path escapes the repo root: {results!r}")
        elif scope == "external" and rel is None:
            if not results.get("sha256"):
                raise RuntimeError("results_xml: a pathless 'external' report needs the envelope's sha256")
            src = Path(envelope_path).resolve().parent / ".klt" / "functional-verification" / "results_icarus.xml"
        else:
            src = publisher.resolve_results_xml(results)
        if src is None:
            raise RuntimeError(f"{envelope_path} names no results XML to freeze")
        raw = src.read_bytes()
        raw_hash = publisher.digest(raw)
        if results.get("sha256") not in (None, raw_hash, raw_hash.removeprefix("sha256:")):
            raise RuntimeError(f"{src} does not match the source envelope's results_xml.sha256")
        data = publisher.blank_hostname(raw.decode("utf-8")).encode("utf-8")
        report_target, envelope_target = dst.resolve(), output_envelope.resolve()
        if {report_target, envelope_target} & {src.resolve(), Path(envelope_path).resolve()}:
            raise ValueError("output paths must differ from the source report and envelope")
        if report_target == envelope_target:
            raise ValueError("the published report and envelope must have distinct paths")
        report_path = report_target.relative_to(repo_root.resolve()).as_posix()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        results.update(path=report_path,
                       scope="repo", sha256=publisher.digest(dst.read_bytes()))
        output_envelope.parent.mkdir(parents=True, exist_ok=True)
        output_envelope.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: cannot publish results: {exc}", file=sys.stderr)
        return 1


def _write(path, doc) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_align = sub.add_parser("alignment")
    p_align.add_argument("--sdc", required=True)

    p_test = sub.add_parser("test")
    p_test.add_argument("--case", required=True)

    p_select = sub.add_parser("select")
    p_select.add_argument("--case", action="append", default=[])
    p_select.add_argument("--rtl", action="store_true")

    p_grade = sub.add_parser("grade")
    p_grade.add_argument("--case", required=True)
    p_grade.add_argument("--corner", required=True)
    p_grade.add_argument("--envelope", required=True)
    p_grade.add_argument("--rc", type=int, required=True)
    p_grade.add_argument("--report", required=True)
    p_grade.add_argument("--elapsed", type=float, default=None)
    p_grade.add_argument("--reference", default=None)
    p_grade.add_argument("--prepare", default=None)
    p_grade.add_argument("--rtl", action="store_true")
    p_grade.add_argument("--publish-rc", type=int, default=0)
    p_grade.add_argument("--out", required=True)

    p_pub = sub.add_parser("publish")
    p_pub.add_argument("--envelope", required=True)
    p_pub.add_argument("--dst", required=True)
    p_pub.add_argument("--output-envelope", required=True)
    p_pub.add_argument("--repo-root", required=True)

    p_agg = sub.add_parser("aggregate")
    p_agg.add_argument("--entries-dir", required=True)
    p_agg.add_argument("--corners", nargs="+", required=True)
    p_agg.add_argument("--cases", nargs="*", default=None)
    p_agg.add_argument("--alignment", required=True)
    p_agg.add_argument("--mode", choices=("routed", "rtl"), default="routed")
    p_agg.add_argument("--prepare", default=None)
    p_agg.add_argument("--reference", default=None)
    p_agg.add_argument("--out", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "alignment":
            print(json.dumps(alignment(Path(args.sdc).read_text(encoding="utf-8"))))
            return 0
        if args.command == "test":
            if args.case not in CASES:
                raise UsageError(f"unknown case {args.case!r}; known: {', '.join(DEFAULT_ORDER)}")
            print(CASES[args.case]["test"])
            return 0
        if args.command == "select":
            for name in select(args.case, routed=not args.rtl):
                print(name)
            return 0
        if args.command == "grade":
            reference = _load_json(args.reference) if args.reference else None
            if args.reference and reference is None:
                raise UsageError(f"no parsable RTL reference at {args.reference}")
            entry = grade(args.case, args.corner, _load_json(args.envelope), args.rc,
                          _load_json(args.report), args.elapsed, reference, routed=not args.rtl,
                          publish_rc=args.publish_rc,
                          prepared=_load_json(args.prepare) if args.prepare else None)
            _write(args.out, entry)
            print(f"{args.corner} / {args.case}: {entry['verdict']}" +
                  ("" if entry["verdict"] == "pass" else " -- " + "; ".join(entry["reasons"][:5])))
            return 0 if entry["verdict"] == "pass" else 1
        if args.command == "publish":
            sys.path.insert(0, str(Path(args.repo_root) / "verification"))
            import results_report as publisher  # noqa: E402
            return publish(Path(args.envelope), Path(args.dst), Path(args.output_envelope),
                           Path(args.repo_root), publisher)
        if args.command == "aggregate":
            sdc_alignment = _load_json(args.alignment)
            if not isinstance(sdc_alignment, dict):
                raise UsageError(f"no parsable alignment at {args.alignment}")
            cases = select(args.cases, routed=args.mode == "routed")
            entries = []
            for path in sorted(Path(args.entries_dir).glob("*.json")):
                entry = _load_json(path)
                if isinstance(entry, dict) and "case" in entry and "corner" in entry:
                    entries.append(entry)
            doc = aggregate(entries, args.corners, cases, sdc_alignment, args.mode,
                            prepared=_load_json(args.prepare) if args.prepare else None,
                            reference=_load_json(args.reference) if args.reference else None)
            _write(args.out, doc)
            print(f"{'PASS' if doc['pass'] else 'FAIL'}: {sum(1 for c in doc['matrix'] if c['verdict'] == 'pass')}"
                  f"/{len(doc['matrix'])} (corner, case) cells passed; wrote {args.out}")
            return 0 if doc["pass"] else 1
        raise UsageError(f"unknown command {args.command!r}")
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
