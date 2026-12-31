"""Run endpoint zero in OSS CVC with one change to the SRAM wrapper, to find why CVC and Icarus disagree.

    python3 cvc_port.py LEG VARIANT [--watch] [--out DIR]     (from the repository root)

LEG is slow, typ or fast. VARIANT is
  direct   the wrapper as published: its input vectors connect straight to the inner memory model
  process  the same wrapper, but A_ADDR, A_DIN and A_BM each pass through an `always @(x) x_r = x;`

Everything else is the same: chip netlist, cell models, SDF, host and command stream. --watch also logs, at
every SRAM write edge, the word at the wrapper port and the word at the inner model's port, and prints how
many differ. It needs PDK_ROOT and CVC_BIN, as flow/usb_ls_device_cvc.py does.
"""
import argparse, gzip, json, os, re, shutil, subprocess, sys
from pathlib import Path

REPO = Path.cwd()
sys.path[:0] = [str(REPO / "flow"), str(REPO / "verification")]
import usb_ls_device_cvc as base
from usb_ls_rx_netlist import sha
from usb_ls_device_commands import grade_trace, write_commands

WRAPPER = REPO / "rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v"
INNER = "i_SRAM_1P_behavioral_bm_bist"


def through_process(text):
    head, tail = text[:text.index("`else")], text[text.index("`else"):]
    for port in ("A_ADDR", "A_DIN", "A_BM"):
        head, n = re.subn(rf"\.{port}\({port}\)", f".{port}({port}_r)", head)
        assert n == 1, port
    mark = "`ifdef FUNCTIONAL  //  functional //"
    assert head.count(mark) == 1
    return head.replace(mark, mark + """
    reg [9:0] A_ADDR_r; reg [15:0] A_DIN_r, A_BM_r;
    always @(A_ADDR) A_ADDR_r = A_ADDR;
    always @(A_DIN) A_DIN_r = A_DIN;
    always @(A_BM) A_BM_r = A_BM;
    initial begin A_ADDR_r = A_ADDR; A_DIN_r = A_DIN; A_BM_r = A_BM; end
""") + tail


def watched_host(netlist):
    srams = re.findall(r"RM_IHPSG13_1P_1024x16_c2_bm_bist\s+(\S+)\s*\(", netlist)
    assert len(srams) == 6, srams
    lines = ['  integer watch; initial watch = $fopen("watch.txt", "w");']
    for name in srams:
        w, i = f"dut.{name}", f"dut.{name}.{INNER}"
        lines.append(f'  always @(posedge {w}.A_CLK) if ({w}.A_MEN && {w}.A_WEN) $fwrite(watch, "%0t {name} '
                     f'%h %h %h %h\\n", $time, {w}.A_ADDR, {w}.A_DIN, {i}.A_ADDR, {i}.A_DIN);')
    text = base.HOST.read_text()
    at = text.rindex("endmodule")
    return text[:at] + "\n".join(lines) + "\n" + text[at:]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("leg", choices=base.LEGS)
    p.add_argument("variant", choices=("direct", "process"))
    p.add_argument("--watch", action="store_true")
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    d = REPO / "flow/post-layout-sdf/usb-cvc-port" / f"{a.leg}-{a.variant}{'-watch' if a.watch else ''}"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    inputs, cells, sdf, stats = base.prepare_inputs(d, Path(os.environ["PDK_ROOT"]).resolve(), base.LEGS[a.leg])
    write_commands(d)
    models = inputs["wrapper"]
    if a.variant == "process":
        (d / "wrapper.v").write_text(through_process(WRAPPER.read_text()))
        text = models.read_text()
        assert text.count(f'"{WRAPPER}"') == 1
        models.write_text(text.replace(f'"{WRAPPER}"', f'"{d / "wrapper.v"}"'))
    host = base.HOST
    if a.watch:
        host = d / "host.v"
        host.write_text(watched_host(inputs["sim"].read_text()))
    build = [os.environ.get("CVC_BIN", "cvc64"), "+notimingchecks", host, inputs["sim"], cells, inputs["udp"],
             models, "+sdf_annotate", f"{sdf}+host_tile.dut"]
    for args, log in ((build, "build.log"), (["./cvcsim"], "simulation.log")):
        with (d / log).open("w") as f:
            subprocess.run([str(x) for x in args], cwd=d, stdout=f, stderr=subprocess.STDOUT, check=True)
    text = (d / "simulation.log").read_text()
    verdict = re.search(r"^(PASS entire host stream|FAIL ).*$", text, re.M)[0]
    raw = (d / "pins.txt").read_bytes()
    r = dict(corner=base.LEGS[a.leg], variant=a.variant, simulator="OSS CVC 7.00b", timing_checks=False,
             verdict=verdict, netlist_sha256=sha(inputs["sim"]), cells_sha256=sha(cells), sdf_sha256=sha(sdf),
             command_sha256=sha(d / "commands.txt"), trace_sha256=sha(d / "pins.txt"), adapted=stats)
    if verdict.startswith("PASS"):
        bus = grade_trace(raw.decode(), json.loads((d / "expected.json").read_text()))
        (d / "bus.json").write_text(json.dumps(bus, indent=2) + "\n")
        r.update(replies=len(bus["replies"]), contention=bus["contention"])
    if a.watch:
        rows = [l.split() for l in (d / "watch.txt").read_text().splitlines()]
        bad = [x for x in rows if x[2:4] != x[4:6]]
        r.update(sram_writes=len(rows), writes_where_inner_port_differs=len(bad), first_differences=[
            dict(ps=int(x[0]), sram=x[1], wrapper=f"{x[2]}:{x[3]}", inner=f"{x[4]}:{x[5]}") for x in bad[:8]])
    (d / "result.json").write_text(json.dumps(r, indent=2) + "\n")
    if a.out:
        a.out.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(d / "result.json", a.out / "result.json")
        (a.out / "pins.txt.gz").write_bytes(gzip.compress(raw, mtime=0))
        if (d / "bus.json").exists():
            shutil.copyfile(d / "bus.json", a.out / "bus.json")
    print(a.leg, a.variant, verdict, {k: r[k] for k in ("replies", "sram_writes", "writes_where_inner_port_differs") if k in r})


main()
