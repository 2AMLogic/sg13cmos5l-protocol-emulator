#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Accuracy and speed of the on-chip classifier, measured at the chip's pins.

    python3 verification/classifier/exam/run.py SEED [--out DIR] [--scale N] [--listen] [--steady | --repeated]

Builds the RTL with Verilator, generates the test mixture (generate.py: rates the
training set did not list, half the messages from independent encoders) from SEED,
plays every signal into a freshly loaded chip and reads the answer from UO_OUT.
With --steady the signals are UART messages without long pauses instead
(steady_uart.py), 400 of each payload; with --repeated they are 600 CAN and 600
WS2812 devices that send the same few messages (repeated.py). Writes answers.jsonl and summary.json. A seed used to choose or tune anything is not
a fair exam; the record says which seeds were.
"""
import argparse
import hashlib
import json
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "verification"), str(ROOT / "firmware/tools")]
import asm  # noqa: E402
from classifier import channel, generate, repeated, steady_uart, traces  # noqa: E402

CODES = {0: None, 0x02: "uart", 0x04: "can", 0x05: "i2c", 0x06: "spi", 0x80: "ws2812", 0xC0: "unknown"}
NS = 20
SETTLE = 20_000     # cycles after the last change in which an answer still counts
PROGRAMS = ("edge_capture", "classifier_measure", "classifier_decide")


PAUSE = 1_100_000   # cycles; listen.asm starts over after about 850,000 quiet ones
LISTEN = {0: None, 2: "uart", 3: "ws2812", 4: "can", 5: "i2c", 6: "spi", 7: "unknown"}

REPEATED = {"repeated_can": repeated.can, "repeated_leds": repeated.leds}

def images(listen=False):
    show = asm.assemble_text((ROOT / "firmware/asm/classifier/show.asm").read_text(), "show").words
    if listen:
        show = [int(x, 16) for x in (ROOT / "firmware/build/classifier_listen.hex").read_text().split()]
    return [show, *([int(x, 16) for x in (ROOT / f"firmware/build/{n}.hex").read_text().split()] for n in PROGRAMS)]


def build(out):
    request = json.loads((ROOT / "verification/request-firmware-classifier.json").read_text())
    sources = [os.path.normpath(ROOT / "verification" / s) for s in request["sources"]]
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "8", "-O3", "-Wno-fatal", "-Wno-lint", "--no-timing",
           "-DFUNCTIONAL=1", "--timescale", "1ns/1ps", "--prefix", "Vchip", "--top-module", request["hdl_toplevel"],
           "-CFLAGS", "-O3", "-Mdir", str(out / "obj"), *sources, str(HERE / "exam.cpp"), "-o", "exam"]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return out / "obj/exam"


def signal(job):
    """(line for exam.cpp, facts) of one signal; pins change on whole cycles from a random phase."""
    seed, kind, i = job
    rng = random.Random(f"{seed}/{kind}/{i}")
    if kind in steady_uart.PAYLOADS or kind in REPEATED:
        raw = REPEATED[kind](rng) if kind in REPEATED else steady_uart.steady(rng, kind)
        tr = channel.finish(raw, rng, generate.impairments(generate.TEST, raw), f"{kind}-{i}", generate.GENERATOR)
    else:
        tr = generate.one(generate.TEST, kind, rng, generate.source_for(generate.TEST, kind, i), i)
    level = sum(w.initial << k for k, w in enumerate(tr.wires))
    first, events, start = level, [], random.Random(f"phase/{seed}/{kind}/{i}").randrange(3)
    changes = sorted((int(t // NS), k, v) for k, w in enumerate(tr.wires) for t, v in w.edges)
    zero = changes[0][0] if changes else 0
    for t, k, v in changes:
        level = level & ~(1 << k) | v << k
        t += start - zero
        if events and events[-1][0] == t:
            events[-1] = (t, level)
        else:
            events.append((t, level))
    line = f"{kind}/{i} {SETTLE} {first} {len(events)} " + " ".join(f"{t} {v}" for t, v in events)
    return line, {"id": f"{kind}/{i}", "label": tr.label, "bit_ns": tr.bit_time_ns, "changes": len(events), "start": start,
                  "last": events[-1][0] if events else 0}


def summary(rows):
    known = [r for r in rows if r["label"] in traces.KNOWN]
    named = [r for r in rows if r["answer"] in traces.KNOWN]
    right = [r for r in named if r["answer"] == r["label"]]
    wrong = [r for r in named if r["answer"] != r["label"]]

    def wilson(k, n, z=1.96):
        p = k / n
        mid, half = p + z * z / 2 / n, z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n)
        return [round(100 * (mid + s * half) / (1 + z * z / n), 2) for s in (-1, 1)]

    def spread(v):
        v = sorted(v)
        return {"median": round(statistics.median(v), 1), "p90": round(v[int(0.9 * len(v))], 1)} if v else None

    out = {"signals": len(rows), "of_the_five_protocols": len(known),
           "named_correctly_pct": round(100 * len(right) / len(known), 2), "named_correctly_ci95": wilson(len(right), len(known)),
           "wrong_name_pct_of_all": round(100 * len(wrong) / len(rows), 2), "wrong_name_ci95": wilson(len(wrong), len(rows)),
           "time_to_name_us": spread([r["us"] for r in right]), "time_to_name_bits": spread([r["us"] * 1000 / r["bit_ns"] for r in right if r["bit_ns"]]),
           "wrong": [[r["id"], r["label"], r["answer"]] for r in wrong], "protocols": {}}
    for k in sorted({r["id"].split("/")[0] for r in known}):
        q, ok = [r for r in known if r["id"].split("/")[0] == k], [r for r in right if r["id"].split("/")[0] == k]
        out["protocols"][k] = {"signals": len(q), "named_correctly_pct": round(100 * len(ok) / len(q), 1), "wrong_names": sum(r["id"].split("/")[0] == k for r in wrong), "time_to_name_us": spread([r["us"] for r in ok])}
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("seed")
    p.add_argument("--out", type=Path)
    p.add_argument("--scale", type=int, default=1)
    p.add_argument("--listen", action="store_true", help="one load, no reset: every signal follows another after a pause (listen.asm)")
    p.add_argument("--steady", action="store_true", help="UART messages without long pauses instead of the test mixture")
    p.add_argument("--repeated", action="store_true", help="CAN and WS2812 devices that repeat themselves instead of the test mixture")
    a = p.parse_args()
    out = a.out or Path(tempfile.mkdtemp())
    out.mkdir(parents=True, exist_ok=True)
    engines = images(a.listen)
    (out / "images.txt").write_text("".join(" ".join(f"{w:04X}" for w in e) + "\n" for e in engines))
    exam = build(out)
    mixture = dict.fromkeys(steady_uart.PAYLOADS, 400) if a.steady else dict.fromkeys(REPEATED, 600) if a.repeated else generate.COMPOSITION[generate.TEST]
    jobs = [(a.seed, k, i) for k, c in mixture.items() for i in range(c * a.scale)]
    workers = max(1, (os.cpu_count() or 4) - 2)
    with ProcessPoolExecutor(workers) as pool:
        made = list(pool.map(signal, jobs, chunksize=16))
    digest = hashlib.sha256("\n".join(line for line, _ in made).encode()).hexdigest()
    # longest signals first, dealt out evenly; with --listen in random order
    order = sorted(made, key=lambda m: -m[1]["last"])
    if a.listen:
        random.Random(f"order/{a.seed}").shuffle(order)
    shards = [order[i::workers * 4] for i in range(workers * 4)]

    def play(shard):
        text = "\n".join(line for line, _ in shard) + "\n"
        return subprocess.run([str(exam), str(out / "images.txt"), *([str(PAUSE)] if a.listen else [])], input=text, capture_output=True, text=True, check=True).stdout.split("\n")

    answers = {}
    with ThreadPoolExecutor(workers) as pool:
        for lines in pool.map(play, shards):
            for line in filter(None, lines):
                name, code, cycle = line.split()
                answers[name] = ((LISTEN if a.listen else CODES)[int(code)], int(cycle))
    rows = []
    for _, f in made:
        answer, cycle = answers[f["id"]]
        rows.append({**f, "answer": answer, "us": round((cycle - f["start"]) * NS / 1000, 2) if answer else None})
    (out / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    s = {"seed": a.seed, "listen": a.listen, "steady": a.steady, "repeated": a.repeated, "signals_sha256": digest, "images_sha256": hashlib.sha256((out / "images.txt").read_bytes()).hexdigest(), **summary(rows)}
    (out / "summary.json").write_text(json.dumps(s, indent=1) + "\n")
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
