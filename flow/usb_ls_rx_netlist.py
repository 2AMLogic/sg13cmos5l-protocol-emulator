#!/usr/bin/env python3
"""Low-speed USB receive on the routed netlist (issue #913): the zero-delay
gate-level leg and the three-corner SDF leg.

Both run through `klt functional-verification` on the frozen S.5
four-engine LibreLane netlist: `gates` runs `verification/usb_ls_rx_pins.py`
(every test of the RTL receive bench, graded at the pins), `sdf` runs
`verification/usb_ls_rx_envelope.py` (one case of each claimed behaviour with
one program load, because the full bench is hours per annotated corner). The netlist and SDF preparation is
`scripts/run_silicon_assurance.py`'s `prepare_sim_netlist` /
`normalize_sdf_text`. The receive program runs at 50 MHz. Scale the 60 MHz
SDC's pin offsets to its 20 ns clock and annotate SRAM output delays per bit.

    python3 flow/usb_ls_rx_netlist.py gates [--jobs 2]
    python3 flow/usb_ls_rx_netlist.py sdf [--corner C ...] [--jobs 2]

`gates`: the golden run plus two negative controls on mutated copies, each a
targeted test that must FAIL with its receive-stage assertion: Engine 1's `wait_cnt[0]`
stuck at 0 (sampling timing) and `uio_oe[3]` stuck at 0 (report enable).

`sdf`: one run per corner with that corner's delays; `klt` must report
`environment.sdf.annotated` true, and the measured report-pin delays must be
non-zero and before the observe point. The receive enable mask must be static.

Environment: `KLT_BIN` (a klt whose interpreter has cocotb 2.1), `PDK_ROOT`
(default ~/share/pdk; use IHP-Open-PDK e73adb4045731ddec21634146d536380057f6a26
for the cell models from gds run 52359005000). Writes `flow/post-layout-sdf/usb-ls-rx/<layout>/<mode>[-<corner>]/`
(git-ignored); `--out DIR` freezes the artifacts in an empty directory inside the repository.
Exit 0 only if every run is as required.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "flow"))
sys.path.insert(0, str(REPO / "verification"))

import sram_output_delay  # noqa: E402
import results_report  # noqa: E402
from post_layout_end_to_end import alignment, publish  # noqa: E402

FROZEN = REPO / "verification/records/post-layout-sdf-regression/artifacts/20261228-204500-222e0d4"
SRAM_COUNT = 5
TOP = "tt_um_2amlogic_protocol_emulator"
CORNERS = ("nom_typ_1p20V_25C", "nom_slow_1p08V_125C", "nom_fast_1p32V_m40C")
MODULES = {"gates": "usb_ls_rx_pins", "control": "usb_ls_rx_pins", "sdf": "usb_ls_rx_envelope"}
ENVELOPE_TESTS = ("test_receive_envelope",)
SCRATCH = REPO / "flow/post-layout-sdf/usb-ls-rx" / FROZEN.name
CONTROL_TEST = "test_report_pins_and_no_drive_on_the_pair"
# These assertions follow all four successful PM_CRC checks and the pin capture.
CONTROL_FAILURES = {
    "mutant-eng1-wait_cnt0-stuck0": r"pin check: 0 packets reported, expected 1: \[\]",
    "mutant-uio_oe3-stuck0": r"pin check: uio_oe was not 0x18 \([1-9][0-9]* cycles\)",
}
EXPECTED_TESTS = (
    "test_committed_images_are_fresh",
    CONTROL_TEST,
    "test_tokens_data_and_handshake_decode",
    "test_one_dribble_bit_is_accepted",
    "test_se0_glitch_filter",
    "test_eop_must_return_to_idle_j",
    "test_se1_aborts_packet_and_recovers",
    "test_negative_controls",
    "test_independent_receiver_grades_the_same_lines",
    "test_shortest_eop_and_idle",
    "test_trailing_transition_is_not_dribble",
    "test_supported_and_reserved_pids",
)


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def stuck_at_zero(text: str, net: str) -> str:
    """Tie every combinational input pin fed by escaped net `net` to 0."""
    pat = re.compile(r"(\.(?:A|B|C|D1|S|A_N|B_N|A1|A2|B1|B2)\d?)\(\\" + re.escape(net) + r" \)")
    text, n = pat.subn(lambda m: m.group(1) + "(1'b0)", text)
    if n == 0:
        sys.exit(f"FATAL: no combinational sink of {net} to fault")
    return text


def disable_uio_oe3(text: str) -> str:
    text, n = re.subn(r"\.(Y|X|Q|Z)\(uio_oe\[3\]\)", r".\1(pad_fault_uio_oe3)", text)
    text, m = re.subn(r"(\n output \[7:0\] uio_oe;\n)",
                      r"\1 wire pad_fault_uio_oe3;\n assign uio_oe[3] = 1'b0;\n", text)
    if (n, m) != (1, 1):
        sys.exit(f"FATAL: uio_oe[3] fault injection found {n} driver(s), {m} declaration(s)")
    return text


def usb_alignment(sdc_text: str) -> dict:
    """Scale the layout's IO delays to the receive program's fixed 50 MHz clock."""
    previous = os.environ.get("PE_SDF_CLOCK_NS")
    os.environ["PE_SDF_CLOCK_NS"] = "20"
    try:
        return alignment(sdc_text)
    finally:
        if previous is None:
            del os.environ["PE_SDF_CLOCK_NS"]
        else:
            os.environ["PE_SDF_CLOCK_NS"] = previous


def prepare(run_dir: Path, pdk: Path, corners) -> dict:
    import run_silicon_assurance as rsa

    netlist = FROZEN / f"{TOP}.v"
    text, renames, pruned = rsa.prepare_sim_netlist(netlist.read_text(encoding="utf-8"))
    (run_dir / "netlist").mkdir(parents=True, exist_ok=True)
    sim = run_dir / "netlist" / f"{TOP}.sim.v"
    sim.write_text(text, encoding="utf-8")
    macros = sorted((REPO / "rtl/vendor").glob("RM_*.v"))
    wrapper = run_dir / "netlist" / "macro-models.sim.v"
    lines = ["// Generated by flow/usb_ls_rx_netlist.py: FUNCTIONAL scoped to the SRAM models.",
             "`define FUNCTIONAL 1"]
    for macro in macros:
        if corners and macro.name == sram_output_delay.CORE_FILE:
            model = run_dir / "netlist" / macro.name
            model.write_text(sram_output_delay.core_model(macro), encoding="utf-8")
            macro = model
        lines.append(f'`include "{macro}"')
    lines.append("`undef FUNCTIONAL")
    owl = REPO / "art" / f"{rsa.OWL_ARTWORK_CELL}.v"
    if owl.is_file() and re.search(rf"\b{re.escape(rsa.OWL_ARTWORK_CELL)}\b", text):
        lines.append(f'`include "{owl}"')
    wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cells = pdk / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog"
    stdcell, udp = cells / "sg13cmos5l_stdcell.v", cells / "sg13cmos5l_udp.v"
    sdc = FROZEN / f"{TOP}.sdc"
    doc = {
        "netlist": {"source": str(netlist.relative_to(REPO)), "source_sha256": sha(netlist),
                    "sim_sha256": sha(sim), "physical_only_cells_pruned": pruned,
                    "instance_renames": len(renames)},
        "flow": "LibreLane (Tiny Tapeout gds workflow, run 52359005000) netlist; Icarus via klt",
        "cell_models": {p.name: sha(p) for p in (stdcell, udp)},
        "sram_models": {str(p.relative_to(REPO)): sha(p) for p in macros},
        "sdc": {"source": str(sdc.relative_to(REPO)), "sha256": sha(sdc)},
        "alignment": usb_alignment(sdc.read_text(encoding="utf-8")),
        "sdf": {},
    }
    for corner in corners:
        src = FROZEN / f"{corner}.sdf"
        out, stats = rsa.normalize_sdf_text(src.read_text(encoding="utf-8"), renames)
        paths = out.count(f'(CELLTYPE "{sram_output_delay.BUFFER}")')
        if stats["macro_cell_blocks_dropped"] != SRAM_COUNT or paths != SRAM_COUNT * sram_output_delay.BITS:
            raise ValueError(f"{corner}: incomplete SRAM delay coverage ({paths} output bits)")
        stats["sram_output_paths"] = paths
        (run_dir / "sdf").mkdir(exist_ok=True)
        dst = run_dir / "sdf" / f"{corner}.normalized.sdf"
        dst.write_text(out, encoding="utf-8")
        doc["sdf"][corner] = {"source": str(src.relative_to(REPO)), "source_sha256": sha(src),
                              "normalized_sha256": sha(dst), **stats}
    (run_dir / "prepare.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return {"doc": doc, "pdk": pdk, "sim": sim, "wrapper": wrapper, "stdcell": stdcell, "udp": udp}


def grade(kind: str, envelope: dict, rc: int, report: dict | None,
          sdf_sha256: str | None, *, name: str | None = None) -> list[str]:
    """Reasons a run is not as required (empty = as required). `kind` is
    `gates`, `sdf` or `control`."""
    reasons = []
    cases = envelope.get("tests") or []
    tests = {t.get("name"): t.get("status") for t in cases}
    if kind == "control":
        if rc != 3 or envelope.get("status") != "fail":
            reasons.append(f"expected a failed simulation test, got exit {rc}, status {envelope.get('status')!r}")
        if len(cases) != 1 or tests != {CONTROL_TEST: "failed"}:
            return reasons + [f"expected only a parsed failure of {CONTROL_TEST}: {tests}"]
        failure = cases[0]
        message = failure.get("error_message") or ""
        pattern = CONTROL_FAILURES.get(name)
        if (failure.get("error_type") != "AssertionError" or pattern is None
                or not re.fullmatch(pattern, message)):
            reasons.append(f"{name}: unexpected failure of {CONTROL_TEST}: {message!r}")
        return reasons
    if rc != 0 or envelope.get("status") != "pass":
        reasons.append(f"klt exit {rc}, status {envelope.get('status')!r}")
    for test in ENVELOPE_TESTS if kind == "sdf" else EXPECTED_TESTS:
        if tests.get(test) != "passed":
            reasons.append(f"{test}: {tests.get(test, 'missing')}")
    if envelope.get("skipped_count") != 0 or envelope.get("failed_count") != 0:
        reasons.append("skipped or failed tests")
    if kind == "sdf":
        sdf = (envelope.get("environment") or {}).get("sdf") or {}
        if sdf.get("annotated") is not True:
            reasons.append("environment.sdf.annotated is not true")
        if not sdf_sha256 or (sdf.get("file") or {}).get("sha256") != sdf_sha256:
            reasons.append("annotated file digest differs from the selected corner's normalized SDF")
        if not report:
            return reasons + ["no pin-delay report"]
        if report.get("captured_cycles", 0) < 1:
            reasons.append("no sampled receive cycles")
        if report.get("contract_violation_count") != 0:
            reasons.append(f"{report.get('contract_violation_count')} late output transitions")
        timing = report.get("alignment_ps") or {}
        observe = timing.get("observe_offset", 0)
        if (timing.get("clock_period"), timing.get("drive_offset"), timing.get("sample_offset")) != (
                20000, 4000, 16000) or not 0 < observe <= 16000:
            reasons.append(f"invalid USB timing alignment: {timing}")
        enable_events = report["pin_events"].get("uio_oe", {}).get("count")
        if enable_events != 0:
            reasons.append(f"expected zero uio_oe transitions during reception, got {enable_events!r}")
        for pin in ("uo_out", "uio_out"):
            stats = report["pin_events"][pin]
            if not stats["count"] or stats["zero_delay"] or not (stats["min_delay_ps"] or 0) > 0:
                reasons.append(f"{pin}: no measured routed delay ({stats})")
            if not 0 < (stats.get("max_delay_ps") or 0) < observe:
                reasons.append(f"{pin}: latest change must precede {observe} ps")
    return reasons


def run_one(name: str, kind: str, run_dir: Path, netlist: Path, prep: dict, corner: str | None,
            out: Path | None) -> dict:
    cell = run_dir / name
    cell.mkdir(parents=True, exist_ok=True)
    request = {
        "schema": "klt.functional_verification.request/1",
        "engine": "icarus",
        "sources": [os.path.relpath(netlist, cell), str(prep["stdcell"]), str(prep["udp"]),
                    os.path.relpath(prep["wrapper"], cell)],
        "hdl_toplevel": TOP,
        "testbench": {"module": MODULES[kind], "search_path": str(REPO / "verification"),
                      "testcase": CONTROL_TEST if kind == "control" else None},
        "options": {"coverage": False, "timescale": ["1ns", "1ps"], "random_seed": 1},
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith("PE_ALIGN_")}
    report_path = cell / "protocol-report.json"
    report_path.unlink(missing_ok=True)
    env["PE_SDF_PROTOCOL_REPORT"] = str(report_path)
    if kind == "sdf":
        sdf = run_dir / "sdf" / f"{corner}.normalized.sdf"
        request["options"]["sdf"] = {"file": os.path.relpath(sdf, cell), "corner": "typ"}
        a = prep["doc"]["alignment"]
        env.update(PE_ALIGN_CLK_PERIOD_NS=repr(a["clock_period_ns"]),
                   PE_ALIGN_DRIVE_OFFSET_NS=repr(a["drive_offset_ns"]),
                   PE_ALIGN_SAMPLE_OFFSET_NS=repr(a["sample_offset_ns"]))
    else:
        request["options"]["defines"] = {"FUNCTIONAL": "1"}
    (cell / "request.json").write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
    start = time.time()
    with (cell / "klt.json").open("w") as stdout, (cell / "console.txt").open("w") as stderr:
        rc = subprocess.run([os.environ.get("KLT_BIN", "klt"), "functional-verification",
                             str(cell / "request.json"), "--format", "json"],
                            stdout=stdout, stderr=stderr, env=env, check=False).returncode
    elapsed = round(time.time() - start)
    try:
        envelope = json.loads((cell / "klt.json").read_text(encoding="utf-8"))
    except ValueError:
        envelope = {}
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
    sdf_sha256 = prep["doc"]["sdf"][corner]["normalized_sha256"] if kind == "sdf" else None
    reasons = grade(kind, envelope, rc, report, sdf_sha256, name=name)
    entry = {"run": name, "kind": kind, "corner": corner, "rc": rc, "elapsed_s": elapsed,
             "as_required": not reasons, "reasons": reasons,
             "netlist_sha256": sha(netlist),
             "tests": {t["name"]: t["status"] for t in envelope.get("tests") or []},
             "sdf": (envelope.get("environment") or {}).get("sdf"),
             "pin_events": (report or {}).get("pin_events") if kind == "sdf" else None}
    if out is not None and envelope:
        dest = out / name
        dest.mkdir(parents=True)
        xml = dest / "results_icarus.xml"
        published = dest / "klt-functional-verification.json"
        if publish(cell / "klt.json", xml, published, REPO, results_report):
            entry["as_required"] = False
            entry["reasons"].append("results XML not published")
        else:
            xml.write_text(public_text(xml, prep["pdk"]), encoding="utf-8")
            doc = json.loads(public_text(published, prep["pdk"]))
            doc["environment"]["results_xml"]["sha256"] = sha(xml)
            published.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        for src in (cell / "request.json", report_path):
            if src.is_file() and (src != report_path or kind == "sdf"):
                (dest / src.name).write_text(public_text(src, prep["pdk"]), encoding="utf-8")
    print(f"== {name}: {'as required' if entry['as_required'] else entry['reasons']} ({elapsed}s)",
          flush=True)
    return entry


def public_text(path: Path, pdk: Path) -> str:
    """Remove host paths from this run's JSON or published JUnit XML."""
    text = path.read_text(encoding="utf-8")
    for root, label in ((REPO, "repo"), (pdk, "PDK_ROOT"), (pdk.resolve(), "PDK_ROOT"),
                        (Path.home(), "home")):
        replacement = f"&lt;{label}&gt;" if path.suffix == ".xml" else f"<{label}>"
        text = text.replace(str(root), replacement)
    return text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mode", choices=("gates", "sdf"))
    parser.add_argument("--corner", action="append", choices=CORNERS)
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    corners = tuple(args.corner or CORNERS) if args.mode == "sdf" else ()
    pdk = Path(os.environ.get("PDK_ROOT") or Path.home() / "share/pdk")
    # a corner subset gets its own scratch, so corners can run as separate processes
    run_dir = SCRATCH / "-".join((args.mode, *(args.corner or ())))
    out = args.out.resolve() if args.out else None
    if out is not None:
        if not out.is_relative_to(REPO) or out.is_relative_to(run_dir) or run_dir.is_relative_to(out):
            parser.error("--out must be inside the repository and separate from the simulation directory")
        if out.exists() and (not out.is_dir() or any(out.iterdir())):
            parser.error("--out must be a new or empty directory")
    run_dir.mkdir(parents=True, exist_ok=True)
    prep = prepare(run_dir, pdk, corners)
    cells = []
    if args.mode == "gates":
        text = prep["sim"].read_text(encoding="utf-8")
        cells.append(("golden", "gates", prep["sim"], None))
        for name, mutate in (("mutant-eng1-wait_cnt0-stuck0",
                              lambda t: stuck_at_zero(t, "u_eng1_core.wait_cnt[0]")),
                             ("mutant-uio_oe3-stuck0", disable_uio_oe3)):
            path = run_dir / "netlist" / f"{name}.v"
            path.write_text(mutate(text), encoding="utf-8")
            cells.append((name, "control", path, None))
    else:
        cells = [(c, "sdf", prep["sim"], c) for c in corners]
    with ThreadPoolExecutor(args.jobs) as pool:
        entries = list(pool.map(
            lambda c: run_one(c[0], c[1], run_dir, c[2], prep, c[3], out), cells))
    doc = {"schema": "pe.usb_ls_rx_netlist/1", "mode": args.mode, "prepare": prep["doc"],
           "limitations": [
               ("SRAMs use functional models with per-bit SDF clock-to-output delays. "
                "Setup, hold and pulse widths are checked by STA." if corners else
                "Zero-delay gates and functional SRAM models."),
               "no pad electrical behaviour; D+/D- are ideal digital levels",
               "SDF annotation is partial: see each envelope's environment.sdf",
           ],
           "runs": entries, "all_as_required": all(e["as_required"] for e in entries)}
    results = run_dir / "results.json"
    results.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "results.json").write_text(public_text(results, pdk), encoding="utf-8")
    return 0 if doc["all_as_required"] else 1


if __name__ == "__main__":
    sys.exit(main())
