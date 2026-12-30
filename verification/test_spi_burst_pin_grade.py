#!/usr/bin/env python3
"""Simulator-free regression tests for the gate/SDF graders of issue #1098."""

import contextlib, io, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "flow"))

import gate_sdf_slice as slc
import grade_gate_sdf_burst_random as grader
import spi_burst_pin_grade as pins

T = 20000
CS, SCLK, MOSI = 0, 1, 2


def trace(glitches=(), hold=2 * T):
    """A 24-edge mode-0 burst; `glitches` are `(t, width, bit, level)`."""
    steps = [(0, CS, "1"), (0, SCLK, "0"), (0, MOSI, "0"), (10 * T, CS, "0")]
    for k in range(24):
        rise = (14 + 4 * k) * T
        steps += [(rise - 2 * T, SCLK, "0"), (rise - 2 * T - (2 * T - hold), MOSI, str(k % 2)),
                  (rise, SCLK, "1")]
    last = (14 + 4 * 23) * T
    steps += [(last + 2 * T, SCLK, "0"), (last + 4 * T, CS, "1")]
    for t, width, bit, level in glitches:
        old = [s for s in sorted(steps, key=lambda s: s[0]) if s[1] == bit and s[0] <= t][-1][2]
        steps += [(t, bit, level), (t + width, bit, old)]
    levels, events = ["x"] * 3, []
    for t, bit, level in sorted(steps, key=lambda s: s[0]):
        levels[bit] = level
        event = {"t_ps": t, "edge_ps": t // T * T, "value": "".join(reversed(levels))}
        if events and events[-1]["t_ps"] == t:
            events[-1] = event
        else:
            events.append(event)
    return events


def broken(events):
    try:
        grade = pins.grade_pins(events, T, CS, SCLK, MOSI)
    except AssertionError as exc:
        return [str(exc)]
    return pins.bound_violations(grade, T, 3, 2, 2)


def main():
    assert broken(trace()) == [], broken(trace())
    # X on MOSI straddling a sampling edge; CS high across the final rise.
    assert broken(trace([(22 * T - 100, 200, MOSI, "x")]))
    assert broken(trace([(106 * T - 100, 200, CS, "1")]))
    # CS glitch between two rises; MOSI X inside a setup interval.
    assert broken(trace([(20 * T, 200, CS, "1")]))
    assert broken(trace([(21 * T, 200, MOSI, "x")]))
    # Pin skew: 150 ps short of two periods fails although launch cycles are 2.
    assert any("hold" in r for r in broken(trace(hold=2 * T - 150)))
    grade = pins.grade_pins(trace(), T, CS, SCLK, MOSI)
    grade["boundary_gaps"][0]["gap_ps"] += 170
    assert pins.bound_violations(grade, T, 3, 2, 2)

    verdicts = [{"name": f"{f}{i}", "protocol": f, "index": i, "verdict": "PASS"}
                for f, n in slc.SLICE.items() for i in range(n)]
    assert slc.slice_problems(verdicts) == []
    assert slc.graded_counts(verdicts) == slc.SLICE
    assert slc.slice_problems(verdicts[1:])

    # An empty or partial matrix never passes.
    with tempfile.TemporaryDirectory() as out, contextlib.redirect_stdout(io.StringIO()):
        os.mkdir(f"{out}/runs")
        assert grader.main(out) == 1
        os.mkdir(f"{out}/runs/gate-spi_burst")
        assert grader.main(out) == 1
    print("test_spi_burst_pin_grade: ok")


if __name__ == "__main__":
    main()
