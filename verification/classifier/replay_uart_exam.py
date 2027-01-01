#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""RTL Verilator harness, 256-phase handoff-race sweep, and graded exam for
Engine 0 zero-loss UART replay (`firmware/build/classifier_replay.hex`).

Engines 1..3 run unmodified (`edge_capture.hex`, `classifier_measure.hex`,
`classifier_decide.hex`). Every simulated cycle checks `uio_oe == 0` and
`uio_out == 0` at the chip pins.

The monitor keeps the status (`uo_out[7:5]`) of both nibble strobes of every
byte. `grade()` checks each UART byte against the sent data and accepts `LOST`
only with exactly one complete reason byte strobed under LOST status.

Usage:
    python3 verification/classifier/replay_uart_exam.py --selfcheck
    python3 verification/classifier/replay_uart_exam.py --sweep-handoff [--out FILE.json]
    python3 verification/classifier/replay_uart_exam.py --seed SEED [--count 400] [--out DIR]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "verification"), str(ROOT / "firmware/tools")]

import asm  # noqa: E402
from classifier import channel, generate, independent_source, steady_uart, traces  # noqa: E402

NS = 20
SETTLE_DEFAULT = 240_000
IMAGE_NAMES = (
    "classifier_replay",
    "edge_capture",
    "classifier_measure",
    "classifier_decide",
)
UO_PROTO = {
    0: None,
    1: "lost",
    2: "uart",
    3: "ws2812",
    4: "can",
    5: "i2c",
    6: "spi",
    7: "unknown",
}

LOST, UART = 1, 2
LOST_REASONS = (0x01, 0x02, 0x03, 0x04)

SIM_CPP = r"""
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#include "Vchip.h"
#include "verilated.h"

double sc_time_stamp() { return 0; }

static Vchip *d;
static bool uio_bad = false;

static inline void tick() {
  d->clk = 1;
  d->eval();
  if (d->uio_oe != 0 || d->uio_out != 0) uio_bad = true;
  d->clk = 0;
  d->eval();
  if (d->uio_oe != 0 || d->uio_out != 0) uio_bad = true;
}

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  std::vector<std::vector<int>> image;
  std::ifstream f(argv[1]);
  for (std::string line; std::getline(f, line);) {
    std::istringstream s(line);
    std::vector<int> w;
    int x;
    while (s >> std::hex >> x) w.push_back(x);
    if (!w.empty()) image.push_back(w);
  }
  if (image.size() != 4) {
    std::fprintf(stderr, "expected 4 engine images, got %zu\n", image.size());
    return 2;
  }

  d = new Vchip;
  d->clk = 0;

  // Input format per line:
  //   id warmup settle first_level n t1 l1 t2 l2 ...
  // Output format per line:
  //   id final_code uio_bad t_name t_first t_last half_byte n_bytes b0 s0 b1 s1 ...
  // sK = status of the low-nibble strobe * 8 + status of the high-nibble strobe.
  // half_byte = 1 if a low nibble was strobed without its high nibble.
  std::string id;
  long warmup, settle;
  int first_level, n;
  while (std::cin >> id >> warmup >> settle >> first_level >> n) {
    std::vector<std::pair<long, int>> ev(n);
    for (auto &e : ev) std::cin >> e.first >> e.second;

    uio_bad = false;
    d->ena = 1;
    d->uio_in = 0;
    d->ui_in = 0x80;
    d->rst_n = 0;
    d->eval();
    for (int i = 0; i < 3; i++) tick();
    d->rst_n = 1;
    tick();

    for (size_t e = 0; e < 4; e++) {
      for (int w : image[e]) {
        for (int b = 15; b >= 0; b--) {
          d->ui_in = 0x80 | (int(e) << 2) | ((w >> b) & 1);
          tick();
        }
      }
    }

    uio_bad = false;
    d->ui_in = 0;
    d->uio_in = (first_level & 0x0F) << 4;
    for (long i = 0; i < warmup; i++) tick();
    if (d->uo_out != 0) {
      std::fprintf(stderr, "%s: non-zero uo_out 0x%02x during warmup\n", id.c_str(), d->uo_out);
      return 1;
    }

    long last_ev = n ? ev.back().first : 0;
    long end = last_ev + settle;
    int k = 0;
    int prev_uo = 0;
    int prev_code = 0;
    int nib_idx = 0;
    int low_nib = 0;
    int low_code = 0;
    long t_name = -1;
    long t_first = -1;
    long t_last = -1;
    int final_code = 0;
    long idle_after_ev = 0;
    bool has_lost_byte = false;
    std::vector<int> out_bytes;
    std::vector<int> out_status;

    for (long t = 0; t < end; t++) {
      while (k < n && ev[k].first <= t) {
        d->uio_in = (ev[k].second & 0x0F) << 4;
        k++;
      }
      tick();
      int uo = d->uo_out & 0xFF;
      int code = (uo >> 5) & 7;
      if (code != prev_code) {
        idle_after_ev = 0;
        prev_code = code;
      }
      if (code != 0 && t_name < 0) {
        t_name = t;
      }
      if (code != 0) {
        final_code = code;
      }
      bool strobe_rise = ((uo & 0x10) != 0) && ((prev_uo & 0x10) == 0);
      prev_uo = uo;
      if (strobe_rise) {
        int nib = uo & 0x0F;
        if (nib_idx == 0) {
          low_nib = nib;
          low_code = code;
          nib_idx = 1;
        } else {
          int byte_val = ((nib & 0x0F) << 4) | (low_nib & 0x0F);
          out_bytes.push_back(byte_val);
          out_status.push_back(low_code * 8 + code);
          if (code == 1) has_lost_byte = true;
          nib_idx = 0;
          if (t_first < 0) t_first = t;
          t_last = t;
        }
        idle_after_ev = 0;
      } else if (t > last_ev && final_code != 0) {
        idle_after_ev++;
        // Non-UART codes (3..7) and LOST (1 after its 1 reason byte) HALT immediately.
        if (final_code >= 3 && idle_after_ev > 64) break;
        if (final_code == 1 && has_lost_byte && idle_after_ev > 64) break;
      }
    }

    std::printf("%s %d %d %ld %ld %ld %d %zu",
                id.c_str(), final_code, uio_bad ? 1 : 0,
                t_name, t_first, t_last, nib_idx, out_bytes.size());
    for (size_t i = 0; i < out_bytes.size(); i++)
      std::printf(" %d %d", out_bytes[i], out_status[i]);
    std::printf("\n");
    std::fflush(stdout);
  }
  delete d;
  return 0;
}
"""


def load_engine_images() -> list[list[int]]:
    build_dir = ROOT / "firmware/build"
    return [
        [int(x, 16) for x in (build_dir / f"{name}.hex").read_text().split()]
        for name in IMAGE_NAMES
    ]


def write_images_file(path: Path, images: list[list[int]] | None = None) -> str:
    imgs = images if images is not None else load_engine_images()
    text = "".join(" ".join(f"{w:04X}" for w in eng) + "\n" for eng in imgs)
    path.write_text(text)
    return hashlib.sha256(text.encode()).hexdigest()


def build_sim(work_dir: Path) -> Path:
    request = json.loads((ROOT / "verification/request-firmware-classifier.json").read_text())
    sources = [os.path.normpath(ROOT / "verification" / s) for s in request["sources"]]
    cpp_path = work_dir / "replay_sim.cpp"
    cpp_path.write_text(SIM_CPP)
    obj_dir = work_dir / "obj"
    cmd = [
        "verilator", "--cc", "--exe", "--build", "-j", "8", "-O3",
        "-Wno-fatal", "-Wno-lint", "--no-timing",
        "-DFUNCTIONAL=1", "--timescale", "1ns/1ps",
        "--prefix", "Vchip", "--top-module", request["hdl_toplevel"],
        "-CFLAGS", "-O3", "-Mdir", str(obj_dir),
        *sources, str(cpp_path), "-o", "replay_sim",
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return obj_dir / "replay_sim"


def trace_to_sim_events(tr: traces.Trace, start_offset: int = 0) -> tuple[int, list[tuple[int, int]]]:
    """Convert a 4-wire Trace to causal 50 MHz cycle transitions `(cyc, level4)`."""
    raw_ev: list[tuple[int, int, int, int]] = []
    seq = 0
    for wk, wire in enumerate(tr.wires):
        for t_ns, lv in wire.edges:
            raw_ev.append((int(t_ns), seq, wk, int(lv)))
            seq += 1
    raw_ev.sort(key=lambda x: (x[0], x[1]))

    level = sum((1 << wk) for wk, wire in enumerate(tr.wires) if wire.initial)
    first_level = level
    if not raw_ev:
        return first_level, []

    zero_cyc = raw_ev[0][0] // NS
    events: list[tuple[int, int]] = []
    idx = 0
    n = len(raw_ev)
    while idx < n:
        c = raw_ev[idx][0] // NS
        while idx < n and (raw_ev[idx][0] // NS) == c:
            _, _, wk, lv = raw_ev[idx]
            if lv:
                level |= (1 << wk)
            else:
                level &= ~(1 << wk)
            idx += 1
        t_rel = (c - zero_cyc) + start_offset
        if t_rel < 0:
            t_rel = 0
        if events and events[-1][0] == t_rel:
            events[-1] = (t_rel, level)
        else:
            events.append((t_rel, level))
    return first_level, events


def format_sim_line(
    sig_id: str,
    first_level: int,
    events: list[tuple[int, int]],
    *,
    warmup: int = 200,
    settle: int = SETTLE_DEFAULT,
) -> str:
    ev_str = " ".join(f"{t} {lv}" for t, lv in events)
    return f"{sig_id} {warmup} {settle} {first_level} {len(events)}" + (f" {ev_str}" if ev_str else "")


def parse_sim_output(stdout: str) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        sig_id = parts[0]
        final_code = int(parts[1])
        uio_bad = bool(int(parts[2]))
        t_name = int(parts[3])
        t_first = int(parts[4])
        t_last = int(parts[5])
        half_byte = bool(int(parts[6]))
        n_bytes = int(parts[7])
        pairs = [int(x) for x in parts[8:]]
        if len(pairs) != 2 * n_bytes:
            raise ValueError(f"{sig_id}: expected {n_bytes} bytes with status, got {len(pairs)} fields")
        results[sig_id] = {
            "id": sig_id,
            "code": final_code,
            "protocol": UO_PROTO.get(final_code),
            "uio_bad": uio_bad,
            "t_name": t_name,
            "t_first": t_first,
            "t_last": t_last,
            "bytes": pairs[0::2],
            "status": [(x >> 3, x & 7) for x in pairs[1::2]],
            "half_byte": half_byte,
        }
    return results


def grade(r: dict, sent: list[int] | None) -> tuple[str, int | None]:
    """(outcome, loss reason) of one run: "exact", "lost", "other" or "wrong".

    exact: every sent byte, in order, under UART status, and nothing else.
    lost:  an exact prefix of the sent bytes under UART status, then exactly one
           known reason byte with both strobes under LOST status.
    other: another verdict or none, with no byte strobed at all.
    wrong: anything else, including LOST without a reason, a byte whose two
           strobes have different status, and a half byte.
    `sent` is None for a signal that carries no 8N1 bytes."""
    data, status = r["bytes"], r["status"]
    if r["half_byte"] or len(status) != len(data):
        return "wrong", None
    n_uart = next((i for i, st in enumerate(status) if st != (UART, UART)), len(status))
    uart, rest = data[:n_uart], data[n_uart:]
    if uart != (sent or [])[: len(uart)]:
        return "wrong", None
    if r["code"] == UART:
        return ("exact" if not rest and uart == sent else "wrong"), None
    if r["code"] == LOST:
        if len(rest) == 1 and status[n_uart] == (LOST, LOST) and rest[0] in LOST_REASONS:
            return "lost", rest[0]
        return "wrong", None
    return ("other" if not data else "wrong"), None


def run_sim_lines(sim_bin: Path, images_file: Path, lines: list[str], workers: int = 1) -> dict[str, dict]:
    if not lines:
        return {}
    if workers <= 1 or len(lines) < 8:
        proc = subprocess.run(
            [str(sim_bin), str(images_file)],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            check=True,
        )
        return parse_sim_output(proc.stdout)

    shards = [lines[i::workers] for i in range(workers)]

    def _play(shard: list[str]) -> dict[str, dict]:
        if not shard:
            return {}
        proc = subprocess.run(
            [str(sim_bin), str(images_file)],
            input="\n".join(shard) + "\n",
            capture_output=True,
            text=True,
            check=True,
        )
        return parse_sim_output(proc.stdout)

    merged: dict[str, dict] = {}
    with ThreadPoolExecutor(workers) as pool:
        for part in pool.map(_play, shards):
            merged.update(part)
    return merged


def raw_ground_truth_bytes(raw: channel.RawTraffic) -> list[int] | None:
    """Decode ground-truth 8N1/8N2 bytes from clean transmitter wire 0; None for DMX512 break."""
    init, edges = raw.wires[0]
    bit_ns = raw.bit_time_ns

    def level_at(t_ns: float) -> int:
        lv = init
        for te, val in edges:
            if te <= t_ns:
                lv = val
            else:
                break
        return lv

    out: list[int] = []
    t_guard = -1.0
    for te, lv in edges:
        if lv == 0 and te >= t_guard:
            b = sum((1 << k) for k in range(8) if level_at(te + (1.5 + k) * bit_ns))
            if level_at(te + 9.5 * bit_ns) != 1:
                return None
            out.append(b)
            t_guard = te + 9.8 * bit_ns
    return out


def make_uart_trace(
    payload: list[int],
    baud: int,
    *,
    gap_bits: float | list[float] = 1.0,
    wire_idx: int = 0,
    stop_bit_override: dict[int, int] | None = None,
    initial_level: int = 1,
) -> traces.Trace:
    bit_ns = 1e9 / baud
    edges: list[tuple[int, int]] = []
    t = 5000.0
    cur = initial_level
    for bi, byte_val in enumerate(payload):
        stop_lv = 1 if (stop_bit_override is None or bi not in stop_bit_override) else stop_bit_override[bi]
        bits = [0] + [(byte_val >> j) & 1 for j in range(8)] + [stop_lv]
        for bit in bits:
            if bit != cur:
                edges.append((int(round(t)), bit))
                cur = bit
            t += bit_ns
        g = gap_bits[bi % len(gap_bits)] if isinstance(gap_bits, list) else gap_bits
        if g > 0:
            if cur != 1:
                edges.append((int(round(t)), 1))
                cur = 1
            t += g * bit_ns
    wires = []
    for wk in range(4):
        if wk == wire_idx:
            wires.append(traces.Wire(initial_level, tuple(edges)))
        else:
            wires.append(traces.Wire(1, ()))
    return traces.Trace("u", "uart", tuple(wires), int(round(t + 20_000)), bit_time_ns=bit_ns)


def settle_cycles_for_baud(bit_ns: float) -> int:
    bit_cyc = int(math.ceil(bit_ns / NS))
    return max(SETTLE_DEFAULT, 36 * bit_cyc + 180_000)


def wilson_ci95(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    mid = p + (z * z) / (2 * n)
    half = z * math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))
    denom = 1 + (z * z) / n
    return [round(100.0 * (mid - half) / denom, 2), round(100.0 * (mid + half) / denom, 2)]


def spread(vals: list[float]) -> dict[str, float] | None:
    if not vals:
        return None
    s = sorted(vals)
    return {
        "min": round(s[0], 2),
        "median": round(statistics.median(s), 2),
        "p90": round(s[min(len(s) - 1, int(0.9 * len(s)))], 2),
        "max": round(s[-1], 2),
    }


def run_handoff_sweep(sim_bin: Path, images_file: Path) -> dict:
    """Condition 2: 256 start phases x 1-clock-step edge injection across the handoff window."""
    # 6-byte UART preamble at 460,800 baud (26 edges -> Engine 3 decides UART at look 22, after byte #5 ends,
    # so the line is idle when Engine 0 executes `ht_quiet` / `WCTL BUF_CFG, 0x01`).
    baud = 460800
    preamble_used = [0x3C, 0x3C, 0x3C, 0x3C, 0x3E, 0xAE]
    preamble_gaps = [1.0, 1.0, 1.0, 38.0, 38.0, 1.0]
    extra_byte = 0x95

    p1_tr = make_uart_trace(preamble_used, baud, gap_bits=preamble_gaps)
    flv, p1_ev = trace_to_sim_events(p1_tr)
    t_after_p1 = p1_ev[-1][0]

    byte_extra_tr = make_uart_trace([extra_byte], baud, gap_bits=1.0)
    _, byte3_rel = trace_to_sim_events(byte_extra_tr)

    # Probe with a 3-clock pulse (guaranteed captured by edge_capture's 3-cycle poll, yet short enough to
    # return to idle before ht_quiet's second `IN R1, UIO_IN` 7 cycles after `IN R0, UIO_IN`) at 1-clock steps.
    workers = max(1, min(8, (os.cpu_count() or 4)))
    probe_lines = []
    for dt in range(4, 24000, 2):
        t_g = t_after_p1 + dt
        merged = list(p1_ev) + [(t_g, flv ^ 0x01), (t_g + 3, flv)]
        probe_lines.append(format_sim_line(f"pr_{dt}", flv, merged, warmup=200, settle=140_000))

    probe_res = run_sim_lines(sim_bin, images_file, probe_lines, workers=workers)
    race_dts = sorted(
        int(k.split("_")[1])
        for k, r in probe_res.items()
        if r["code"] == 1 and r["bytes"] == [0x02]
    )
    if not race_dts:
        raise RuntimeError("Could not locate handoff window with 3-cycle glitch probe; check preamble timing")

    center_dt = race_dts[len(race_dts) // 2]
    win_lo = max(4, min(race_dts) - 24)
    win_hi = max(race_dts) + 24

    # Full 256-phase x 1-clock sweep across [win_lo .. win_hi] for BOTH:
    #   Mode A: live incoming UART byte (`extra_byte = 0x95`) whose start bit lands at every 1-clock offset
    #   Mode B: 3-clock narrow glitch pulse (`1 -> 0 -> 1`) landing at every 1-clock offset
    sweep_lines: list[str] = []
    expected_live = preamble_used + [extra_byte]
    expected_glitch = preamble_used

    for phase in range(256):
        warmup = 200 + phase
        for dt in range(win_lo, win_hi + 1):
            t_inj = t_after_p1 + dt
            # Mode A: live UART byte starting at t_inj
            ev_live = list(p1_ev) + [(t_inj + tc, lv) for tc, lv in byte3_rel]
            sweep_lines.append(format_sim_line(f"L_{phase}_{dt}", flv, ev_live, warmup=warmup, settle=140_000))
            # Mode B: 3-cycle glitch pulse starting at t_inj (returns to idle in 3 cycles)
            ev_gl = list(p1_ev) + [(t_inj, flv ^ 0x01), (t_inj + 3, flv)]
            sweep_lines.append(format_sim_line(f"G_{phase}_{dt}", flv, ev_gl, warmup=warmup, settle=140_000))

    res = run_sim_lines(sim_bin, images_file, sweep_lines, workers=workers)

    counts = {
        "live_total": 0,
        "live_exact_ok": 0,
        "live_lost_race_0x02": 0,
        "live_other_lost": 0,
        "live_silent_wrong": 0,
        "glitch_total": 0,
        "glitch_exact_ok": 0,
        "glitch_lost_race_0x02": 0,
        "glitch_other_lost": 0,
        "glitch_silent_wrong": 0,
        "uio_violations": 0,
    }
    failures: list[dict] = []

    for key, r in res.items():
        if r["uio_bad"]:
            counts["uio_violations"] += 1
        is_live = key.startswith("L_")
        exp = expected_live if is_live else expected_glitch
        prefix = "live" if is_live else "glitch"
        counts[f"{prefix}_total"] += 1
        outcome, _ = grade(r, exp)
        if outcome == "exact":
            counts[f"{prefix}_exact_ok"] += 1
        elif outcome == "lost" and r["bytes"] == [0x02]:
            counts[f"{prefix}_lost_race_0x02"] += 1
        elif outcome == "lost":
            counts[f"{prefix}_other_lost"] += 1
        else:
            counts[f"{prefix}_silent_wrong"] += 1
            if len(failures) < 10:
                failures.append({"id": key, "got": r, "expected": exp})

    return {
        "preamble": preamble_used,
        "extra_byte": extra_byte,
        "baud": baud,
        "phases_swept": 256,
        "dt_window_cycles_after_preamble": [win_lo, win_hi],
        "window_width_cycles": win_hi - win_lo + 1,
        "total_runs": len(sweep_lines),
        "probe_race_center_dt": center_dt,
        "counts": counts,
        "failures": failures,
    }


def strobe_program(strobes: list[tuple[int, int]], final: int) -> list[int]:
    """Engine 0 image that strobes the given (status, nibble) pairs, then shows `final` and halts."""
    # Wait first: the pins still show the load status when the engines start.
    src = ["LDI R1, 0xFF", "WCTL PIN_UO_MASK, R1", "LDI R0, 200", "LDI R2, 1", "wait: SUB R0, R2", "BNZ wait"]
    for status, nib in strobes:
        base = (status << 5) | nib
        for v in (base, base | 0x10, base):
            src += [f"LDI R1, 0x{v:02X}", "OUT UO_OUT, R1"]
    src += [f"LDI R1, 0x{final << 5:02X}", "OUT UO_OUT, R1", "HALT"]
    return asm.assemble_text("\n".join(src) + "\n").words


def run_grader_controls(sim_bin: Path) -> dict:
    """Show on the RTL that the monitor and `grade()` reject faulty reports and accept a sound one."""
    def byte(status: int, value: int) -> list[tuple[int, int]]:
        return [(status, value & 0xF), (status, value >> 4)]

    sent = [0x17, 0x3C]
    good, wrong = byte(UART, 0x17), byte(UART, 0x02)
    why = byte(LOST, 0x03)
    cases = {
        "exact": (good + byte(UART, 0x3C), UART, "exact"),
        "prefix_then_reason": (good + why, LOST, "lost"),
        "wrong_byte_no_reason": (wrong, LOST, "wrong"),
        "wrong_prefix_then_reason": (byte(UART, 0xFF) + byte(LOST, 0x02), LOST, "wrong"),
        "good_byte_no_reason": (good, LOST, "wrong"),
        "half_reason": (good + why[:1], LOST, "wrong"),
        "two_reasons": (good + why + why, LOST, "wrong"),
        "reason_split_over_two_statuses": (good + [(UART, 3), (LOST, 0)], LOST, "wrong"),
        "unknown_reason": (good + byte(LOST, 0x09), LOST, "wrong"),
        "byte_under_another_verdict": (good, 6, "wrong"),
    }
    idle = asm.assemble_text("HALT\n").words
    out = {}
    for name, (strobes, final, want) in cases.items():
        with tempfile.TemporaryDirectory() as tmp:
            images = Path(tmp) / "images.txt"
            write_images_file(images, [strobe_program(strobes, final), idle, idle, idle])
            line = format_sim_line(name, 0x0F, [], warmup=100, settle=4000)
            r = run_sim_lines(sim_bin, images, [line])[name]
        got = grade(r, sent)[0]
        # The monitor must have seen every strobe with the status the program gave it.
        seen = [st for pair in r["status"] for st in pair]
        intact = (r["code"] == final and len(seen) + r["half_byte"] == len(strobes)
                  and seen == [st for st, _ in strobes][: len(seen)])
        out[name] = {"want": want, "got": got, "bytes": r["bytes"], "status": r["status"],
                     "half_byte": r["half_byte"], "ok": intact and got == want}
    return out


def run_selfcheck(sim_bin: Path, images_file: Path) -> dict:
    """Comprehensive RTL dev check: 120 Condition-3/self-aliasing corners, non-UART forwarding,
    lap/framing negative controls, and 200 dev-seed official traces."""
    lines: list[str] = []
    meta: dict[str, dict] = {}

    # 1. All 120 Condition-3 & self-aliasing corners across 10 bauds (including 1200/2400 16-bit CYC wrap!).
    # Each Condition-3 prefix has >= 36 edges (covering 100% of uart_solve's MAX_CLEAN=36 window with no 1T pulse),
    # followed by trailing frames with varied inter-frame gaps so unmodified Engines 2 & 3 classify UART.
    bauds = [1200, 2400, 9600, 19200, 38400, 57600, 115200, 230400, 312500, 460800]
    tail = [0x3E, 0xAE, 0x4C, 0x89, 0x70, 0xEF, 0xE9, 0x4B]
    tail_gaps = [38.0, 2.0, 5.0, 35.0, 1.0, 4.0, 30.0, 2.0]
    c3_ok = [
        ([0x33] * 5 + tail, [1.0] * 4 + [38.0] + tail_gaps),
        ([0x66] * 5 + tail, [0.0] * 4 + [38.0] + tail_gaps),
        ([0x3C] * 6 + tail, [1.0] * 5 + [38.0] + tail_gaps),
        ([0x9C] * 6 + tail, [0.0, 2.0, 0.0, 2.0, 0.0, 38.0] + tail_gaps),
        ([0x0C, 0x3C, 0x8C, 0x1C] * 2 + tail, [1.0] * 7 + [38.0] + tail_gaps),
        ([0xCC, 0xE6, 0x9C, 0xCE] * 2 + tail, [1.0] * 7 + [38.0] + tail_gaps),
        ([0xF0, 0x80] * 6 + tail, [1.0] * 11 + [38.0] + tail_gaps),
    ]
    c3_unsure = [
        ([0xCC] * 6, 1.0),
        ([0x98] * 6, 0.0),
        ([0xF0] * 12, 0.0),
        ([0x55] * 6, 0.0),
        ([0x9C] * 6, 1.0),
    ]
    for bi, baud in enumerate(bauds):
        bit_ns = 1e9 / baud
        settle = settle_cycles_for_baud(bit_ns)
        for ci, (payload, gap) in enumerate(c3_ok):
            tr = make_uart_trace(payload, baud, gap_bits=gap, wire_idx=ci % 4)
            flv, ev = trace_to_sim_events(tr, start_offset=10)
            sid = f"c3ok_{baud}_{ci}"
            lines.append(format_sim_line(sid, flv, ev, settle=settle))
            meta[sid] = {"kind": "c3_ok", "baud": baud, "expected": payload}
        for ui, (payload, gap) in enumerate(c3_unsure):
            tr = make_uart_trace(payload, baud, gap_bits=gap, wire_idx=ui % 4)
            flv, ev = trace_to_sim_events(tr, start_offset=10)
            sid = f"c3un_{baud}_{ui}"
            lines.append(format_sim_line(sid, flv, ev, settle=settle))
            meta[sid] = {"kind": "c3_unsure", "baud": baud, "gt": payload}

    # 2. Non-UART forwarding (CAN -> 4, I2C -> 5, SPI -> 6, WS2812 -> 3; if upstream classifier calls a CAN trace unknown=7, bytes must still be [])
    for proto, want_codes in (("can", (4, 7)), ("i2c", (5,)), ("spi", (6,)), ("ws2812", (3,))):
        for k in (1, 3, 4):
            tr = generate.one(generate.TEST, proto, random.Random(f"dev-nu/{proto}/{k}"), generate.GENERATOR, k)
            flv, ev = trace_to_sim_events(tr, start_offset=5)
            sid = f"nu_{proto}_{k}"
            lines.append(format_sim_line(sid, flv, ev, settle=140_000))
            meta[sid] = {"kind": "non_uart", "proto": proto, "want_codes": want_codes}

    # 3. Buffer lap test (UART preamble classified as UART + fast 0x55 burst -> exact prefix + LOST 0x01)
    lap_payload = [0x3C] * 10 + tail + [0x55] * 60
    lap_tr = make_uart_trace(
        lap_payload,
        460800,
        gap_bits=[1.0] * 9 + [38.0] + tail_gaps + [1.0] * 60,
    )
    flv, ev = trace_to_sim_events(lap_tr, start_offset=5)
    lines.append(format_sim_line("neg_lap", flv, ev, settle=180_000))
    meta["neg_lap"] = {"kind": "neg_lap", "gt": lap_payload}

    # 4. Bad stop bit (stop=0 on byte #12 after UART classification -> LOST 0x03) and non-idle start (initial=0 -> LOST 0x03)
    bad_stop_tr = make_uart_trace(
        [0x3C] * 10 + tail,
        115200,
        gap_bits=[1.0] * 9 + [38.0] + tail_gaps,
        stop_bit_override={12: 0},
    )
    flv, ev = trace_to_sim_events(bad_stop_tr, start_offset=5)
    lines.append(format_sim_line("neg_stop", flv, ev, settle=180_000))
    meta["neg_stop"] = {"kind": "neg_frame", "gt": [0x3C] * 10 + tail}

    non_idle_tr = make_uart_trace([0x41, 0x42, 0x43, 0x44], 115200, gap_bits=1.0, initial_level=0)
    # Force first edge to be rising 0->1 on wire 0 so classifier still sees UART-rate pulses or Engine 0 rejects rising start!
    flv, ev = trace_to_sim_events(non_idle_tr, start_offset=5)
    lines.append(format_sim_line("neg_nonidle", 0x0E, [(5, 0x0F)] + [(t + 200, lv) for t, lv in ev], settle=80_000))
    meta["neg_nonidle"] = {"kind": "neg_nonidle", "gt": [0x41, 0x42, 0x43, 0x44]}

    # 4b. Directed 11-cycle write-window sweep at 16-bit CYC rollover (0xFFFF -> 0x0000) + >256-edge boundary:
    # Sweep warmup across 32 1-clock steps so the final buffered edge of a 46-byte (>256-edge) 115,200-baud gapless
    # message crosses 0xFFFF -> 0x0000 at every alignment relative to edge_capture's 11-cycle record loop,
    # both ending at true idle and followed by an extra byte after a pause.
    roll_base = list(b"The quick brown fox jumps over 42 lazy dogs!!?")  # 46 bytes (>256 edges), gapless
    tr_roll_idle = make_uart_trace(roll_base, 115200, gap_bits=0.0, wire_idx=1)
    flv_ri, ev_ri = trace_to_sim_events(tr_roll_idle, start_offset=10)
    assert len(ev_ri) > 256
    base_warm = 200 + ((65536 - ((80820 + ev_ri[-1][0]) & 0xFFFF)) & 0xFF)
    for step in range(32):
        sid_i = f"roll_idle_{step}"
        lines.append(format_sim_line(sid_i, flv_ri, ev_ri, warmup=base_warm + step, settle=settle_cycles_for_baud(tr_roll_idle.bit_time_ns)))
        meta[sid_i] = {"kind": "rollover", "gt": roll_base}
        tr_roll_next = make_uart_trace(roll_base + [0x5A], 115200, gap_bits=[0.0] * 45 + [12.0, 0.0], wire_idx=2)
        flv_rn, ev_rn = trace_to_sim_events(tr_roll_next, start_offset=10)
        sid_n = f"roll_next_{step}"
        lines.append(format_sim_line(sid_n, flv_rn, ev_rn, warmup=base_warm + step, settle=settle_cycles_for_baud(tr_roll_next.bit_time_ns)))
        meta[sid_n] = {"kind": "rollover", "gt": roll_base + [0x5A]}

    # 4c. Multi-ring-wrap (> 2 * 512 edges, 180 ASCII bytes) across 9,600 .. 230,400 baud:
    wrap_rng = random.Random(92011)
    wrap_payload = [wrap_rng.randrange(32, 127) for _ in range(180)]
    for wi, wbaud in enumerate((9600, 38400, 115200, 230400)):
        tr_wrap = make_uart_trace(wrap_payload, wbaud, gap_bits=1.0, wire_idx=wi % 4)
        flv_w, ev_w = trace_to_sim_events(tr_wrap, start_offset=5 + wi)
        assert len(ev_w) > 2 * 512
        sid_w = f"ring_wrap_{wbaud}"
        lines.append(format_sim_line(sid_w, flv_w, ev_w, settle=settle_cycles_for_baud(tr_wrap.bit_time_ns)))
        meta[sid_w] = {"kind": "ring_wrap", "gt": wrap_payload, "baud": wbaud}

    # 5. 200 dev-seed uncut 8N1/8N2 traces from generate.TEST + independent_source
    dev_rng = random.Random("dev-only-selfcheck-20261228")
    n_dev = 0
    while n_dev < 200:
        sub_rng = random.Random(dev_rng.getrandbits(64))
        src = generate.INDEPENDENT if (n_dev % 5 < 2) else generate.GENERATOR
        raw = (
            independent_source.traffic("uart", sub_rng, generate.TEST)
            if src == generate.INDEPENDENT
            else generate.build(generate.TEST, "uart", sub_rng)
        )
        gt = raw_ground_truth_bytes(raw)
        imp = replace(generate.impairments(generate.TEST, raw), cut_p=0.0)
        tr = channel.finish(raw, sub_rng, imp, f"dev_{n_dev}", src)
        flv, ev = trace_to_sim_events(tr, start_offset=sub_rng.randrange(1, 25))
        settle = settle_cycles_for_baud(raw.bit_time_ns)
        if gt is None:
            sid = f"dev_dmx_{n_dev}"
            lines.append(format_sim_line(sid, flv, ev, settle=settle))
            meta[sid] = {"kind": "dmx"}
            continue
        sid = f"dev_u_{n_dev}"
        lines.append(format_sim_line(sid, flv, ev, settle=settle))
        meta[sid] = {"kind": "dev_uart", "gt": gt, "baud": raw.params.get("baud")}
        n_dev += 1

    workers = max(1, min(8, (os.cpu_count() or 4)))
    res = run_sim_lines(sim_bin, images_file, lines, workers=workers)

    report = {
        "c3_ok_pass": 0,
        "c3_ok_total": 0,
        "c3_unsure_pass": 0,
        "c3_unsure_total": 0,
        "non_uart_pass": 0,
        "non_uart_total": 0,
        "neg_lap_ok": False,
        "neg_stop_ok": False,
        "neg_nonidle_ok": False,
        "rollover_pass": 0,
        "rollover_total": 0,
        "ring_wrap_pass": 0,
        "ring_wrap_total": 0,
        "dmx_rejected": 0,
        "dmx_total": 0,
        "dev_uart_total": 0,
        "dev_uart_recovered": 0,
        "dev_uart_lost": 0,
        "dev_uart_other_proto": 0,
        "dev_uart_wrong_bytes": 0,
        "uio_violations": 0,
        "failures": [],
    }

    for sid, m in meta.items():
        r = res[sid]
        if r["uio_bad"]:
            report["uio_violations"] += 1
        kind = m["kind"]
        outcome, reason = grade(r, m.get("gt", m.get("expected")))
        if kind == "c3_ok":
            report["c3_ok_total"] += 1
            if outcome == "exact" or (outcome == "lost" and r["bytes"] == [0x02]):
                report["c3_ok_pass"] += 1
            else:
                report["failures"].append({"id": sid, "got": r, "meta": m})
        elif kind == "c3_unsure":
            report["c3_unsure_total"] += 1
            # Must NEVER emit silent wrong UART bytes! Either LOST 0x04 or non-UART/unknown if classifier declined UART.
            if outcome in ("lost", "other"):
                report["c3_unsure_pass"] += 1
            else:
                report["failures"].append({"id": sid, "got": r, "meta": m})
        elif kind == "non_uart":
            report["non_uart_total"] += 1
            if outcome == "other" and r["code"] in m["want_codes"]:
                report["non_uart_pass"] += 1
            else:
                report["failures"].append({"id": sid, "got": r, "meta": m})
        elif kind == "neg_lap":
            report["neg_lap_ok"] = outcome == "lost" and reason == 0x01
            if not report["neg_lap_ok"]:
                report["failures"].append({"id": sid, "got": r})
        elif kind == "neg_frame":
            report["neg_stop_ok"] = outcome == "lost" and reason == 0x03
            if not report["neg_stop_ok"]:
                report["failures"].append({"id": sid, "got": r})
        elif kind == "neg_nonidle":
            report["neg_nonidle_ok"] = outcome in ("lost", "other")
            if not report["neg_nonidle_ok"]:
                report["failures"].append({"id": sid, "got": r})
        elif kind == "rollover":
            report["rollover_total"] += 1
            if outcome == "exact":
                report["rollover_pass"] += 1
            else:
                report["failures"].append({"id": sid, "got": r, "gt_len": len(m["gt"])})
        elif kind == "ring_wrap":
            report["ring_wrap_total"] += 1
            if outcome == "exact":
                report["ring_wrap_pass"] += 1
            else:
                report["failures"].append({"id": sid, "got": r, "baud": m["baud"], "gt_len": len(m["gt"])})
        elif kind == "dmx":
            report["dmx_total"] += 1
            if outcome in ("lost", "other"):
                report["dmx_rejected"] += 1
            else:
                report["failures"].append({"id": sid, "got": r})
        elif kind == "dev_uart":
            report["dev_uart_total"] += 1
            if outcome == "exact":
                report["dev_uart_recovered"] += 1
            elif outcome == "lost":
                report["dev_uart_lost"] += 1
            elif outcome == "other":
                report["dev_uart_other_proto"] += 1
            else:
                report["dev_uart_wrong_bytes"] += 1
                report["failures"].append({"id": sid, "got": r, "gt": m["gt"], "baud": m["baud"]})

    return report


def run_graded_exam(
    sim_bin: Path,
    images_file: Path,
    images_sha256: str,
    seed: str,
    count: int,
    out_dir: Path | None,
    *,
    steady_mode: bool = False,
) -> dict:
    """Run the graded zero-loss UART exam on `seed` across `count` uncut 8N1/8N2 traces."""
    lines: list[str] = []
    specs: list[dict] = []

    for i in range(count):
        if steady_mode:
            src = "steady"
            rng = random.Random(f"uart-replay-steady/{seed}/{i}")
            raw = steady_uart.steady(rng)
            gt = raw_ground_truth_bytes(raw)
            assert gt is not None
        else:
            # Deterministic per-index RNG with 60% generate.TEST / 40% independent_source.traffic
            # Retry sub-index only if generate.build produces a non-8N1 DMX512 break frame (tracked separately).
            src = generate.INDEPENDENT if (i % 5 >= 3) else generate.GENERATOR
            attempt = 0
            while True:
                rng = random.Random(f"uart-replay-exam/{seed}/{i}/{attempt}")
                raw = (
                    independent_source.traffic("uart", rng, generate.TEST)
                    if src == generate.INDEPENDENT
                    else generate.build(generate.TEST, "uart", rng)
                )
                gt = raw_ground_truth_bytes(raw)
                if gt is not None:
                    break
                attempt += 1

        imp_rng = random.Random(f"uart-replay-imp/{seed}/{i}")
        imp = replace(generate.impairments(generate.TEST, raw), cut_p=0.0)
        tr = channel.finish(raw, imp_rng, imp, f"uart/{i}", src)

        phase_rng = random.Random(f"uart-replay-phase/{seed}/{i}")
        warmup = 200 + phase_rng.randrange(256)
        start_off = phase_rng.randrange(1, 32)
        flv, ev = trace_to_sim_events(tr, start_offset=start_off)
        settle = settle_cycles_for_baud(raw.bit_time_ns)
        sid = f"uart/{i}"
        lines.append(format_sim_line(sid, flv, ev, warmup=warmup, settle=settle))
        specs.append({
            "id": sid,
            "source": src,
            "baud": raw.params.get("baud"),
            "bit_ns": raw.bit_time_ns,
            "gt_bytes": gt,
            "warmup": warmup,
            "start_offset": start_off,
            "last_edge_cyc": ev[-1][0] if ev else 0,
        })

    signals_sha256 = hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
    workers = max(1, min(8, (os.cpu_count() or 4)))
    sim_res = run_sim_lines(sim_bin, images_file, lines, workers=workers)

    rows: list[dict] = []
    recovered = 0
    lost_count = 0
    non_uart_count = 0
    wrong_count = 0
    uio_violations = 0
    lost_reasons: dict[str, int] = {}
    dt_first_us: list[float] = []
    dt_first_bits: list[float] = []
    dt_last_us: list[float] = []
    dt_last_bits: list[float] = []

    for sp in specs:
        r = sim_res[sp["id"]]
        if r["uio_bad"]:
            uio_violations += 1
        gt = sp["gt_bytes"]
        verdict, reason = grade(r, gt)
        if verdict == "exact":
            outcome = "recovered"
            recovered += 1
            if r["t_name"] >= 0 and r["t_first"] >= 0 and r["t_last"] >= 0:
                f_us = (r["t_first"] - r["t_name"]) * NS / 1000.0
                l_us = (r["t_last"] - r["t_name"]) * NS / 1000.0
                dt_first_us.append(f_us)
                dt_last_us.append(l_us)
                dt_first_bits.append(f_us * 1000.0 / sp["bit_ns"])
                dt_last_bits.append(l_us * 1000.0 / sp["bit_ns"])
        elif verdict == "lost":
            outcome = "lost"
            lost_count += 1
            rk = f"0x{reason:02x}"
            lost_reasons[rk] = lost_reasons.get(rk, 0) + 1
        elif verdict == "other":
            outcome = f"classified_{r['protocol']}"
            non_uart_count += 1
        else:
            outcome = "wrong_bytes"
            wrong_count += 1

        rows.append({
            **sp,
            "code": r["code"],
            "protocol": r["protocol"],
            "outcome": outcome,
            "lost_reason": reason,
            "decoded_bytes": r["bytes"],
            "byte_status": r["status"],
            "half_byte": r["half_byte"],
            "t_name_cyc": r["t_name"],
            "t_first_cyc": r["t_first"],
            "t_last_cyc": r["t_last"],
            "uio_bad": r["uio_bad"],
        })

    summary = {
        "seed": seed,
        "mode": "steady_uart" if steady_mode else "mixture_uart",
        "signals": count,
        "images_sha256": images_sha256,
        "signals_sha256": signals_sha256,
        "uio_violations": uio_violations,
        "full_recovery_count": recovered,
        "full_recovery_pct": round(100.0 * recovered / count, 2) if count else 0.0,
        "full_recovery_ci95": wilson_ci95(recovered, count),
        "silent_wrong_count": wrong_count,
        "silent_wrong_pct": round(100.0 * wrong_count / count, 2) if count else 0.0,
        "silent_wrong_ci95": wilson_ci95(wrong_count, count),
        "lost_count": lost_count,
        "lost_pct": round(100.0 * lost_count / count, 2) if count else 0.0,
        "lost_reasons": lost_reasons,
        "classifier_non_uart_count": non_uart_count,
        "classifier_non_uart_pct": round(100.0 * non_uart_count / count, 2) if count else 0.0,
        "t_name_to_first_byte_us": spread(dt_first_us),
        "t_name_to_first_byte_bits": spread(dt_first_bits),
        "t_name_to_last_byte_us": spread(dt_last_us),
        "t_name_to_last_byte_bits": spread(dt_last_bits),
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        ans_name = "steady_answers.jsonl.gz" if steady_mode else "answers.jsonl.gz"
        sum_name = "steady_summary.json" if steady_mode else "summary.json"
        payload_bytes = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
        with (out_dir / ans_name).open("wb") as raw_f:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz_f:
                gz_f.write(payload_bytes)
        (out_dir / sum_name).write_text(json.dumps(summary, indent=2) + "\n")

    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selfcheck", action="store_true", help="run dev RTL self-check suite")
    ap.add_argument("--sweep-handoff", action="store_true", help="run 256-phase x 1-clock handoff race sweep")
    ap.add_argument("--seed", type=str, help="run graded exam with SEED")
    ap.add_argument("--steady", action="store_true", help="draw exam signals from steady_uart.steady(rng)")
    ap.add_argument("--count", type=int, default=400, help="number of uncut 8N1/8N2 UART signals for --seed")
    ap.add_argument("--out", type=Path, help="output directory (for --seed) or JSON path (for --sweep-handoff)")
    args = ap.parse_args(argv)

    if not (args.selfcheck or args.sweep_handoff or args.seed):
        ap.error("specify at least one of --selfcheck, --sweep-handoff, or --seed")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        images_file = work / "images.txt"
        images_sha = write_images_file(images_file)
        sim_bin = build_sim(work)

        if args.selfcheck:
            rep = run_selfcheck(sim_bin, images_file)
            rep["grader_controls"] = run_grader_controls(sim_bin)
            print(json.dumps(rep, indent=2))
            if (
                rep["uio_violations"] != 0
                or not all(c["ok"] for c in rep["grader_controls"].values())
                or rep["dev_uart_wrong_bytes"] != 0
                or not rep["neg_lap_ok"]
                or not rep["neg_stop_ok"]
                or not rep["neg_nonidle_ok"]
                or rep["non_uart_pass"] != rep["non_uart_total"]
                or rep["rollover_pass"] != rep["rollover_total"]
                or rep["ring_wrap_pass"] != rep["ring_wrap_total"]
                or rep["c3_ok_pass"] != rep["c3_ok_total"]
                or rep["c3_unsure_pass"] != rep["c3_unsure_total"]
            ):
                return 1

        if args.sweep_handoff:
            sw = run_handoff_sweep(sim_bin, images_file)
            if args.out and args.out.suffix == ".json":
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(sw, indent=2) + "\n")
            print(json.dumps(sw, indent=2))
            c = sw["counts"]
            if c["uio_violations"] != 0 or c["live_silent_wrong"] != 0 or c["glitch_silent_wrong"] != 0:
                return 1

        if args.seed:
            out_dir = args.out if (args.out and args.out.suffix != ".json") else None
            ex = run_graded_exam(sim_bin, images_file, images_sha, args.seed, args.count, out_dir, steady_mode=args.steady)
            print(json.dumps(ex, indent=2))
            if ex["uio_violations"] != 0 or ex["silent_wrong_count"] != 0:
                return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
