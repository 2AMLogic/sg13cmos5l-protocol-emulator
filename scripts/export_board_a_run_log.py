#!/usr/bin/env python3
"""Export a Board A hopper truth log and its analyzer recording as a unified run log."""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Iterator, Sequence
from heapq import merge
from operator import itemgetter
from pathlib import Path

import run_log

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fpga" / "icepi_zero"))
import board_a_hopper as hopper


def _match_record(records: Iterator[dict], expected: dict, *, legacy_timing: bool) -> dict:
    """Require the saved switch or exchange to agree with the capture used for export."""
    saved = next(records, None)
    where = f"slot {expected['slot']} {expected['type']}"
    if saved is None:
        raise ValueError(f"truth log ended before {where}")
    for field, value in expected.items():
        # Early v1 writers omitted reply times. The bound trace supplies them.
        if legacy_timing and field in ("reply_start_ns", "reply_end_ns") and field not in saved:
            saved[field] = value
        if field not in saved or type(saved[field]) is not type(value) or saved[field] != value:
            raise ValueError(f"{where}: {field} disagrees with the analyzer or seeded schedule")
    return saved


def _add_exchange(builder: run_log.RunLogBuilder, end_ns: int, exchange: dict) -> bool:
    """Add the observed transfers and report whether v1 can represent the outcome."""
    protocol, verdict = exchange["protocol"], exchange["verdict"]
    if protocol is None:
        return False
    sent = [int(exchange["sent_value"], 16)] if exchange["sent_value"] is not None else None
    start = exchange["t_ns"]
    if sent is not None:
        builder.add_byte_transfer(start, board="a", direction="tx", protocol=protocol, data=sent)

    # A framing/stuff error can have a timestamp but no decoded payload.
    # Zip values to times only where the producer has one entry per frame.
    ends = exchange["reply_end_ns"]
    frames = exchange["reply_values"]
    payload = []
    if len(frames) == len(ends):
        for value, t_ns in zip(frames, ends):
            if value != "empty":
                data = bytes.fromhex(value.removeprefix("0x"))
                payload.extend(data)
                if verdict != "interrupted" and t_ns <= end_ns:
                    builder.add_byte_transfer(t_ns, board="a", direction="rx", protocol=protocol, data=data)

    if sent is None:
        return False
    if verdict == "timeout":
        # The producer records the request start, but no timeout-decision time.
        trip = builder.add_round_trip(
            start,
            protocol=protocol,
            sent_bytes=sent,
            sent_t_ns=start,
            reply_bytes=None,
            verdict="timeout",
        )
        trip["time_basis"] = "request_start"
    elif (
        verdict in ("ok", "wrong")
        and payload
        and ends[-1] <= end_ns
        and "empty" not in frames
        and len(exchange["reply_start_ns"]) == len(ends)
    ):
        trip = builder.add_round_trip(
            ends[-1],
            protocol=protocol,
            sent_bytes=sent,
            sent_t_ns=start,
            reply_bytes=payload,
            verdict="ok" if verdict == "ok" else "wrong_reply",
        )
        if exchange["violations"]:
            trip["violations"] = exchange["violations"]
    else:
        return False
    return True


def _slot_events(
    builder: run_log.RunLogBuilder, records: Iterator[dict], header: dict, trace: hopper.LaTraceCapture
) -> Iterator[dict]:
    legacy_timing = "reply_timing" not in header
    for slot, start, end, exchanges in hopper.decode_trace_slots(header, trace):
        saved = _match_record(
            records, slot.truth_switch(builder.seed, start, end), legacy_timing=legacy_timing
        )
        switch = builder.add_protocol_switch(
            saved["switch_t_ns"], slot=saved["slot"], slot_kind=saved["slot_kind"], protocol=saved["protocol"]
        )
        builder.add_marker_pulse(start, slot=slot.slot, lane="sw_marker")
        for observed in exchanges:
            exchange = _match_record(records, observed, legacy_timing=legacy_timing)
            if not _add_exchange(builder, end, exchange):
                switch.setdefault("unmapped_exchanges", []).append(exchange)
        yield from builder.drain_events()
    if next(records, None) is not None:
        raise ValueError("truth log has additional records after the last analyzer window")


def _wire_edges(lane: str, signal: hopper.Signal) -> Iterator[dict]:
    for t_ns, level in signal.transitions:
        yield {"type": "wire_edge", "observed_by": "wire", "lane": lane, "level": level, "t_ns": int(t_ns)}


def export_run(truth: Path, analyzer: Path, *, git_commit: str) -> Iterator[dict]:
    """Yield replay records in analyzer time, buffering at most one slot of decoded events."""
    with truth.open(encoding="utf-8") as stream:
        records = run_log.iter_jsonl(stream)
        header = next(records, {})
        if header.get("type") != "truth_header" or header.get("schema") != hopper.TRUTH_LOG_SCHEMA:
            raise ValueError(f"expected truth_header with schema {hopper.TRUTH_LOG_SCHEMA} in {truth}")
        kinds = {"fpga": "fpga_hardware", "fpga_rtl_sim_rehearsal": "simulation"}
        platform = header.get("platform")
        if not isinstance(platform, str) or platform not in kinds:
            raise ValueError(f"unsupported truth platform {platform!r}")
        if header.get("prng") != hopper.PRNG_NAME:
            raise ValueError(f"unsupported truth prng {header.get('prng')!r}")
        if header.get("reply_timing", "sender-poll-v1") != "sender-poll-v1":
            raise ValueError(f"unsupported truth reply_timing {header['reply_timing']!r}")
        builder = run_log.RunLogBuilder(
            source_kind=kinds[platform],
            seed=header.get("seed"),
            date_utc=header.get("date_utc"),
            git_commit=git_commit,
            clock_hz=header.get("board_a_clock_hz"),
        )
        trace = hopper.parse_la_trace(analyzer)
        if trace.trace_sha256 != header.get("trace_sha256"):
            raise ValueError(
                "trace_sha256 mismatch: supply the exact analyzer file used to grade this truth log"
            )
        cfg = header.get("schedule_config")
        if not isinstance(cfg, dict) or cfg.get("seed") != builder.seed:
            raise ValueError("truth header seed disagrees with schedule_config")
        if not run_log.is_strict_int(cfg.get("num_slots")) or cfg["num_slots"] != trace.marker_pulses - 1:
            raise ValueError(
                "schedule_config.num_slots disagrees with analyzer marker count (including end marker)"
            )

        wires = []
        for direction, bank in (("a_to_b", trace.a2b), ("b_to_a", trace.b2a)):
            for bit, signal in bank.items():
                lane = f"{direction}_{bit}"
                builder.add_lane(lane, direction, signal.initial)
                wires.append(_wire_edges(lane, signal))
        builder.add_lane("sw_marker", "marker", trace.marker.initial)
        wires.append(_wire_edges("sw_marker", trace.marker))
        yield {**builder.build_header(), "board_a_truth": header}
        # merge is stable: a switch opens its window before a simultaneous wire edge.
        yield from merge(_slot_events(builder, records, header, trace), *wires, key=itemgetter("t_ns"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path, help="graded .truth.jsonl from --bench hop")
    parser.add_argument("analyzer", type=Path, help="original .la.txt or graded analyzer transition table")
    parser.add_argument(
        "--git-commit", required=True, help="commit used for the run (7–40 lowercase hex digits)"
    )
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.output.exists() and any(args.output.samefile(p) for p in (args.truth, args.analyzer)):
            raise ValueError("output must be separate from the truth and analyzer inputs")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as scratch:
            staged = Path(scratch) / "run.jsonl"
            with staged.open("w", encoding="utf-8") as stream:
                for record in export_run(args.truth, args.analyzer, git_commit=args.git_commit):
                    stream.write(run_log.format_record_line(record) + "\n")
            staged.replace(args.output)
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        parser.exit(1, f"export failed: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
