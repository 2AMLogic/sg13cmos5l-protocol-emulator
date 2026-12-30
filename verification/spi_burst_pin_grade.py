"""Simulator-free grade of the SPI mode-0 burst from resolved board-level transitions
(issue #1098). Used by `sdf_protocol_spi_burst.py` and by
`flow/grade_gate_sdf_burst_random.py`; self-test: `test_spi_burst_pin_grade.py`.

The bounds apply to the elapsed time at the pins: MOSI setup and hold at
least `need_cycles` clock periods, byte-boundary SCLK gap at most
`max_gap_cycles` periods. No allowance is made for routed pin skew. The
cycles between the launching clk edges are reported beside each figure.

Every level change counts, including to X or Z. All sampling edges must fall
in one continuous CS-low interval, SCLK must be known inside it, and MOSI
must be 0 or 1 at every sampling edge.
"""


from math import isfinite


def changes(events, bit):
    """`[(t_ps, launch_edge_ps, level)]` of one bit: its first observed level,
    then every change of level."""
    out = []
    for event in events:
        value = event["value"]
        level = value[len(value) - 1 - bit].lower()
        if not out or level != out[-1][2]:
            out.append((event["t_ps"], event["edge_ps"], level))
    return out


def _cycles(later, earlier, period_ps):
    if later[1] is None or earlier[1] is None:
        return None
    return (later[1] - earlier[1]) / period_ps


def grade_pins(events, period_ps, cs_bit, sclk_bit, mosi_bit):
    """Measure one run. Raises AssertionError if the trace is not gradeable."""
    cs, sclk, mosi = (changes(events, b) for b in (cs_bit, sclk_bit, mosi_bit))
    rises = [b for a, b in zip(sclk, sclk[1:]) if a[2] == "0" and b[2] == "1"]
    assert rises, "no SCLK rising edge at the pin"
    assert [c[2] for c in cs] == ["1", "0", "1"], (
        "expected one CS assertion between idle-high levels", cs
    )
    _, cs_fall, cs_rise = cs
    assert all(cs_fall[0] <= r[0] < cs_rise[0] for r in rises), "SCLK rise with CS not low"
    assert all(s[2] in "01" for s in sclk), "unknown board SCLK"
    edges = []
    for index, rise in enumerate(rises):
        t = rise[0]
        past = [m for m in mosi if m[0] <= t]
        assert past and past[-1][2] in "01", f"MOSI unknown at sampling edge {index}"
        before = past[-1] if past[-1][0] >= cs_fall[0] else cs_fall
        after = next((m for m in mosi if t < m[0] < cs_rise[0]), cs_rise)
        edges.append({
            "index": index,
            "sclk_rise_ps": t,
            "setup_ps": t - before[0],
            "hold_ps": after[0] - t,
            "setup_cycles": _cycles(rise, before, period_ps),
            "hold_cycles": _cycles(after, rise, period_ps),
        })
    gaps = []
    for boundary in range(8, len(rises), 8):
        rise = rises[boundary]
        fall = [s for s in sclk if s[2] == "0" and s[0] < rise[0]][-1]
        gaps.append({
            "after_byte": boundary // 8,
            "gap_ps": rise[0] - fall[0],
            "gap_cycles": _cycles(rise, fall, period_ps),
        })
    return {
        "cs_windows": 1,
        "sampling_edges": len(edges),
        **_minima(edges),
        "boundary_gaps": gaps,
        "edges": edges,
    }


_INTERVALS = ("setup_ps", "hold_ps", "setup_cycles", "hold_cycles")


def _minima(edges):
    return {f"min_{key}": min(e[key] for e in edges) for key in _INTERVALS}


def _measured(value):
    return (type(value) is int or (type(value) is float and isfinite(value))) and value >= 0


def evidence_problems(grade, n_bytes):
    """Validate both programs' raw evidence before trusting any verdict."""
    if not isinstance(grade, dict):
        return ["missing pin grade"]
    count = 8 * n_bytes
    edges = grade.get("edges")
    if not isinstance(edges, list) or len(edges) != count or grade.get("sampling_edges") != count:
        return [f"expected {count} measured sampling edges"]
    problems = []
    if grade.get("cs_windows") != 1:
        problems.append("expected one CS window")
    last_rise = -1
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict) or edge.get("index") != index:
            return [f"expected edge index {index}"]
        rise = edge.get("sclk_rise_ps")
        if not _measured(rise) or rise <= last_rise:
            return [f"invalid or unordered SCLK rise at edge {index}"]
        if not all(_measured(edge.get(k)) for k in _INTERVALS):
            return [f"missing or invalid interval at edge {index}"]
        last_rise = rise
    for key, minimum in _minima(edges).items():
        if grade.get(key) != minimum:
            problems.append(f"{key} disagrees with measured edges ({minimum})")
    gaps = grade.get("boundary_gaps")
    if not isinstance(gaps, list) or len(gaps) != n_bytes - 1:
        return problems + [f"expected {n_bytes - 1} measured boundary gaps"]
    for byte, gap in enumerate(gaps, start=1):
        if not isinstance(gap, dict) or gap.get("after_byte") != byte or not all(
            _measured(gap.get(k)) for k in ("gap_ps", "gap_cycles")
        ):
            problems.append(f"invalid gap after byte {byte}")
    return problems


def bound_violations(grade, period_ps, n_bytes, need_cycles, max_gap_cycles):
    """Every bound the measured pin intervals break, as strings."""
    out = []
    if grade["cs_windows"] != 1:
        out.append(f"{grade['cs_windows']} CS windows")
    if grade["sampling_edges"] != 8 * n_bytes:
        out.append(f"{grade['sampling_edges']} sampling edges, expected {8 * n_bytes}")
    for name in ("setup", "hold"):
        if grade[f"min_{name}_ps"] < need_cycles * period_ps:
            out.append(f"MOSI {name} {grade[f'min_{name}_ps']} ps < {need_cycles * period_ps} ps")
    if len(grade["boundary_gaps"]) != n_bytes - 1:
        out.append(f"{len(grade['boundary_gaps'])} boundary gaps, expected {n_bytes - 1}")
    for gap in grade["boundary_gaps"]:
        if gap["gap_ps"] > max_gap_cycles * period_ps:
            out.append(f"gap after byte {gap['after_byte']} {gap['gap_ps']} ps "
                       f"> {max_gap_cycles * period_ps} ps")
    return out


def zero_setup_rejected(grade, period_ps):
    """The mutant is rejected for its own defect, not for pin skew: setup or
    hold is under one whole clock period."""
    return min(grade["min_setup_ps"], grade["min_hold_ps"]) < period_ps
