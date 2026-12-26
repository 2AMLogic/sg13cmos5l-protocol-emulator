"""Run independent wired pairs concurrently and stream their graded observations."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from check_run_log import RunMetrics
from run_log import RunLogBuilder


def graded_transfers(evidence):
    """The single-board smoke and each two-board phase grade Board A's TX trace."""
    if evidence["bench"] == "smoke":
        phases = [("smoke", {"grade": evidence["grade"], "pm_crc": evidence["pm_crc"]})]
    elif evidence["bench"] == "can-handshake":
        phases = [(name, evidence[name]) for name in ("solo_no_ack", "connected_ack")]
    else:
        phases = [(name, evidence[name]) for name in ("uart_slot", "can_flash_boot_slot")]

    for phase, result in phases:
        grade = result["grade"]
        if grade["protocol"] == "uart_tx":
            payload = grade["frames"]
            protocol, count = "uart", len(payload)  # one UART frame per byte
        else:
            payload = grade["data"]
            protocol, count = "can_2a", 1  # one decoded CAN data frame
        yield {
            "type": "byte_transfer", "board": "a", "direction": "tx", "protocol": protocol,
            "phase": phase, "evidence": result, "bytes": [int(b, 16) for b in payload], "verified_frames": count,
        }


def run_pairs(pairs, *, bench, repeat, simulate, program, run_bench, json_path, md_path):
    platform = "fpga_rtl_sim_rehearsal" if simulate else "fpga"
    pair_ids = [f"pair-{i}" for i in range(1, len(pairs) + 1)]
    builder = RunLogBuilder(
        source_kind="simulation" if simulate else "fpga_hardware",
        seed=0,  # these three benches have fixed firmware and deterministic inputs
        git_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip(),
        date_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        lanes=[{"id": f"{pair_id}_a_tx", "direction": "a_to_b", "idle_level": 1} for pair_id in pair_ids],
        notes="Times are workstation observation times when each completed bench was graded.",
    )
    metadata = {"bench": bench, "platform": platform, "is_silicon": False, "is_physical_fpga_run": not simulate}
    started = time.monotonic_ns()
    lock = threading.Lock()
    with json_path.with_suffix(".jsonl").open("w", encoding="utf-8") as log:
        def write(row):
            log.write(json.dumps(row, separators=(",", ":")) + "\n")
            log.flush()

        write({**builder.build_header(), **metadata, "pairs": pair_ids})

        def worker(pair_id, ports):
            pair = {
                "pair_id": pair_id, "completed": 0,
                "verified_frames": 0, "verified_hops": 0, "error_count": 0,
            }
            start = time.monotonic()
            phase = "program"
            iteration = 0
            try:
                if program is not None:
                    for port in ports:
                        program(port)
                phase = "bench"
                for iteration in range(1, repeat + 1):
                    evidence = run_bench(*ports)
                    with lock:
                        t_ns = time.monotonic_ns() - started
                        for transfer in graded_transfers(evidence):
                            write({
                                **transfer, **metadata, "pair_id": pair_id, "iteration": iteration,
                                "t_ns": t_ns, "lane": f"{pair_id}_a_tx", "observed_by": "board_a_log",
                                "pass": True,
                            })
                            pair["verified_frames"] += transfer["verified_frames"]
                    pair["completed"] += 1
                    pair["verified_hops"] += int(bench == "identify")
            except Exception as exc:  # noqa: BLE001 -- preserve results from independent pairs
                pair["error_count"] = 1
                pair["failure"] = {"phase": phase, "iteration": iteration, "message": str(exc)}
                print(f"FAIL [{pair_id}] {phase}: {exc}", file=sys.stderr)
            pair["pass"] = pair["error_count"] == 0
            pair["elapsed_seconds"] = time.monotonic() - start
            return pair

        with ThreadPoolExecutor(max_workers=len(pairs)) as pool:
            results = list(pool.map(worker, pair_ids, pairs))
        elapsed_ns = time.monotonic_ns() - started
        elapsed = elapsed_ns / 1e9
        frames = sum(p["verified_frames"] for p in results)
        errors = sum(p["error_count"] for p in results)
        # These benches expose decoded bytes but do not instrument timed classifier
        # windows. Keep their pair-specific counts separate from v1 window metrics.
        summary = {
            **RunMetrics().to_summary_record(elapsed_ns), **metadata, "pass": errors == 0, "repeat": repeat,
            "verified_frames": frames, "verified_hops": sum(p["verified_hops"] for p in results),
            "error_count": errors, "elapsed_seconds": elapsed, "frames_per_second": frames / elapsed,
            "pairs": results,
        }
        write(summary)
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    verdict = "PASS" if summary["pass"] else "FAIL"
    rows = [
        f"# {bench} — {verdict}", "", f"Platform {platform}", "",
        "| Pair | Verdict | Completed | Verified frames | Verified hops | Errors |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for pair in results:
        rows.append(f"| {pair['pair_id']} | {'PASS' if pair['pass'] else 'FAIL'} | {pair['completed']}/{repeat} | "
                    f"{pair['verified_frames']} | {pair['verified_hops']} | {pair['error_count']} |")
    rows.extend(["", f"{frames} verified frames in {elapsed:.3f} s ({frames / elapsed:.2f} frames/s), {errors} errors.", ""])
    md_path.write_text("\n".join(rows), encoding="utf-8")
    print(f"{verdict} [{bench}] {len(pairs)} pairs, {frames} verified frames, {errors} errors. {json_path}")
    return int(errors != 0)
