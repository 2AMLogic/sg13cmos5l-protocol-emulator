#!/usr/bin/env python3
"""The cycle check of the browser build (issue #899): the normal simulation
(Icarus Verilog on `site/wasm/rtl/board_pair.v` + the unmodified RTL) and the
WebAssembly build (Verilator, the same Verilog, run under node) over the same
committed stimulus, compared on every cycle.

For each stimulus of `make_stimulus.STIMULI` (board A loading a committed sender
image over its pins, board B booting from the `flash_layout_watch.json` flash):

  1. `iverilog` compiles `board_pair_tb.v`, `vvp` runs it: two 64-bit words per
     cycle -- every top-level output of both chips and their resolved `uio_in`
     (pins), then the observation word (`ob_b`: mailbox, engine and fetch state).
  2. `run_node.mjs` steps the WebAssembly build over the same input words and
     writes the same two words per cycle.
  3. Every line must be equal. The first difference is reported and fails.
  4. Negative controls: the comparison must fail on a flipped bit in each word
     of one cycle, and on a dropped cycle.

    python3 site/wasm/check_cycle.py [--chip site/wasm/chip.js] [--workdir DIR]
                                     [--only uart|can] [--skip-iverilog REF_DIR]

`--skip-iverilog` reuses `REF_DIR/<name>.icarus.txt` from an earlier run.
Exit code 0: every stimulus matched and every control failed as it must.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import make_stimulus  # noqa: E402

RTL = [
    "src/tt_um_2amlogic_protocol_emulator.v",
    "rtl/protocol_core.v",
    "rtl/protocol_program_memory.v",
    "rtl/protocol_boot_rom.v",
    "rtl/protocol_engine_shim.v",
    "rtl/protocol_extension.v",
    "rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v",
    "rtl/vendor/RM_IHPSG13_1P_core_behavioral_bm_bist.v",
]


def run(cmd: list[str], **kw) -> None:
    print("    $ " + " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def compare(icarus: list[str], wasm: list[str], what: str) -> list[str]:
    """Problems between two per-cycle traces ([] when they agree)."""
    problems = []
    if len(icarus) != len(wasm):
        problems.append(f"{what}: {len(icarus)} cycles in the Icarus trace, {len(wasm)} in the WebAssembly trace")
    for n, (a, b) in enumerate(zip(icarus, wasm)):
        if a != b:
            pa, oa = a.split()
            pb, ob = b.split()
            which = []
            if pa != pb:
                which.append(f"pins {pa} vs {pb}")
            if oa != ob:
                which.append(f"observation {oa} vs {ob}")
            problems.append(f"{what}: cycle {n}: " + "; ".join(which))
            if len(problems) > 5:
                break
    return problems


def controls(wasm: list[str], what: str) -> list[str]:
    """The comparison must fail on each of these alterations."""
    mid = len(wasm) // 2
    pins, ob = wasm[mid].split()
    flipped_pin = f"{int(pins, 16) ^ 1:016x} {ob}"
    flipped_ob = f"{pins} {int(ob, 16) ^ (1 << 63):016x}"
    cases = {
        "a flipped uo_out_a bit": wasm[:mid] + [flipped_pin] + wasm[mid + 1:],
        "a flipped mailbox bit": wasm[:mid] + [flipped_ob] + wasm[mid + 1:],
        "a dropped cycle": wasm[:mid] + wasm[mid + 1:],
    }
    failed = []
    for name, altered in cases.items():
        if not compare(wasm, altered, what):
            failed.append(name)
    return failed


def icarus_trace(work: Path, stimulus: Path, flash_a: Path, flash_b: Path, out: Path) -> None:
    sim = work / "sim"
    sim.mkdir(exist_ok=True)
    binary = sim / "board_pair_tb"
    run(["iverilog", "-g2012", "-DFUNCTIONAL", "-o", str(binary),
         str(HERE / "rtl" / "board_pair.v"), str(HERE / "rtl" / "board_pair_tb.v"),
         *[str(ROOT / r) for r in RTL]], cwd=ROOT)
    run(["vvp", "-n", str(binary), f"+stimulus={stimulus}", f"+flash_a={flash_a}",
         f"+flash_b={flash_b}", f"+out={out}"], cwd=ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wasm_trace(chip: Path, stimulus: Path, flash_a: Path, flash_b: Path, out: Path) -> None:
    run(["node", str(HERE / "run_node.mjs"), str(chip), str(stimulus), str(flash_a), str(flash_b), str(out)])


def read_trace(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--chip", type=Path, default=HERE / "chip.js")
    ap.add_argument("--workdir", type=Path, default=None, help="keep the traces here (default: a temporary dir)")
    ap.add_argument("--only", choices=sorted(make_stimulus.STIMULI), default=None)
    ap.add_argument("--skip-iverilog", type=Path, default=None,
                    help="reuse <DIR>/<name>.icarus.txt instead of running Icarus")
    args = ap.parse_args(argv)
    if not args.chip.is_file():
        print(f"check_cycle: {args.chip} is missing; site/wasm/build.sh builds it", file=sys.stderr)
        return 1
    names = [args.only] if args.only else list(make_stimulus.STIMULI)
    work = args.workdir or Path(tempfile.mkdtemp(prefix="wasm-cycle-"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"check_cycle: chip {args.chip}, work {work}")
    make_stimulus.build(work, None)
    failed = False
    for name in names:
        stimulus, flash_a, flash_b = work / f"stimulus_{name}.hex", work / "flash_empty.hex", work / "flash_watch.hex"
        icarus_txt, wasm_txt = work / f"{name}.icarus.txt", work / f"{name}.wasm.txt"
        print(f"  {name}: {sum(1 for _ in stimulus.open())} cycles")
        if args.skip_iverilog and (args.skip_iverilog / f"{name}.icarus.txt").is_file():
            icarus_txt = args.skip_iverilog / f"{name}.icarus.txt"
            print("    Icarus trace reused")
        else:
            icarus_trace(work, stimulus, flash_a, flash_b, icarus_txt)
        wasm_trace(args.chip, stimulus, flash_a, flash_b, wasm_txt)
        problems = compare(read_trace(icarus_txt), read_trace(wasm_txt), f"{name}: Icarus vs WebAssembly")
        if problems:
            failed = True
            for p in problems[:6]:
                print("    FAIL " + p)
        else:
            print(f"    PASS {len(read_trace(icarus_txt))} cycles identical")
        not_failed = controls(read_trace(wasm_txt), name)
        if not_failed:
            failed = True
            print(f"    FAIL {name}: the comparison did not fail on: {', '.join(not_failed)}")
        else:
            print("    PASS the comparison fails on a flipped pin bit, a flipped mailbox bit, a dropped cycle")
    if args.workdir is None:
        shutil.rmtree(work, ignore_errors=True)
    print("check_cycle: " + ("FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
