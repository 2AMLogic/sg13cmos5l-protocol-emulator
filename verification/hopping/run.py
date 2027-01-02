"""Build the two chip models once, then simulate one continuous run per process."""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import gzip
import json
import subprocess
import time
from pathlib import Path

import experiment as exp


def command(*args):
    return subprocess.check_output(args, cwd=exp.ROOT, text=True).strip()


def build():
    obj = exp.ROOT / "verification/.artifact-scratch/hopping/obj"
    obj.mkdir(parents=True, exist_ok=True)
    subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "8", "--Mdir", obj,
                    "--top-module", "hop_board", *exp.RTL, exp.HERE / "hop.cpp"], check=True)
    return obj / "Vhop_board"


def simulate(binary, data):
    start = time.monotonic()
    raw = subprocess.check_output([binary], input=data)
    return raw, round(time.monotonic() - start, 3)


def pilot(binary):
    from export import export_log
    import check_run_log

    names = ["spi", "i2c", "uart", "can_2a", "ws2812", "noise", "silence"]
    seed = 902
    data = exp.stream(seed, names)
    raw, seconds = simulate(binary, data)
    again, elapsed = simulate(binary, exp.stream(seed, names))
    if raw != again:
        raise ValueError("non-repeatable schedule or RTL trace")
    meta = dict(seed=seed, git_commit=command("git", "rev-parse", "HEAD"), date_utc=utc())
    records = export_log(raw, names, **meta)
    check = check_run_log.check_log(records, publish=True)
    if not check.ok or any(not w.round_trips_ok for w in check.windows[:4]):
        raise ValueError(f"pilot failed {check.errors} {check.windows}")
    bad, _ = simulate(binary, exp.stream(seed, ["uart"], broken=True))
    mutant = export_log(bad, ["uart"], **meta)
    from report import summarize
    row, = summarize(mutant)
    if not row.wrong or row.metrics.conversation_ns is not None or not row.timeout:
        raise ValueError("wrong XOR peer escaped grading")
    cycles = int(raw.splitlines()[-1].split()[0]) // 20
    print(f"Pilot seed {seed}, {cycles} A cycles, {seconds} s and {elapsed} s, identical traces, "
          f"{cycles / seconds:.0f} cycles/s. Mutant UART wrong replies {row.wrong}, timed out.")


def utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, nargs="?", help="new output directory (omit for pilot)")
    parser.add_argument("--jobs", type=int, default=12)
    args = parser.parse_args()
    binary = build()
    if not args.out:
        pilot(binary)
        return
    from export import export_log
    import run_log

    meta = dict(git_commit=command("git", "rev-parse", "HEAD"), date_utc=utc())
    plan = dict(**meta, seeds=list(exp.SEEDS), jobs=args.jobs, inputs=exp.inputs(),
                simulator=command("verilator", "--version"),
                flash_sha256=exp.digest(exp.demo.flash_image()))
    subprocess.run(["git", "diff", "--exit-code", "HEAD", "--", *plan["inputs"]], cwd=exp.ROOT, check=True)
    args.out.mkdir(parents=True)
    (args.out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")

    def shard(seed):
        names = exp.schedule(seed)
        data = exp.stream(seed, names)
        raw, seconds = simulate(binary, data)
        # Delta times make the large, repetitive pin traces compress well.
        prev = 0
        with gzip.GzipFile(filename=str(args.out / f"{seed}.trace.gz"), mode="wb", mtime=0) as f:
            for line in raw.splitlines():
                t, event = line.split(b" ", 1)
                f.write(str(int(t) - prev).encode() + b" " + event + b"\n")
                prev = int(t)
        records = export_log(raw, names, seed=seed, **meta)
        log = args.out / f"{seed}.jsonl"
        run_log.write_run_log(log, records)
        print(command("python3", "scripts/check_run_log.py", str(log.resolve()), "--publish"),
              f"RTL {seconds} s", flush=True)
        return dict(seed=seed, seconds=seconds, trials=len(names), input_sha256=exp.digest(data),
                    raw_sha256=exp.digest(raw), log_sha256=exp.digest(log.read_bytes()))

    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(shard, exp.SEEDS))
    elapsed = round(time.monotonic() - start, 3)
    (args.out / "runtime.json").write_text(json.dumps(dict(shards=results, wall_s=elapsed), indent=2) + "\n")
    print(f"{len(results)} seeds in {elapsed} s")


if __name__ == "__main__":
    main()
