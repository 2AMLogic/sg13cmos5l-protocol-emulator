#!/usr/bin/env python3
"""Unified JSON Lines run-log reader, writer, simulator exporters, and trimmer (#896).

Every simulated or bench protocol-hop run is saved in one line-oriented UTF-8
JSON Lines format (`2am-protocol-run-log`, `schema_version = 1`) that the demo
site (`#897`, `#898`) replays, live mode (`#901`) streams, and
`scripts/check_run_log.py` independently verifies from raw events.

Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import io
import json
import math
import re
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

FORMAT_NAME = "2am-protocol-run-log"
SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION})

SOURCE_KINDS = ("simulation", "fpga_hardware", "synthetic")
PUBLISHABLE_SOURCE_KINDS = frozenset({"simulation", "fpga_hardware"})
SOURCE_DISPLAY_LABELS: dict[str, str] = {
    "simulation": "Simulation",
    "fpga_hardware": "FPGA hardware",
    "synthetic": "Synthetic (development fixture — not a run)",
}

LANE_DIRECTIONS = ("a_to_b", "b_to_a", "shared", "marker", "status")
STIMULUS_LANE_DIRECTIONS = frozenset({"a_to_b", "shared"})

OBSERVED_BY_VALUES = ("wire", "board_b_pins", "board_a_log", "sim_internal")
SLOT_KINDS = ("protocol", "silence", "noise")
INTERACTION_MODES = ("round_trip", "one_way", "none")
ROUND_TRIP_VERDICTS = ("ok", "wrong_reply", "timeout")
ONE_WAY_VERDICTS = ("ok", "wrong_value")
ENGINE_LOAD_PHASES = ("start", "end")
BOARDS = ("a", "b")
TRANSFER_DIRECTIONS = ("tx", "rx")

OBSERVED_EVENT_TYPES = frozenset(
    {
        "wire_edge",
        "marker_pulse",
        "protocol_switch",
        "status_rejected",
        "status_accepted",
        "engine_load",
        "classifier_score",
        "byte_transfer",
        "round_trip",
        "one_way_decode",
        "board_disconnect",
    }
)
STRUCTURAL_RECORD_TYPES = frozenset(
    {
        "header",
        "dropped_edge_span",
        "window_summary",
        "run_summary",
    }
)
ALL_RECORD_TYPES = OBSERVED_EVENT_TYPES | STRUCTURAL_RECORD_TYPES

# Committed development sample budget (64 KiB << #898's 3 MB whole-page budget)
# and default trimmed browser log ceiling (512 KiB).
SAMPLE_MAX_BYTES = 65_536
DEFAULT_BROWSER_MAX_BYTES = 524_288

GIT_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
DATE_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PM_CRC_RE = re.compile(r"^0x[0-9a-f]{4}$")
# One engine's whole program image: four pages of 256 words (DR 0037).
MAX_LOAD_WORDS = 1024


class RunLogFormatError(ValueError):
    """Raised when a run-log record or JSONL stream violates the format schema."""


def is_strict_int(value: object) -> bool:
    """Return True iff `value` is an `int` and NOT a `bool`."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: object) -> bool:
    """Return True iff `value` is a finite `int` or `float` (and NOT a `bool`)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def is_valid_date_utc(value: object) -> bool:
    """Validate strict `YYYY-MM-DDTHH:MM:SSZ` ISO-8601 UTC timestamp."""
    if not isinstance(value, str) or not DATE_UTC_RE.fullmatch(value):
        return False
    try:
        _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _to_ns(t_ns: int | float) -> int:
    if isinstance(t_ns, bool) or not isinstance(t_ns, (int, float)) or not math.isfinite(t_ns):
        raise RunLogFormatError(f"invalid timestamp t_ns={t_ns!r}")
    rounded = int(round(t_ns))
    if rounded < 0:
        raise RunLogFormatError(f"negative timestamp t_ns={rounded}")
    return rounded


def _normalize_bytes(values: Sequence[int] | bytes, field_name: str) -> list[int]:
    if isinstance(values, (str, dict)) or not isinstance(values, (Sequence, bytes)):
        raise RunLogFormatError(f"{field_name} must be a non-empty sequence of byte integers")
    out: list[int] = []
    for item in values:
        if not is_strict_int(item) or not (0 <= int(item) <= 255):
            raise RunLogFormatError(f"{field_name} contains invalid byte {item!r}")
        out.append(int(item))
    if not out:
        raise RunLogFormatError(f"{field_name} must be non-empty")
    return out


def parse_jsonl(text: str) -> list[dict[str, Any]]:
    """Parse strict UTF-8 JSON Lines into a list of record dicts."""
    if not text or not text.strip():
        raise RunLogFormatError("run log is empty")
    return list(iter_jsonl(text.splitlines()))


def iter_jsonl(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Read JSON Lines records without buffering an entire capture."""
    for line_no, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            raise RunLogFormatError(f"line {line_no}: blank lines are not permitted in JSON Lines")
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise RunLogFormatError(f"line {line_no}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise RunLogFormatError(f"line {line_no}: JSON record must be an object")
        yield obj


def read_run_log(path: Path | str) -> list[dict[str, Any]]:
    """Read and parse a `.jsonl` run-log file."""
    return parse_jsonl(Path(path).read_text(encoding="utf-8"))


def format_record_line(record: Mapping[str, Any]) -> str:
    """Serialize one record dict to a compact JSON line (without trailing newline)."""
    if not isinstance(record, Mapping):
        raise RunLogFormatError("record must be a mapping")
    return json.dumps(dict(record), separators=(",", ":"), ensure_ascii=False)


def format_jsonl(records: Sequence[Mapping[str, Any]]) -> str:
    """Serialize a sequence of records to `\n`-terminated JSON Lines."""
    if not records:
        raise RunLogFormatError("cannot format an empty record sequence")
    return "".join(format_record_line(rec) + "\n" for rec in records)


def write_run_log(path: Path | str, records: Sequence[Mapping[str, Any]]) -> None:
    """Write `records` to `path` as UTF-8 JSON Lines."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(format_jsonl(records), encoding="utf-8")


def stream_record(stream: TextIO, record: Mapping[str, Any]) -> None:
    """Write and flush a single JSON Lines record to `stream` (for live mode `#901`)."""
    stream.write(format_record_line(record) + "\n")
    stream.flush()


def is_stimulus_wire_edge(
    record: Mapping[str, Any],
    lane_directions: Mapping[str, str],
) -> bool:
    """Return True iff `record` is a wire edge that can start a new protocol window.

    Only edges on `"a_to_b"` or `"shared"` lanes count (never `"b_to_a"`,
    `"marker"`, or `"status"` lanes; and on a `"shared"` lane, an explicit
    `"driver": "b"` simulation tag is excluded).
    """
    if record.get("type") != "wire_edge":
        return False
    lane = record.get("lane")
    if not isinstance(lane, str):
        return False
    direction = lane_directions.get(lane)
    if direction not in STIMULUS_LANE_DIRECTIONS:
        return False
    if direction == "shared" and record.get("driver") == "b":
        return False
    return True


class RunLogBuilder:
    """Ergonomic builder and simulator/trace exporter for `2am-protocol-run-log` v1."""

    def __init__(
        self,
        *,
        source_kind: str,
        seed: int,
        git_commit: str,
        date_utc: str,
        lanes: Sequence[Mapping[str, Any]] = (),
        clock_hz: int | None = 50_000_000,
        notes: str | None = None,
    ) -> None:
        if source_kind not in SOURCE_KINDS:
            raise RunLogFormatError(f"invalid source_kind={source_kind!r}")
        if not is_strict_int(seed) or seed < 0:
            raise RunLogFormatError(f"invalid seed={seed!r}")
        if not isinstance(git_commit, str) or not GIT_COMMIT_RE.fullmatch(git_commit):
            raise RunLogFormatError(f"invalid git_commit={git_commit!r}")
        if not is_valid_date_utc(date_utc):
            raise RunLogFormatError(f"invalid date_utc={date_utc!r}")
        if clock_hz is not None and (not is_strict_int(clock_hz) or clock_hz <= 0):
            raise RunLogFormatError(f"invalid clock_hz={clock_hz!r}")

        self.source_kind = source_kind
        self.seed = int(seed)
        self.git_commit = git_commit
        self.date_utc = date_utc
        self.clock_hz = clock_hz
        self.notes = notes
        self._lanes: dict[str, dict[str, Any]] = {}
        self._events: list[tuple[int, dict[str, Any]]] = []

        for lane in lanes:
            self.add_lane(
                str(lane["id"]),
                str(lane["direction"]),
                int(lane["idle_level"]),
                pin=str(lane["pin"]) if lane.get("pin") is not None else None,
                description=str(lane["description"]) if lane.get("description") is not None else None,
            )

    def add_lane(
        self,
        lane_id: str,
        direction: str,
        idle_level: int,
        *,
        pin: str | None = None,
        description: str | None = None,
    ) -> None:
        if not lane_id or not isinstance(lane_id, str):
            raise RunLogFormatError("lane id must be a non-empty string")
        if direction not in LANE_DIRECTIONS:
            raise RunLogFormatError(f"lane {lane_id!r}: invalid direction {direction!r}")
        if not is_strict_int(idle_level) or idle_level not in (0, 1):
            raise RunLogFormatError(f"lane {lane_id!r}: idle_level must be 0 or 1")
        entry: dict[str, Any] = {
            "id": lane_id,
            "direction": direction,
            "idle_level": int(idle_level),
        }
        if pin is not None:
            entry["pin"] = pin
        if description is not None:
            entry["description"] = description
        self._lanes[lane_id] = entry

    def add_event(self, record: Mapping[str, Any]) -> dict[str, Any]:
        rec = dict(record)
        t_ns = _to_ns(rec["t_ns"])
        rec["t_ns"] = t_ns
        self._events.append((t_ns, rec))
        return rec

    def add_protocol_switch(
        self,
        t_ns: int | float,
        *,
        slot: int,
        slot_kind: str = "protocol",
        protocol: str | None = None,
        interaction: str | None = None,
        observed_by: str = "board_a_log",
    ) -> dict[str, Any]:
        if slot_kind not in SLOT_KINDS:
            raise RunLogFormatError(f"invalid slot_kind={slot_kind!r}")
        if slot_kind == "protocol":
            if not isinstance(protocol, str) or not protocol:
                raise RunLogFormatError("protocol slot requires a non-empty protocol name")
            resolved_interaction = interaction if interaction is not None else "round_trip"
            if resolved_interaction not in ("round_trip", "one_way"):
                raise RunLogFormatError(f"invalid protocol interaction={resolved_interaction!r}")
        else:
            if protocol is not None:
                raise RunLogFormatError(f"{slot_kind} slot must have protocol=None")
            resolved_interaction = interaction if interaction is not None else "none"
            if resolved_interaction != "none":
                raise RunLogFormatError(f"{slot_kind} slot must have interaction='none'")
        return self.add_event(
            {
                "type": "protocol_switch",
                "t_ns": _to_ns(t_ns),
                "observed_by": observed_by,
                "slot": slot,
                "slot_kind": slot_kind,
                "protocol": protocol,
                "interaction": resolved_interaction,
            }
        )

    def add_marker_pulse(
        self,
        t_ns: int | float,
        *,
        slot: int,
        lane: str | None = None,
        observed_by: str = "wire",
    ) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "type": "marker_pulse",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
            "slot": slot,
        }
        if lane is not None:
            rec["lane"] = lane
        return self.add_event(rec)

    def add_wire_edge(
        self,
        t_ns: int | float,
        *,
        lane: str,
        level: int,
        observed_by: str = "wire",
        driver: str | None = None,
    ) -> dict[str, Any]:
        if not is_strict_int(level) or level not in (0, 1):
            raise RunLogFormatError(f"wire_edge level must be 0 or 1, got {level!r}")
        rec: dict[str, Any] = {
            "type": "wire_edge",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
            "lane": lane,
            "level": int(level),
        }
        if driver is not None:
            if driver not in BOARDS:
                raise RunLogFormatError(f"invalid wire_edge driver={driver!r}")
            rec["driver"] = driver
        return self.add_event(rec)

    def add_status_rejected(
        self,
        t_ns: int | float,
        *,
        observed_by: str = "board_b_pins",
        rejected_protocol: str | None = None,
    ) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "type": "status_rejected",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
        }
        if rejected_protocol is not None:
            rec["rejected_protocol"] = rejected_protocol
        return self.add_event(rec)

    def add_status_accepted(
        self,
        t_ns: int | float,
        *,
        protocol: str,
        observed_by: str = "board_b_pins",
    ) -> dict[str, Any]:
        if not isinstance(protocol, str) or not protocol:
            raise RunLogFormatError("status_accepted requires a non-empty protocol")
        return self.add_event(
            {
                "type": "status_accepted",
                "t_ns": _to_ns(t_ns),
                "observed_by": observed_by,
                "protocol": protocol,
            }
        )

    def add_engine_load(
        self,
        t_ns: int | float,
        *,
        board: str,
        engine: int,
        phase: str,
        protocol: str,
        word_count: int | None = None,
        pm_crc: int | str | None = None,
        observed_by: str = "sim_internal",
    ) -> dict[str, Any]:
        if board not in BOARDS:
            raise RunLogFormatError(f"engine_load board must be 'a' or 'b', got {board!r}")
        if not is_strict_int(engine) or not (0 <= engine <= 3):
            raise RunLogFormatError(f"engine must be 0..3, got {engine!r}")
        if phase not in ENGINE_LOAD_PHASES:
            raise RunLogFormatError(f"engine_load phase must be 'start' or 'end', got {phase!r}")
        if not isinstance(protocol, str) or not protocol:
            raise RunLogFormatError("engine_load requires a non-empty protocol")
        rec: dict[str, Any] = {
            "type": "engine_load",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
            "board": board,
            "engine": int(engine),
            "phase": phase,
            "protocol": protocol,
        }
        if word_count is not None:
            if not is_strict_int(word_count) or not (1 <= word_count <= MAX_LOAD_WORDS):
                raise RunLogFormatError(f"word_count must be 1..{MAX_LOAD_WORDS}, got {word_count!r}")
            rec["word_count"] = int(word_count)
        if pm_crc is not None:
            if is_strict_int(pm_crc) and 0 <= int(pm_crc) <= 0xFFFF:
                crc_str = f"0x{int(pm_crc):04x}"
            elif isinstance(pm_crc, str) and PM_CRC_RE.fullmatch(pm_crc.lower()):
                crc_str = pm_crc.lower()
            else:
                raise RunLogFormatError(f"invalid pm_crc={pm_crc!r}")
            rec["pm_crc"] = crc_str
        return self.add_event(rec)

    def add_classifier_score(
        self,
        t_ns: int | float,
        *,
        scores: Mapping[str, int | float],
        candidate: str | None = None,
        engine: int | None = None,
        observed_by: str = "sim_internal",
    ) -> dict[str, Any]:
        if not scores:
            raise RunLogFormatError("classifier_score.scores must be non-empty")
        clean_scores: dict[str, int | float] = {}
        for proto, val in scores.items():
            if not isinstance(proto, str) or not proto or not is_finite_number(val):
                raise RunLogFormatError(f"invalid classifier score {proto!r}: {val!r}")
            clean_scores[proto] = val
        rec: dict[str, Any] = {
            "type": "classifier_score",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
            "scores": clean_scores,
        }
        if candidate is not None:
            rec["candidate"] = candidate
        if engine is not None:
            rec["engine"] = engine
        return self.add_event(rec)

    def add_byte_transfer(
        self,
        t_ns: int | float,
        *,
        board: str,
        direction: str,
        protocol: str,
        data: Sequence[int] | bytes,
        observed_by: str = "board_a_log",
    ) -> dict[str, Any]:
        if board not in BOARDS:
            raise RunLogFormatError(f"invalid board={board!r}")
        if direction not in TRANSFER_DIRECTIONS:
            raise RunLogFormatError(f"invalid direction={direction!r}")
        return self.add_event(
            {
                "type": "byte_transfer",
                "t_ns": _to_ns(t_ns),
                "observed_by": observed_by,
                "board": board,
                "direction": direction,
                "protocol": protocol,
                "bytes": _normalize_bytes(data, "byte_transfer.bytes"),
            }
        )

    def add_round_trip(
        self,
        t_ns: int | float,
        *,
        protocol: str,
        sent_bytes: Sequence[int] | bytes,
        reply_bytes: Sequence[int] | bytes | None,
        verdict: str = "ok",
        sent_t_ns: int | float | None = None,
        observed_by: str = "board_a_log",
    ) -> dict[str, Any]:
        if verdict not in ROUND_TRIP_VERDICTS:
            raise RunLogFormatError(f"invalid round_trip verdict={verdict!r}")
        end_ns = _to_ns(t_ns)
        norm_sent = _normalize_bytes(sent_bytes, "round_trip.sent_bytes")
        norm_reply: list[int] | None
        if reply_bytes is None:
            if verdict != "timeout":
                raise RunLogFormatError("reply_bytes=None is only valid when verdict='timeout'")
            norm_reply = None
        else:
            norm_reply = _normalize_bytes(reply_bytes, "round_trip.reply_bytes")
        rec: dict[str, Any] = {
            "type": "round_trip",
            "t_ns": end_ns,
            "observed_by": observed_by,
            "protocol": protocol,
            "sent_bytes": norm_sent,
            "reply_bytes": norm_reply,
            "verdict": verdict,
        }
        if sent_t_ns is not None:
            s_ns = _to_ns(sent_t_ns)
            if s_ns > end_ns:
                raise RunLogFormatError(f"sent_t_ns ({s_ns}) exceeds round_trip t_ns ({end_ns})")
            rec["sent_t_ns"] = s_ns
        return self.add_event(rec)

    def add_one_way_decode(
        self,
        t_ns: int | float,
        *,
        protocol: str,
        decoded_bytes: Sequence[int] | bytes,
        verdict: str = "ok",
        observed_by: str = "wire",
    ) -> dict[str, Any]:
        if verdict not in ONE_WAY_VERDICTS:
            raise RunLogFormatError(f"invalid one_way_decode verdict={verdict!r}")
        return self.add_event(
            {
                "type": "one_way_decode",
                "t_ns": _to_ns(t_ns),
                "observed_by": observed_by,
                "protocol": protocol,
                "decoded_bytes": _normalize_bytes(decoded_bytes, "one_way_decode.decoded_bytes"),
                "verdict": verdict,
            }
        )

    def add_board_disconnect(
        self,
        t_ns: int | float,
        *,
        board: str,
        reason: str | None = None,
        observed_by: str = "board_a_log",
    ) -> dict[str, Any]:
        if board not in BOARDS:
            raise RunLogFormatError(f"invalid board={board!r}")
        rec: dict[str, Any] = {
            "type": "board_disconnect",
            "t_ns": _to_ns(t_ns),
            "observed_by": observed_by,
            "board": board,
        }
        if reason is not None:
            rec["reason"] = reason
        return self.add_event(rec)

    # ------------------------------------------------------------------
    # Simulator & Trace Exporters
    # ------------------------------------------------------------------

    def add_waveform_signals(
        self,
        signals: Mapping[str, Any],
        *,
        lane_directions: Mapping[str, str] | None = None,
        default_direction: str = "a_to_b",
        observed_by: str = "wire",
        t_offset_ns: float = 0.0,
    ) -> int:
        """Export transitions from `verification/reference_models/waveform.Signal` objects.

        Registers any undeclared lane using `signal.initial` as `idle_level` and
        rounds float nanosecond transition times onto the single integer `t_ns`
        run time base. Returns the number of `wire_edge` records added.
        """
        directions = lane_directions or {}
        added = 0
        for lane_id, sig in signals.items():
            initial = 1 if getattr(sig, "initial") else 0
            direction = directions.get(lane_id, default_direction)
            if lane_id not in self._lanes:
                desc = getattr(sig, "name", "") or None
                self.add_lane(lane_id, direction, initial, description=desc)
            current = initial
            for raw_t, raw_v in getattr(sig, "transitions"):
                lvl = 1 if raw_v else 0
                if lvl == current:
                    continue
                self.add_wire_edge(
                    t_offset_ns + float(raw_t),
                    lane=lane_id,
                    level=lvl,
                    observed_by=observed_by,
                )
                current = lvl
                added += 1
        return added

    def add_rle_trace(
        self,
        rle_records: Sequence[Any],
        *,
        pin_map: Mapping[str, tuple[str, int, str]],
        clk_period_ns: int = 20,
        t_offset_ns: int = 0,
        observed_by: str = "wire",
    ) -> int:
        """Export `wire_edge` transitions from `fpga/icepi_zero/run_icepi_zero.py` RLE traces.

        `pin_map` maps `lane_id -> (port_kind, bit_index, lane_direction)`, where
        `port_kind` is one of `"uo"`, `"uio"`, `"uio_out"`, `"uio_oe"`.
        """
        if not rle_records:
            raise RunLogFormatError("cannot export an empty RLE trace")

        def _extract_bit(rec: Any, port_kind: str, bit: int) -> int:
            if not (0 <= bit <= 7):
                raise RunLogFormatError(f"pin bit index out of range: {bit}")
            if port_kind == "uo":
                word = int(rec.uo_out)
            elif port_kind == "uio":
                word = int(rec.resolved_uio)
            elif port_kind == "uio_out":
                word = int(rec.uio_out)
            elif port_kind == "uio_oe":
                word = int(rec.uio_oe)
            else:
                raise RunLogFormatError(f"unknown RLE port_kind={port_kind!r}")
            return (word >> bit) & 1

        first = rle_records[0]
        levels: dict[str, int] = {}
        for lane_id, (port_kind, bit, direction) in pin_map.items():
            init_lvl = _extract_bit(first, port_kind, bit)
            if lane_id not in self._lanes:
                self.add_lane(lane_id, direction, init_lvl, pin=f"{port_kind}[{bit}]")
            levels[lane_id] = init_lvl

        cycle = 0
        added = 0
        for idx, rec in enumerate(rle_records):
            if idx > 0:
                t_ns = t_offset_ns + cycle * clk_period_ns
                for lane_id, (port_kind, bit, _direction) in pin_map.items():
                    lvl = _extract_bit(rec, port_kind, bit)
                    if lvl != levels[lane_id]:
                        self.add_wire_edge(t_ns, lane=lane_id, level=lvl, observed_by=observed_by)
                        levels[lane_id] = lvl
                        added += 1
            cycle += int(rec.run_cycles)
        return added

    def add_pin_events(
        self,
        pin_events: Sequence[Any],
        *,
        pin_map: Mapping[str, tuple[str, int, str]],
        clk_period_ns: int = 20,
        t_offset_ns: int = 0,
        observed_by: str = "wire",
    ) -> int:
        """Export `wire_edge` transitions from `scripts/run_digital_twin_hil.py` `PinEvent` traces.

        `pin_map` maps `lane_id -> (port_kind, bit_index, lane_direction)`, where
        `port_kind` is one of `"ui"`, `"uo"`, `"uio"`, `"uio_out"`, `"uio_oe"`.
        """
        if not pin_events:
            raise RunLogFormatError("cannot export an empty PinEvent sequence")

        def _extract_bit(ev: Any, port_kind: str, bit: int) -> int:
            if not (0 <= bit <= 7):
                raise RunLogFormatError(f"pin bit index out of range: {bit}")
            if port_kind == "ui":
                word = int(ev.ui_in)
            elif port_kind == "uo":
                word = int(ev.uo_out)
            elif port_kind == "uio":
                word = int(ev.uio_bin)
            elif port_kind == "uio_out":
                word = int(ev.uio_out)
            elif port_kind == "uio_oe":
                word = int(ev.uio_oe)
            else:
                raise RunLogFormatError(f"unknown PinEvent port_kind={port_kind!r}")
            return (word >> bit) & 1

        first = pin_events[0]
        levels: dict[str, int] = {}
        for lane_id, (port_kind, bit, direction) in pin_map.items():
            init_lvl = _extract_bit(first, port_kind, bit)
            if lane_id not in self._lanes:
                self.add_lane(lane_id, direction, init_lvl, pin=f"{port_kind}[{bit}]")
            levels[lane_id] = init_lvl

        added = 0
        for ev in pin_events[1:]:
            if hasattr(ev, "t_ns"):
                t_ns = _to_ns(t_offset_ns + float(ev.t_ns))
            else:
                t_ns = t_offset_ns + int(ev.phase_edge) * clk_period_ns
            for lane_id, (port_kind, bit, _direction) in pin_map.items():
                lvl = _extract_bit(ev, port_kind, bit)
                if lvl != levels[lane_id]:
                    self.add_wire_edge(t_ns, lane=lane_id, level=lvl, observed_by=observed_by)
                    levels[lane_id] = lvl
                    added += 1
        return added

    def add_logic_analyzer_csv(
        self,
        csv_text_or_path: str | Path,
        *,
        channel_map: Mapping[str, tuple[str, str]],
        time_column: str | None = None,
        observed_by: str = "wire",
    ) -> int:
        """Import digital logic-analyzer CSV transitions (`t_ns` or `Time [s]` column).

        `channel_map` maps `csv_column_name -> (lane_id, lane_direction)`.
        Initial sample values set `idle_level` for newly added lanes; subsequent
        level changes emit `wire_edge` records.
        """
        if isinstance(csv_text_or_path, Path):
            raw_csv = csv_text_or_path.read_text(encoding="utf-8")
        else:
            raw_csv = csv_text_or_path
        reader = csv.DictReader(io.StringIO(raw_csv))
        if not reader.fieldnames:
            raise RunLogFormatError("logic-analyzer CSV has no header row")

        t_col = time_column
        if t_col is None:
            for cand in ("t_ns", "time_ns", "Time [ns]", "Time [s]", "time_s"):
                if cand in reader.fieldnames:
                    t_col = cand
                    break
        if t_col is None or t_col not in reader.fieldnames:
            raise RunLogFormatError(f"could not find timestamp column in {reader.fieldnames!r}")
        scale = 1_000_000_000.0 if ("s]" in t_col and "ns]" not in t_col) or t_col.endswith("_s") else 1.0

        levels: dict[str, int] = {}
        added = 0
        for row_idx, row in enumerate(reader):
            t_ns = _to_ns(float(row[t_col]) * scale)
            for col_name, (lane_id, direction) in channel_map.items():
                lvl = int(row[col_name].strip())
                if lvl not in (0, 1):
                    raise RunLogFormatError(f"CSV column {col_name!r} has non-binary level {lvl!r}")
                if row_idx == 0 and lane_id not in levels:
                    if lane_id not in self._lanes:
                        self.add_lane(lane_id, direction, lvl)
                    levels[lane_id] = lvl
                    continue
                if lane_id not in levels:
                    if lane_id not in self._lanes:
                        self.add_lane(lane_id, direction, lvl)
                    levels[lane_id] = lvl
                elif lvl != levels[lane_id]:
                    self.add_wire_edge(t_ns, lane=lane_id, level=lvl, observed_by=observed_by)
                    levels[lane_id] = lvl
                    added += 1
        return added

    def build_header(self) -> dict[str, Any]:
        if not self._lanes:
            raise RunLogFormatError("run log must declare at least one lane in header.lanes")
        header: dict[str, Any] = {
            "type": "header",
            "format": FORMAT_NAME,
            "schema_version": SCHEMA_VERSION,
            "source_kind": self.source_kind,
            "seed": self.seed,
            "git_commit": self.git_commit,
            "date_utc": self.date_utc,
            "time_unit": "ns",
            "origin_t_ns": 0,
            "lanes": [dict(v) for v in self._lanes.values()],
        }
        if self.clock_hz is not None:
            header["clock_hz"] = self.clock_hz
        if self.notes is not None:
            header["notes"] = self.notes
        return header

    def build_records(self, *, include_summaries: bool = False) -> list[dict[str, Any]]:
        """Return `[header, ...sorted_events]` (plus computed summaries if requested)."""
        header = self.build_header()
        sorted_events = [dict(rec) for _t, rec in sorted(self._events, key=lambda item: item[0])]
        base_records = [header, *sorted_events]
        if not include_summaries:
            return base_records

        import check_run_log  # local import so check_run_log remains standalone

        windows, summary = check_run_log.recompute_metrics(base_records)
        win_by_slot = {w.slot: w for w in windows}

        # Insert each window_summary cleanly at the end of its window, and run_summary last.
        out: list[dict[str, Any]] = [header]
        current_slot: int | None = None
        last_t_ns = 0
        for rec in sorted_events:
            if rec["type"] == "protocol_switch":
                if current_slot is not None and current_slot in win_by_slot:
                    out.append(win_by_slot[current_slot].to_summary_record(last_t_ns))
                current_slot = int(rec["slot"])
            last_t_ns = max(last_t_ns, int(rec.get("end_t_ns", rec["t_ns"])))
            out.append(rec)

        if current_slot is not None and current_slot in win_by_slot:
            out.append(win_by_slot[current_slot].to_summary_record(last_t_ns))
        out.append(summary.to_summary_record(last_t_ns))
        return out

    def drain_events(self) -> list[dict[str, Any]]:
        """Take the accumulated events in timestamp order for incremental export.

        Returns the live record dicts, not copies: the exporter relies on
        edits made to a record before its drain reaching the output.
        """
        self._events.sort(key=lambda item: item[0])
        events = [event for _, event in self._events]
        self._events.clear()
        return events


# ===========================================================================
# Browser-Safe Log Trimming (`trim_run_log`)
# ===========================================================================


def _trim_once(
    records: Sequence[Mapping[str, Any]],
    *,
    max_edges_per_window: int,
    tail_edges_per_window: int,
) -> tuple[list[dict[str, Any]], int]:
    """Single-pass edge trimmer preserving every non-edge event and window anchor edge."""
    if max_edges_per_window < 1:
        raise RunLogFormatError("max_edges_per_window must be >= 1")
    if tail_edges_per_window < 0:
        raise RunLogFormatError("tail_edges_per_window must be >= 0")
    if not records or records[0].get("type") != "header":
        raise RunLogFormatError("records[0] must be a header record")

    header = dict(records[0])
    lane_directions = {
        str(lane["id"]): str(lane["direction"])
        for lane in header.get("lanes", ())
        if isinstance(lane, Mapping) and "id" in lane and "direction" in lane
    }

    # Partition post-header records into segments starting at each `protocol_switch`.
    segments: list[list[dict[str, Any]]] = [[]]
    for raw in records[1:]:
        rec = dict(raw)
        if rec.get("type") == "protocol_switch":
            segments.append([rec])
        else:
            segments[-1].append(rec)

    newly_dropped = 0
    out_body: list[dict[str, Any]] = []

    for seg in segments:
        if not seg:
            continue
        edge_positions = [idx for idx, r in enumerate(seg) if r.get("type") == "wire_edge"]
        m = len(edge_positions)
        if m <= max_edges_per_window:
            kept_seg_indices = set(edge_positions)
        else:
            kept_edge_ranks: set[int] = set()
            # Unconditionally pin the first stimulus edge of the window!
            for rank, seg_idx in enumerate(edge_positions):
                if is_stimulus_wire_edge(seg[seg_idx], lane_directions):
                    kept_edge_ranks.add(rank)
                    break

            rem = max_edges_per_window - len(kept_edge_ranks)
            tail_quota = min(tail_edges_per_window, rem // 2) if rem > 1 else 0
            head_quota = rem - tail_quota

            for rank in range(m):
                if head_quota <= 0:
                    break
                if rank not in kept_edge_ranks:
                    kept_edge_ranks.add(rank)
                    head_quota -= 1

            for rank in range(m - 1, -1, -1):
                if tail_quota <= 0:
                    break
                if rank not in kept_edge_ranks:
                    kept_edge_ranks.add(rank)
                    tail_quota -= 1

            kept_seg_indices = {edge_positions[rank] for rank in kept_edge_ranks}

        # Emit surviving records in exact chronological order, coalescing contiguous
        # runs of dropped `wire_edge` and pre-existing `dropped_edge_span` items.
        pending_drop_run: list[dict[str, Any]] = []

        def _flush_drop_run() -> None:
            nonlocal newly_dropped
            if not pending_drop_run:
                return
            # If the run consists solely of an untouched pre-existing span, emit it unchanged.
            if len(pending_drop_run) == 1 and pending_drop_run[0].get("type") == "dropped_edge_span":
                out_body.append(dict(pending_drop_run[0]))
                pending_drop_run.clear()
                return

            start_t = int(pending_drop_run[0]["t_ns"])
            end_t = start_t
            total_dropped = 0
            lanes_seen: set[str] = set()
            final_levels: dict[str, int] = {}
            for item in pending_drop_run:
                if item.get("type") == "wire_edge":
                    t_val = int(item["t_ns"])
                    end_t = max(end_t, t_val)
                    total_dropped += 1
                    newly_dropped += 1
                    lane_name = str(item["lane"])
                    lanes_seen.add(lane_name)
                    final_levels[lane_name] = int(item["level"])
                else:
                    end_t = max(end_t, int(item["end_t_ns"]))
                    total_dropped += int(item["dropped_edges"])
                    for lane_name in item.get("lanes", ()):
                        lanes_seen.add(str(lane_name))
                    for lane_name, lvl in item.get("final_levels", {}).items():
                        lanes_seen.add(str(lane_name))
                        final_levels[str(lane_name)] = int(lvl)

            out_body.append(
                {
                    "type": "dropped_edge_span",
                    "t_ns": start_t,
                    "end_t_ns": end_t,
                    "dropped_edges": total_dropped,
                    "lanes": sorted(lanes_seen),
                    "final_levels": {k: final_levels[k] for k in sorted(final_levels)},
                }
            )
            pending_drop_run.clear()

        for idx, rec in enumerate(seg):
            rtype = rec.get("type")
            if rtype == "wire_edge" and idx not in kept_seg_indices:
                pending_drop_run.append(rec)
            elif rtype == "dropped_edge_span":
                pending_drop_run.append(rec)
            else:
                _flush_drop_run()
                out_body.append(rec)
        _flush_drop_run()

    if newly_dropped > 0 or header.get("trimmed"):
        header["trimmed"] = True
    return [header, *out_body], newly_dropped


def trim_run_log(
    records: Sequence[Mapping[str, Any]],
    *,
    max_edges_per_window: int = 256,
    tail_edges_per_window: int = 32,
    max_bytes: int | None = None,
) -> list[dict[str, Any]]:
    """Trim excess interior `wire_edge` events while preserving exact demo times.

    Guarantees:
    - Never drops any non-`wire_edge` record (`protocol_switch`, `status_rejected`,
      `status_accepted`, `engine_load`, `classifier_score`, `byte_transfer`,
      `round_trip`, `one_way_decode`, `board_disconnect`, summaries).
    - Always keeps the first stimulus `wire_edge` of every protocol window.
    - Marks every omitted span with a `dropped_edge_span` record carrying exact
      `[t_ns, end_t_ns]`, `dropped_edges`, `lanes`, and `final_levels`.
    """
    cap = max_edges_per_window
    trimmed, _ = _trim_once(
        records,
        max_edges_per_window=cap,
        tail_edges_per_window=min(tail_edges_per_window, cap // 2),
    )
    if max_bytes is None:
        return trimmed

    while len(format_jsonl(trimmed).encode("utf-8")) > max_bytes and cap > 1:
        cap = max(1, cap // 2)
        trimmed, _ = _trim_once(
            records,
            max_edges_per_window=cap,
            tail_edges_per_window=min(tail_edges_per_window, cap // 2),
        )

    actual_bytes = len(format_jsonl(trimmed).encode("utf-8"))
    if actual_bytes > max_bytes:
        raise RunLogFormatError(
            f"non-droppable events and anchor edges require {actual_bytes} B, exceeding max_bytes={max_bytes}"
        )
    return trimmed


def build_development_sample_records(
    *,
    git_commit: str = "7a106c475",
    date_utc: str = "2026-12-24T09:00:00Z",
    seed: int = 896,
) -> list[dict[str, Any]]:
    """Build the committed `synthetic` UI development sample (`docs/data/run_log_sample.jsonl`).

    Uses real reference-model wire waveforms (`uart`, `can_2a`, and `ws2812`)
    while labelling `source_kind='synthetic'` so `check_run_log.py --publish`
    refuses to publish it as a measured simulation or FPGA hardware run.
    """
    repo_root = Path(__file__).resolve().parent.parent
    verif_dir = str(repo_root / "verification")
    if verif_dir not in sys.path:
        sys.path.insert(0, verif_dir)

    from reference_models import can_2a, uart, ws2812  # noqa: E402
    from reference_models.waveform import Signal  # noqa: E402

    lanes = [
        {"id": "a_to_b_0", "direction": "a_to_b", "idle_level": 1, "description": "Lane 0 A->B (UART TX / CAN bus)"},
        {"id": "a_to_b_1", "direction": "a_to_b", "idle_level": 0, "description": "Lane 1 A->B (WS2812 DIN)"},
        {"id": "b_to_a_0", "direction": "b_to_a", "idle_level": 1, "description": "Lane 0 B->A (UART RX reply / CAN ACK+reply)"},
        {"id": "sw_marker", "direction": "marker", "idle_level": 0, "description": "Board A switch pulse to logic analyser"},
    ]
    builder = RunLogBuilder(
        source_kind="synthetic",
        seed=seed,
        git_commit=git_commit,
        date_utc=date_utc,
        lanes=lanes,
        clock_hz=50_000_000,
        notes="Synthetic UI development sample with reference-model UART/CAN/WS2812 wire waveforms; not a measured run.",
    )

    # Slot 0: Cold-start 1 Mbaud 8N1 UART round-trip
    builder.add_protocol_switch(0, slot=0, slot_kind="protocol", protocol="uart", interaction="round_trip")
    builder.add_marker_pulse(0, slot=0, lane="sw_marker")
    builder.add_wire_edge(0, lane="sw_marker", level=1)
    builder.add_wire_edge(40, lane="sw_marker", level=0)

    uart_ab = Signal(1, name="a_to_b_0")
    t_end = uart.encode_frame(0x55, 1_000_000, uart_ab, t0=400.0)
    t_req2_end = uart.encode_frame(0xA5, 1_000_000, uart_ab, t0=t_end + 4_000.0)
    builder.add_waveform_signals({"a_to_b_0": uart_ab}, lane_directions={"a_to_b_0": "a_to_b"})

    builder.add_classifier_score(6_000, scores={"uart": 0.65, "can_2a": 0.20, "ws2812": 0.05}, candidate="uart", engine=1)
    builder.add_classifier_score(10_200, scores={"uart": 0.97, "can_2a": 0.03, "ws2812": 0.00}, candidate="uart", engine=1)
    builder.add_status_accepted(10_600, protocol="uart")
    builder.add_engine_load(10_640, board="b", engine=2, phase="start", protocol="uart", word_count=96, pm_crc=0x4E21)
    builder.add_engine_load(12_800, board="b", engine=2, phase="end", protocol="uart", word_count=96, pm_crc=0x4E21)
    builder.add_byte_transfer(int(round(t_req2_end)), board="a", direction="tx", protocol="uart", data=[0xA5])

    uart_ba = Signal(1, name="b_to_a_0")
    t_rep_end = uart.encode_frame(0x5A, 1_000_000, uart_ba, t0=t_req2_end + 1_200.0)
    builder.add_waveform_signals({"b_to_a_0": uart_ba}, lane_directions={"b_to_a_0": "b_to_a"})
    builder.add_byte_transfer(int(round(t_rep_end)), board="b", direction="tx", protocol="uart", data=[0x5A])
    builder.add_round_trip(
        int(round(t_rep_end)),
        protocol="uart",
        sent_bytes=[0xA5],
        reply_bytes=[0x5A],
        verdict="ok",
        sent_t_ns=int(round(t_end + 4_000.0)),
    )

    # Slot 1: Switch UART -> CAN 2.0A (500 kbit/s, 2000 ns/bit)
    builder.add_protocol_switch(50_000, slot=1, slot_kind="protocol", protocol="can_2a", interaction="round_trip")
    builder.add_marker_pulse(50_000, slot=1, lane="sw_marker")
    builder.add_wire_edge(50_000, lane="sw_marker", level=1)
    builder.add_wire_edge(50_040, lane="sw_marker", level=0)
    builder.add_engine_load(50_080, board="a", engine=2, phase="start", protocol="can_2a", word_count=188, pm_crc=0x9C04)
    builder.add_engine_load(50_520, board="a", engine=2, phase="end", protocol="can_2a", word_count=188, pm_crc=0x9C04)

    can_ab = Signal(1, name="a_to_b_0")
    stuffed_bits, tail_bits = can_2a.encode_frame(0x123, bytes([0xCA, 0xFE]))
    t_cursor = 50_600.0
    for bit in [*stuffed_bits, *tail_bits]:
        can_ab.add(t_cursor, bit)
        t_cursor += 2_000.0
    can_ab.add(t_cursor, 1)
    builder.add_waveform_signals({"a_to_b_0": can_ab}, lane_directions={"a_to_b_0": "a_to_b"})

    builder.add_status_rejected(56_600, rejected_protocol="uart")
    builder.add_classifier_score(80_000, scores={"can_2a": 0.78, "uart": 0.12, "ws2812": 0.00}, candidate="can_2a", engine=1)
    builder.add_classifier_score(140_000, scores={"can_2a": 0.99, "uart": 0.01, "ws2812": 0.00}, candidate="can_2a", engine=1)
    builder.add_status_accepted(142_000, protocol="can_2a")
    builder.add_engine_load(142_040, board="b", engine=2, phase="start", protocol="can_2a", word_count=188, pm_crc=0x9C04)
    builder.add_engine_load(145_600, board="b", engine=2, phase="end", protocol="can_2a", word_count=188, pm_crc=0x9C04)

    can_ba = Signal(1, name="b_to_a_0")
    rep_stuffed, rep_tail = can_2a.encode_frame(0x124, bytes([0x35, 0x01]))
    t_rep = max(t_cursor + 4_000.0, 148_000.0)
    t_rep_start = t_rep
    for bit in [*rep_stuffed, *rep_tail]:
        can_ba.add(t_rep, bit)
        t_rep += 2_000.0
    can_ba.add(t_rep, 1)
    builder.add_waveform_signals({"b_to_a_0": can_ba}, lane_directions={"b_to_a_0": "b_to_a"})
    builder.add_byte_transfer(int(round(t_cursor)), board="a", direction="tx", protocol="can_2a", data=[0xCA, 0xFE])
    builder.add_byte_transfer(int(round(t_rep)), board="b", direction="tx", protocol="can_2a", data=[0x35, 0x01])
    builder.add_round_trip(
        int(round(t_rep)),
        protocol="can_2a",
        sent_bytes=[0xCA, 0xFE],
        reply_bytes=[0x35, 0x01],
        verdict="ok",
        sent_t_ns=int(round(t_rep_start)),
    )

    # Slot 2: Quiet silence interval (Board B retains CAN 2.0A with zero false rejections)
    t_slot2 = int(round(t_rep + 10_000.0))
    builder.add_protocol_switch(t_slot2, slot=2, slot_kind="silence", protocol=None, interaction="none")
    builder.add_marker_pulse(t_slot2, slot=2, lane="sw_marker")

    # Slot 3: Switch CAN 2.0A -> one-way WS2812B (no classifier_score events in this slot,
    # exercising the UI's score-absent hardware path and one-way decode handling).
    t_slot3 = t_slot2 + 30_000
    builder.add_protocol_switch(t_slot3, slot=3, slot_kind="protocol", protocol="ws2812", interaction="one_way")
    builder.add_marker_pulse(t_slot3, slot=3, lane="sw_marker")
    ws_sig = Signal(0, name="a_to_b_1")
    t_ws = float(t_slot3 + 500)
    pixel_grb = (0x00, 0xFF, 0x80)
    for byte_val in pixel_grb:
        for bit_idx in range(7, -1, -1):
            bit_val = (byte_val >> bit_idx) & 1
            th = ws2812.T1H_NS if bit_val else ws2812.T0H_NS
            tl = ws2812.T1L_NS if bit_val else ws2812.T0L_NS
            ws_sig.add(t_ws, 1)
            ws_sig.add(t_ws + th, 0)
            t_ws += th + tl
    builder.add_waveform_signals({"a_to_b_1": ws_sig}, lane_directions={"a_to_b_1": "a_to_b"})
    builder.add_status_rejected(t_slot3 + 3_400, rejected_protocol="can_2a")
    builder.add_status_accepted(t_slot3 + 18_500, protocol="ws2812")
    builder.add_byte_transfer(int(round(t_ws)), board="a", direction="tx", protocol="ws2812", data=list(pixel_grb))
    t_latch = int(round(t_ws + ws2812.RES_MIN_NS + 2_000.0))
    builder.add_one_way_decode(t_latch, protocol="ws2812", decoded_bytes=list(pixel_grb), verdict="ok")

    full_records = builder.build_records(include_summaries=True)
    # Trim excess interior edges per window so the sample stays compact and includes
    # real `dropped_edge_span` records for the #897 viewer to exercise.
    return trim_run_log(full_records, max_edges_per_window=20, tail_edges_per_window=4, max_bytes=SAMPLE_MAX_BYTES)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p_trim = sub.add_parser("trim", help="Trim excess wire_edge events while preserving exact demo times")
    p_trim.add_argument("input", type=Path, help="Input .jsonl run log")
    p_trim.add_argument("-o", "--output", type=Path, required=True, help="Output trimmed .jsonl path")
    p_trim.add_argument("--max-edges-per-window", type=int, default=256, help="Maximum wire_edge records kept per window")
    p_trim.add_argument("--tail-edges-per-window", type=int, default=32, help="Tail wire_edge quota per window")
    p_trim.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_BROWSER_MAX_BYTES,
        help=f"Byte budget ceiling (default: {DEFAULT_BROWSER_MAX_BYTES})",
    )

    p_sample = sub.add_parser("write-sample", help="Generate the committed synthetic development sample log")
    p_sample.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("docs/data/run_log_sample.jsonl"),
        help="Destination path (default: docs/data/run_log_sample.jsonl)",
    )

    args = ap.parse_args(list(argv) if argv is not None else None)
    if args.command == "trim":
        records = read_run_log(args.input)
        trimmed = trim_run_log(
            records,
            max_edges_per_window=args.max_edges_per_window,
            tail_edges_per_window=args.tail_edges_per_window,
            max_bytes=args.max_bytes,
        )
        write_run_log(args.output, trimmed)
        return 0

    if args.command == "write-sample":
        sample_records = build_development_sample_records()
        write_run_log(args.output, sample_records)
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
