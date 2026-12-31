#!/usr/bin/env bash
#
# flow/run-swd-target-gate-level.sh -- run the SWD target bench
# (verification/test_firmware_swd_target.py, UNMODIFIED) against the routed
# LibreLane netlist of the submitted top, zero-delay. The image fills all four
# program pages (DR 0037). The executable body is flow/_gate_level_run.sh.
#
# Controls: the bench's own damaged programs must be rejected (they are tests in
# the bench), and the whole bench must fail on a copy of the netlist with the
# net `\u_core.wait_cnt[0]` held at 0.
#
# Zero-delay Icarus + cocotb on a Tiny Tapeout LibreLane netlist: no SDF, no pad
# behaviour, no synthesis or timing number.
#
# Usage:  ./flow/run-swd-target-gate-level.sh [--netlist FILE]
# Env:    PDK_ROOT must contain ihp-sg13cmos5l/ (default ~/share/pdk).
# Writes flow/swd-target-gate-level/ (gitignored).
set -euo pipefail

# shellcheck source=_gate_level_run.sh
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER="${BASH_SOURCE[0]}"
SCRATCH="${REPO_ROOT}/flow/swd-target-gate-level"
NETLIST="${REPO_ROOT}/verification/records/post-layout-sdf-regression/artifacts/20261230-182240-be9d350/tt_um_2amlogic_protocol_emulator.v"
MODULE=test_firmware_swd_target
PROTOCOL="SWD target"

source "${REPO_ROOT}/flow/_gate_level_run.sh"
gate_level_run "$@"
