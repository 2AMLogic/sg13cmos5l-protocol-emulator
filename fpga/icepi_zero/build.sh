#!/usr/bin/env bash
# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
#
# Synthesize, place-and-route, pack an ECP5 bitstream, and emit build_metrics.json
# for the Icepi Zero v1.3 / v1.4 FPGA Digital Twin (`LFE5U-25F-6BG256C`).
#
# Discovers `yosys`, `nextpnr-ecp5`, and `ecppack` from `$PATH` or
# `$HOME/pdks/tools/oss-cad-suite/bin`.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

if [[ -d "${HOME}/pdks/tools/oss-cad-suite/bin" ]]; then
  export PATH="${HOME}/pdks/tools/oss-cad-suite/bin:${PATH}"
fi

find_tool() {
  local name="$1"
  if ! command -v "${name}" >/dev/null 2>&1; then
    echo "ERROR: required ECP5 tool '${name}' not found on PATH or \$HOME/pdks/tools/oss-cad-suite/bin" >&2
    exit 1
  fi
  command -v "${name}"
}

YOSYS="$(find_tool yosys)"
NEXTPNR="$(find_tool nextpnr-ecp5)"
ECPPACK="$(find_tool ecppack)"

cd "${SCRIPT_DIR}"
mkdir -p build

VERILOG_SRCS=(
  "sram_1024x16_ecp5.v"
  "spi_flash_bram.v"
  "lane_link.v"
  "host_bridge.v"
  "icepi_zero_top.v"
  "../../rtl/protocol_boot_rom.v"
  "../../rtl/protocol_core.v"
  "../../rtl/protocol_engine_shim.v"
  "../../rtl/protocol_extension.v"
  "../../rtl/protocol_program_memory.v"
  "../../src/tt_um_2amlogic_protocol_emulator.v"
)

echo "==> [1/4] Yosys ECP5 synthesis (synth_ecp5 -noccu2 with isolated wrapper ABC9 cones)"
"${YOSYS}" -l build/yosys.log \
  -p "read_verilog ${VERILOG_SRCS[*]}; setattr -mod -set keep_hierarchy 1 spi_flash_bram host_bridge; synth_ecp5 -noccu2 -run begin:coarse -top icepi_zero_top; proc -latches error; flatten; tribuf -logic; deminout; opt_expr; opt_clean; opt -nodffe -nosdff; fsm; opt; wreduce; peepopt; opt_clean; techmap -map +/cmp2lut.v -D LUT_WIDTH=4; opt_expr; opt_clean; alumacc; opt; memory -nomap; opt_clean; scratchpad -set abc9.D 1000; synth_ecp5 -noccu2 -run map_ram:check; setattr -mod -unset keep_hierarchy *; flatten; opt_clean; hierarchy -check; blackbox =A:whitebox; delete t:tt_2am_owl_emblem; write_json build/icepi_zero.json; tee -o build/yosys_stat.json stat -json"

echo "==> [2/4] nextpnr-ecp5 place-and-route (LFE5U-25F-6BG256C @ 50.0 MHz, East-wing wrapper EBR floorplan)"
PNR_OK=0
# seed:timing weight. The same OSS CAD Suite release places the DR 0037 build
# differently per platform: 4:120 closes on Linux x64 (CI), 104:90 on macOS arm64.
for PNR_TRY in 4:120 102:90 104:90 102:25 101:60 102:60 107:90 103:60 3:40; do
  PNR_SEED="${PNR_TRY%%:*}"
  if "${NEXTPNR}" \
    --25k \
    --package CABGA256 \
    --speed 6 \
    --seed "${PNR_SEED}" \
    --placer-heap-timingweight "${PNR_TRY##*:}" \
    --pre-place pre_place.py \
    --json build/icepi_zero.json \
    --lpf icepi_zero.lpf \
    --textcfg build/icepi_zero.config \
    --freq 60 \
    --report build/nextpnr_report.json \
    > build/nextpnr.log 2>&1; then
    echo "    nextpnr-ecp5 closed >= 50.0 MHz on seed ${PNR_SEED}"
    PNR_OK=1
    break
  fi
  SEED_MHZ="$(grep -Eo 'Max frequency for clock[^:]+: [0-9.]+ MHz' build/nextpnr.log | tail -n 1 || true)"
  echo "    seed ${PNR_SEED} did not meet 50.0 MHz (${SEED_MHZ:-see build/nextpnr.log}); retrying next seed..."
done
if [[ "${PNR_OK}" -ne 1 ]]; then
  echo "ERROR: nextpnr-ecp5 failed to close >= 50.0 MHz across candidate seeds; last log tail:" >&2
  tail -n 60 build/nextpnr.log >&2 || true
  exit 1
fi

echo "==> [3/4] ecppack compressed bitstream generation"
"${ECPPACK}" --compress build/icepi_zero.config build/icepi_zero.bit

echo "==> [4/4] Extracting timing & utilization summary -> fpga/icepi_zero/build_metrics.json"
# Consume the complete version output before selecting a line. Closing the
# pipe early can SIGPIPE the tool launcher when it emits diagnostics.
YOSYS_VER="$("${YOSYS}" -V)"
YOSYS_VER="${YOSYS_VER%%$'\n'*}"
NEXTPNR_VER="$("${NEXTPNR}" --version 2>&1)"
NEXTPNR_VER="${NEXTPNR_VER##*$'\n'}"

python3 - "${SCRIPT_DIR}" "${REPO_ROOT}" "${YOSYS_VER}" "${NEXTPNR_VER}" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

script_dir = Path(sys.argv[1])
repo_root = Path(sys.argv[2])
yosys_ver = sys.argv[3].strip()
nextpnr_ver = sys.argv[4].strip()

yosys_stat = json.loads((script_dir / "build" / "yosys_stat.json").read_text(encoding="utf-8"))
nextpnr_rep = json.loads((script_dir / "build" / "nextpnr_report.json").read_text(encoding="utf-8"))
bit_path = script_dir / "build" / "icepi_zero.bit"
bit_bytes = bit_path.read_bytes()
bit_sha256 = hashlib.sha256(bit_bytes).hexdigest()

design_stats = yosys_stat.get("design", {})
cells_by_type = design_stats.get("num_cells_by_type", {})

latch_cells = {
    k: v for k, v in cells_by_type.items()
    if "LATCH" in k.upper() or k.startswith("$_DLATCH")
}
latch_count = sum(latch_cells.values())
if latch_count != 0:
    raise SystemExit(f"FAIL: inferred {latch_count} latch(es): {latch_cells}")

fmax_map = nextpnr_rep.get("fmax", {})
if not fmax_map:
    raise SystemExit("FAIL: nextpnr_report.json contains no fmax entries")

clk_key, clk_info = next(iter(fmax_map.items()))
achieved_fmax = round(float(clk_info["achieved"]), 3)
target_fmax = round(float(clk_info["constraint"]), 3)

if achieved_fmax < 50.0:
    raise SystemExit(
        f"FAIL: achieved clk_50mhz fmax {achieved_fmax:.3f} MHz is below 50.0 MHz target"
    )

util_raw = nextpnr_rep.get("utilization", {})
tracked_resources = ("TRELLIS_COMB", "TRELLIS_FF", "DP16KD", "TRELLIS_IO", "DCCA", "EHXPLLL", "MULT18X18D")
utilization = {}
for res in tracked_resources:
    if res in util_raw:
        used = int(util_raw[res]["used"])
        avail = int(util_raw[res]["available"])
        pct = round(100.0 * used / avail, 2) if avail else 0.0
        utilization[res] = {"used": used, "available": avail, "utilization_pct": pct}

lut4_count = int(cells_by_type.get("LUT4", 0))
trellis_ff_count = int(utilization.get("TRELLIS_FF", {}).get("used", cells_by_type.get("TRELLIS_FF", 0)))
dp16kd_count = int(utilization.get("DP16KD", {}).get("used", cells_by_type.get("DP16KD", 0)))

if dp16kd_count < 1:
    raise SystemExit("FAIL: expected >= 1 inferred DP16KD EBR block RAM")

metrics = {
    "schema": "icepi-zero-fpga-build-metrics/v1",
    "flow": "oss-cad-suite-ecp5 (yosys synth_ecp5 + nextpnr-ecp5 + ecppack)",
    "board": "Icepi Zero v1.3 / v1.4",
    "device": "LFE5U-25F-6BG256C",
    "package": "CABGA256",
    "speed_grade": 6,
    "top_module": "icepi_zero_top",
    "dut_module": "tt_um_2amlogic_protocol_emulator",
    "architecture": "DR 0027 4-engine concurrent protocol emulator (5 x 1024x16 SRAM)",
    "engine_count": 4,
    "clock": {
        "port": "clk_50mhz",
        "site": "M1",
        "net": clk_key,
        "target_mhz": target_fmax,
        "fmax_mhz": achieved_fmax,
        "slack_ns": round(1000.0 / target_fmax - 1000.0 / achieved_fmax, 3),
        "meets_50mhz": achieved_fmax >= 50.0,
    },
    "summary": {
        "lut4": lut4_count,
        "trellis_comb": utilization.get("TRELLIS_COMB", {}).get("used", 0),
        "trellis_ff": trellis_ff_count,
        "dp16kd_ebr": dp16kd_count,
        "trellis_io": utilization.get("TRELLIS_IO", {}).get("used", 0),
        "latch_count": latch_count,
    },
    "yosys_cells": {
        k: int(cells_by_type[k])
        for k in sorted(cells_by_type)
        if not k.startswith("$")
    },
    "nextpnr_utilization": utilization,
    "bitstream": {
        "path": str(bit_path.relative_to(repo_root)),
        "compressed": True,
        "size_bytes": len(bit_bytes),
        "sha256": bit_sha256,
    },
    "toolchain": {
        "yosys": yosys_ver,
        "nextpnr_ecp5": nextpnr_ver,
    },
}

out_path = script_dir / "build_metrics.json"
out_path.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

docs_data_dir = repo_root / "docs" / "data"
docs_data_dir.mkdir(parents=True, exist_ok=True)
(docs_data_dir / "icepi_zero_fpga.json").write_text(
    json.dumps(metrics, indent=2) + "\n", encoding="utf-8"
)
print(
    f"OK: LFE5U-25F-6BG256C bitstream built — "
    f"LUT4={lut4_count}, TRELLIS_FF={trellis_ff_count}, DP16KD={dp16kd_count}, "
    f"latches={latch_count}, fmax={achieved_fmax:.2f} MHz (target {target_fmax:.2f} MHz), "
    f"bitstream={len(bit_bytes)} bytes"
)
PY
