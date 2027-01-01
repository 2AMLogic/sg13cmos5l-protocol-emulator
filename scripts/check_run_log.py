#!/usr/bin/env python3
"""Independent verifier and three-time recomputation checker for run logs (#896).

Recomputes the three demo times (`rejection_ns`, `acceptance_ns`,
`conversation_ns`) strictly from raw events starting at the first stimulus wire
edge of each new protocol window (never Board A's `protocol_switch` log entry
or `marker_pulse`), reports missing times as `null`/`missing` (never `0`) with
counts, refuses `"synthetic"` logs in `--publish` mode, and rejects any log
whose stored `window_summary` or `run_summary` disagrees with the raw events.

Usage:
    python3 scripts/check_run_log.py <log.jsonl> [<log2.jsonl> ...] [--publish] [--max-bytes N] [--format text|json]

Exit codes:
    0  all checked run logs passed
    1  at least one run log failed verification
    2  CLI usage or I/O error

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_log  # noqa: E402


@dataclass(frozen=True)
class WindowMetrics:
    """Raw-event recomputed demo metrics for one `protocol_switch` window."""

    slot: int
    switch_t_ns: int
    slot_kind: str
    protocol: str | None
    interaction: str
    prior_b_protocol: str | None
    first_edge_t_ns: int | None
    rejection_ns: int | None
    rejection_missing_reason: str | None
    acceptance_ns: int | None
    acceptance_missing_reason: str | None
    conversation_ns: int | None
    conversation_missing_reason: str | None
    accepted_protocol: str | None
    wrong_name_count: int
    missed_switch: bool
    false_rejection_count: int
    round_trips_ok: int
    round_trips_failed: int
    one_way_decodes_ok: int
    one_way_decodes_failed: int

    def to_summary_record(self, t_ns: int) -> dict[str, Any]:
        return {
            "type": "window_summary",
            "t_ns": t_ns,
            "slot": self.slot,
            "slot_kind": self.slot_kind,
            "protocol": self.protocol,
            "first_edge_t_ns": self.first_edge_t_ns,
            "rejection_ns": self.rejection_ns,
            "acceptance_ns": self.acceptance_ns,
            "conversation_ns": self.conversation_ns,
            "accepted_protocol": self.accepted_protocol,
            "wrong_name_count": self.wrong_name_count,
            "missed_switch": self.missed_switch,
            "false_rejection_count": self.false_rejection_count,
            "round_trips_ok": self.round_trips_ok,
            "round_trips_failed": self.round_trips_failed,
            "one_way_decodes_ok": self.one_way_decodes_ok,
            "one_way_decodes_failed": self.one_way_decodes_failed,
        }


@dataclass(frozen=True)
class RunMetrics:
    """Aggregate counts recomputed from raw events across the entire run."""

    window_count: int = 0
    protocol_window_count: int = 0
    silence_window_count: int = 0
    noise_window_count: int = 0
    measured_rejection_count: int = 0
    missing_rejection_count: int = 0
    missing_rejection_by_reason: dict[str, int] = field(default_factory=dict)
    measured_acceptance_count: int = 0
    missing_acceptance_count: int = 0
    missing_acceptance_by_reason: dict[str, int] = field(default_factory=dict)
    measured_conversation_count: int = 0
    missing_conversation_count: int = 0
    missing_conversation_by_reason: dict[str, int] = field(default_factory=dict)
    wrong_name_count: int = 0
    missed_switch_count: int = 0
    false_rejection_count: int = 0
    round_trips_ok: int = 0
    round_trips_failed: int = 0
    one_way_decodes_ok: int = 0
    one_way_decodes_failed: int = 0

    def to_summary_record(self, t_ns: int) -> dict[str, Any]:
        return {
            "type": "run_summary",
            "t_ns": t_ns,
            "window_count": self.window_count,
            "protocol_window_count": self.protocol_window_count,
            "silence_window_count": self.silence_window_count,
            "noise_window_count": self.noise_window_count,
            "missing_rejection_count": self.missing_rejection_count,
            "missing_acceptance_count": self.missing_acceptance_count,
            "missing_conversation_count": self.missing_conversation_count,
            "wrong_name_count": self.wrong_name_count,
            "missed_switch_count": self.missed_switch_count,
            "false_rejection_count": self.false_rejection_count,
            "round_trips_ok": self.round_trips_ok,
            "round_trips_failed": self.round_trips_failed,
            "one_way_decodes_ok": self.one_way_decodes_ok,
            "one_way_decodes_failed": self.one_way_decodes_failed,
        }


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    errors: list[str]
    header: dict[str, Any] | None
    windows: list[WindowMetrics]
    summary: RunMetrics


# ===========================================================================
# Schema & Causal Stream Validation
# ===========================================================================


def _validate_byte_list(val: object, label: str, errors: list[str]) -> bool:
    if not isinstance(val, list) or not val:
        errors.append(f"{label} must be a non-empty list of integers in 0..255")
        return False
    for b in val:
        if not run_log.is_strict_int(b) or not (0 <= int(b) <= 255):
            errors.append(f"{label} contains invalid byte {b!r}")
            return False
    return True


def _validate_header(
    header: Mapping[str, Any],
    *,
    publish: bool,
    errors: list[str],
) -> dict[str, str]:
    """Validate `header` record and return `lane_id -> direction` map."""
    if header.get("type") != "header":
        errors.append("line 1: first record must have type='header'")
        return {}

    if header.get("format") != run_log.FORMAT_NAME:
        errors.append(f"header.format must be {run_log.FORMAT_NAME!r}, got {header.get('format')!r}")

    ver = header.get("schema_version")
    if not run_log.is_strict_int(ver) or ver not in run_log.SUPPORTED_SCHEMA_VERSIONS:
        errors.append(f"header.schema_version {ver!r} is unknown or unsupported (supported: {sorted(run_log.SUPPORTED_SCHEMA_VERSIONS)})")

    source_kind = header.get("source_kind")
    if not isinstance(source_kind, str) or source_kind not in run_log.SOURCE_KINDS:
        errors.append(f"header.source_kind must be one of {run_log.SOURCE_KINDS}, got {source_kind!r}")
    elif publish and source_kind not in run_log.PUBLISHABLE_SOURCE_KINDS:
        errors.append(
            f"header.source_kind={source_kind!r} refused in publishing mode "
            f"(published site logs must be one of {sorted(run_log.PUBLISHABLE_SOURCE_KINDS)})"
        )

    seed = header.get("seed")
    if not run_log.is_strict_int(seed) or int(seed) < 0:
        errors.append(f"header.seed must be a non-negative integer, got {seed!r}")

    git_commit = header.get("git_commit")
    if not isinstance(git_commit, str) or not run_log.GIT_COMMIT_RE.fullmatch(git_commit):
        errors.append(f"header.git_commit must be 7..40 lowercase hex digits, got {git_commit!r}")

    date_utc = header.get("date_utc")
    if not run_log.is_valid_date_utc(date_utc):
        errors.append(f"header.date_utc must be valid ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ', got {date_utc!r}")

    if header.get("time_unit") != "ns":
        errors.append(f"header.time_unit must be 'ns', got {header.get('time_unit')!r}")

    origin = header.get("origin_t_ns")
    if not run_log.is_strict_int(origin) or int(origin) != 0:
        errors.append(f"header.origin_t_ns must be integer 0, got {origin!r}")

    if "clock_hz" in header and header["clock_hz"] is not None:
        clk = header["clock_hz"]
        if not run_log.is_strict_int(clk) or int(clk) <= 0:
            errors.append(f"header.clock_hz must be a positive integer, got {clk!r}")

    if "trimmed" in header and not isinstance(header["trimmed"], bool):
        errors.append(f"header.trimmed must be a boolean, got {header['trimmed']!r}")

    lanes_raw = header.get("lanes")
    lane_directions: dict[str, str] = {}
    if not isinstance(lanes_raw, list) or not lanes_raw:
        errors.append("header.lanes must be a non-empty list of lane definitions")
        return lane_directions

    for idx, lane in enumerate(lanes_raw):
        if not isinstance(lane, Mapping):
            errors.append(f"header.lanes[{idx}] must be an object")
            continue
        lid = lane.get("id")
        direction = lane.get("direction")
        idle = lane.get("idle_level")
        if not isinstance(lid, str) or not lid:
            errors.append(f"header.lanes[{idx}].id must be a non-empty string")
            continue
        if lid in lane_directions:
            errors.append(f"header.lanes[{idx}].id={lid!r} is duplicated")
            continue
        if not isinstance(direction, str) or direction not in run_log.LANE_DIRECTIONS:
            errors.append(f"header.lanes[{idx}] ({lid!r}): direction must be one of {run_log.LANE_DIRECTIONS}, got {direction!r}")
            continue
        if not run_log.is_strict_int(idle) or int(idle) not in (0, 1):
            errors.append(f"header.lanes[{idx}] ({lid!r}): idle_level must be 0 or 1, got {idle!r}")
            continue
        lane_directions[lid] = direction

    return lane_directions


def _validate_records(
    records: Sequence[Mapping[str, Any]],
    lane_directions: Mapping[str, str],
    errors: list[str],
) -> None:
    """Validate per-record fields, provenance, slot numbering, and monotonic `t_ns`."""
    prev_t_ns = 0
    expected_slot = 0
    current_interaction: str | None = None

    for line_no, rec in enumerate(records[1:], start=2):
        rtype = rec.get("type")
        if not isinstance(rtype, str) or rtype not in run_log.ALL_RECORD_TYPES:
            errors.append(f"line {line_no}: unknown record type {rtype!r}")
            continue
        if rtype == "header":
            errors.append(f"line {line_no}: duplicate header record is not permitted")
            continue

        t_ns = rec.get("t_ns")
        if not run_log.is_strict_int(t_ns) or int(t_ns) < 0:
            errors.append(f"line {line_no} ({rtype}): t_ns must be a non-negative integer, got {t_ns!r}")
            continue
        t_val = int(t_ns)
        if t_val < prev_t_ns:
            errors.append(
                f"line {line_no} ({rtype}): timestamp t_ns={t_val} is out of order (preceding timestamp reached {prev_t_ns})"
            )
        prev_t_ns = max(prev_t_ns, t_val)

        if rtype in run_log.OBSERVED_EVENT_TYPES:
            obs = rec.get("observed_by")
            if not isinstance(obs, str) or obs not in run_log.OBSERVED_BY_VALUES:
                errors.append(
                    f"line {line_no} ({rtype}): observed_by must be one of {run_log.OBSERVED_BY_VALUES}, got {obs!r}"
                )

        if rtype == "wire_edge":
            lane = rec.get("lane")
            if not isinstance(lane, str) or lane not in lane_directions:
                errors.append(f"line {line_no} (wire_edge): undeclared lane {lane!r}")
            lvl = rec.get("level")
            if not run_log.is_strict_int(lvl) or int(lvl) not in (0, 1):
                errors.append(f"line {line_no} (wire_edge): level must be 0 or 1, got {lvl!r}")
            if "driver" in rec and rec["driver"] is not None and rec["driver"] not in run_log.BOARDS:
                errors.append(f"line {line_no} (wire_edge): driver must be 'a' or 'b', got {rec['driver']!r}")

        elif rtype == "marker_pulse":
            slot = rec.get("slot")
            if not run_log.is_strict_int(slot) or int(slot) < 0:
                errors.append(f"line {line_no} (marker_pulse): slot must be non-negative int, got {slot!r}")
            lane = rec.get("lane")
            if lane is not None:
                if not isinstance(lane, str) or lane not in lane_directions:
                    errors.append(f"line {line_no} (marker_pulse): undeclared lane {lane!r}")
                elif lane_directions[lane] != "marker":
                    errors.append(f"line {line_no} (marker_pulse): lane {lane!r} must have direction='marker'")

        elif rtype == "protocol_switch":
            slot = rec.get("slot")
            if not run_log.is_strict_int(slot) or int(slot) != expected_slot:
                errors.append(f"line {line_no} (protocol_switch): expected sequential slot={expected_slot}, got {slot!r}")
            else:
                expected_slot += 1
            sk = rec.get("slot_kind")
            proto = rec.get("protocol")
            inter = rec.get("interaction")
            if sk not in run_log.SLOT_KINDS:
                errors.append(f"line {line_no} (protocol_switch): invalid slot_kind={sk!r}")
            elif sk == "protocol":
                if not isinstance(proto, str) or not proto:
                    errors.append(f"line {line_no} (protocol_switch): protocol slot requires non-empty protocol string")
                if inter not in ("round_trip", "one_way"):
                    errors.append(
                        f"line {line_no} (protocol_switch): protocol slot interaction must be 'round_trip' or 'one_way', got {inter!r}"
                    )
                current_interaction = str(inter) if isinstance(inter, str) else None
            else:
                if proto is not None:
                    errors.append(f"line {line_no} (protocol_switch): {sk} slot must have protocol=null")
                if inter != "none":
                    errors.append(f"line {line_no} (protocol_switch): {sk} slot must have interaction='none', got {inter!r}")
                current_interaction = "none"

        elif rtype == "status_rejected":
            rp = rec.get("rejected_protocol")
            if rp is not None and (not isinstance(rp, str) or not rp):
                errors.append(f"line {line_no} (status_rejected): rejected_protocol must be non-empty string or null")

        elif rtype == "status_accepted":
            proto = rec.get("protocol")
            if not isinstance(proto, str) or not proto:
                errors.append(f"line {line_no} (status_accepted): protocol must be a non-empty string")

        elif rtype == "engine_load":
            if rec.get("board") not in run_log.BOARDS:
                errors.append(f"line {line_no} (engine_load): board must be 'a' or 'b', got {rec.get('board')!r}")
            eng = rec.get("engine")
            if not run_log.is_strict_int(eng) or not (0 <= int(eng) <= 3):
                errors.append(f"line {line_no} (engine_load): engine must be 0..3, got {eng!r}")
            if rec.get("phase") not in run_log.ENGINE_LOAD_PHASES:
                errors.append(f"line {line_no} (engine_load): phase must be 'start' or 'end', got {rec.get('phase')!r}")
            proto = rec.get("protocol")
            if not isinstance(proto, str) or not proto:
                errors.append(f"line {line_no} (engine_load): protocol must be non-empty string")
            if "word_count" in rec and rec["word_count"] is not None:
                wc = rec["word_count"]
                if not run_log.is_strict_int(wc) or not (1 <= int(wc) <= run_log.MAX_LOAD_WORDS):
                    errors.append(f"line {line_no} (engine_load): word_count must be 1..{run_log.MAX_LOAD_WORDS}, got {wc!r}")
            if "pm_crc" in rec and rec["pm_crc"] is not None:
                crc = rec["pm_crc"]
                if not isinstance(crc, str) or not run_log.PM_CRC_RE.fullmatch(crc):
                    errors.append(f"line {line_no} (engine_load): pm_crc must match '0x<4 lowercase hex>', got {crc!r}")

        elif rtype == "classifier_score":
            scores = rec.get("scores")
            if not isinstance(scores, Mapping) or not scores:
                errors.append(f"line {line_no} (classifier_score): scores must be a non-empty object")
            else:
                for k, v in scores.items():
                    if not isinstance(k, str) or not k or not run_log.is_finite_number(v):
                        errors.append(f"line {line_no} (classifier_score): invalid score entry {k!r}: {v!r}")

        elif rtype == "byte_transfer":
            if rec.get("board") not in run_log.BOARDS:
                errors.append(f"line {line_no} (byte_transfer): board must be 'a' or 'b'")
            if rec.get("direction") not in run_log.TRANSFER_DIRECTIONS:
                errors.append(f"line {line_no} (byte_transfer): direction must be 'tx' or 'rx'")
            if not isinstance(rec.get("protocol"), str) or not rec.get("protocol"):
                errors.append(f"line {line_no} (byte_transfer): protocol must be a non-empty string")
            _validate_byte_list(rec.get("bytes"), f"line {line_no} (byte_transfer.bytes)", errors)

        elif rtype == "round_trip":
            if current_interaction == "one_way":
                errors.append(f"line {line_no} (round_trip): round_trip is invalid inside a one_way protocol window")
            if not isinstance(rec.get("protocol"), str) or not rec.get("protocol"):
                errors.append(f"line {line_no} (round_trip): protocol must be a non-empty string")
            verdict = rec.get("verdict")
            if verdict not in run_log.ROUND_TRIP_VERDICTS:
                errors.append(f"line {line_no} (round_trip): invalid verdict={verdict!r}")
            _validate_byte_list(rec.get("sent_bytes"), f"line {line_no} (round_trip.sent_bytes)", errors)
            reply = rec.get("reply_bytes")
            if reply is None:
                if verdict != "timeout":
                    errors.append(f"line {line_no} (round_trip): reply_bytes=null requires verdict='timeout'")
            else:
                _validate_byte_list(reply, f"line {line_no} (round_trip.reply_bytes)", errors)
            if "sent_t_ns" in rec and rec["sent_t_ns"] is not None:
                st = rec["sent_t_ns"]
                if not run_log.is_strict_int(st) or int(st) < 0 or int(st) > t_val:
                    errors.append(f"line {line_no} (round_trip): invalid sent_t_ns={st!r} for t_ns={t_val}")

        elif rtype == "one_way_decode":
            if not isinstance(rec.get("protocol"), str) or not rec.get("protocol"):
                errors.append(f"line {line_no} (one_way_decode): protocol must be a non-empty string")
            if rec.get("verdict") not in run_log.ONE_WAY_VERDICTS:
                errors.append(f"line {line_no} (one_way_decode): invalid verdict={rec.get('verdict')!r}")
            _validate_byte_list(rec.get("decoded_bytes"), f"line {line_no} (one_way_decode.decoded_bytes)", errors)

        elif rtype == "board_disconnect":
            if rec.get("board") not in run_log.BOARDS:
                errors.append(f"line {line_no} (board_disconnect): board must be 'a' or 'b'")

        elif rtype == "dropped_edge_span":
            end_t = rec.get("end_t_ns")
            if not run_log.is_strict_int(end_t) or int(end_t) < t_val:
                errors.append(f"line {line_no} (dropped_edge_span): end_t_ns={end_t!r} must be an integer >= t_ns ({t_val})")
            else:
                prev_t_ns = max(prev_t_ns, int(end_t))
            cnt = rec.get("dropped_edges")
            if not run_log.is_strict_int(cnt) or int(cnt) < 1:
                errors.append(f"line {line_no} (dropped_edge_span): dropped_edges must be integer >= 1, got {cnt!r}")
            lanes = rec.get("lanes")
            if not isinstance(lanes, list) or not lanes:
                errors.append(f"line {line_no} (dropped_edge_span): lanes must be a non-empty list")
            else:
                for lid in lanes:
                    if not isinstance(lid, str) or lid not in lane_directions:
                        errors.append(f"line {line_no} (dropped_edge_span): undeclared lane {lid!r}")
            fl = rec.get("final_levels")
            if not isinstance(fl, Mapping) or not fl:
                errors.append(f"line {line_no} (dropped_edge_span): final_levels must be a non-empty object")
            else:
                for lid, lvl in fl.items():
                    if lid not in lane_directions:
                        errors.append(f"line {line_no} (dropped_edge_span): undeclared lane {lid!r} in final_levels")
                    if not run_log.is_strict_int(lvl) or int(lvl) not in (0, 1):
                        errors.append(f"line {line_no} (dropped_edge_span): final_levels[{lid!r}] must be 0 or 1")


# ===========================================================================
# Raw-Event Three-Time Recomputation
# ===========================================================================


def recompute_metrics(
    records: Sequence[Mapping[str, Any]],
) -> tuple[list[WindowMetrics], RunMetrics]:
    """Recompute per-window demo times and run-wide counts strictly from raw events."""
    header = records[0]
    lane_directions = {
        str(lane["id"]): str(lane["direction"])
        for lane in header.get("lanes", ())
        if isinstance(lane, Mapping) and "id" in lane and "direction" in lane
    }

    # Group raw observed events by protocol_switch window.
    raw_windows: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    pre_switch_false_rejections = 0
    b_protocol: str | None = None

    for raw in records[1:]:
        rtype = raw.get("type")
        if rtype in ("window_summary", "run_summary", "dropped_edge_span"):
            continue
        if rtype == "protocol_switch":
            raw_windows.append((dict(raw), []))
        elif raw_windows:
            raw_windows[-1][1].append(dict(raw))
        else:
            if rtype == "status_rejected":
                pre_switch_false_rejections += 1
            elif rtype == "status_accepted" and isinstance(raw.get("protocol"), str):
                b_protocol = str(raw["protocol"])

    computed_windows: list[WindowMetrics] = []

    for sw, events in raw_windows:
        slot = int(sw["slot"])
        switch_t_ns = int(sw["t_ns"])
        slot_kind = str(sw["slot_kind"])
        truth_proto = str(sw["protocol"]) if sw.get("protocol") is not None else None
        interaction = str(sw["interaction"])
        prior_b_protocol = b_protocol

        first_edge_t_ns: int | None = None
        for ev in events:
            if run_log.is_stimulus_wire_edge(ev, lane_directions):
                first_edge_t_ns = int(ev["t_ns"])
                break

        rejection_ns: int | None = None
        acceptance_ns: int | None = None
        conversation_ns: int | None = None
        accepted_protocol: str | None = None
        wrong_name_count = 0
        false_rejection_count = 0
        round_trips_ok = 0
        round_trips_failed = 0
        one_way_decodes_ok = 0
        one_way_decodes_failed = 0

        # Track whether Board B currently holds the old protocol from before this window's first edge.
        holding_prior_mismatch = False

        for ev in events:
            etype = ev.get("type")
            t_ev = int(ev["t_ns"])
            before_first_edge = first_edge_t_ns is None or t_ev < first_edge_t_ns

            if not before_first_edge and first_edge_t_ns is not None and t_ev == first_edge_t_ns:
                # Evaluated lazily below via b_protocol snapshot on first >= first_edge_t_ns event.
                pass

            if etype == "status_rejected":
                if slot_kind == "silence":
                    # #886: "Silence is not a rejection. A quiet UART is still a UART."
                    false_rejection_count += 1
                    b_protocol = None
                elif before_first_edge:
                    # Rejected before any wire edge of the new window arrived -> false rejection of steady/idle state.
                    false_rejection_count += 1
                    b_protocol = None
                elif slot_kind == "noise":
                    if b_protocol is not None and rejection_ns is None:
                        rejection_ns = t_ev - first_edge_t_ns  # type: ignore[operator]
                    elif b_protocol is None:
                        false_rejection_count += 1
                    b_protocol = None
                else:
                    # slot_kind == "protocol" and t_ev >= first_edge_t_ns
                    if b_protocol == truth_proto:
                        # Dropping the already-matching truth protocol is a false rejection!
                        false_rejection_count += 1
                    elif b_protocol is not None and rejection_ns is None:
                        rejection_ns = t_ev - first_edge_t_ns  # type: ignore[operator]
                    elif b_protocol is None and rejection_ns is not None and accepted_protocol is None:
                        # Duplicate rejection pulse while already unbound
                        false_rejection_count += 1
                    b_protocol = None

            elif etype == "status_accepted":
                named = str(ev["protocol"])
                b_protocol = named
                if slot_kind in ("silence", "noise"):
                    wrong_name_count += 1
                elif before_first_edge:
                    if named != truth_proto:
                        wrong_name_count += 1
                else:
                    if named == truth_proto:
                        if acceptance_ns is None:
                            acceptance_ns = t_ev - first_edge_t_ns  # type: ignore[operator]
                            accepted_protocol = named
                    else:
                        wrong_name_count += 1

            elif etype == "round_trip":
                verdict = ev.get("verdict")
                ev_proto = ev.get("protocol")
                if verdict == "ok" and ev_proto == truth_proto:
                    round_trips_ok += 1
                    if (
                        slot_kind == "protocol"
                        and interaction == "round_trip"
                        and not before_first_edge
                        and conversation_ns is None
                    ):
                        conversation_ns = t_ev - first_edge_t_ns  # type: ignore[operator]
                else:
                    round_trips_failed += 1

            elif etype == "one_way_decode":
                if ev.get("verdict") == "ok" and ev.get("protocol") == truth_proto:
                    one_way_decodes_ok += 1
                else:
                    one_way_decodes_failed += 1

        del holding_prior_mismatch

        # Classify exact missing-time reasons (never 0!)
        if rejection_ns is not None:
            rej_reason: str | None = None
        elif slot_kind == "silence":
            rej_reason = "silence"
        elif first_edge_t_ns is None:
            rej_reason = "no_wire_edge"
        elif prior_b_protocol is None:
            rej_reason = "no_prior_protocol"
        elif slot_kind == "protocol" and prior_b_protocol == truth_proto:
            rej_reason = "same_protocol"
        else:
            rej_reason = "missed_rejection"

        if acceptance_ns is not None:
            acc_reason: str | None = None
        elif slot_kind in ("silence", "noise"):
            acc_reason = slot_kind
        elif first_edge_t_ns is None:
            acc_reason = "no_wire_edge"
        elif prior_b_protocol == truth_proto:
            acc_reason = "already_accepted"
        elif wrong_name_count > 0:
            acc_reason = "wrong_name"
        else:
            acc_reason = "missed_switch"

        if conversation_ns is not None:
            conv_reason: str | None = None
        elif slot_kind in ("silence", "noise"):
            conv_reason = slot_kind
        elif interaction == "one_way":
            conv_reason = "one_way_protocol"
        elif first_edge_t_ns is None:
            conv_reason = "no_wire_edge"
        else:
            conv_reason = "no_valid_reply"

        missed_switch = bool(
            slot_kind == "protocol"
            and prior_b_protocol != truth_proto
            and acceptance_ns is None
        )

        computed_windows.append(
            WindowMetrics(
                slot=slot,
                switch_t_ns=switch_t_ns,
                slot_kind=slot_kind,
                protocol=truth_proto,
                interaction=interaction,
                prior_b_protocol=prior_b_protocol,
                first_edge_t_ns=first_edge_t_ns,
                rejection_ns=rejection_ns,
                rejection_missing_reason=rej_reason,
                acceptance_ns=acceptance_ns,
                acceptance_missing_reason=acc_reason,
                conversation_ns=conversation_ns,
                conversation_missing_reason=conv_reason,
                accepted_protocol=accepted_protocol,
                wrong_name_count=wrong_name_count,
                missed_switch=missed_switch,
                false_rejection_count=false_rejection_count,
                round_trips_ok=round_trips_ok,
                round_trips_failed=round_trips_failed,
                one_way_decodes_ok=one_way_decodes_ok,
                one_way_decodes_failed=one_way_decodes_failed,
            )
        )

    rej_reasons: dict[str, int] = {}
    acc_reasons: dict[str, int] = {}
    conv_reasons: dict[str, int] = {}
    for w in computed_windows:
        if w.rejection_missing_reason is not None:
            rej_reasons[w.rejection_missing_reason] = rej_reasons.get(w.rejection_missing_reason, 0) + 1
        if w.acceptance_missing_reason is not None:
            acc_reasons[w.acceptance_missing_reason] = acc_reasons.get(w.acceptance_missing_reason, 0) + 1
        if w.conversation_missing_reason is not None:
            conv_reasons[w.conversation_missing_reason] = conv_reasons.get(w.conversation_missing_reason, 0) + 1

    run_metrics = RunMetrics(
        window_count=len(computed_windows),
        protocol_window_count=sum(1 for w in computed_windows if w.slot_kind == "protocol"),
        silence_window_count=sum(1 for w in computed_windows if w.slot_kind == "silence"),
        noise_window_count=sum(1 for w in computed_windows if w.slot_kind == "noise"),
        measured_rejection_count=sum(1 for w in computed_windows if w.rejection_ns is not None),
        missing_rejection_count=sum(1 for w in computed_windows if w.rejection_ns is None),
        missing_rejection_by_reason=rej_reasons,
        measured_acceptance_count=sum(1 for w in computed_windows if w.acceptance_ns is not None),
        missing_acceptance_count=sum(1 for w in computed_windows if w.acceptance_ns is None),
        missing_acceptance_by_reason=acc_reasons,
        measured_conversation_count=sum(1 for w in computed_windows if w.conversation_ns is not None),
        missing_conversation_count=sum(1 for w in computed_windows if w.conversation_ns is None),
        missing_conversation_by_reason=conv_reasons,
        wrong_name_count=sum(w.wrong_name_count for w in computed_windows),
        missed_switch_count=sum(1 for w in computed_windows if w.missed_switch),
        false_rejection_count=pre_switch_false_rejections + sum(w.false_rejection_count for w in computed_windows),
        round_trips_ok=sum(w.round_trips_ok for w in computed_windows),
        round_trips_failed=sum(w.round_trips_failed for w in computed_windows),
        one_way_decodes_ok=sum(w.one_way_decodes_ok for w in computed_windows),
        one_way_decodes_failed=sum(w.one_way_decodes_failed for w in computed_windows),
    )
    return computed_windows, run_metrics


def _verify_claimed_summaries(
    records: Sequence[Mapping[str, Any]],
    windows: Sequence[WindowMetrics],
    summary: RunMetrics,
    errors: list[str],
) -> None:
    """Reject any `window_summary` or `run_summary` field that disagrees with raw events."""
    win_by_slot = {w.slot: w for w in windows}
    seen_window_slots: set[int] = set()
    seen_run_summary = False

    required_win_fields = (
        "slot_kind",
        "protocol",
        "first_edge_t_ns",
        "rejection_ns",
        "acceptance_ns",
        "conversation_ns",
    )
    optional_win_fields = (
        "accepted_protocol",
        "wrong_name_count",
        "missed_switch",
        "false_rejection_count",
        "round_trips_ok",
        "round_trips_failed",
        "one_way_decodes_ok",
        "one_way_decodes_failed",
    )
    run_summary_fields = (
        "window_count",
        "protocol_window_count",
        "silence_window_count",
        "noise_window_count",
        "missing_rejection_count",
        "missing_acceptance_count",
        "missing_conversation_count",
        "wrong_name_count",
        "missed_switch_count",
        "false_rejection_count",
        "round_trips_ok",
        "round_trips_failed",
        "one_way_decodes_ok",
        "one_way_decodes_failed",
    )

    for line_no, rec in enumerate(records[1:], start=2):
        rtype = rec.get("type")
        if rtype == "window_summary":
            slot = rec.get("slot")
            if not run_log.is_strict_int(slot) or int(slot) not in win_by_slot:
                errors.append(f"line {line_no} (window_summary): references unknown slot {slot!r}")
                continue
            slot_id = int(slot)
            if slot_id in seen_window_slots:
                errors.append(f"line {line_no} (window_summary): duplicate summary for slot {slot_id}")
                continue
            seen_window_slots.add(slot_id)
            truth = win_by_slot[slot_id]
            for fname in required_win_fields:
                if fname not in rec:
                    errors.append(f"line {line_no} (window_summary slot={slot_id}): missing required field {fname!r}")
                    continue
                claimed = rec[fname]
                expected = getattr(truth, fname)
                if type(claimed) is not type(expected) or claimed != expected:
                    errors.append(
                        f"line {line_no} (window_summary slot={slot_id}): claimed {fname}={claimed!r} "
                        f"disagrees with raw-event recomputation {expected!r}"
                    )
            for fname in optional_win_fields:
                if fname in rec:
                    claimed = rec[fname]
                    expected = getattr(truth, fname)
                    if type(claimed) is not type(expected) or claimed != expected:
                        errors.append(
                            f"line {line_no} (window_summary slot={slot_id}): claimed {fname}={claimed!r} "
                            f"disagrees with raw-event recomputation {expected!r}"
                        )

        elif rtype == "run_summary":
            if seen_run_summary:
                errors.append(f"line {line_no} (run_summary): duplicate run_summary record")
                continue
            seen_run_summary = True
            for fname in run_summary_fields:
                if fname not in rec:
                    errors.append(f"line {line_no} (run_summary): missing required field {fname!r}")
                    continue
                claimed = rec[fname]
                expected = getattr(summary, fname)
                if type(claimed) is not type(expected) or claimed != expected:
                    errors.append(
                        f"line {line_no} (run_summary): claimed {fname}={claimed!r} "
                        f"disagrees with raw-event recomputation {expected!r}"
                    )


def check_log(
    records_or_text: str | Sequence[Mapping[str, Any]],
    *,
    publish: bool = False,
    max_bytes: int | None = None,
) -> CheckResult:
    """Validate a run log and recompute all three demo times from raw events."""
    errors: list[str] = []
    if isinstance(records_or_text, str):
        if max_bytes is not None:
            actual_bytes = len(records_or_text.encode("utf-8"))
            if actual_bytes > max_bytes:
                errors.append(f"run log size {actual_bytes} B exceeds max_bytes={max_bytes} B")
        try:
            records: list[dict[str, Any]] = run_log.parse_jsonl(records_or_text)
        except run_log.RunLogFormatError as exc:
            return CheckResult(ok=False, errors=[*errors, str(exc)], header=None, windows=[], summary=RunMetrics())
    else:
        if not records_or_text:
            return CheckResult(ok=False, errors=["run log has no records"], header=None, windows=[], summary=RunMetrics())
        records = [dict(r) for r in records_or_text]
        if max_bytes is not None:
            actual_bytes = len(run_log.format_jsonl(records).encode("utf-8"))
            if actual_bytes > max_bytes:
                errors.append(f"run log size {actual_bytes} B exceeds max_bytes={max_bytes} B")

    header = dict(records[0])
    lane_directions = _validate_header(header, publish=publish, errors=errors)
    _validate_records(records, lane_directions, errors)

    if errors:
        return CheckResult(ok=False, errors=errors, header=header, windows=[], summary=RunMetrics())

    windows, summary = recompute_metrics(records)
    _verify_claimed_summaries(records, windows, summary, errors)
    return CheckResult(
        ok=not errors,
        errors=errors,
        header=header,
        windows=windows,
        summary=summary,
    )


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", type=Path, help="Run-log JSONL file(s) to check")
    ap.add_argument(
        "--publish",
        action="store_true",
        help="Publishing mode: refuse 'synthetic' development logs (#889 / #896)",
    )
    ap.add_argument(
        "--max-bytes",
        type=int,
        default=None,
        help="Optional byte-size ceiling for each checked file",
    )
    ap.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text)",
    )
    args = ap.parse_args(list(argv) if argv is not None else None)

    overall_ok = True
    json_reports: list[dict[str, Any]] = []

    for p in args.paths:
        try:
            raw_bytes = p.read_bytes()
            text = raw_bytes.decode("utf-8")
        except OSError as exc:
            print(f"ERROR: cannot read {p}: {exc}", file=sys.stderr)
            return 2
        except UnicodeDecodeError as exc:
            print(f"ERROR: {p} is not valid UTF-8: {exc}", file=sys.stderr)
            return 1

        res = check_log(text, publish=args.publish, max_bytes=args.max_bytes)
        if not res.ok:
            overall_ok = False

        if args.format == "json":
            json_reports.append(
                {
                    "path": str(p),
                    "bytes": len(raw_bytes),
                    "ok": res.ok,
                    "errors": res.errors,
                    "source_kind": res.header.get("source_kind") if res.header else None,
                    "windows": [asdict(w) for w in res.windows],
                    "summary": asdict(res.summary),
                }
            )
        else:
            if res.ok and res.header is not None:
                sk = str(res.header["source_kind"])
                label = run_log.SOURCE_DISPLAY_LABELS.get(sk, sk)
                s = res.summary
                print(
                    f"OK {p} ({len(raw_bytes)} B, {label}, seed={res.header['seed']}, "
                    f"commit={res.header['git_commit']}): {s.window_count} window(s), "
                    f"rej={s.measured_rejection_count}/{s.window_count} (missing {s.missing_rejection_count}), "
                    f"acc={s.measured_acceptance_count}/{s.window_count} (missing {s.missing_acceptance_count}), "
                    f"conv={s.measured_conversation_count}/{s.window_count} (missing {s.missing_conversation_count})"
                )
            else:
                for err in res.errors:
                    print(f"FAIL {p}: {err}", file=sys.stderr)

    if args.format == "json":
        print(json.dumps(json_reports if len(json_reports) != 1 else json_reports[0], indent=2))

    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
