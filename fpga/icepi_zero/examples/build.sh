#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Build the isolated 50 MHz test fixture. This does not program a board.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/pdks/tools/oss-cad-suite/bin:$PATH"
mkdir -p build
# Use the same clock and UART constraints as the general-purpose wrapper.
grep -E '^(SYSCONFIG|BLOCK|.*"(clk_50mhz|usb_tx|usb_rx)")' ../icepi_zero.lpf >build/replay.lpf
sources=(
  ../sram_1024x16_ecp5.v ../host_bridge.v replay_top.v
  ../../../rtl/protocol_{boot_rom,core,engine_shim,extension,program_memory}.v
  ../../../src/tt_um_2amlogic_protocol_emulator.v
)
yosys -l build/yosys.log -p "
  read_verilog ${sources[*]}
  setattr -mod -set keep_hierarchy 1 host_bridge replay_inputs
  synth_ecp5 -noccu2 -dff -run begin:coarse -top replay_top
  proc -latches error; flatten; tribuf -logic; deminout; opt_expr; opt_clean
  opt -nodffe -nosdff; fsm; opt; wreduce; peepopt; opt_clean
  techmap -map +/cmp2lut.v -D LUT_WIDTH=4; opt_expr; opt_clean; alumacc
  opt; memory -nomap; opt_clean; scratchpad -set abc9.D 1000
  synth_ecp5 -noccu2 -dff -run map_ram:check
  setattr -mod -unset keep_hierarchy *; flatten; opt_clean; hierarchy -check
  blackbox =A:whitebox; delete t:tt_2am_owl_emblem
  write_json build/replay.json" >build/synthesis.log
# Place the nine bridge RAMs and eight stimulus RAMs in the east wing.
sed 's/or "u_host_bridge" in cname/or "u_host_bridge" in cname or "u_replay" in cname/' ../pre_place.py >build/place.py
# The LPF sets clk_50mhz to 50 MHz. Force the same timing-driven route
# as the measured image, and check the actual post-route result before packing.
rm -f build/replay.bit
nextpnr-ecp5 --25k --package CABGA256 --speed 6 --seed 102 \
  --pre-place build/place.py --placer-heap-timingweight 40 --tmg-ripup \
  --json build/replay.json --lpf build/replay.lpf --textcfg build/replay.config \
  --freq 60 --report build/report.json >build/pnr.log 2>&1
python3 - <<'PY'
import json
from pathlib import Path

clock, = json.loads(Path("build/report.json").read_text())["fmax"].values()
if clock["constraint"] != 50 or clock["achieved"] < 50:
    raise SystemExit(f"50 MHz timing check failed {clock}")
print(f'50 MHz timing met at {clock["achieved"]:.2f} MHz')
PY
ecppack --compress build/replay.config build/replay.bit
python3 -c 'import hashlib, pathlib; print(hashlib.sha256(pathlib.Path("build/replay.bit").read_bytes()).hexdigest())'
