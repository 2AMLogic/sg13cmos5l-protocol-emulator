#!/usr/bin/env bash
#
# flow/run-ps2-gate-level.sh -- run the row-13 stretch-column PS/2 device
# firmware bench (verification/test_firmware_ps2.py, UNMODIFIED) against the
# LibreLane gate-level netlist of the submitted top, zero-delay (issue #235;
# spec/verification-plan.md sections 3 and 7). It does what
# flow/run-ws2812-gate-level.sh does for the WS2812 bench, in a separate
# file so that the live records hashing the other runners stay live; the
# executable body the two share is flow/_gate_level_run.sh (issue #404).
#
# Flow attribution: the netlist is a Tiny Tapeout LibreLane artifact (DR
# 0002's sign-off flow). The simulator is Icarus + cocotb, driven through the
# template's own test/Makefile `GATES=yes` plumbing (stdcell + UDP models from
# the PDK, the vendored SRAM macro model, -DFUNCTIONAL). No klt synthesis or
# timing number is produced or implied. Zero-delay: no SDF, no pad electrical
# behaviour, no measured wall-clock pulse width. The bus timing the bench
# grades is core cycles x the 20 ns simulation clock; the pad model has zero
# delay and ideal pull-ups.
#
# Which netlist: by default the same frozen copy flow/run-firmware-gate-level.sh
# uses, the `tt_submission` netlist of gds run 38083802720, frozen under
# verification/records/post-layout-sdf-regression/. Override with
# --netlist <file>.
#
# Negative controls, both required:
#  1. The bench's own mutant programs (no inhibit check, short hold-off, no
#     ACK, late and early data, even parity, push-pull pads, unchecked host
#     parity) run on the netlist and must be rejected by the reference model
#     or the pad model. They are tests in the bench and must PASS on the golden
#     netlist.
#  2. The same bench on a copy of the netlist with ONE fault injected: the net
#     `\u_core.wait_cnt[0]` (bit 0 of the WAIT counter) stuck at 0 on every
#     combinational input pin it feeds. Every PS/2 phase is timed by a WAIT,
#     so the bench must FAIL (a parsed results.xml with failures, not
#     a compile error), or this script fails.
#
# Usage:  ./flow/run-ps2-gate-level.sh [--netlist FILE]
# Env:    PDK_ROOT must contain ihp-sg13cmos5l/ (default ~/share/pdk).
# Writes flow/ps2-gate-level/ (gitignored): per-run results.xml, logs,
# the mutated netlist, summary.json.

set -euo pipefail

# shellcheck source=_gate_level_run.sh
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER="${BASH_SOURCE[0]}"
SCRATCH="${REPO_ROOT}/flow/ps2-gate-level"
NETLIST="${REPO_ROOT}/verification/records/post-layout-sdf-regression/artifacts/20261212-022000-420f513/tt_um_2amlogic_protocol_emulator.v"
MODULE=test_firmware_ps2
PROTOCOL="PS/2"

source "${REPO_ROOT}/flow/_gate_level_run.sh"
gate_level_run "$@"
