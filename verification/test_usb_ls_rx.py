"""Low-Speed USB receive-only on the four-engine top (issue #913, DR 0031 Step 2a).

Cocotb entry point wrapper (`request-usb-ls-rx.json`).
"""

import importlib.util
from pathlib import Path

import cocotb  # noqa: F401

_IMPL_PATH = Path(__file__).resolve().parent / "cocotb" / "usb_ls_rx" / "test_usb_ls_rx.py"
_SPEC = importlib.util.spec_from_file_location("_usb_ls_rx_impl", _IMPL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

test_committed_images_are_fresh = _MOD.test_committed_images_are_fresh
test_report_pins_and_no_drive_on_the_pair = _MOD.test_report_pins_and_no_drive_on_the_pair
test_tokens_data_and_handshake_decode = _MOD.test_tokens_data_and_handshake_decode
test_one_dribble_bit_is_accepted = _MOD.test_one_dribble_bit_is_accepted
test_se0_glitch_filter = _MOD.test_se0_glitch_filter
test_eop_must_return_to_idle_j = _MOD.test_eop_must_return_to_idle_j
test_se1_aborts_packet_and_recovers = _MOD.test_se1_aborts_packet_and_recovers
test_negative_controls = _MOD.test_negative_controls
test_independent_receiver_grades_the_same_lines = _MOD.test_independent_receiver_grades_the_same_lines
test_shortest_eop_and_idle = _MOD.test_shortest_eop_and_idle
test_trailing_transition_is_not_dribble = _MOD.test_trailing_transition_is_not_dribble
test_supported_and_reserved_pids = _MOD.test_supported_and_reserved_pids
