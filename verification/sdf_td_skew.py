"""Pure helper for `sdf_protocol_eth_10bt` (issue #877): the TD+/TD- pair
out of the monitor's transition list, their skew per launching clk edge, and
each line's error from the bit grid.

Kept free of cocotb so a plain unittest can cover it."""

from reference_models.ethernet_10bt import HALF_BIT_PS

#: The receiver's own edge tolerance (`decode(changes, tolerance_ps=...)`):
#: the bound the raw-time edge errors are held to.
EDGE_TOLERANCE_PS = 5_000


def bit_changes(transitions, pin, bit=0):
    """`(t_ps, level, edge_ps)` for each *change* of bit `bit` of `pin`.

    `transitions` is the monitor's retained event list (dicts with `pin`,
    `t_ps`, `value`, `edge_ps` -- `value` is the whole vector MSB first, so
    the last character is bit 0). An event on `pin` that leaves the bit
    where it was (another bit of the same port moved) is dropped. An unknown
    level raises: a driven output that is not 0 or 1 is a failure to name,
    not a sample to skip.
    """
    changes, level = [], None
    for event in transitions:
        if event["pin"] != pin:
            continue
        character = event["value"][-1 - bit]
        if character not in "01":
            raise ValueError(f"{pin}[{bit}] is {character!r} at {event['t_ps']} ps")
        value = int(character)
        if value == level:
            continue
        level = value
        changes.append((event["t_ps"], value, event["edge_ps"]))
    return changes


def pair_td(transitions, td_p="uo_out", td_n="uio_out", bit=0):
    """Pair the TD+ and TD- changes that one clk pin edge launched.

    Returns `(pairs, unpaired, td_p_changes, td_n_changes)`. `pairs` is
    `[{"edge_ps", "t_p_ps", "t_n_ps", "skew_ps"}]` in launch-edge order: the
    two lines changed from the same clk pin edge, and `skew_ps` is the time
    between the two transitions reaching their pins. `unpaired` is
    `[{"pin", "t_ps", "edge_ps"}]` in time order: a change whose launch edge
    moved the other line not at all. A differential pair changes both lines
    at every transition inside the burst; one line alone moves only where
    the pair leaves or returns to its equal-line idle.
    """
    p_changes = bit_changes(transitions, td_p, bit)
    n_changes = bit_changes(transitions, td_n, bit)
    n_by_edge = {edge: t for t, _level, edge in n_changes}
    p_edges = {edge for _t, _level, edge in p_changes}
    pairs, unpaired = [], []
    for t, _level, edge in p_changes:
        t_n = n_by_edge.get(edge)
        if t_n is None:
            unpaired.append({"pin": td_p, "t_ps": t, "edge_ps": edge})
        else:
            pairs.append({"edge_ps": edge, "t_p_ps": t, "t_n_ps": t_n, "skew_ps": abs(t - t_n)})
    unpaired += [
        {"pin": td_n, "t_ps": t, "edge_ps": edge}
        for t, _level, edge in n_changes
        if edge not in p_edges
    ]
    unpaired.sort(key=lambda change: change["t_ps"])
    pairs.sort(key=lambda pair: pair["edge_ps"])
    return pairs, unpaired, p_changes, n_changes


def grid_error(times_ps, start_ps, grid_ps):
    """Each time's distance in ps from the nearest point of the `grid_ps`
    grid anchored at `start_ps` (integer arithmetic; the anchor's own error
    is 0)."""
    return [
        abs(t - start_ps - round((t - start_ps) / grid_ps) * grid_ps)
        for t in times_ps
    ]


def td_measurement(transitions, *, clock_period_ps, cycles_per_half_bit, corner,
                   sta_bound_ps, sta_record, half_bit_ps=HALF_BIT_PS, oe_pin="uio_oe"):
    """Grade one burst's retained pin transitions and build the measurement
    doc.

    `sta_bound_ps` is the largest skew STA allows inside the tile at this
    corner (`None` when the corner is not one the STA record names, or in
    the unaligned debug mode): then `within_sta_bound` is `None` and nothing
    is claimed. Every figure is recomputed from the `pairs`, `unpaired` and
    `oe_changes` lists the doc carries. `failures` lists what does not hold;
    an over-bound skew is *recorded* (`within_sta_bound: false`), never
    folded into `failures`, so the caller can file the doc before asserting.
    """
    pairs, unpaired, p_changes, n_changes = pair_td(transitions)
    oe_changes = bit_changes(transitions, oe_pin)
    p_times = [t for t, _level, _edge in p_changes]
    n_times = [t for t, _level, _edge in n_changes]
    failures = []
    doc = {
        "units": {
            "time": "ps (simulation time at the run's clock)",
            "skew": "ps between the TD+ and TD- transitions one clk pin edge launched",
            "edge_error": "ps from the nearest grid point, each line's grid anchored at that line's own first transition",
        },
        "clock_period_ps": clock_period_ps,
        "cycles_per_half_bit": cycles_per_half_bit,
        "half_bit_ps": half_bit_ps,
        "corner": corner,
        "sta_bound_ps": sta_bound_ps,
        "sta_record": sta_record,
        "edge_tolerance_ps": EDGE_TOLERANCE_PS,
        "pairs": pairs,
        "unpaired": unpaired,
        "oe_changes": [{"t_ps": t, "level": level, "edge_ps": edge} for t, level, edge in oe_changes],
    }
    if not p_changes:
        failures.append("no TD+ transition observed at the pin")
    if not n_changes:
        failures.append("no TD- transition observed at the pin")
    if not pairs:
        failures.append("no clk edge launched both a TD+ and a TD- transition")
    if not (p_changes and n_changes):
        doc.update({"burst_start_ps": None, "burst_end_ps": None, "max_skew_ps": None,
                    "edge_error_50ns_ps": None, "edge_error_clock_ps": None,
                    "within_sta_bound": None, "failures": failures})
        return doc

    start = min(p_times[0], n_times[0])
    end = max(p_times[-1], n_times[-1])
    inside = [change for change in unpaired if start < change["t_ps"] < end]
    if inside:
        failures.append(
            f"{len(inside)} transition(s) inside the burst moved one line alone "
            f"(first: {inside[0]})"
        )
    oe_inside = [t for t, _level, _edge in oe_changes if start < t < end]
    if oe_inside:
        failures.append(f"uio_oe[0] changed {len(oe_inside)} time(s) inside the burst (first: {oe_inside[0]} ps)")
    enabled = [level for t, level, _edge in oe_changes if t <= start]
    if not enabled or enabled[-1] != 1:
        failures.append("uio_oe[0] is not driven at the burst start: no uio_oe rise before the first transition")
    skews = [pair["skew_ps"] for pair in pairs]
    max_skew = max(skews)
    within = None if sta_bound_ps is None else max_skew <= sta_bound_ps
    # Each line's grid is anchored at that line's own first transition, so a
    # line's edge error is its own -- pin-delay variation and the bench
    # clock's rounding -- and the offset between the two lines is the skew,
    # reported on its own.
    doc.update({
        "burst_start_ps": start,
        "burst_end_ps": end,
        "td_p_transitions": len(p_changes),
        "td_n_transitions": len(n_changes),
        "max_skew_ps": max_skew,
        "max_skew_at": max(pairs, key=lambda pair: pair["skew_ps"]),
        "within_sta_bound": within,
        "edge_error_50ns_ps": {
            "td_p": max(grid_error(p_times, p_times[0], half_bit_ps)),
            "td_n": max(grid_error(n_times, n_times[0], half_bit_ps)),
        },
        "edge_error_clock_ps": {
            "td_p": max(grid_error(p_times, p_times[0], clock_period_ps * cycles_per_half_bit)),
            "td_n": max(grid_error(n_times, n_times[0], clock_period_ps * cycles_per_half_bit)),
        },
    })
    for name, errors in (("50ns", doc["edge_error_50ns_ps"]), ("clock", doc["edge_error_clock_ps"])):
        worst = max(errors.values())
        if worst > EDGE_TOLERANCE_PS:
            failures.append(f"edge error {worst} ps from the {name} grid exceeds the receiver's {EDGE_TOLERANCE_PS} ps tolerance")
    doc["failures"] = failures
    return doc
