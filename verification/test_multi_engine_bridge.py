"""Cocotb entry point wrapper for Multi-Engine Demo A (`request-multi-engine-bridge.json`)."""

import importlib.util
from pathlib import Path

import cocotb  # noqa: F401

_IMPL_PATH = (
    Path(__file__).resolve().parent
    / "cocotb"
    / "multi_engine_bridge"
    / "test_multi_engine_bridge.py"
)
_SPEC = importlib.util.spec_from_file_location("_multi_engine_bridge_impl", _IMPL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

test_concurrent_uart_spi_ws2812_bridge = _MOD.test_concurrent_uart_spi_ws2812_bridge
test_disjoint_pin_mask_steal_and_cross_engine_isolation = (
    _MOD.test_disjoint_pin_mask_steal_and_cross_engine_isolation
)
