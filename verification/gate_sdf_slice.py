"""The constrained-random slice run on gates and SDF (issue #1098), shared by
`sdf_protocol_random.py` and `flow/grade_gate_sdf_burst_random.py`."""

from collections import Counter

SLICE = {"uart": 4, "spi": 4, "i2c": 2, "i2c_rd": 1, "uart_rx": 2}
SDF_SKIPPED_TESTS = (
    "test_negative_controls_mutated_templates_fail",
    "test_i2c_rd_negative_controls",
    "test_uart_rx_negative_controls",
)


def graded_counts(verdicts):
    """Cases per family actually graded, from the verdict entries."""
    return dict(Counter(v["protocol"] for v in verdicts))


def slice_problems(verdicts):
    """Differences between the graded cases and the selected slice."""
    out = []
    for family, count in SLICE.items():
        got = sorted(v["index"] for v in verdicts if v["protocol"] == family)
        if got != list(range(count)):
            out.append(f"{family}: graded case indices {got}, expected 0..{count - 1}")
    out += [f"unexpected family {f}" for f in graded_counts(verdicts) if f not in SLICE]
    out += [f"{v['name']}: verdict {v['verdict']}" for v in verdicts if v["verdict"] != "PASS"]
    return out
