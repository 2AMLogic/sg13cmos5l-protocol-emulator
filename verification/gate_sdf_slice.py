"""The constrained-random slice run on gates and SDF (issue #1098), shared by
`sdf_protocol_random.py` and `flow/grade_gate_sdf_burst_random.py`."""

from collections import Counter

from firmware_templates import I2C_GRADES, SPI_HALF_PERIODS, coverage, generate

SLICE = {"uart": 4, "spi": 4, "i2c": 2, "i2c_rd": 1, "uart_rx": 2}
SDF_SKIPPED_TESTS = (
    "test_negative_controls_mutated_templates_fail",
    "test_i2c_rd_negative_controls",
    "test_uart_rx_negative_controls",
)


# test_random_regression.RECORDED_SEED (that module needs cocotb to import).
SEED = 20261009


def selected_cases():
    return [case for family, count in SLICE.items() for case in generate(SEED, family, count)]


def coverage_problems(recorded):
    """The recorded cover bins must be those of the selected cases."""
    return [] if recorded == coverage(selected_cases()) else [
        "coverage.json is missing or is not the coverage of the selected cases"]


# Inventory of the three mutated-template tests in test_random_regression.py.
GATE_CONTROL_NAMES = (
    "uart_bit_period_minus_3", "uart_0xff_stream_bit_period_plus_3",
    "uart_0xff_stream_bit_period_minus_3", "spi_wrong_cpol_idle",
    "uart_rx_wait_plus_2", "uart_rx_sender_rate_plus_10pct", "uart_rx_sender_rate_minus_10pct",
    *(f"spi_mode{mode}_zero_setup_g{half}" for mode in range(4)
      for half in (min(SPI_HALF_PERIODS), max(SPI_HALF_PERIODS))),
    *(f"{grade}_{mutation}" for grade in I2C_GRADES for mutation in (
        "low_phase_minus_30", "uio_od_left_at_reset", "non_polling_under_stretch",
        "truncated_capture", "rd_uio_od_left_at_reset")),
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
