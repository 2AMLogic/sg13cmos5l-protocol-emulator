"""Gate-level / post-layout entry point for the seeded constrained-random
regression (issue #1098; target-spec row 8).

Runs `test_random_regression.py`'s tests, byte-unchanged. Named only by
`flow/run-gate-sdf-burst-random.sh`; no RTL request names it.

With `PE_ALIGN_*` unset (zero-delay gate level) nothing is patched. With it
set, the routed-delay alignment of `sdf_protocol_alignment` is applied to
every module of the regression that clocks a capture or a reactive
peripheral, the same way the directed protocol wrappers apply it:
`RisingEdge` to the observe point, `capture_pin_bits` / `capture_ports`
monitored for pin delay, the SPI ceiling control, and (as
`sdf_protocol_uart_rx` does, for the reason stated there) the upper bound of
`first_sample_latency_range` one cycle later. That window is a static
harness window, not the row-10 bound; `latency_window_extension` in the
report records how many graded frames actually needed the extra cycle.

Slice. Only the first `SLICE[family]` cases of each family's deterministic
sequence run (case i is byte-identical at any sweep size): SDF annotation and
simulation cost on a shared host rules out the default set. With alignment on,
the three mutated-template control tests are registered as *skipped* (they
cost more simulated cycles than the slice); the gate-level run executes them.
"""

import copy
import json
import os
from pathlib import Path

import cocotb

import sdf_protocol_alignment as _align
import test_firmware_i2c as _i2c
import test_firmware_i2c_sr as _i2c_sr
import test_firmware_spi as _spi
import test_firmware_uart as _uart
import test_firmware_uart_rx as _rx
import test_random_regression as bench
from gate_sdf_slice import SDF_SKIPPED_TESTS, SLICE, graded_counts, slice_problems

PROTOCOL = "random_regression"

_generate = bench.ft.generate
_case_count = bench.case_count


class _RegressionCount(int):
    """Marks the regression's own `case_count()`. A plain `DEFAULT_CASES`
    (how `test_i2c_rd_negative_controls` asks) is equal but not sliced."""


def _sliced_generate(seed, protocol, count):
    if isinstance(count, _RegressionCount):
        count = SLICE[protocol]
    return _generate(seed, protocol, count)


bench.case_count = lambda: _RegressionCount(_case_count())
bench.ft.generate = _sliced_generate

REPORT = _align.install(
    PROTOCOL,
    bench,
    edge_modules=(_uart, _spi, _i2c, _i2c_sr, _rx),
    capture_modules=(bench, _spi, _i2c, _i2c_sr),
    capture_source=_uart,
    period_modules=(bench, _uart, _spi, _i2c, _rx),
    ports_modules=(_rx,),
    spi_check_burst=True,
)
TESTS = _align.register(bench, globals())
# The grader refuses a report or verdict file captured in any other run.
REPORT.doc["run"] = os.environ.get("PE_RUN_ID")


@cocotb.test()
async def test_zzz_report_executed_slice(dut):
    """The bench writes its default case count into `verdicts.json`; replace
    it with the per-family counts of the cases actually graded."""
    problems = slice_problems(bench.VERDICTS)
    assert not problems, problems
    if bench._ARTIFACT_DIR:
        path = Path(bench._ARTIFACT_DIR) / "verdicts.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["cases_per_protocol"] = graded_counts(doc["verdicts"])
        doc["run"] = os.environ.get("PE_RUN_ID")
        path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")

if _align.ALIGNMENT is not None:
    for _name in SDF_SKIPPED_TESTS:
        _test = copy.copy(globals()[_name])
        _test.skip = True
        globals()[_name] = _test

    _zero_delay_range = _rx.first_sample_latency_range
    _raw_frame_ok = bench.frame_ok
    _WINDOW = {"frames_graded": 0, "frames_needing_the_extra_cycle": 0}

    def _routed_range(period_cycles):
        lo, hi = _zero_delay_range(period_cycles)
        return lo, hi + 1

    def _counting_frame_ok(spec, res, period, strict=False):
        _WINDOW["frames_graded"] += 1
        if res.get("first_latency") == _zero_delay_range(period)[1] + 1:
            _WINDOW["frames_needing_the_extra_cycle"] += 1
        REPORT.add_measurement("latency_window_extension", dict(_WINDOW))
        return _raw_frame_ok(spec, res, period, strict)

    _rx.first_sample_latency_range = _routed_range
    bench.frame_ok = _counting_frame_ok
