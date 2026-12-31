#!/usr/bin/env python3
"""Run RTL benches with the supplied netlist beside the RTL, compared every cycle.

Some benches read registers inside the RTL, so they cannot run on a netlist.
Here the bench drives the RTL, unmodified, and a second top module gives the
netlist the same clock, reset and input pins. On every falling clock
edge outside reset it checks all 24 outputs. On each of the six SRAMs
it checks the three control pins and data out, plus the address when the
memory is selected and data in when written.

Every defined RTL bit must match. An unwritten word may be X in the RTL.
A mismatch stops the simulation. The FUNCTIONAL models have zero delay,
so this comparison covers logic only. Record the origin and routing stage
of the supplied netlist separately.

Each run must compare at least one cycle and observe a memory write.
The first test of each module runs again with the cycle counter's bit 2
held low at its sinks. That run must detect a mismatch.

Usage: python3 flow/run_lockstep_gate_level.py --netlist FILE [--jobs N] [MODULE ...]
Writes flow/lockstep-gate-level/ (gitignored): logs and summary.json.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOP = "tt_um_2amlogic_protocol_emulator"
OUT = REPO / "flow" / "lockstep-gate-level"
RTL = [f"src/{TOP}.v"] + [f"rtl/protocol_{n}.v" for n in
                          ("core", "boot_rom", "program_memory", "engine_shim", "extension")]
MEMORIES = (
    ("u_prog_mem", "u_prog_mem.u_sram"),
    ("u_eng1_pm", "u_eng1_pm.u_sram"),
    ("u_eng2_pm", "u_eng2_pm.u_sram"),
    ("u_eng3_pm", "u_eng3_pm.u_sram"),
    ("u_ext", "u_ext.u_sram"),
    ("u_ext_b", "u_ext.u_sram_b"),
)
PORTS = ("A_ADDR", "A_DIN", "A_DOUT", "A_WEN", "A_MEN", "A_REN")
#: Bench module and net held low in its negative control.
MODULES = {
    "test_firmware_classifier": r"\u_ext.cyc[2] ",
    "test_firmware_classifier_replay_uart": r"\u_ext.cyc[2] ",
    "test_firmware_edge_capture": r"\u_ext.cyc[2] ",
    "test_s6_dr0039_extensions": r"\u_ext.cyc[2] ",
    "test_s6_pins": r"\u_ext.cyc[2] ",
}


def shadow() -> str:
    checks = [f'    check("{p}", {TOP}.{p}, g_{p});' for p in ("uo_out", "uio_out", "uio_oe")]
    for label, inst in MEMORIES:
        ram = f"{TOP}.{inst}"
        when = {"A_ADDR": f"if ({ram}.A_MEN !== 1'b0) ", "A_DIN": f"if ({ram}.A_MEN !== 1'b0 && {ram}.A_WEN !== 1'b0) "}
        for p in PORTS:
            checks.append(f'    {when.get(p, "")}check("{label}.{p}", {ram}.{p}, g.\\{inst} .{p});')
    writes = " || ".join(f"(g.\\{inst} .A_WEN === 1'b1 && g.\\{inst} .A_MEN === 1'b1)" for _, inst in MEMORIES)
    return f"""`timescale 1ns/1ps
module gate_shadow;
  wire [7:0] g_uo_out, g_uio_out, g_uio_oe;
  gate_netlist g(.clk({TOP}.clk), .rst_n({TOP}.rst_n), .ena({TOP}.ena), .ui_in({TOP}.ui_in),
    .uio_in({TOP}.uio_in), .uo_out(g_uo_out), .uio_out(g_uio_out), .uio_oe(g_uio_oe));
  integer cycles = 0, writes = 0;
  reg live = 1'b0;
  integer b;
  task check(input [255:0] what, input [15:0] rtl, input [15:0] gate);
    if (rtl !== gate) for (b = 0; b < 16; b = b + 1) if (rtl[b] !== 1'bx && rtl[b] !== gate[b]) begin
      $display("LOCKSTEP DIFFERENCE %0s bit %0d rtl %b gate %b at %0t after %0d cycles", what, b, rtl, gate, $time, cycles);
      $finish;
    end
  endtask
  always @(negedge {TOP}.rst_n) live = 1'b1;
  always @(negedge {TOP}.clk) if (live && {TOP}.rst_n === 1'b1) begin
    cycles = cycles + 1;
    if ({writes}) writes = writes + 1;
{chr(10).join(checks)}
    if (cycles % 100000 == 0) $display("LOCKSTEP cycles %0d writes %0d", cycles, writes);
  end
  final $display("LOCKSTEP END cycles %0d writes %0d", cycles, writes);
endmodule
"""


def run(job):
    module, test, kind, netlist, pdk = job
    d = OUT / f"{module}-{test or 'all'}-{kind}"
    d.mkdir(parents=True)
    text = netlist.read_text()
    text, n = re.subn(rf"^module {TOP}\b", "module gate_netlist", text, flags=re.M)
    assert n == 1, "top module not found once"
    held = 0
    if kind == "control":
        net = MODULES[module]
        text, held = re.subn(r"(\.(?:A|B|C|S|A_N|B_N|A1|A2|A3|B1|B2|C1)\d?)\(" + re.escape(net) + r"\)", r"\1(1'b0)", text)
        assert held, f"no cell input on {net}"
    (d / "gate.v").write_text(text)
    (d / "shadow.v").write_text(shadow())
    cells = pdk / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog"
    vendor = REPO / "rtl/vendor"
    sources = [REPO / p for p in RTL] + [vendor / "RM_IHPSG13_1P_1024x16_c2_bm_bist.v",
               vendor / "RM_IHPSG13_1P_core_behavioral_bm_bist.v", REPO / "art/tt_2am_owl_emblem.v",
               cells / "sg13cmos5l_udp.v", cells / "sg13cmos5l_stdcell.v", d / "gate.v", d / "shadow.v"]
    b = subprocess.run(["iverilog", "-g2012", "-DFUNCTIONAL", "-s", TOP, "-s", "gate_shadow", "-o", d / "sim.vvp",
                        *sources], capture_output=True, text=True)
    (d / "build.log").write_text(b.stdout + b.stderr)
    if b.returncode:
        return {"module": module, "test": test, "kind": kind, "error": b.stderr[-600:]}
    cfg = lambda *a: subprocess.run(["cocotb-config", *a], capture_output=True, text=True, check=True).stdout.strip()
    libpy = cfg("--libpython")
    pygpi = subprocess.run(["cocotb-config", "--pygpi-entry-point"], capture_output=True, text=True)
    env = dict(os.environ, PYTHONPATH=f"{REPO / 'verification'}:{os.environ.get('PYTHONPATH', '')}",
               COCOTB_TEST_MODULES=module, COCOTB_TOPLEVEL=TOP, TOPLEVEL_LANG="verilog", COCOTB_RANDOM_SEED="1",
               COCOTB_RESULTS_FILE=str(d / "results.xml"), LIBPYTHON_LOC=libpy,
               PYGPI_PYTHON_BIN=cfg("--python-bin"))
    if pygpi.returncode == 0 and pygpi.stdout.strip():
        env["GPI_USERS"] = f"{libpy};{pygpi.stdout.strip()}"
    if test:
        env["COCOTB_TEST_FILTER"] = f"{test}$"
    with open(d / "sim.log", "w") as log:
        subprocess.run(["vvp", "-n", "-M", cfg("--lib-dir"), "-m", cfg("--lib-name", "vpi", "icarus"), d / "sim.vvp"],
                       cwd=REPO / "verification", env=env, stdout=log, stderr=subprocess.STDOUT)
    log = (d / "sim.log").read_text()
    end = re.findall(r"LOCKSTEP END cycles (\d+) writes (\d+)", log)
    cases = []
    if (d / "results.xml").exists():
        cases = [(c.get("name"), c.find("failure") is None and c.find("error") is None and c.find("skipped") is None)
                 for c in ET.parse(d / "results.xml").getroot().iter("testcase")]
    ran = [c for c in cases if not test or c[0] == test]
    diff = re.findall(r"LOCKSTEP DIFFERENCE.*", log)
    cycles, writes = map(int, end[-1]) if end else (0, 0)
    ok = bool(diff) if kind == "control" else (not diff and cycles > 0 and writes > 0 and bool(ran)
                                               and all(p for _, p in ran))
    (d / "gate.v").unlink()
    (d / "sim.vvp").unlink()
    return {"module": module, "test": test, "kind": kind, "as_required": ok, "cycles_compared": cycles,
            "memory_write_cycles": writes, "tests": ran, "first_difference": diff[:1], "inputs_held_at_0": held}


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--netlist", type=Path, required=True)
    a.add_argument("--jobs", type=int, default=2)
    a.add_argument("modules", nargs="*", default=[])
    a = a.parse_args()
    pdk = Path(os.environ["PDK_ROOT"])
    shutil.rmtree(OUT, ignore_errors=True)
    jobs = []
    for m in a.modules or MODULES:
        tests = re.findall(r"@cocotb\.test\([^)]*\)\nasync def (\w+)", (REPO / f"verification/{m}.py").read_text())
        assert tests, m
        jobs += [(m, t, "golden", a.netlist, pdk) for t in tests] + [(m, tests[0], "control", a.netlist, pdk)]
    with cf.ThreadPoolExecutor(a.jobs) as pool:
        runs = []
        for r in pool.map(run, jobs):
            print(json.dumps(r), flush=True)
            runs.append(r)
    good = all(r.get("as_required") for r in runs)
    (OUT / "summary.json").write_text(json.dumps({
        "netlist": a.netlist.name, "netlist_sha256": hashlib.sha256(a.netlist.read_bytes()).hexdigest(),
        "flow": "Supplied netlist beside RTL, Icarus and cocotb with zero-delay cells",
        "ok": good, "runs": runs}, indent=1) + "\n")
    print("OK" if good else "FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
