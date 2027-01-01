#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Simulate the bridge and engine together, including UART serialization.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/pdks/tools/oss-cad-suite/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
iverilog -g2012 -s tb -o build/tb ../../host_bridge.v ../../../../rtl/protocol_core.v top.v tb.v
vvp build/tb
python3 check.py
