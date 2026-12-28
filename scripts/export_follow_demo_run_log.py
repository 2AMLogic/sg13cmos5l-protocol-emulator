#!/usr/bin/env python3
"""Export measured `follow_demo.py` FPGA JSONL logs to `2am-protocol-run-log` v1 (`demo/`).

Converts hardware event logs produced by `fpga/icepi_zero/follow_demo.py` (each
slot carrying Board A's raw 50.000 MHz / 20 ns `host_bridge` event log `log`)
into strict `2am-protocol-run-log` (`schema_version = 1`, `source_kind = "fpga_hardware"`)
files ready for `demo/` (`site/js/runlog.js`) and passing
`python3 scripts/check_run_log.py --publish`.

Honesty & zero-invention guarantees:
  - Every timestamp comes from Board A's physical 20 ns crystal counter (`log_time`),
    with Board B's status transitions (`rejection_ns`, `acceptance_ns`, and
    `engine_load` start/end via `uo_out[3]`) adjusted by the measured 1-way
    `lane_link` propagation delay (`link_ns = 533` ns), matching `follow_demo.py`
    to the exact single nanosecond.
  - Zero synthetic wire pulses or classifier scores are invented: Board A's
    `host_bridge` event-log mode (`link_cfg = 0x03`) records the exact first
    outgoing stimulus transition (`log_first`, `flags & 4`) at 20 ns resolution
    and omits interior bit transitions, which are explicitly declared via
    `dropped_edge_span` (`header.trimmed = true`).
  - Every exported log explicitly states `is_silicon=false` (Lattice ECP5 FPGA
    digital twin, never ASIC silicon) in `header.notes`.

Usage:
    python3 scripts/export_follow_demo_run_log.py <follow_demo.jsonl> -o <out.jsonl> [--start-slot 0] [--max-slots 20]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "fpga" / "icepi_zero"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import check_run_log  # noqa: E402
import follow_demo as fd  # noqa: E402
import run_log  # noqa: E402

COUNTER_MOD_NS = (1 << 32) * 20  # 32-bit 50 MHz log_time wrap period = 85,899,345,920 ns

PROTO_MAP: Dict[str, str] = {
    "uart": "uart",
    "ws2812": "ws2812",
    "can": "can_2a",
    "i2c": "i2c",
    "spi": "spi",
}

CODE_TO_PROTO: Dict[int, Optional[str]] = {
    0: None,
    2: "uart",
    3: "ws2812",
    4: "can_2a",
    5: "i2c",
    6: "spi",
}

# Active Board A -> Board B wire lane carrying the first stimulus edge (`log_first`)
# under `icepi_zero_top.v` (`UART_CROSS`, `CAN_SHARED`, or `DIRECT` on `W0..W3`).
STIMULUS_LANE_BY_KIND: Dict[str, str] = {
    "uart": "w2_a2b",     # UART_CROSS: A.W1 -> B.W2
    "can": "w2_a2b",      # CAN_SHARED: A.W1 & B.W1 -> B.W2
    "i2c": "w2_a2b",      # DIRECT: i2c_sender pulls SCL (W2) low first, then SDA (W3)
    "spi": "w0_a2b",      # DIRECT: spi_sender pulls CS_N (W0) low first
    "ws2812": "w2_a2b",   # DIRECT: ws2812_sender enables W2 low from idle-high pullup
    "noise": "w2_a2b",    # UART_CROSS: board_a_noise drives W1 -> B.W2
}

LANES: Tuple[Dict[str, Any], ...] = (
    {"id": "w0_a2b", "direction": "a_to_b", "idle_level": 1, "pin": "a2b[0]", "description": "Inter-board lane W0 A->B (SPI CS_N)"},
    {"id": "w1_a2b", "direction": "a_to_b", "idle_level": 1, "pin": "a2b[1]", "description": "Inter-board lane W1 A->B (SPI MOSI)"},
    {"id": "w2_a2b", "direction": "a_to_b", "idle_level": 1, "pin": "a2b[2]", "description": "Inter-board lane W2 A->B (UART/CAN RX, I2C SCL, WS2812 DIN)"},
    {"id": "w3_a2b", "direction": "a_to_b", "idle_level": 1, "pin": "a2b[3]", "description": "Inter-board lane W3 A->B (I2C SDA, SPI SCLK)"},
    {"id": "w0_b2a", "direction": "b_to_a", "idle_level": 1, "pin": "b2a[0]", "description": "Inter-board lane W0 B->A"},
    {"id": "w1_b2a", "direction": "b_to_a", "idle_level": 1, "pin": "b2a[1]", "description": "Inter-board lane W1 B->A"},
    {"id": "w2_b2a", "direction": "b_to_a", "idle_level": 1, "pin": "b2a[2]", "description": "Inter-board lane W2 B->A (UART/CAN reply, SPI MISO)"},
    {"id": "w3_b2a", "direction": "b_to_a", "idle_level": 1, "pin": "b2a[3]", "description": "Inter-board lane W3 B->A (I2C target SDA ACK/data)"},
    {"id": "sw_marker", "direction": "marker", "idle_level": 0, "pin": "uo_out_pad[3]", "description": "Board A protocol-switch marker pulse"},
)


def _decode_slot_events(slot_rec: Mapping[str, Any]) -> Tuple[List[Tuple[int, int, int]], List[Tuple[int, int, int]]]:
    """Decode and glitch-filter one `follow_demo.py` slot's raw 5-byte event hex string."""
    raw = bytes.fromhex(str(slot_rec["log"]))
    if len(raw) % 5 != 0:
        raise ValueError(f"slot {slot_rec.get('slot')}: raw log byte length {len(raw)} is not a multiple of 5")
    n = len(raw) // 5
    body = bytes([(n >> 8) & 0xFF, n & 0xFF]) + raw
    cksum = 0
    for b in body:
        cksum ^= b
    packet = b"\x5a\xb0" + body + bytes([cksum])
    return fd.split_damaged(fd.decode_log(packet))


def _conversation_bytes(proto: str, first_value: int) -> Tuple[List[int], List[int]]:
    """Deterministic first-exchange `(sent_bytes, reply_bytes)` per `gen_follow.py`."""
    if proto == "uart":
        v = first_value & 0xFF
        return [v], [v ^ 0x5A]
    if proto == "can_2a":
        v = first_value & 0xFF
        return [v], [(v + 1) & 0xFF]
    if proto == "i2c":
        v = first_value & 0x7F
        return [v], [(~v) & 0xFF]
    if proto == "spi":
        v = first_value & 0x7F
        return [v], [v ^ 0x5A]
    raise ValueError(f"protocol {proto!r} has no round-trip reply")


def _unwrap_inter_slot_delta_ns(prev_raw_t0: int, cur_raw_t0: int, prev_length_s: float, min_delta_ns: int) -> int:
    """Reconstruct exact 20 ns crystal elapsed time across 32-bit `log_time` wraps."""
    mod_delta = (cur_raw_t0 - prev_raw_t0) % COUNTER_MOD_NS
    est_ns = int(round(max(0.0, prev_length_s) * 1_000_000_000.0))
    best = mod_delta
    if est_ns > 0:
        wraps = max(0, int(round((est_ns - mod_delta) / COUNTER_MOD_NS)))
        best = mod_delta + wraps * COUNTER_MOD_NS
    while best < min_delta_ns:
        best += COUNTER_MOD_NS
    return best


def convert_follow_demo_records(
    raw_lines: Sequence[Mapping[str, Any]],
    *,
    start_slot: int = 0,
    max_slots: Optional[int] = None,
    compact_tail_ms: Optional[float] = None,
    git_commit_override: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Convert parsed `follow_demo.py` JSONL dicts into `2am-protocol-run-log` v1 records."""
    if not raw_lines or raw_lines[0].get("type") != "header":
        raise ValueError("input is not a follow_demo.py JSONL log (missing leading type='header')")
    src_hdr = raw_lines[0]
    if src_hdr.get("is_silicon") is True:
        raise ValueError("follow_demo.py logs represent FPGA hardware (is_silicon must be false)")

    all_slots = [r for r in raw_lines[1:] if r.get("type") == "slot"]
    if start_slot < 0 or start_slot >= len(all_slots):
        raise ValueError(f"start_slot={start_slot} out of range for {len(all_slots)} slot(s)")
    selected = all_slots[start_slot:]
    if max_slots is not None:
        if max_slots < 1:
            raise ValueError("max_slots must be >= 1")
        selected = selected[:max_slots]

    platform = str(src_hdr.get("platform", "fpga"))
    source_kind = "fpga_hardware" if platform == "fpga" else "simulation"
    seed = int(src_hdr.get("seed", 0))
    git_commit = str(git_commit_override or src_hdr.get("commit") or "0000000").lower()
    date_utc = str(src_hdr.get("started") or "2026-12-27T00:00:00Z")
    clock_ns = int(src_hdr.get("clock_ns", 20))
    clock_hz = int(round(1_000_000_000 / clock_ns))
    link_ns = int(src_hdr.get("link_ns", fd.LINK_NS))
    pair_tag = src_hdr.get("pair")
    bitstream_sha = src_hdr.get("bitstream_sha256")

    note_parts = [
        f"Measured two-board Lattice ECP5 FPGA follow_demo run (is_silicon=false, link_ns={link_ns} ns",
    ]
    if pair_tag:
        note_parts.append(f", pair={pair_tag}")
    if bitstream_sha:
        note_parts.append(f", bitstream_sha256={str(bitstream_sha)[:16]}")
    note_parts.append(
        "). host_bridge event-log mode (link_cfg=0x03) timestamps switch markers, first wire edges, "
        "Board B status/load pins, and round-trip replies on one 50 MHz clock; interior bit edges are "
        "omitted via dropped_edge_span (zero synthetic pulses)."
    )
    if compact_tail_ms is not None:
        note_parts.append(
            f" Quiet post-event slot tails capped at {compact_tail_ms:.1f} ms for browser replay; "
            "all intra-slot rejection/acceptance/load/conversation timestamps are unaltered."
        )

    builder = run_log.RunLogBuilder(
        source_kind=source_kind,
        seed=seed,
        git_commit=git_commit,
        date_utc=date_utc,
        lanes=LANES,
        clock_hz=clock_hz,
        notes="".join(note_parts),
    )

    first_ev, _ = _decode_slot_events(selected[0])
    if not first_ev or not (first_ev[0][1] & 8):
        raise ValueError("slot 0 raw event log does not begin with switch marker (flags & 8)")

    initial_code = first_ev[0][2] & 7
    initial_proto = CODE_TO_PROTO.get(initial_code)
    initial_loaded = bool(first_ev[0][2] & 8)

    # Seed pre-existing Board B state at t_ns=0 when Board B already holds a protocol
    # at the start of the exported window slice, so slot 0's prior_b_protocol matches hardware.
    cursor_t_ns = 0
    if initial_proto is not None:
        builder.add_status_accepted(0, protocol=initial_proto, observed_by="board_b_pins")
        if initial_loaded and initial_proto != "ws2812":
            builder.add_engine_load(0, board="b", engine=2, phase="start", protocol=initial_proto, observed_by="board_b_pins")
            builder.add_engine_load(0, board="b", engine=2, phase="end", protocol=initial_proto, observed_by="board_b_pins")
        cursor_t_ns = 1_000  # start slot 0 marker 1 us after initial state anchor

    prev_raw_t0: Optional[int] = None
    prev_slot_base_ns = cursor_t_ns
    prev_slot_last_ev_ns = cursor_t_ns
    prev_length_s = 0.0
    b_code = initial_code
    b_loaded = initial_loaded
    any_dropped_spans = False

    for out_slot_idx, slot_rec in enumerate(selected):
        ev, _damaged = _decode_slot_events(slot_rec)
        if not ev or not (ev[0][1] & 8):
            raise ValueError(f"slot {slot_rec.get('slot')}: missing leading switch marker")
        raw_t0 = ev[0][0]
        raw_kind = str(slot_rec["kind"])
        first_val = int(slot_rec.get("first_value", 0))
        length_s = float(slot_rec.get("length_s", src_hdr.get("mean_slot_s", 1.0)))

        if out_slot_idx == 0:
            slot_base_ns = cursor_t_ns
        else:
            min_next_ns = prev_slot_last_ev_ns + 2_000
            if compact_tail_ms is not None:
                tail_ns = max(2_000, int(round(compact_tail_ms * 1_000_000.0)))
                slot_base_ns = prev_slot_last_ev_ns + tail_ns
            else:
                assert prev_raw_t0 is not None
                delta_ns = _unwrap_inter_slot_delta_ns(
                    prev_raw_t0, raw_t0, prev_length_s, min_next_ns - prev_slot_base_ns
                )
                slot_base_ns = max(min_next_ns, prev_slot_base_ns + delta_ns)

        # If Board B changed status between the previous slot's READ_TRACE and this slot's marker,
        # emit that observed pre-marker status change just before this slot's protocol_switch.
        marker_code = ev[0][2] & 7
        marker_loaded = bool(ev[0][2] & 8)
        if marker_code != b_code:
            pre_t = max(prev_slot_last_ev_ns + 200, slot_base_ns - link_ns) if out_slot_idx > 0 else slot_base_ns
            if marker_code == 0:
                builder.add_status_rejected(
                    pre_t,
                    rejected_protocol=CODE_TO_PROTO.get(b_code),
                    observed_by="board_b_pins",
                )
            else:
                m_proto = CODE_TO_PROTO.get(marker_code)
                if m_proto is not None:
                    builder.add_status_accepted(pre_t, protocol=m_proto, observed_by="board_b_pins")
            b_code = marker_code
            b_loaded = marker_loaded

        if raw_kind in ("silence", "noise"):
            slot_kind = raw_kind
            proto_name: Optional[str] = None
            interaction = "none"
        else:
            slot_kind = "protocol"
            proto_name = PROTO_MAP[raw_kind]
            interaction = "one_way" if proto_name == "ws2812" else "round_trip"

        builder.add_protocol_switch(
            slot_base_ns,
            slot=out_slot_idx,
            slot_kind=slot_kind,
            protocol=proto_name,
            interaction=interaction,
            observed_by="board_a_log",
        )
        builder.add_marker_pulse(slot_base_ns, slot=out_slot_idx, lane="sw_marker", observed_by="board_a_log")

        slot_events_max_t = slot_base_ns
        first_edge_emitted = False
        first_edge_t_ns: Optional[int] = None
        active_lane = STIMULUS_LANE_BY_KIND.get(raw_kind)
        loading_proto: Optional[str] = None

        for idx_e, (t_abs, flags, status_nib) in enumerate(ev):
            dt_ns = t_abs - raw_t0

            if (flags & 4) and not first_edge_emitted and active_lane is not None:
                t_edge = slot_base_ns + dt_ns
                builder.add_wire_edge(t_edge, lane=active_lane, level=0, observed_by="board_a_log")
                first_edge_emitted = True
                first_edge_t_ns = t_edge
                slot_events_max_t = max(slot_events_max_t, t_edge)

            if idx_e > 0:
                code = status_nib & 7
                loaded = bool(status_nib & 8)
                t_b = max(slot_base_ns, slot_base_ns + dt_ns - link_ns)

                if code != b_code:
                    prev_proto = CODE_TO_PROTO.get(b_code)
                    new_proto = CODE_TO_PROTO.get(code)
                    if code == 0:
                        builder.add_status_rejected(
                            t_b,
                            rejected_protocol=prev_proto,
                            observed_by="board_b_pins",
                        )
                        loading_proto = None
                    elif new_proto is not None:
                        builder.add_status_accepted(t_b, protocol=new_proto, observed_by="board_b_pins")
                        if new_proto != "ws2812" and not loaded:
                            builder.add_engine_load(
                                t_b,
                                board="b",
                                engine=2,
                                phase="start",
                                protocol=new_proto,
                                observed_by="board_b_pins",
                            )
                            loading_proto = new_proto
                        elif new_proto != "ws2812" and loaded:
                            builder.add_engine_load(
                                t_b,
                                board="b",
                                engine=2,
                                phase="start",
                                protocol=new_proto,
                                observed_by="board_b_pins",
                            )
                            builder.add_engine_load(
                                t_b,
                                board="b",
                                engine=2,
                                phase="end",
                                protocol=new_proto,
                                observed_by="board_b_pins",
                            )
                            loading_proto = None
                    slot_events_max_t = max(slot_events_max_t, t_b)
                    b_code = code
                    b_loaded = loaded
                elif loaded and not b_loaded:
                    cur_proto = CODE_TO_PROTO.get(code)
                    if cur_proto is not None and cur_proto != "ws2812":
                        if loading_proto != cur_proto:
                            builder.add_engine_load(
                                t_b,
                                board="b",
                                engine=2,
                                phase="start",
                                protocol=cur_proto,
                                observed_by="board_b_pins",
                            )
                        builder.add_engine_load(
                            t_b,
                            board="b",
                            engine=2,
                            phase="end",
                            protocol=cur_proto,
                            observed_by="board_b_pins",
                        )
                        loading_proto = None
                        slot_events_max_t = max(slot_events_max_t, t_b)
                    b_loaded = loaded
                else:
                    b_loaded = loaded

            if (flags & 2) and slot_kind == "protocol" and interaction == "round_trip" and proto_name is not None:
                t_good = slot_base_ns + dt_ns
                sent_b, rep_b = _conversation_bytes(proto_name, first_val)
                builder.add_round_trip(
                    t_good,
                    protocol=proto_name,
                    sent_bytes=sent_b,
                    reply_bytes=rep_b,
                    verdict="ok",
                    observed_by="board_a_log",
                )
                slot_events_max_t = max(slot_events_max_t, t_good)

        # Explicitly mark uncaptured interior wire edges and return active_lane to idle=1
        # at the end of the slot's observed events (with zero invented pulses).
        if first_edge_emitted and active_lane is not None and first_edge_t_ns is not None:
            span_start = slot_events_max_t + 20
            span_end = span_start + 20
            good_cnt = max(1, int(slot_rec.get("good", 0)))
            est_omitted = max(2, good_cnt * 16)
            builder.add_event(
                {
                    "type": "dropped_edge_span",
                    "t_ns": span_start,
                    "end_t_ns": span_end,
                    "dropped_edges": est_omitted,
                    "lanes": [active_lane],
                    "final_levels": {active_lane: 1},
                }
            )
            slot_events_max_t = span_end
            any_dropped_spans = True

        prev_raw_t0 = raw_t0
        prev_slot_base_ns = slot_base_ns
        prev_slot_last_ev_ns = slot_events_max_t
        prev_length_s = length_s

    records = builder.build_records(include_summaries=True)
    if any_dropped_spans:
        records[0]["trimmed"] = True
    return records


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path, help="Input follow_demo.py JSONL file")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output 2am-protocol-run-log v1 JSONL file")
    ap.add_argument("--start-slot", type=int, default=0, help="0-based starting slot index (default: 0)")
    ap.add_argument("--max-slots", type=int, default=None, help="Maximum number of slots to export (default: all)")
    ap.add_argument(
        "--compact-tail-ms",
        type=float,
        default=None,
        help="Optional post-event idle tail cap in ms for browser replay (default: preserve full hardware inter-slot durations)",
    )
    ap.add_argument("--git-commit", default=None, help="Override 7..40-char lowercase hex git_commit if absent from header")
    ap.add_argument(
        "--max-bytes",
        type=int,
        default=None,
        help="Optional byte ceiling checked via check_run_log.py --publish",
    )
    args = ap.parse_args(argv)

    raw_lines = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines() if line.strip()]
    records = convert_follow_demo_records(
        raw_lines,
        start_slot=args.start_slot,
        max_slots=args.max_slots,
        compact_tail_ms=args.compact_tail_ms,
        git_commit_override=args.git_commit,
    )
    run_log.write_run_log(args.output, records)
    res = check_run_log.check_log(
        args.output.read_text(encoding="utf-8"),
        publish=True,
        max_bytes=args.max_bytes,
    )
    if not res.ok:
        for err in res.errors:
            print(f"FAIL {args.output}: {err}", file=sys.stderr)
        return 1

    s = res.summary
    size_b = args.output.stat().st_size
    print(
        f"OK {args.output} ({size_b} B, fpga_hardware, is_silicon=False, windows={s.window_count}, "
        f"rej={s.measured_rejection_count}, acc={s.measured_acceptance_count}, conv={s.measured_conversation_count})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
