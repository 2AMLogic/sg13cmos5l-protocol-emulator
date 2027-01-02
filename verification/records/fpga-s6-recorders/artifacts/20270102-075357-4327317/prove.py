"""Prove host_bridge.v (new) is cycle-equivalent to the old one while no live command is received.

usage: prove.py OLD.v NEW.v OUTDIR   (needs yosys)

Both bridges share every input. The two RAMs (read and written only through the
registers compared here) are cut: their read data is a shared free input, and
their complete ports are compared, so equal RAMs stay equal. Equal
state, live_a = live_b = 0, is shown to hold after power-up (all registers zero)
and to be preserved by every clock, provided no command byte 0x08 or 0x09 arrives.
"""
import re, subprocess, sys
from pathlib import Path
old, new, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
def prep(path, name):
    s = Path(path).read_text()
    def one(a, b):
        nonlocal s
        assert s.count(a) == 1, (path, a)
        s = s.replace(a, b)
    one("module host_bridge #(", f"module {name} #(")
    one("    input  wire        clk,\n", "    input  wire        clk,\n    input wire [15:0] cut_prog_q,\n    input wire [39:0] cut_trace_q,\n    output wire live_cmd,\n    output wire [40:0] cut_prog_port,\n    output wire [62:0] cut_trace_port,\n")
    one("prog_rd_data <= prog_ram[prog_rd_addr];", "prog_rd_data <= cut_prog_q;")
    one("trace_rd_data <= trace_ram[trace_rd_addr];", "trace_rd_data <= cut_trace_q;")
    one("      prog_ram[prog_wr_addr] <= prog_wr_data;\n", "")
    one("      trace_ram[trace_wr_addr] <= trace_wr_data;\n", "")
    one("  reg [15:0] prog_ram [0:PROG_DEPTH-1];\n", "")
    one("  reg [39:0] trace_ram [0:TRACE_DEPTH-1];\n", "")
    i = s.rindex("endmodule")
    s = s[:i] + "  assign live_cmd = state == ST_WAIT_CMD && rx_valid && rx_byte[7:1] == 7'h04;\n" \
        "  assign cut_prog_port = {prog_we, prog_wr_addr, prog_wr_data, prog_rd_addr};\n" \
        "  assign cut_trace_port = {trace_we, trace_wr_addr, trace_wr_data, trace_rd_addr};\n" + s[i:]
    (out / f"{name}.v").write_text(s)
prep(old, "gold"); prep(new, "gate")
def regs(name):
    subprocess.run(["yosys", "-q", "-p", f"read_verilog {out}/{name}.v; hierarchy -top {name}; proc; opt_clean; "
        f"select -write {out}/{name}.sel t:$dff t:$adff t:$sdff t:$dffe t:$adffe t:$sdffe t:$dffsr t:$aldff %co1:+[Q] w:* %i w:*:* %u; select -assert-none t:$mem* t:$dlatch*; write_json {out}/{name}.json"], check=True)
    import json
    m = json.loads((out / f"{name}.json").read_text())["modules"][name]
    q = set()
    for c in m["cells"].values():
        if "Q" in c["connections"] and "D" in c["connections"]:
            q |= set(c["connections"]["Q"])
    names, covered = [], set()
    for n, w in m["netnames"].items():
        bits = set(w["bits"])
        if not w.get("hide_name") and bits and bits <= q:
            names.append(n); covered |= bits
    assert covered == q, "unnamed register bits"
    outs = [n for n, p in m["ports"].items() if p["direction"] == "output"]
    return names, outs, m
g, go, gm = regs("gold"); n, no, nm = regs("gate")
assert go == no
assert set(g) <= set(n), set(g) - set(n)
extra = sorted(set(n) - set(g))
assert extra == ["b_head", "b_lost", "b_pending", "b_prev", "b_seq", "b_tail", "live_a", "live_b", "return_q"], extra
print("registers compared:", len(g), *sorted(g)); print("outputs compared:", *(x for x in go if x != "live_cmd"))
print("registers only in the new bridge:", *extra)
ins = [(p, len(v["bits"])) for p, v in gm["ports"].items() if v["direction"] == "input"]
top = "module miter(" + ", ".join(f"input [{w-1}:0] {p}" for p, w in ins) + ", output live_cmd);\n"
for k in ("gold", "gate"):
    top += f"  {k} {k}(" + ", ".join(f".{p}({p})" for p, _ in ins) + (", .live_cmd(live_cmd)" if k == "gate" else "") + ");\n"
(out / "miter.v").write_text(top + "endmodule\n")
prove = " ".join(f"-prove gold.{x} gate.{x}" for x in sorted(set(g) | set(go)) if x != "live_cmd")
script = (f"read_verilog {out}/gold.v {out}/gate.v {out}/miter.v; hierarchy -top miter; proc; flatten; async2sync\n")
(out / "prove.ys").write_text(script.replace("; ", "\n") +
    f"sat -verify -tempinduct -seq 0 -maxsteps 3 -set-init-zero -set live_cmd 0 {prove} -prove gate.live_a 1'0 -prove gate.live_b 1'0 miter\n")
r = subprocess.run(["yosys", "-l", str(out / "prove.log"), "-q", "-s", str(out / "prove.ys")])
print("PASS" if r.returncode == 0 else "FAIL"); sys.exit(r.returncode)
