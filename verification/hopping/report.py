"""Recompute the full roster experiment from the published v1 shards.

The command line checks a run against the revision in its plan.json, so later
changes to the roster, firmware or shared scripts cannot affect the result.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

# Everything experiment.py and export.py import or read, apart from the cited records.
TREES = ("firmware", "fpga", "rtl", "scripts", "src", ":(glob)verification/*.py",
         "verification/cocotb", "verification/hopping", "verification/reference_models")


def extract_revision(plan, dest):
    """Copy the run's sources out of git, without touching the checkout."""
    commit = plan["git_commit"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"bad run revision {commit!r}")
    records = [path for path in plan["inputs"] if path.startswith("verification/records/")]
    tar = subprocess.run(["git", "archive", "--format=tar", commit, "--", *TREES, *records],
                         cwd=Path(__file__).resolve().parents[2], capture_output=True)
    if tar.returncode:
        raise ValueError(f"cannot read run revision {commit}, which needs full git history: "
                         + tar.stderr.decode().strip())
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as archive:
        archive.extractall(dest, filter="data")


def rerun(args):
    """Run this reporter on the modules, firmware and roster of the run revision."""
    plan = json.loads((args.directory / "plan.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        extract_revision(plan, tmp)
        reporter = Path(tmp) / "verification/hopping/report.py"
        shutil.copyfile(__file__, reporter)
        command = [sys.executable, reporter, args.directory.resolve(), "--in-place"]
        if args.replay:
            command.append("--replay")
        if args.out:
            command.extend(["--out", args.out.resolve()])
        return subprocess.run(command).returncode


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--replay", action="store_true", help="re-export every pin trace and compare to v1")
    parser.add_argument("--out", type=Path, help="write fresh summaries here instead of checking saved ones")
    parser.add_argument("--in-place", action="store_true",
                        help="use the files beside this script, which must match the run's pins")
    return parser.parse_args()


if __name__ == "__main__":
    # Before the imports below, which load the surrounding tree's firmware tables.
    ARGS = parse_args()
    if not ARGS.in_place:
        sys.exit(rerun(ARGS))

import experiment as exp  # noqa: E402
import check_run_log  # noqa: E402
import run_log  # noqa: E402
from export import export_log, windows  # noqa: E402
from reference_models import modbus_rtu  # noqa: E402


@dataclass
class Trial:
    metrics: check_run_log.WindowMetrics
    observed: str
    accepted: list[str]
    pair: tuple[str, str] | None
    gaps: tuple[str, ...]
    decode_ns: int | None
    wrong: int
    reply_timeouts: int
    no_byte: int | None  # Only the instrumented senders have a pulse counter.
    modbus_timeouts: int | None = None

    @property
    def truth(self):
        return self.metrics.protocol or self.metrics.slot_kind

    @property
    def timeout(self):
        if self.metrics.interaction == "round_trip":
            return self.metrics.conversation_ns is None
        return self.metrics.interaction == "one_way" and self.decode_ns is None


def summarize(records):
    checked = check_run_log.check_log(records, publish=True)
    if not checked.ok:
        raise ValueError(checked.errors)
    switches, events = [], defaultdict(list)
    for record in records[1:]:
        if record["type"] == "protocol_switch":
            switches.append(record)
        else:
            events[len(switches) - 1].append(record)

    rows, last, gaps = [], None, []
    for w, sw in zip(checked.windows, switches, strict=True):
        if (w.first_edge_t_ns is None) != (w.slot_kind == "silence"):
            raise ValueError(f"missing or unexpected stimulus in slot {w.slot}")
        pair = None
        if w.protocol:
            if sw["previous"] != last or sw["intervening"] != gaps:
                raise ValueError(f"bad transition history at slot {w.slot}")
            if last and last != w.protocol:
                pair = last, w.protocol
            last = w.protocol
        else:
            gaps.append(w.slot_kind)
        observation = sw["mailbox"]
        if (observation is None) != (sw["mailbox_writes"] == 0):
            raise ValueError("missing classifier evidence")
        if observation is None:
            observed = "no answer"
        else:
            t, byte = observation
            anchor = w.first_edge_t_ns if w.first_edge_t_ns is not None else w.switch_t_ns
            if not anchor <= t < sw["end_t_ns"]:
                raise ValueError("mailbox observation outside window")
            observed = {**exp.LOADED, 128: "ws2812", 192: "unknown"}.get(byte, f"0x{byte:02x}")

        counts = Counter()
        decode = None
        for event in events[w.slot]:
            if event["type"] == "round_trip":
                counts[event["verdict"]] += 1
            if (event["type"] == "one_way_decode" and event["protocol"] == w.protocol
                    and event["verdict"] == "ok" and decode is None
                    and w.first_edge_t_ns is not None and event["t_ns"] >= w.first_edge_t_ns):
                decode = event["t_ns"] - w.first_edge_t_ns
        accepted = [e["protocol"] for e in events[w.slot] if e["type"] == "status_accepted"]
        rows.append(Trial(w, observed, accepted, pair, tuple(gaps), decode, counts["wrong_reply"],
                          counts["timeout"], sw.get("results_without_request_byte")))
        if w.protocol:
            gaps = []
    return rows


def coverage(rows, families=exp.FAMILIES, repeats=6):
    counts = Counter(row.pair for row in rows if row.pair)
    expected = Counter({pair: repeats for pair in permutations(families, 2)})
    if counts != expected:
        raise ValueError(f"ordered pair coverage: missing {expected - counts}, extra {counts - expected}")
    return counts


def reconstruct(path):
    t = 0
    raw = bytearray()
    with gzip.open(path, "rb") as f:
        for line in f:
            delta, event = line.split(b" ", 1)
            t += int(delta)
            raw.extend(str(t).encode() + b" " + event)
    return bytes(raw)


def modbus_timeouts(events, end):
    """Count unanswered client requests independently of the sender pulse rule."""
    bit_ns = 434 * 20
    wait_ns = 2 * 255 * 66 * 20  # Two silent polling rounds in modbus_client.asm.
    reset = end - 200 * 20  # hop.cpp mutes the lanes and resets A before the slot ends.
    samples = [(t, pins) for t, tag, pins in events if tag == "W"]
    if not samples:
        return 0
    times, pins = zip(*samples)
    count = 0
    for frame in modbus_rtu.decode_frame(times, pins, bit_ns, de_bit=0, tx_bit=2):
        request = frame.decoded()
        if (not request or len(request) != 8 or modbus_rtu.crc16_modbus(request)
                or modbus_rtu.check_de_window(frame, bit_ns)):
            continue
        # W samples are changes. Include DE's falling edge to check the initial
        # RX level, then require DE low and B's W1 (packed bit 5) high throughout.
        close = frame.de_close_ns
        deadline = close + wait_ns
        if deadline <= reset and all((value & 0x21) == 0x20
                                     for t, value in samples if close <= t < deadline):
            count += 1
    return count


def verify(directory, replay=False):
    plan = json.loads((directory / "plan.json").read_text())
    runtime = json.loads((directory / "runtime.json").read_text())
    seeds = list(exp.SEEDS)
    if plan["seeds"] != seeds or [s["seed"] for s in runtime["shards"]] != seeds:
        raise ValueError("missing, duplicated or unexpected seed")
    for suffix in (".jsonl", ".trace.gz"):
        if {p.name for p in directory.glob("*" + suffix)} != {f"{s}{suffix}" for s in seeds}:
            raise ValueError("missing or unexpected shard " + suffix)
    if plan["inputs"] != exp.inputs() or plan["flash_sha256"] != exp.digest(exp.demo.flash_image()):
        raise ValueError(f"experiment inputs differ from run revision {plan['git_commit']}")
    all_rows = []
    for shard in runtime["shards"]:
        seed = shard["seed"]
        names = exp.schedule(seed)
        raw = reconstruct(directory / f"{seed}.trace.gz")
        data = (directory / f"{seed}.jsonl").read_bytes()
        if (exp.digest(data) != shard["log_sha256"] or exp.digest(raw) != shard["raw_sha256"]
                or exp.digest(exp.stream(seed, names)) != shard["input_sha256"]):
            raise ValueError(f"shard {seed} changed")
        records = run_log.parse_jsonl(data.decode())
        meta = dict(seed=seed, git_commit=plan["git_commit"], date_utc=plan["date_utc"])
        if records[0]["source_kind"] != "simulation" or any(records[0][k] != v for k, v in meta.items()):
            raise ValueError(f"wrong provenance for {seed}")
        if replay and export_log(raw, names, **meta) != records:
            raise ValueError(f"wire replay disagrees for {seed}")
        rows = summarize(records)
        if [r.truth for r in rows] != names or len(rows) != shard["trials"]:
            raise ValueError(f"missing or unexpected trial in {seed}")
        if any(r.metrics.interaction != exp.CASES[r.truth].mode for r in rows):
            raise ValueError(f"wrong interaction in {seed}")
        for row, (start, end, name, events) in zip(rows, windows(raw), strict=True):
            if name != row.truth or start != row.metrics.switch_t_ns:
                raise ValueError(f"probe window disagrees for {seed}")
            if name == "modbus_rtu":
                row.modbus_timeouts = modbus_timeouts(events, end)
        all_rows.extend(rows)
    coverage(all_rows)
    return all_rows


def distribution(values):
    samples = sorted(x for x in values if x is not None)
    if not samples:
        return 0, None, None, None, len(values)
    n = len(samples)
    return n, statistics.median(samples), samples[math.ceil(.95 * n) - 1], samples[-1], len(values) - n


def admission(rows):
    n = len(rows)
    named = sum(not r.metrics.missed_switch for r in rows)
    success = sum(not r.timeout for r in rows)
    faults = sum(bool(r.metrics.wrong_name_count or r.metrics.false_rejection_count) for r in rows)
    passed = n > 0 and min(named, success) * 100 >= 95 * n and faults * 100 <= n
    return n, named, success, faults, "pass" if passed else "fail"


METRICS = ("Rejection", "Acceptance", "Conversation", "One-way decode")


def timings(rows):
    return [
        distribution([r.metrics.rejection_ns for r in rows]),
        distribution([r.metrics.acceptance_ns for r in rows]),
        distribution([r.metrics.conversation_ns for r in rows]),
        distribution([r.decode_ns for r in rows]),
    ]


def heatmap(pairs):
    """Shared scale for the four panels. Keep missing and diagonal distinct."""
    colors = ["#d3f0e9", "#8dd9c9", "#ffc873", "#ff9669", "#ed7062"]
    width, height = 1420, 630
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height * 4}">',
           '<title>Time from first stimulus by directed pair, 95th percentile in ms</title>',
           '<style>text{font:14px sans-serif;fill:#142e3e} .heading{font:bold 24px sans-serif}</style>',
           '<rect width="100%" height="100%" fill="#fff"/>']
    for m, metric in enumerate(METRICS):
        svg.extend([f'<g transform="translate(0 {height * m})">',
                    f'<text x="12" y="34" class="heading">{metric} · p95 ms</text>'])
        for i, (label, color) in enumerate(zip(
                ["≤1", "≤2", "≤5", "≤10", ">10", "missing"], colors + ["#e5ebef"])):
            x = 638 + i * 128
            svg.append(f'<rect x="{x}" y="17" width="24" height="18" fill="{color}"/>'
                       f'<text x="{x + 30}" y="32">{label}</text>')
        svg.append('<text x="12" y="75">From ↓ / To →</text>')
        for i, source in enumerate(exp.FAMILIES):
            y = 85 + i * 38
            svg.append(f'<text x="12" y="{y+23}">{source}</text>')
            for j, dest in enumerate(exp.FAMILIES):
                x = 124 + j * 92
                if i == 0:
                    svg.append(f'<text x="{x+45}" y="75" text-anchor="middle">{dest}</text>')
                if source == dest:
                    continue
                n, median, p95, worst, missing = timings(pairs[source, dest])[m]
                color, label = "#e5ebef", "–"
                if n:
                    ms = p95 / 1e6
                    color = colors[sum(ms > t for t in (1, 2, 5, 10))]
                    label = f"{ms:.2f}"
                svg.append(f'<g><title>{source} → {dest}, n={n}, median={median}, p95={p95}, '
                           f'max={worst} ns, missing={missing}</title>'
                           f'<rect x="{x}" y="{y}" width="90" height="36" fill="{color}"/>'
                           f'<text x="{x+45}" y="{y+23}" text-anchor="middle">{label}</text></g>')
        svg.append("</g>")
    return "\n".join(svg + ["</svg>", ""])


def table(lines, header, rows):
    def line(fields):
        return "| " + " | ".join(map(str, fields)) + " |"

    lines.extend(["", line(header), line(["---"] * len(header))])
    lines.extend(line(row) for row in rows)
    lines.append("")


def faults(rows):
    measured = [r for r in rows if r.no_byte is not None]
    pulses = [sum(r.metrics.round_trips_ok for r in measured), sum(r.wrong for r in measured),
              sum(r.reply_timeouts for r in measured), sum(r.no_byte for r in measured)]
    return [
        sum(r.metrics.wrong_name_count for r in rows),
        sum(r.metrics.missed_switch for r in rows),
        sum(r.metrics.false_rejection_count for r in rows),
        *(pulses if measured else ["–"] * 4),
        sum(r.metrics.one_way_decodes_failed for r in rows),
        sum(r.timeout and r.metrics.interaction == "one_way" for r in rows),
        sum(r.timeout for r in rows),
    ]


def latency_cells(rows):
    for stats in timings(rows):
        yield " / ".join("–" if x is None else str(x) for x in stats)


def render(rows):
    groups, pairs = defaultdict(list), defaultdict(list)
    for r in rows:
        groups[r.truth].append(r)
        if r.pair:
            pairs[r.pair].append(r)
    counts = coverage(rows)
    gates = {name: admission(groups[name]) for name in exp.FAMILIES}
    roster = [name for name, gate in gates.items() if gate[-1] == "pass"]
    lines = [
        "# Full-roster follow · two-chip RTL simulation", "",
        f"**Bench roster** — {', '.join(roster) or 'none'}. "
        f"{len(rows):,} windows across {len(exp.SEEDS)} seeds, {counts.total():,} transitions "
        f"covering {len(counts)} ordered pairs six times each. "
        f"{sum(bool(r.gaps) for r in rows if r.pair)} cross silence, noise or both.", "",
        "## Admission", "",
        "Each gate uses all arrivals, including initial windows. At least 95% must avoid a "
        "missed switch (including already held names), at least 95% must complete a correct "
        "reply or decode and at most 1% may contain a wrong status name or false rejection. "
        "Counts below are windows. A name alone cannot satisfy the payload gate.",
    ]
    table(lines, ["Family", "Mode", "Windows", "No miss", "Completed", "Faulty status", "Gate"],
          ([name, exp.CASES[name].mode, *gate] for name, gate in gates.items()))
    lines.extend([
        "## Confusion matrix", "",
        "First classifier write from the first stimulus edge (slot start for silence). "
        "Unknown is an explicit 0xC0. No answer means there was no such write. "
        "All names the pinned classifier can emit are shown, plus any other observed codes.",
    ])
    names = sorted(set(exp.NAMES.values()) | {r.observed for r in rows} - {"unknown", "no answer"})
    names.extend(["unknown", "no answer"])
    truth = exp.FAMILIES + exp.CONTROLS
    table(lines, ["Truth", "n", *names],
          ([name, len(groups[name]), *(c[col] for col in names)]
           for name in truth for c in [Counter(r.observed for r in groups[name])]))
    lines.extend(["### Accepted names on B's pins", "",
                  "All status acceptance events, including later changes in the same window. "
                  "A retained name emits no event."])
    named = sorted(set(exp.NAMES.values()) | {label for r in rows for label in r.accepted})
    table(lines, ["Truth", *named],
          ([name, *(c[col] for col in named)] for name in truth
           for c in [Counter(label for r in groups[name] for label in r.accepted)]))
    lines.extend(["## Outcomes", "",
                  "Wrong names and false rejections count status events. Misses count windows "
                  "under #896. Failed decode counts one-way windows without a correct decode. "
                  "No one-way receiver runs on B. Slot timeouts include every protocol "
                  "window without a correct payload, including failed decodes.", "",
                  "Only four senders have result pulses recorded on A. The totals for OK, "
                  "wrong replies, attempt timeouts and unpaired pulses cover **UART, CAN, "
                  "I²C and SPI only**. A dash means pulse counts are unavailable. The first "
                  "three counts require a complete request byte. Unpaired pulses include "
                  "SPI priming and I²C address NACKs."])
    table(lines, ["Truth", "Wrong names", "Misses", "False rejects", "OK", "Wrong replies",
                  "Attempt timeouts", "Unpaired", "Wrong decodes", "Failed decode", "Slot timeouts"],
          [[name, *faults(groups[name])] for name in truth] + [["Total", *faults(rows)]])
    modbus = [r.modbus_timeouts for r in groups["modbus_rtu"] if r.modbus_timeouts is not None]
    if modbus:
        lines.extend(["### Modbus RTU timeouts from the saved probes", "",
                      f"A separate wire check found **{sum(modbus):,} unanswered requests** "
                      f"across {len(modbus)} Modbus RTU windows. Each required a complete "
                      "eight-byte request with valid CRC at 8,680 ns/bit and RX high for "
                      "673,200 ns after driver release. Interrupted frames and partial waits "
                      "are excluded. These timeouts leave the pulse totals and slot gates unchanged.", ""])
    lines.extend(["## Latency from the first stimulus edge", "",
                  "Each cell gives **n / median / p95 / worst / missing** in ns. "
                  "The median uses the midpoint, p95 the nearest rank. Missing includes "
                  "inapplicable metrics. Dashes mean no sample.", "", "### By destination"])
    table(lines, ["To", *METRICS], ([name, *latency_cells(groups[name])] for name in exp.FAMILIES))
    lines.extend(["### By ordered pair", "",
                  "Heat map cells show p95 in ms. The diagonal is blank. "
                  "The four gap counts give direct / silence / noise / both. "
                  "Initial windows and boundaries between seeds contribute no pair.", "",
                  "![p95 latency in milliseconds by ordered pair](heatmap.svg)"])
    gap_types = [(), ("silence",), ("noise",), ("silence", "noise")]
    table(lines, ["From", "To", "Gap counts", *METRICS],
          ([a, b, " / ".join(str(c[g]) for g in gap_types), *latency_cells(pairs[a, b])]
           for a, b in permutations(exp.FAMILIES, 2) for c in [Counter(r.gaps for r in pairs[a, b])]))
    return {"report.md": "\n".join(lines), "heatmap.svg": heatmap(pairs)}


def main(args):
    rows = verify(args.directory, args.replay)
    summaries = render(rows)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    for name, data in summaries.items():
        if args.out:
            with (args.out / name).open("x", encoding="utf-8") as out:
                out.write(data)
        elif (args.directory / name).read_text() != data:
            raise ValueError(f"{name} does not reproduce")
    print(summaries["report.md"].splitlines()[2])


if __name__ == "__main__":
    main(ARGS)
