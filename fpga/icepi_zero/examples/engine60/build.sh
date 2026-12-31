#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Local synthesis only. No board access.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/pdks/tools/oss-cad-suite/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p build
rm -f build/engine60.bit
python3 ../../../../firmware/tools/asm.py pixel.asm --out-dir build
python3 - <<'ROM'
from pathlib import Path
words = Path("build/pixel.hex").read_text().splitlines()
if len(words) > 256:
    raise SystemExit("firmware exceeds ROM")
Path("build/pixel.rom").write_text("\n".join(words + ["0000"] * (256 - len(words))) + "\n")
ROM
./test.sh
ecppll -n pll60 -i 50 -o 60 -f build/pll.v
grep -E '^(SYSCONFIG|BLOCK|.*"(clk_50mhz|usb_tx|usb_rx)")' ../../icepi_zero.lpf >build/demo.lpf
yosys -l build/yosys.log -p "
    read_verilog build/pll.v ../../host_bridge.v ../../../../rtl/protocol_core.v top.v
    synth_ecp5 -top engine60_top -json build/design.json
" >build/synthesis.log
nextpnr-ecp5 --25k --package CABGA256 --speed 6 --seed 102 --freq 60 \
    --json build/design.json --lpf build/demo.lpf --textcfg build/engine60.config \
    --report build/report.json >build/pnr.log 2>&1
python3 - <<'PY'
import json
from pathlib import Path
report = json.loads(Path("build/report.json").read_text())
top = json.loads(Path("build/design.json").read_text())["modules"]["engine60_top"]
directions = {name: port["direction"] for name, port in top["ports"].items()}
if (directions != {"clk_50mhz": "input", "usb_rx": "input", "usb_tx": "output"}
        or report["utilization"]["TRELLIS_IO"]["used"] != 3):
    raise SystemExit(f"unexpected external ports {directions}")
pll, = (c["parameters"] for c in top["cells"].values() if c["type"] == "EHXPLLL")
if 50 * int(pll["CLKFB_DIV"], 2) != 60 * int(pll["CLKI_DIV"], 2):
    raise SystemExit("wrong PLL ratio")
(name, clock), = report["fmax"].items()
# nextpnr rounds the derived period to 16,666 ps (60.0024 MHz).
if ("clk60" not in name or not 60 <= clock["constraint"] < 60.01
        or not clock["achieved"] >= clock["constraint"]):
    raise SystemExit(f"60 MHz timing check failed for {name} {clock}")
print(f'{name}: {clock["achieved"]:.2f} MHz')
PY
ecppack --compress build/engine60.config build/engine60.bit
shasum -a 256 build/engine60.bit
