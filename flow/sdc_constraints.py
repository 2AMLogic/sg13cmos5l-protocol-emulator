#!/usr/bin/env python3
"""Strict SDC constraint reader, request builder, and SPEF annotation validator.

Shared by `flow/run-sta-post-route-sweep.sh` (def mode) and
`flow/run-sta-corner-sweep.sh` (netlist-estimate verilog mode) for issue #522.

Design rules enforced here (Judge review on PR #538):
  1. Preserve exact SDC port and clock scope:
     - Active lines only (`#` comments stripped before directive matching).
     - Exactly one `create_clock -name clk -period <P>` on port `clk` (`P > 0`).
     - `set_input_delay` on clock `clk` must cover all 18 non-clock input ports
       (`ena`, `rst_n`, `ui_in[0..7]`, `uio_in[0..7]`) uniformly, with no
       missing, duplicate, or unexpected port.
     - `set_output_delay` on clock `clk` must cover all 24 output ports
       (`uo_out[0..7]`, `uio_out[0..7]`, `uio_oe[0..7]`) uniformly, with no
       missing, duplicate, or unexpected port. Together with `set_input_delay`
       this requires exact coverage of all 42 non-clock I/O ports of the tile
       before emitting scalar `input_delay_ns` / `output_delay_ns`.
     - `set_load -pin_load` must cover all 24 output ports uniformly, with no
       missing, duplicate, or unexpected port.
     - `set_driving_cell` must cover all 18 non-clock input ports (with `clk`
       optionally included, as LibreLane's `write_sdc` emits) uniformly, with
       strict Liberty identifier validation on `-lib_cell` and `-pin`.
     - `set_propagated_clock` on `clk` is tracked from active directives only
       and required in post-route mode.
     - `set_clock_uncertainty` accepts either a single scalar on `clk` or a
       `-setup` / `-hold` pair (or single side) on `clk`, mapping to
       `{"setup_ns": ..., "hold_ns": ...}` for `klt.sta.request/1`.
     - `set_max_fanout` is recorded in `electrical_rules_not_applied` so
       electrical design rules are distinguished from timing-endpoint coverage.
     - `set_clock_transition` and `set_timing_derate` are recorded in
       `not_expressible_in_request`.
     - Any unrecognized active SDC directive fails closed.
  2. Data-only handoff: derived JSON is written as a file and read back with
     `json.load` when building `klt.sta.request/1` -- zero shell `eval`.
  3. Post-route SPEF annotation check (`validate_spef_annotation` /
     `verify_post_route_results`): fails on a missing `spef_annotation` block,
     zero net counts, `delay_changed != True`, reader warnings, partially
     unannotated drivers, or any unannotated net / non-floating driver outside
     the documented exceptions (`VGND`, `VPWR`, `ena`).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

HDL_TOPLEVEL = "tt_um_2amlogic_protocol_emulator"
CLOCK_PORT = "clk"
SRAM_CELL = "RM_IHPSG13_1P_1024x16_c2_bm_bist"
MACRO_LIB_CORNERS = {
    "slow_1p08V_125C": "slow_1p08V_125C",
    "typ_1p20V_25C": "typ_1p20V_25C",
    "fast_1p32V_m40C": "fast_1p32V_m55C",
}

NON_CLOCK_INPUT_PORTS: frozenset[str] = frozenset(
    ["ena", "rst_n"]
    + [f"ui_in[{i}]" for i in range(8)]
    + [f"uio_in[{i}]" for i in range(8)]
)
OUTPUT_PORTS: frozenset[str] = frozenset(
    [f"uo_out[{i}]" for i in range(8)]
    + [f"uio_out[{i}]" for i in range(8)]
    + [f"uio_oe[{i}]" for i in range(8)]
)
TILE_IO_PORTS: frozenset[str] = NON_CLOCK_INPUT_PORTS | OUTPUT_PORTS
assert len(NON_CLOCK_INPUT_PORTS) == 18
assert len(OUTPUT_PORTS) == 24
assert len(TILE_IO_PORTS) == 42

ALLOWED_MISSING_DESIGN_NETS: frozenset[str] = frozenset({"VGND", "VPWR", "ena"})
ALLOWED_UNANNOTATED_DRIVERS: frozenset[str] = frozenset({"ena"})

LIBERTY_IDENT_RE = re.compile(r"^[A-Za-z0-9_$.]+$")
_CLOCK_TARGET_RE = re.compile(r"^(?:\{?clk\}?|\[\s*get_clocks\s+\{?clk\}?\s*\])$")
_PORT_TARGET_RE = re.compile(r"^\[\s*get_ports\s+(?:\{([^}]+)\}|(\S+))\s*\]$")

_CREATE_CLOCK_RE = re.compile(
    r"^create_clock\s+-name\s+(\S+)\s+-period\s+(\S+)\s+(.+)$"
)
_IO_DELAY_RE = re.compile(
    r"^(set_input_delay|set_output_delay)\s+(\S+)\s+-clock\s+"
    r"(\[\s*get_clocks\s+[^\]]+\]|\S+)(?:\s+-add_delay)?\s+(.+)$"
)
_SET_LOAD_RE = re.compile(r"^set_load\s+-pin_load\s+(\S+)\s+(.+)$")
_SET_DRIVING_CELL_RE = re.compile(
    r"^set_driving_cell\s+-lib_cell\s+(\S+)\s+-pin\s+(?:\{([^}]*)\}|(\S+))"
    r"(?:\s+-input_transition_rise\s+(\S+))?"
    r"(?:\s+-input_transition_fall\s+(\S+))?"
    r"\s+(.+)$"
)
_SET_PROPAGATED_RE = re.compile(r"^set_propagated_clock\s+(.+)$")
_SET_CLOCK_TRANSITION_RE = re.compile(r"^set_clock_transition\s+(\S+)\s+(.+)$")
_SET_TIMING_DERATE_RE = re.compile(
    r"^set_timing_derate\s+-(early|late)\s+(\S+)$"
)
_SET_MAX_FANOUT_RE = re.compile(
    r"^set_max_fanout\s+(\S+)\s+\[\s*current_design\s*\]$"
)


class SdcConstraintError(ValueError):
    """Raised when an SDC or STA response violates a strict sweep invariant."""


def _strip_comments_and_continuations(text: str) -> list[tuple[int, str]]:
    """Return `(lineno, active_line)` pairs with `#` comments removed."""
    joined: list[tuple[int, str]] = []
    acc = ""
    start_line = 1
    for lineno, raw in enumerate(text.splitlines(), 1):
        # Strip `#` comment outside `{...}` / `[...]` when `#` starts a line or
        # follows whitespace (Tcl comment rule approximation sufficient for SDC).
        cleaned_chars: list[str] = []
        brace_depth = 0
        bracket_depth = 0
        prev_ws = True
        for ch in raw:
            if ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]" and bracket_depth > 0:
                bracket_depth -= 1
            elif ch == "#" and brace_depth == 0 and bracket_depth == 0 and prev_ws:
                break
            cleaned_chars.append(ch)
            prev_ws = ch.isspace()
        line = "".join(cleaned_chars).rstrip()
        if not acc:
            start_line = lineno
        if line.endswith("\\"):
            acc += line[:-1] + " "
            continue
        full = (acc + line).strip()
        acc = ""
        if full:
            joined.append((start_line, full))
    if acc.strip():
        joined.append((start_line, acc.strip()))
    return joined


def _parse_finite_float(token: str, what: str, *, allow_zero: bool = True) -> float:
    try:
        val = float(token)
    except ValueError as exc:
        raise SdcConstraintError(f"{what}: {token!r} is not a number") from exc
    if not math.isfinite(val):
        raise SdcConstraintError(f"{what}: {token!r} must be finite")
    if allow_zero:
        if val < 0:
            raise SdcConstraintError(f"{what}: {token!r} must be >= 0")
    else:
        if val <= 0:
            raise SdcConstraintError(f"{what}: {token!r} must be > 0")
    return val


def _parse_single_port(expr: str, what: str) -> str:
    m = _PORT_TARGET_RE.match(expr.strip())
    if not m:
        raise SdcConstraintError(f"{what}: expected single [get_ports {{port}}], got {expr!r}")
    port = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    if not port or any(ch.isspace() for ch in port):
        raise SdcConstraintError(f"{what}: multi-port or empty get_ports {expr!r} is not supported")
    return port


def _check_clock_target(expr: str, what: str) -> None:
    if not _CLOCK_TARGET_RE.match(expr.strip()):
        raise SdcConstraintError(f"{what}: expected clock target {CLOCK_PORT!r}, got {expr!r}")


def _parse_clock_uncertainty(rest: str, where: str) -> tuple[str, float]:
    """Parse `set_clock_uncertainty` arguments into `(mode, value)` where mode
    is `'scalar'`, `'setup'`, or `'hold'`."""
    # Split keeping `[get_clocks ...]` intact as one trailing target expression.
    m_mode_first = re.match(r"^-(setup|hold)\s+(\S+)\s+(.+)$", rest)
    if m_mode_first:
        mode, val_tok, target = m_mode_first.groups()
        _check_clock_target(target, where)
        return mode, _parse_finite_float(val_tok, where, allow_zero=True)
    m_val_first = re.match(r"^(\S+)\s+-(setup|hold)\s+(.+)$", rest)
    if m_val_first:
        val_tok, mode, target = m_val_first.groups()
        _check_clock_target(target, where)
        return mode, _parse_finite_float(val_tok, where, allow_zero=True)
    m_scalar = re.match(r"^(\S+)\s+(.+)$", rest)
    if m_scalar and not m_scalar.group(1).startswith("-"):
        val_tok, target = m_scalar.groups()
        if any(flag in target for flag in ("-setup", "-hold", "-from", "-to", "-rise", "-fall")):
            raise SdcConstraintError(f"{where}: unsupported set_clock_uncertainty flags in {rest!r}")
        _check_clock_target(target, where)
        return "scalar", _parse_finite_float(val_tok, where, allow_zero=True)
    raise SdcConstraintError(f"{where}: unparsable set_clock_uncertainty {rest!r}")


def _check_exact_port_map(
    seen: dict[str, Any],
    expected: frozenset[str],
    directive: str,
    source_name: str,
) -> Any:
    got = set(seen)
    missing = sorted(expected - got)
    extra = sorted(got - expected)
    if missing or extra:
        parts = []
        if missing:
            parts.append(f"missing {len(missing)} port(s): {missing[:6]}")
        if extra:
            parts.append(f"unexpected port(s): {extra[:6]}")
        raise SdcConstraintError(
            f"{source_name}: {directive} must cover all {len(expected)} expected ports "
            f"({'; '.join(parts)})"
        )
    distinct = set(seen.values())
    if len(distinct) != 1:
        raise SdcConstraintError(
            f"{source_name}: non-uniform {directive} values across ports: {sorted(distinct)}"
        )
    return next(iter(distinct))


def parse_sdc_text(
    text: str,
    *,
    source_name: str = "<sdc>",
    require_propagated_clock: bool = True,
) -> dict[str, Any]:
    """Strictly parse a flow-of-record SDC into a JSON-serializable dict."""
    clock_periods: list[float] = []
    propagated_count = 0
    input_delays: dict[str, float] = {}
    output_delays: dict[str, float] = {}
    output_loads: dict[str, float] = {}
    driving_cells: dict[str, tuple[str, str]] = {}
    unc_scalar: list[float] = []
    unc_setup: list[float] = []
    unc_hold: list[float] = []
    has_clock_transition = False
    has_timing_derate = False
    has_max_fanout = False

    for lineno, line in _strip_comments_and_continuations(text):
        where = f"{source_name}:{lineno}"
        cmd = line.split(None, 1)[0]

        if cmd == "current_design":
            parts = line.split()
            if len(parts) != 2 or parts[1].strip("{}") != HDL_TOPLEVEL:
                raise SdcConstraintError(
                    f"{where}: expected 'current_design {HDL_TOPLEVEL}', got {line!r}"
                )
            continue

        if cmd == "create_clock":
            m = _CREATE_CLOCK_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported create_clock form {line!r}")
            clk_name, period_tok, port_expr = m.groups()
            if clk_name != CLOCK_PORT:
                raise SdcConstraintError(
                    f"{where}: expected create_clock -name {CLOCK_PORT}, got {clk_name!r}"
                )
            port = _parse_single_port(port_expr, where)
            if port != CLOCK_PORT:
                raise SdcConstraintError(
                    f"{where}: create_clock must target port {CLOCK_PORT!r}, got {port!r}"
                )
            clock_periods.append(_parse_finite_float(period_tok, where, allow_zero=False))
            continue

        if cmd == "set_propagated_clock":
            m = _SET_PROPAGATED_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: malformed set_propagated_clock {line!r}")
            _check_clock_target(m.group(1), where)
            propagated_count += 1
            continue

        if cmd in ("set_input_delay", "set_output_delay"):
            m = _IO_DELAY_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported {cmd} form {line!r}")
            _, delay_tok, clk_expr, port_expr = m.groups()
            _check_clock_target(clk_expr, where)
            port = _parse_single_port(port_expr, where)
            delay_val = _parse_finite_float(delay_tok, where, allow_zero=True)
            target_map = input_delays if cmd == "set_input_delay" else output_delays
            if port in target_map:
                raise SdcConstraintError(f"{where}: duplicate {cmd} for port {port!r}")
            target_map[port] = delay_val
            continue

        if cmd == "set_load":
            m = _SET_LOAD_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported set_load form {line!r}")
            load_tok, port_expr = m.groups()
            port = _parse_single_port(port_expr, where)
            load_val = _parse_finite_float(load_tok, where, allow_zero=True)
            if port in output_loads:
                raise SdcConstraintError(f"{where}: duplicate set_load for port {port!r}")
            output_loads[port] = load_val
            continue

        if cmd == "set_driving_cell":
            m = _SET_DRIVING_CELL_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported set_driving_cell form {line!r}")
            cell_raw, pin_braced, pin_plain, tr_rise, tr_fall, port_expr = m.groups()
            cell = cell_raw.strip("{}")
            pin = (pin_braced if pin_braced is not None else pin_plain).strip()
            if not LIBERTY_IDENT_RE.match(cell):
                raise SdcConstraintError(
                    f"{where}: invalid driving cell identifier {cell_raw!r}"
                )
            if not LIBERTY_IDENT_RE.match(pin):
                raise SdcConstraintError(
                    f"{where}: invalid driving pin identifier {pin!r}"
                )
            if tr_rise is not None:
                _parse_finite_float(tr_rise, f"{where} -input_transition_rise", allow_zero=True)
            if tr_fall is not None:
                _parse_finite_float(tr_fall, f"{where} -input_transition_fall", allow_zero=True)
            port = _parse_single_port(port_expr, where)
            if port in driving_cells:
                raise SdcConstraintError(f"{where}: duplicate set_driving_cell for port {port!r}")
            driving_cells[port] = (cell, pin)
            continue

        if cmd == "set_clock_uncertainty":
            rest = line[len(cmd) :].strip()
            mode, val = _parse_clock_uncertainty(rest, where)
            if mode == "scalar":
                unc_scalar.append(val)
            elif mode == "setup":
                unc_setup.append(val)
            else:
                unc_hold.append(val)
            continue

        if cmd == "set_clock_transition":
            m = _SET_CLOCK_TRANSITION_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported set_clock_transition {line!r}")
            _parse_finite_float(m.group(1), where, allow_zero=True)
            _check_clock_target(m.group(2), where)
            has_clock_transition = True
            continue

        if cmd == "set_timing_derate":
            m = _SET_TIMING_DERATE_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported set_timing_derate {line!r}")
            _parse_finite_float(m.group(2), where, allow_zero=False)
            has_timing_derate = True
            continue

        if cmd == "set_max_fanout":
            m = _SET_MAX_FANOUT_RE.match(line)
            if not m:
                raise SdcConstraintError(f"{where}: unsupported set_max_fanout {line!r}")
            _parse_finite_float(m.group(1), where, allow_zero=False)
            has_max_fanout = True
            continue

        raise SdcConstraintError(f"{where}: unrecognized or unsupported SDC directive {cmd!r}")

    if len(clock_periods) != 1:
        raise SdcConstraintError(
            f"{source_name}: expected exactly one create_clock -name {CLOCK_PORT}, "
            f"found {len(clock_periods)}"
        )
    if propagated_count > 1:
        raise SdcConstraintError(
            f"{source_name}: expected at most one set_propagated_clock, found {propagated_count}"
        )
    propagated_clock = propagated_count == 1
    if require_propagated_clock and not propagated_clock:
        raise SdcConstraintError(
            f"{source_name}: missing active set_propagated_clock on {CLOCK_PORT}"
        )

    input_delay_ns = _check_exact_port_map(
        input_delays, NON_CLOCK_INPUT_PORTS, "set_input_delay", source_name
    )
    output_delay_ns = _check_exact_port_map(
        output_delays, OUTPUT_PORTS, "set_output_delay", source_name
    )
    output_load_pf = _check_exact_port_map(
        output_loads, OUTPUT_PORTS, "set_load -pin_load", source_name
    )

    drv_without_clk = {p: v for p, v in driving_cells.items() if p != CLOCK_PORT}
    cell_name, pin_name = _check_exact_port_map(
        drv_without_clk, NON_CLOCK_INPUT_PORTS, "set_driving_cell", source_name
    )
    if CLOCK_PORT in driving_cells and driving_cells[CLOCK_PORT] != (cell_name, pin_name):
        raise SdcConstraintError(
            f"{source_name}: non-uniform set_driving_cell on {CLOCK_PORT}: "
            f"{driving_cells[CLOCK_PORT]} vs {(cell_name, pin_name)}"
        )

    if unc_scalar and (unc_setup or unc_hold):
        raise SdcConstraintError(
            f"{source_name}: cannot mix scalar set_clock_uncertainty with -setup/-hold"
        )
    if len(unc_scalar) > 1 or len(unc_setup) > 1 or len(unc_hold) > 1:
        raise SdcConstraintError(
            f"{source_name}: duplicate set_clock_uncertainty directive"
        )
    clock_uncertainty: float | dict[str, float] | None
    if unc_scalar:
        clock_uncertainty = unc_scalar[0]
    elif unc_setup or unc_hold:
        clock_uncertainty = {}
        if unc_setup:
            clock_uncertainty["setup_ns"] = unc_setup[0]
        if unc_hold:
            clock_uncertainty["hold_ns"] = unc_hold[0]
    else:
        clock_uncertainty = None

    not_expressible: list[str] = []
    if has_clock_transition:
        not_expressible.append("set_clock_transition")
    if has_timing_derate:
        not_expressible.append("set_timing_derate")

    electrical_rules_not_applied: list[str] = []
    if has_max_fanout:
        electrical_rules_not_applied.append("set_max_fanout")

    basename = os.path.basename(source_name)
    return {
        "source": f"final/sdc/{basename} of the gds workflow run (frozen beside this file)",
        "clock_period_ns": clock_periods[0],
        "input_delay_ns": input_delay_ns,
        "input_delay_ports": sorted(input_delays),
        "output_delay_ns": output_delay_ns,
        "output_delay_ports": sorted(output_delays),
        "clock_uncertainty": clock_uncertainty,
        "driving_cell": {"cell": cell_name, "pin": pin_name},
        "driving_cell_ports": sorted(driving_cells),
        "output_load_pf": output_load_pf,
        "output_load_ports": sorted(output_loads),
        "propagated_clock": propagated_clock,
        "not_expressible_in_request": not_expressible,
        "electrical_rules_not_applied": electrical_rules_not_applied,
    }


def parse_sdc_file(
    sdc_path: Path,
    *,
    require_propagated_clock: bool = True,
) -> dict[str, Any]:
    text = sdc_path.read_text(encoding="utf-8")
    return parse_sdc_text(
        text,
        source_name=str(sdc_path),
        require_propagated_clock=require_propagated_clock,
    )


def _macro_entry(pdk_root: str, request_dir: str | None = None) -> list[dict[str, Any]]:
    sram = os.path.join(pdk_root, "ihp-sg13cmos5l", "libs.ref", "sg13cmos5l_sram")
    entries: list[dict[str, Any]] = [
        {
            "cell": SRAM_CELL,
            "lef": os.path.join(sram, "lef", f"{SRAM_CELL}.lef"),
            "lib": {
                k: os.path.join(sram, "lib", f"{SRAM_CELL}_{v}.lib")
                for k, v in MACRO_LIB_CORNERS.items()
            },
        }
    ]
    owl_lef = Path(__file__).resolve().parent.parent / "art" / "tt_2am_owl_emblem.lef"
    owl_lib = Path(__file__).resolve().parent.parent / "art" / "tt_2am_owl_emblem.lib"
    if owl_lef.is_file() and owl_lib.is_file():
        lef_str = os.path.relpath(str(owl_lef), request_dir) if request_dir else str(owl_lef)
        lib_str = os.path.relpath(str(owl_lib), request_dir) if request_dir else str(owl_lib)
        entries.append(
            {
                "cell": "tt_2am_owl_emblem",
                "lef": lef_str,
                "lib": {k: lib_str for k in MACRO_LIB_CORNERS},
            }
        )
    return entries


def _validate_derived_driving_cell(drv: Any) -> dict[str, str]:
    if not isinstance(drv, dict) or set(drv) != {"cell", "pin"}:
        raise SdcConstraintError(f"derived driving_cell must be {{'cell', 'pin'}}, got {drv!r}")
    cell, pin = drv["cell"], drv["pin"]
    if not isinstance(cell, str) or not isinstance(pin, str):
        raise SdcConstraintError("derived driving_cell cell/pin must be strings")
    return {"cell": cell, "pin": pin}


def build_post_route_request_dict(
    derived: dict[str, Any],
    *,
    request_path: Path,
    corner: str,
    def_abs: Path,
    spef_abs: Path,
    pdk_root: str,
) -> dict[str, Any]:
    if not derived.get("propagated_clock"):
        raise SdcConstraintError("post-route STA request requires propagated_clock=True")
    request_dir = str(request_path.parent)
    constraints: dict[str, Any] = {
        "clock_port": CLOCK_PORT,
        "clock_period_ns": float(derived["clock_period_ns"]),
        "propagated_clock": True,
        "input_delay_ns": float(derived["input_delay_ns"]),
        "output_delay_ns": float(derived["output_delay_ns"]),
    }
    unc = derived.get("clock_uncertainty")
    if unc is not None:
        constraints["clock_uncertainty_ns"] = unc
    drv = derived.get("driving_cell")
    if drv is not None:
        constraints["driving_cell"] = _validate_derived_driving_cell(drv)
    load = derived.get("output_load_pf")
    if load is not None:
        constraints["output_load_pf"] = float(load)

    return {
        "schema": "klt.sta.request/1",
        "def": os.path.relpath(str(def_abs), request_dir),
        "spef": os.path.relpath(str(spef_abs), request_dir),
        "hdl_toplevel": HDL_TOPLEVEL,
        "geometry_source": "routed",
        "pdk": {"cell_library": "sg13cmos5l_stdcell", "corner": corner},
        "constraints": constraints,
        "macros": _macro_entry(pdk_root, request_dir),
    }


def build_netlist_request_dict(
    derived: dict[str, Any],
    *,
    request_path: Path,
    corner: str,
    netlist_abs: Path,
    pdk_root: str,
) -> dict[str, Any]:
    request_dir = str(request_path.parent)
    return {
        "schema": "klt.sta.request/1",
        "verilog": os.path.relpath(str(netlist_abs), request_dir),
        "hdl_toplevel": HDL_TOPLEVEL,
        "pdk": {"cell_library": "sg13cmos5l_stdcell", "corner": corner},
        "constraints": {
            "clock_port": CLOCK_PORT,
            "clock_period_ns": float(derived["clock_period_ns"]),
            "input_delay_ns": float(derived["input_delay_ns"]),
            "output_delay_ns": float(derived["output_delay_ns"]),
            "wire_load_model": "1k",
            "wire_load_mode": "top",
        },
        "macros": _macro_entry(pdk_root, request_dir),
    }


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def validate_spef_annotation(ann: Any, *, corner: str = "<corner>") -> None:
    """Validate that `spef_annotation` proves parasitics were applied on all
    timed nets, permitting only the documented exceptions (`VGND`, `VPWR`, `ena`)."""
    if not isinstance(ann, dict) or not ann:
        raise SdcConstraintError(f"{corner}: missing or empty spef_annotation block")

    nets_total = ann.get("nets_total")
    nets_ann = ann.get("nets_annotated")
    design_total = ann.get("design_nets_total")
    design_ann = ann.get("design_nets_annotated")
    for name, val in (
        ("nets_total", nets_total),
        ("nets_annotated", nets_ann),
        ("design_nets_total", design_total),
        ("design_nets_annotated", design_ann),
    ):
        if not _is_int(val) or val <= 0:
            raise SdcConstraintError(
                f"{corner}: spef_annotation.{name} must be a positive integer, got {val!r}"
            )
    if nets_ann != nets_total:
        raise SdcConstraintError(
            f"{corner}: SPEF nets not fully annotated ({nets_ann}/{nets_total})"
        )
    if design_ann > design_total:
        raise SdcConstraintError(
            f"{corner}: design_nets_annotated ({design_ann}) > design_nets_total ({design_total})"
        )

    if ann.get("delay_changed") is not True:
        raise SdcConstraintError(
            f"{corner}: spef_annotation.delay_changed must be true, got {ann.get('delay_changed')!r}"
        )
    rw = ann.get("reader_warning_count")
    if not _is_int(rw) or rw != 0:
        raise SdcConstraintError(
            f"{corner}: spef_annotation.reader_warning_count must be 0, got {rw!r}"
        )
    part = ann.get("partially_unannotated_driver_count")
    if not _is_int(part) or part != 0:
        raise SdcConstraintError(
            f"{corner}: spef_annotation.partially_unannotated_driver_count must be 0, got {part!r}"
        )

    missing_count = design_total - design_ann
    missing_sample = ann.get("design_nets_missing_sample")
    if not isinstance(missing_sample, list) or not all(isinstance(s, str) for s in missing_sample):
        raise SdcConstraintError(
            f"{corner}: spef_annotation.design_nets_missing_sample must be a list of net names"
        )
    if len(missing_sample) != missing_count or len(set(missing_sample)) != missing_count:
        raise SdcConstraintError(
            f"{corner}: missing design net count ({missing_count}) does not match "
            f"design_nets_missing_sample ({missing_sample!r})"
        )
    unexpected_nets = sorted(set(missing_sample) - ALLOWED_MISSING_DESIGN_NETS)
    if unexpected_nets:
        raise SdcConstraintError(
            f"{corner}: unexpected unannotated design net(s) {unexpected_nets} "
            f"(only {sorted(ALLOWED_MISSING_DESIGN_NETS)} allowed)"
        )

    unann_drv = ann.get("unannotated_driver_count")
    float_drv = ann.get("floating_driver_count")
    if not _is_int(unann_drv) or not _is_int(float_drv) or float_drv < 0 or unann_drv < float_drv:
        raise SdcConstraintError(
            f"{corner}: invalid driver counts unannotated={unann_drv!r}, floating={float_drv!r}"
        )
    non_floating = unann_drv - float_drv
    drv_sample = ann.get("unannotated_driver_sample")
    drv_detail = ann.get("unannotated_driver_detail")
    if not isinstance(drv_sample, list) or not all(isinstance(s, str) for s in drv_sample):
        raise SdcConstraintError(
            f"{corner}: spef_annotation.unannotated_driver_sample must be a list of strings"
        )
    if not isinstance(drv_detail, list) or not all(isinstance(d, dict) for d in drv_detail):
        raise SdcConstraintError(
            f"{corner}: spef_annotation.unannotated_driver_detail must be a list of objects"
        )
    if len(drv_sample) != non_floating or len(drv_detail) != non_floating:
        raise SdcConstraintError(
            f"{corner}: non-floating unannotated driver count ({non_floating}) does not match "
            f"sample ({drv_sample!r}) / detail ({drv_detail!r})"
        )
    detail_pins = [d.get("pin") for d in drv_detail]
    if any(not isinstance(p, str) for p in detail_pins) or set(detail_pins) != set(drv_sample):
        raise SdcConstraintError(
            f"{corner}: unannotated_driver_detail pins {detail_pins!r} disagree with "
            f"unannotated_driver_sample {drv_sample!r}"
        )
    unexpected_drivers = sorted(set(drv_sample) - ALLOWED_UNANNOTATED_DRIVERS)
    if unexpected_drivers:
        raise SdcConstraintError(
            f"{corner}: unexpected unannotated driver(s) {unexpected_drivers} "
            f"(only {sorted(ALLOWED_UNANNOTATED_DRIVERS)} allowed)"
        )


def verify_post_route_entries(entries: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Verify post-route sweep entries; return `(summary_lines, note_lines)`
    or raise `SdcConstraintError` on any violation."""
    if not isinstance(entries, list) or not entries:
        raise SdcConstraintError("post-route results must be a non-empty JSON list")
    summaries: list[str] = []
    notes: list[str] = []
    errors: list[str] = []
    for entry in entries:
        corner = str(entry.get("corner", "<unknown>"))
        resp = entry.get("response")
        if not isinstance(resp, dict):
            errors.append(f"{corner}: missing response object")
            continue
        checks = (
            ("geometry_source=routed", resp.get("geometry_source") == "routed"),
            ("clock_mode=propagated", resp.get("clock_mode") == "propagated"),
            ("timing_status=constrained", resp.get("timing_status") == "constrained"),
            (
                "constraint_completeness=complete",
                (resp.get("constraint_completeness") or {}).get("status") == "complete",
            ),
            # klt leaves the path out for a file it counts as outside the repository;
            # the content hash is there whenever the SPEF was read.
            (
                "spef read",
                (resp.get("spef_path") or {}).get("path") is not None
                or bool(resp.get("spef_content_hash")),
            ),
        )
        for name, ok in checks:
            if not ok:
                errors.append(f"{corner}: post-route invariant violated: {name}")
        try:
            validate_spef_annotation(resp.get("spef_annotation"), corner=corner)
        except SdcConstraintError as exc:
            errors.append(str(exc))
            continue
        ann = resp["spef_annotation"]
        if not ann.get("annotation_complete", False):
            notes.append(
                f"NOTE: {corner}: spef_annotation.annotation_complete is false "
                f"({ann['design_nets_annotated']}/{ann['design_nets_total']} design nets named; "
                f"missing allowed non-timed nets {ann['design_nets_missing_sample']}; "
                f"unannotated drivers {[d.get('pin') for d in ann['unannotated_driver_detail']]})"
            )
        ws = resp.get("worst_slack_ns")
        wh = resp.get("worst_hold_slack_ns")
        summaries.append(
            f"{corner}: setup WNS {ws:+.5f} ns, hold WNS {wh:+.5f} ns, "
            f"violations {resp.get('setup_violation_count')}/{resp.get('hold_violation_count')}"
        )
    if errors:
        raise SdcConstraintError("\n".join(f"FATAL: {e}" for e in errors))
    return summaries, notes


def _cmd_derive(args: argparse.Namespace) -> int:
    derived = parse_sdc_file(
        args.sdc,
        require_propagated_clock=not args.allow_ideal_clock,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(derived, indent=2) + "\n", encoding="utf-8")
    print(
        f"== constraints (from {args.sdc.name}): "
        f"period {derived['clock_period_ns']} ns, "
        f"input +{derived['input_delay_ns']} ns ({len(derived['input_delay_ports'])} ports), "
        f"output +{derived['output_delay_ns']} ns ({len(derived['output_delay_ports'])} ports), "
        f"uncertainty {json.dumps(derived['clock_uncertainty'])}, "
        f"driving {json.dumps(derived['driving_cell'])}, "
        f"load {derived['output_load_pf']} pF ==",
        file=sys.stderr,
    )
    not_expr = derived["not_expressible_in_request"]
    if not_expr:
        print(
            "WARNING: the SDC carries timing directives the klt sta request schema "
            f"does not apply here ({','.join(not_expr)}); recorded in {args.out}.",
            file=sys.stderr,
        )
    elec = derived["electrical_rules_not_applied"]
    if elec:
        print(
            "NOTE: the SDC carries electrical design rules not applied by klt sta "
            f"({','.join(elec)}); recorded in {args.out}.",
            file=sys.stderr,
        )
    return 0


def _cmd_build_post_route(args: argparse.Namespace) -> int:
    derived = json.loads(args.derived.read_text(encoding="utf-8"))
    req = build_post_route_request_dict(
        derived,
        request_path=args.request,
        corner=args.corner,
        def_abs=args.def_path,
        spef_abs=args.spef_path,
        pdk_root=args.pdk_root,
    )
    args.request.parent.mkdir(parents=True, exist_ok=True)
    args.request.write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")
    return 0


def _cmd_build_netlist(args: argparse.Namespace) -> int:
    derived = json.loads(args.derived.read_text(encoding="utf-8"))
    req = build_netlist_request_dict(
        derived,
        request_path=args.request,
        corner=args.corner,
        netlist_abs=args.netlist_path,
        pdk_root=args.pdk_root,
    )
    args.request.parent.mkdir(parents=True, exist_ok=True)
    args.request.write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")
    return 0


def _cmd_verify_results(args: argparse.Namespace) -> int:
    entries = json.loads(args.results.read_text(encoding="utf-8"))
    summaries, notes = verify_post_route_entries(entries)
    for note in notes:
        print(note, file=sys.stderr)
    for line in summaries:
        print(line)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_derive = sub.add_parser("derive")
    p_derive.add_argument("sdc", type=Path)
    p_derive.add_argument("out", type=Path)
    p_derive.add_argument("--allow-ideal-clock", action="store_true")
    p_derive.set_defaults(func=_cmd_derive)

    p_post = sub.add_parser("build-post-route-request")
    p_post.add_argument("derived", type=Path)
    p_post.add_argument("request", type=Path)
    p_post.add_argument("corner")
    p_post.add_argument("def_path", type=Path)
    p_post.add_argument("spef_path", type=Path)
    p_post.add_argument("pdk_root")
    p_post.set_defaults(func=_cmd_build_post_route)

    p_net = sub.add_parser("build-netlist-request")
    p_net.add_argument("derived", type=Path)
    p_net.add_argument("request", type=Path)
    p_net.add_argument("corner")
    p_net.add_argument("netlist_path", type=Path)
    p_net.add_argument("pdk_root")
    p_net.set_defaults(func=_cmd_build_netlist)

    p_ver = sub.add_parser("verify-post-route-results")
    p_ver.add_argument("results", type=Path)
    p_ver.set_defaults(func=_cmd_verify_results)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SdcConstraintError as exc:
        msg = str(exc)
        if not msg.startswith("FATAL:"):
            msg = f"FATAL: {msg}"
        print(msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
