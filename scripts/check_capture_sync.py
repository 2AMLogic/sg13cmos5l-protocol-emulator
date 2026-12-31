#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""The capture and watch hardware must read the pins through two flip-flops.

An RTL simulation cannot show a missing synchronizer, so this checks the
structure. Yosys elaborates `protocol_extension` and for every bit of
`pin_ui_in` and `pin_uio_in`:

  1. the pin drives the D input of one flip-flop and nothing else;
  2. that flip-flop drives the D input of one flip-flop and nothing else.

DR 0021 accepts direct sampling for `IN`, whose sample lands in one register.
Here one pin decides several registers at once, which must not disagree.

    python3 scripts/check_capture_sync.py [--rtl rtl/protocol_extension.v]
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS = ("pin_ui_in", "pin_uio_in")


def netlist(rtl):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "net.json"
        script = (f"read_verilog -sv {rtl}; hierarchy -top protocol_extension; proc; flatten; opt_clean; "
                  f"splitnets -ports; simplemap; opt_clean; write_json {out}")
        # The macro is a black box here: its pins are never driven by an input pin directly.
        run = subprocess.run(["yosys", "-q", "-p", "read_verilog -DFUNCTIONAL -lib -sv "
                              f"{ROOT / 'rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v'}; " + script],
                             capture_output=True, text=True)
        if run.returncode:
            raise SystemExit(f"yosys failed:\n{run.stdout[-1500:]}{run.stderr[-1500:]}")
        return json.loads(out.read_text())["modules"]["protocol_extension"]


def problems(mod):
    loads = {}
    for name, cell in mod["cells"].items():
        for port, bits in cell["connections"].items():
            if cell["port_directions"][port] == "input":
                for bit in bits:
                    loads.setdefault(bit, []).append((name, port))
    ports = {n: p for n, p in mod["ports"].items()}
    outputs = {b for p in ports.values() if p["direction"] == "output" for b in p["bits"]}

    def only_flop(bit, what):
        got = loads.get(bit, [])
        if bit in outputs:
            return None, f"{what} drives an output port"
        if len(got) != 1:
            return None, f"{what} drives {len(got)} loads, not one flip-flop"
        name, port = got[0]
        cell = mod["cells"][name]
        if not cell["type"].startswith(("$_DFF_", "$_SDFF_")) or port != "D":
            return None, f"{what} drives {cell['type']}.{port}, not the D of a flip-flop without enable"
        return cell["connections"]["Q"][0], None

    out, seen = [], 0
    for port, info in ports.items():
        base = port.split("[")[0]
        if base not in PINS:
            continue
        for i, bit in enumerate(info["bits"]):
            seen += 1
            label = port if "[" in port else f"{port}[{i}]"
            q, why = only_flop(bit, label)
            if not why:
                _, why = only_flop(q, f"the first flip-flop of {label}")
            if why:
                out.append(why)
    if seen != 16:
        out.append(f"found {seen} input pins, expected 16")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rtl", type=Path, default=ROOT / "rtl/protocol_extension.v")
    bad = problems(netlist(ap.parse_args().rtl))
    for line in bad:
        print("FAIL:", line)
    if not bad:
        print("PASS: all 16 pins reach the capture and watch hardware through two flip-flops")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
