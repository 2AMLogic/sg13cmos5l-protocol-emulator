"""Cocotb entry point wrapper for Multi-Engine Demo B (`request-multi-engine-loopback.json`)."""

import importlib.util
from pathlib import Path

import cocotb  # noqa: F401

_IMPL_PATH = (
    Path(__file__).resolve().parent
    / "cocotb"
    / "multi_engine_loopback"
    / "test_multi_engine_loopback.py"
)
_SPEC = importlib.util.spec_from_file_location("_multi_engine_loopback_impl", _IMPL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

test_ondie_pushpull_and_opendrain_controller_target_loopback = (
    _MOD.test_ondie_pushpull_and_opendrain_controller_target_loopback
)
test_runtime_sec_pm_lo_software_boot_and_reload_engine3 = (
    _MOD.test_runtime_sec_pm_lo_software_boot_and_reload_engine3
)
test_simultaneous_mailbox_read_write_and_four_engine_ring = (
    _MOD.test_simultaneous_mailbox_read_write_and_four_engine_ring
)
test_shim_executing_matches_core_executing_across_all_opcodes_and_stalls = (
    _MOD.test_shim_executing_matches_core_executing_across_all_opcodes_and_stalls
)
