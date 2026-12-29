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
"""

import sdf_protocol_alignment as _align
import test_firmware_i2c as _i2c
import test_firmware_i2c_sr as _i2c_sr
import test_firmware_spi as _spi
import test_firmware_uart as _uart
import test_firmware_uart_rx as _rx
import test_random_regression as bench

PROTOCOL = "random_regression"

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

if _align.ALIGNMENT is not None:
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
