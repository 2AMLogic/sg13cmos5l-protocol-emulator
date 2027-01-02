#!/usr/bin/env python3
"""Build the project's home page from the committed test logs (issue #898).

    python3 site/home/build.py --out DIR    write the whole site to DIR
    python3 site/home/build.py --check      build in memory and check it (used by lint)

Test results are counted here from the evidence, and the design facts are read from the
README, the UART program and the candidate layout and timing records; neither is typed in. The switching results
use board pair 2. The program library adds separate, single-board captures. Nothing is loaded
from another server.

DIR gets index.html, protocols.html, the interactive die art, the layout picture, a render of the workbench-io board (cropped
from docs/images/main-board-top.png in that repository), the three product PDFs and
`demo/` (the scene in `site/`). The `viewer` job of `.github/workflows/gds.yaml` builds into
`gh-pages/`, and then the Tiny Tapeout viewer action adds its three files there and
publishes everything together. That action APPENDS a page that redirects to its 3D
viewer to index.html. The page therefore ends in an unclosed comment, which makes
browsers ignore whatever follows it. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
from collections import Counter
from functools import reduce
from html import escape
from operator import xor
from pathlib import Path
from urllib.parse import quote

import ethernet
import explorer
import performance

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "verification" / "records"
sys.path.insert(0, str(ROOT / "fpga/icepi_zero"))
import check_s6_record  # noqa: E402
import follow_demo  # noqa: E402
from bundle import check as check_recognition  # noqa: E402
from autoscan import report  # noqa: E402

# Evidence links point at the current regrades. Read switch events, CAN
# traces and sweep data from the hash-checked acquisition records.
RECOUNT = "20261230-182504-eaca8b6"
SALEAE = "20261230-213500-4f54cc5"
HOST_TXN = "20261230-213000-4f54cc5"
FOLLOW = "20261230-190006-e60d64a"
EARLIER = "20261229-043000-ba2e5e0"
CAN_LINK = "20270101-215039-02dc2e1"
CAN = "20261230-194332-e60d64a"
TRACK = "20261227-053900-582146c"
TOLERANCE = "20261230-171928-e60d64a"
CLASSIFIER_DATA = "20261230-155132-e60d64a"
CONTEST = "20261230-182432-7b0a818"
UART_REPLAY = "20261230-162548-7ca6295"
#: the run the demo plays by default, and the live record it belongs to
DEMO_LINK = "20270102-043900-aaa9801"
DEMO = "20270101-210907-6cddd29"
DEMO_LOG = "recorded/follow-sim.jsonl"
REPO = "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator"
WORKBENCH = "https://github.com/2AMLogic/workbench-io"
PAGES = "https://2amlogic.github.io/sg13cmos5l-protocol-emulator/"
NAMES = {"uart": "UART", "can": "CAN", "i2c": "I²C", "spi": "SPI", "ws2812": "WS2812"}
# Name, rate as the README's protocol table gives it, program, row in that table.
PROTOCOLS = [
    ("UART", "1 Mbaud", "uart_tx", 1), ("SPI, all four modes", "12.5 MHz", "spi_mode0_burst3", 3), ("I²C", "370.4 kHz", "i2c_fast", 4),
    ("WS2812 LEDs", "793.7 kbit/s", "ws2812", 5), ("PS/2 device", "12.2–12.4 kHz", "ps2_device", 6),
    ("SWD debug probe", "5.56 MHz", "swd_probe", 7), ("Low-speed USB, sending", "1.515 Mbit/s", "usb_ls_tx", 8),
    ("CAN 2.0A", "125 kbit/s", "can_2a", 9), ("1-Wire", "15.0–16.6 kbit/s", "onewire_master", 10),
    ("Modbus RTU", "115.2 kbaud", "modbus_rtu", 11), ("DMX512 lighting", "250 kbaud", "dmx512_tx", 12),
    ("DALI lighting", "1,200 bit/s", "dali_master", 13), ("MIDI", "31.25 kbaud", "midi_tx", 14),
    ("NEC infrared", "37.99 kHz", "nec_ir", 15), ("I²S audio, sending", "3.125 MHz", "i2s_tx", 15), ("JTAG", "5.56 MHz", "jtag_probe", 16)]
END = "\n<!-- Anything appended below is ignored; see site/home/build.py."


WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()


def word(n: int) -> str:
    """A count as the page's sentences write it."""
    return WORDS[n] if n < len(WORDS) else f"{n:,}"


def artifact(experiment: str, record: str, name: str) -> bytes:
    """A record's artifact, if it still has the hash the record lists for it."""
    path = RECORDS / experiment / "artifacts" / record / name
    text = (RECORDS / experiment / "records" / f"{record}.md").read_text(encoding="utf-8")
    meta = json.JSONDecoder().raw_decode(text.split("<!-- record-meta", 1)[1].lstrip())[0]
    hashes = {item["path"]: item["content_hash"] for item in meta["provenance"]["inputs"]}
    raw = path.read_bytes()
    if hashes.get(path.relative_to(ROOT).as_posix()) != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError(f"{experiment}: {name} is not the file record {record} lists")
    return raw


def analyse_slot(row: dict, status: int | None) -> tuple[dict, list]:
    """Restore the USB framing of a slot and replay the recorded status events."""
    raw = bytes.fromhex(row["log"])
    if len(raw) % 5:
        raise ValueError("incomplete five-byte status event")
    body = (len(raw) // 5).to_bytes(2, "big") + raw
    packet = b"\x5a\xb0" + body + bytes([reduce(xor, body)])
    events, damaged = follow_demo.split_damaged(follow_demo.decode_log(packet))
    return follow_demo.analyse(row["kind"], events, {}, status), damaged


def switching_results() -> dict[str, str]:
    """Replay the archived status bytes with the bench's predeclared glitch rule."""
    follow = RECORDS / "fpga-follow-demo"
    record = (follow / "records" / f"{FOLLOW}.md").read_text(encoding="utf-8")
    meta = json.JSONDecoder().raw_decode(record.split("<!-- record-meta", 1)[1].lstrip())[0]
    seeds = {7601, 7602, 7603}
    log_files = [follow / "artifacts" / FOLLOW / f"{seed}.jsonl.gz" for seed in sorted(seeds)]
    hashes = {i["path"]: i["content_hash"] for i in meta["provenance"]["inputs"]}
    metrics = ROOT / "fpga/icepi_zero/build_metrics.json"
    for path in (*log_files, metrics):
        digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        if hashes[path.relative_to(ROOT).as_posix()] != digest:
            raise ValueError(f"switch test input changed: {path.name}")
    build = json.loads(metrics.read_bytes())
    image = build["bitstream"]["sha256"]
    clock = build["clock"]
    if build["engine_count"] != 4 or clock["target_mhz"] != 50 or not clock["meets_50mhz"]:
        raise ValueError("expected the four-engine 50 MHz FPGA image")
    runs = set()
    transitions = set()
    stats = Counter()
    times = {kind: [] for kind in NAMES}
    for log_path in log_files:
        with gzip.open(log_path, "rt", encoding="utf-8") as lines:
            header = json.loads(next(lines))
            seed = header["seed"]
            if (seed not in seeds or seed in runs or header["type"] != "header"
                    or header["platform"] != "fpga" or header["is_silicon"] is not False
                    or header["pair"] != "pair2" or header["clock_ns"] != 20
                    or header["link_ns"] != follow_demo.LINK_NS or header["kinds"] != list(NAMES)
                    or header["count"] != 2000 or header["mean_slot_s"] != 1
                    or header["bitstream_sha256"] != image
                    or (header["commit"] != meta["git_revision"]
                        and not header["commit"].startswith(FOLLOW.rsplit("-", 1)[1]))):
                raise ValueError(f"unexpected switch run {log_path.name}")
            order = follow_demo.choose(seed, header["count"], header["kinds"])
            values = follow_demo.values(seed, header["count"])
            status = None
            for slot, kind in enumerate(order):
                row = json.loads(next(lines))
                if (row["type"] != "slot" or row["slot"] != slot or row["kind"] != kind
                        or row["first_value"] != values[slot]):
                    raise ValueError(f"unexpected interval in {log_path.name}, slot {slot}")
                result, damaged = analyse_slot(row, status)
                status = result["last_status"]
                missed = bool(result["between"] or result["wrong"] or result["dropped"] or result["accept_ns"] is None)
                stats["missed"] += missed
                if missed or result["held"] == kind or result["first_edge_ns"] is None or result["accept_ns"] <= 0:
                    raise ValueError(f"review status changes for seed {seed}, slot {slot}")
                if result["held"] is not None:
                    transitions.add((result["held"], kind))
                times[kind].append(result["accept_ns"])
                stats.update(damaged=len(damaged), errors=row["link_errors"],
                             right=row["good_second_half"], failed=row["bad_second_half"])
            end = json.loads(next(lines))
            if end["type"] != "end" or end["slots"] != len(order) or next(lines, None) is not None:
                raise ValueError(f"check completion of {log_path.name}")
            runs.add(seed)

    if runs != seeds or transitions != {(a, b) for a in NAMES for b in NAMES if a != b}:
        raise ValueError("switch campaign changed")
    medians = {k: follow_demo.pct(v, 50) / 1e6 for k, v in times.items()}
    if ({k for k, ms in medians.items() if ms < 1} != {"i2c", "spi", "ws2812"}
            or not all(9 <= medians[k] <= 11 for k in ("uart", "can"))):
        raise ValueError("review the sentence about the median times")
    # Percentiles use unrounded nanoseconds. Only the display rounds to 0.01 ms.
    data = {k: [round(ns / 1e4) for ns in v] for k, v in times.items()}
    table = "".join(f"<tr><td>{NAMES[k]}<td>{len(v):,}<td>{follow_demo.pct(v, 50) / 1e6:.2f}"
                    f"<td>{follow_demo.pct(v, 95) / 1e6:.2f}<td>{max(v) / 1e6:.2f}" for k, v in times.items())
    damaged = "one status reading" if stats["damaged"] == 1 else f"{stats['damaged']:,} status readings"
    return {
        "N": f"{sum(map(len, times.values())):,}", "PAIRS": str(len(transitions)),
        "RUNS": str(len(runs)), "PERRUN": f"{header['count']:,}", "MISSED": str(stats["missed"]), "DAMAGE": damaged, "FMAX": f"{clock['fmax_mhz']:.3f}",
        "ERRORS": f"{stats['errors']:,}", "FAILED": f"{stats['failed']:,}",
        "REPLIES": f"{stats['right'] + stats['failed']:,}", "WORST": f"{max(map(max, times.values())) / 1e6:.2f}",
        "TBL": table, "NAMES": json.dumps(NAMES, ensure_ascii=False), "DATA": json.dumps(data, separators=(",", ":")),
    }


def find(pattern: str, text: str) -> tuple[str, ...]:
    match = re.search(pattern, text, re.M)
    if not match:
        raise SystemExit(f"build.py: the record no longer holds {pattern!r}")
    return match.groups()


def entry() -> dict[str, str]:
    """The contest sections: facts read from the README, the UART program and the candidate layout and timing records."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8").replace("`", "")
    rows = {int(ln.split("|")[1]): ln for ln in readme.splitlines() if re.match(r"\| \d+ \| \*\*", ln)}
    assert set(rows) == {p[3] for p in PROTOCOLS} | {2}, "the README's protocol table changed"  # row 2 is UART receive
    for name, rate, program, row in PROTOCOLS:
        assert all(x in rows[row] for x in (rate, f"{program}.asm", "SDF")), f"{name}: the README row no longer matches"
    source = (ROOT / "firmware/asm/uart_tx.asm").read_text(encoding="utf-8")
    loop = find(r"^f1_bit:\n\.cyclesec \w+\n([\s\S]*?)\.endcyclesec", source)[0]
    say = {"MOV": "copy the byte", "AND": "keep one bit", "OUT": "drive the pin", "SHF": "next bit into place",
           "SUB": "count down", "WAIT": "wait", "BNZ": "repeat"}
    code, total = [], 0
    for line in loop.splitlines():
        op, args = line.split(";")[0].split(None, 1)
        cycles = int(args) + 1 if op == "WAIT" else 1
        total += cycles
        code.append(f'{op:<5}{args.strip():<13}<span class="dim">{cycles:>2}  {say[op]}</span>')
    assert total == 50, "the UART bit loop is no longer 50 cycles"

    # The older assurance summary belongs to the four-SRAM layout. Read
    # the six-SRAM S.6 layout from its actual flow and corner sweep instead.
    timing = RECORDS / "librelane-corner-timing"
    artifacts = timing / "artifacts/20261230-182110-be9d350"
    run = json.loads((artifacts / "gds-run-commit-id.json").read_text())
    metrics = json.loads((artifacts / "final-metrics.json").read_text())
    sweep = (timing / "records/20261230-182115-be9d350.md").read_text()
    if not run["commit"].startswith("3df15dc0b") or metrics["design__instance__count__macros"] != 7:
        raise ValueError("review candidate identity, memory count and owl macro")
    for check in ("setup", "hold"):
        margins = [float(v) for k, v in metrics.items() if k.startswith(f"timing__{check}__ws__corner:")]
        if len(margins) != 3 or min(margins) <= 0:
            raise ValueError(f"expected three positive {check} margins")
    width, height = map(float, metrics["design__die__bbox"].split()[2:])
    slow = find(r"^\| .slow_1p08V_125C. \| ([0-9.]+) \|", sweep)[0]
    audit = json.loads((ROOT / "docs/data/silicon_assurance_summary.json").read_text(encoding="utf-8"))
    return {
        "CORNERS": find(r"x (\d+) corners", audit["headline_summary"]["track1b_multi_engine_sdf"])[0],
        "NP": str(len(PROTOCOLS)), "CODE": "\n".join(code), "CYC": f"{total} cycles",
        "RUN": run["workflow_url"], "DIE": f"{width / 1000:.2f} × {height / 1000:.2f} mm",
        "REV": run["commit"][:9], "CELLS": f"{metrics['design__instance__count__stdcell']:,}",
        "USED": f"{metrics['design__instance__utilization']:.1%}",
        "SLACK": slow, "MARGIN": f"{metrics['timing__setup__ws']:.4f}",
        "THM": find(r"^\| Lean 4 theorems .*\| (\d+) \|$", readme)[0],
        "LEC": find(r"^\| Equivalence against .*\| (\d+ of \d+) port bundles", readme)[0],
        "BUG": find(r"^\| Planted .*\| (\d+ of \d+) \|$", readme)[0],
    }


def contest() -> dict[str, str]:
    """The rules-against-learning figures, from the committed contest result and its protocol."""
    folder = RECORDS / "classifier-contest" / "artifacts" / CONTEST
    summary = json.loads((folder / "contest_summary.json").read_text(encoding="utf-8"))
    gate = json.loads((ROOT / "verification/classifier/contest_protocol.json").read_text(encoding="utf-8"))
    limit = gate["qualification"]["max_wrong_name_rate"]
    finalists = summary["finalists"]
    wrong = {k: finalists[k]["counts_and_rates"]["wrong_all"] for k in ("classify_rules", "classify_learned")}
    known = {k: finalists[k]["counts_and_rates"]["known_correct"] for k in wrong}
    # "neither qualified" is only true while the result says so and both rates are over the limit
    assert summary["decision"]["outcome"] == "neither_qualifies", "the contest has a winner now"
    assert all(w["rate"] > limit for w in wrong.values()), "a finalist is within the limit"
    assert wrong["classify_learned"]["rate"] > wrong["classify_rules"]["rate"], "learning no longer did worse"
    total = summary["dataset"]["total_traces"]
    assert all(w["n"] == total for w in wrong.values())
    pct1 = lambda r: f"{100 * r:.1f}"  # noqa: E731
    return {
        "CT": f"{total:,}", "CTK": f"{summary['dataset']['known_traces']:,}", "CGATE": f"{100 * limit:g}",
        "CRW": pct1(wrong["classify_rules"]["rate"]), "CLW": pct1(wrong["classify_learned"]["rate"]),
        "CRWK": str(wrong["classify_rules"]["k"]), "CLWK": str(wrong["classify_learned"]["k"]),
        "CRC": pct1(known["classify_rules"]["rate"]), "CLC": pct1(known["classify_learned"]["rate"]),
        "CID": CONTEST,
    }


def limits() -> dict[str, str]:
    """The test date and the figures in the page's list of limits."""
    track = (RECORDS / "fpga-protocol-tracking" / "records" / f"{TRACK}.md").read_text(encoding="utf-8")
    assert "no wrong name while a known protocol was playing" in track
    missed, changes = find(r"missed (\d+) of (\d+) changes to UART", track)
    fpga = (ROOT / "fpga/icepi_zero/README.md").read_text(encoding="utf-8")
    sent, arrives = find(r'the WS2812 sender\'s (\d+) ns "0" pulse arrives as about (\d+) ns', fpga)
    high = find(r"\(0: (\d+) high", (ROOT / "fpga/icepi_zero/firmware/ws2812_sender.asm").read_text(encoding="utf-8"))[0]
    assert int(sent) == 20 * int(high), "the WS2812 sender's short pulse changed"
    record = (RECORDS / "fpga-follow-demo" / "records" / f"{FOLLOW}.md").read_text(encoding="utf-8")
    day = find(r"^- \*\*Timestamp / author\*\*: (\d{4}-\d{2}-\d{2}),", record)[0]
    return {
        "MISS": missed, "UARTCH": changes, "PSENT": sent, "PGOT": arrives,
        "DAY": datetime.date.fromisoformat(day).strftime("%-d %B %Y"),
    }


# S.5 reference artwork in the routed die image at 222e0d44c.
REFERENCE_ART = "93880b50223e85d4719152d98133f34b34325f9eace315c39c1ac81956dfa107"


def art_status(home: Path) -> str:
    """Require both simulations to identify the exact layout they depict."""
    actual = hashlib.sha256((ROOT / "art/tt_2am_owl_emblem.gds").read_bytes()).hexdigest()
    for folder, digest in (("die-art", REFERENCE_ART), ("die-art/s6", actual)):
        record = home / folder / "layout.sha256"
        if not record.is_file() or record.read_text(encoding="ascii").strip() != digest:
            raise SystemExit(f"Missing or stale {folder}/layout.sha256. Rerun site/home/render_art.py.")
    return "Both previews use the metal patterns from their respective layouts."


def track_frames(home: Path) -> dict[str, str]:
    """Expand the two sets of GDS bands and their angle palettes into local SVGs."""
    data = json.loads((home / "track-art.json").read_text(encoding="ascii"))
    if data["layout"] != (home / "die-art/s6/layout.sha256").read_text(encoding="ascii").strip():
        raise SystemExit("Stale S.6 track data. Rerun site/home/render_art.py.")
    frames = {}
    for mode in ("owl", "wordmark"):
        paths = data[mode]["paths"]
        if not paths or not all(re.fullmatch(r"[Mhvz0-9 -]+", d) for d in paths):
            raise ValueError(f"Invalid {mode} track geometry")
        for angle in range(120, 151):
            colors = data[mode]["colors"].get(str(angle), [])
            if len(colors) != len(paths) or not all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in colors):
                raise ValueError(f"Invalid {mode} track colors at {angle / 10:.1f}°")
            frames[f"die-art/s6/{mode}-{angle}.svg"] = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 86400 83160" shape-rendering="crispEdges">\n'
                '<rect width="100%" height="100%"/>\n'
                + "".join(f'<path fill="{c}" d="{d}"/>\n' for c, d in zip(colors, paths))
                + "</svg>\n"
            )
    return frames


def can_handshake() -> dict[str, str]:
    """Count the two conditions separately from the captured board statuses."""
    root = RECORDS / "fpga-can-handshake"
    record = (root / "records" / f"{CAN}.md").read_text(encoding="utf-8")
    log = root / "artifacts" / CAN / "run_logs.tar.gz"
    digest, = find(re.escape(log.relative_to(ROOT).as_posix()) +
                   r'",\s*"content_hash": "sha256:([0-9a-f]{64})"', record)
    if hashlib.sha256(log.read_bytes()).hexdigest() != digest:
        raise ValueError("CAN handshake archive changed")
    ack = solo = rounds = 0
    with tarfile.open(log, "r:gz") as traces:
        # The excluded start before the board run left only empty trace files.
        files = sorted(m.name for m in traces if m.size and m.name.endswith(".traces.jsonl"))
        if files != [f"campaign_s6/pair2_{batch:02d}.traces.jsonl" for batch in range(1, 22)]:
            raise ValueError("Expected the 21 S.6 CAN batches")
        for name in files:
            rows = [json.loads(line) for line in traces.extractfile(name)]
            r = len(rows) // 3
            if not r or len(rows) % 3 or [row["kind"] for row in rows] != ["trace", "trace", "board_b"] * r:
                raise ValueError(f"Incomplete CAN trial in {name}")
            for reset, active, receiver in zip(rows[::3], rows[1::3], rows[2::3]):
                solo += reset["records"][-1][3] == 0x61 and reset["grade"]["pass"] is True
                ack += (active["records"][-1][3] == 0x41 and receiver["uo_out"] == 0xC1
                        and active["grade"]["pass"] is True)
                rounds += 1
    if (ack, solo) != (rounds, rounds):
        raise ValueError("Unexpected S.6 CAN handshake result")
    return {"CAN_ROUNDS": str(rounds)}


def bridge_overlap(summary: dict) -> str:
    """Quote the S.5 post-route bridge test only when all timing runs agree."""
    track = summary["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]
    demos = {d["demo_id"]: d for d in track["demos"]}
    for key, engines in (("multi_engine_bridge", [0, 1, 2]), ("multi_engine_loopback", [0, 1])):
        demo = demos[key]
        if (summary["signoff_provenance"]["ci_run_id"] != "52359005000"
                or demo["engines_exercised"] != engines or demo["clock_freq_mhz"] != 50
                or demo["logger_resolution_ps"] != 1 or not demo["all_3_corners_pass"]
                or len(demo["corners"]) != 3 or not all(c["pass"] for c in demo["corners"].values())):
            raise ValueError("check the S.5 multi-engine test records before publishing")
    checks = [c["multi_engine_check"] for c in demos["multi_engine_bridge"]["corners"].values()]
    counts = {c["all_three_engines_simultaneous_cycles"] for c in checks}
    if len(counts) != 1 or min(counts) <= 0 or any(c["violations"] or c["sdf_sclk_period_spread_ps"] != 0 for c in checks):
        raise ValueError("inconsistent bridge overlap or SPI timing")
    return f"{counts.pop():,}"


def program_index(catalog) -> str:
    """Link every program to the same row that supplies its name and timing."""
    groups = []
    for label, programs in catalog.items():
        sample = " · ".join(escape(name) for _, name, _ in programs[:3])
        links = "".join(
            f'<a href="protocols.html#{key}"><b>{escape(name)}</b><span>{escape(rate)}</span></a>'
            for key, name, rate in programs
        )
        groups.append(
            f'<details><summary><b>{escape(label)}</b><span class="qty">{len(programs)}</span>'
            f'<span class="sample">{sample}</span></summary><div class="list">{links}</div></details>'
        )
    return "\n".join(groups)


def page(measured, records, catalog) -> str:
    fill = {
        **switching_results(),
        **can_handshake(),
        "REPO": REPO, "WB": WORKBENCH, "REL": f"{REPO}/releases/tag/S.6", "B": f"{REPO}/blob/main/",
        "V": f"{REPO}/blob/main/verification/records/", "FD": FOLLOW, "EARLIER": EARLIER, "RECOUNT": RECOUNT,
        "SALEAE": SALEAE, "HOST_TXN": HOST_TXN, "CAN_LINK": CAN_LINK, "TR": TRACK,
        "UREC": UART_REPLAY,
        "VIEW": "https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&amp;model=" + quote(PAGES + "tinytapeout.oas", safe=""),
    }
    percussion = performance.load()
    fill["OVERLAP"] = bridge_overlap(json.loads((ROOT / "docs/data/silicon_assurance_summary.json").read_text()))
    fill["HITS"] = str(percussion["hits"])
    fill["INSTANTS"] = str(percussion["instants"])
    fill["LARGEST"] = str(max(percussion["words"]))
    fill["LARGESTBAR"] = str(percussion["words"].index(max(percussion["words"])) + 1)
    fill["PROGRAMS"] = "".join(
        f'<span style="height:{100*w/max(percussion["words"]):.3f}%"></span>' for w in percussion["words"])
    fill["TOTAL"] = str(sum(map(len, catalog.values())))
    fill["GROUPS"] = str(len(catalog))
    fill["CATALOG"] = program_index(catalog)
    fill["FPGAPROGS"] = str(len({name.split(".")[0] for name in measured}))
    fill["FPGACASES"] = str(len(measured))
    traces = [r for r in records["cases"].values() if r["status"] == "ok"]
    fill["CHANGES"] = str(sum(len(r["records"])-1 for r in traces))
    fill["BEFORE"] = str(sum(t <= r["tick"] for r in traces for t, _, _ in r["records"][1:]))
    fill["TRIALS"] = word(len(traces))
    first = records["cases"]["uart"]
    fill["UCHANGES"] = str(len(first["records"]) - 1)
    fill["UBEFORE"] = str(sum(t <= first["tick"] for t, _, _ in first["records"][1:]))
    fill["UBYTES"] = word(len(first["payload"]["bytes"]))
    for figures in (entry(), contest(), limits(), timing_sweep(), uart_replay(), host_transactions(),
                    analyzer(), recorder_preview(), recognition_scores()):
        assert not figures.keys() & fill.keys(), "two figures share a name"
        fill.update(figures)
    traces = ethernet.load()
    fill["ETH_RECORD"] = ethernet.RECORD
    fill["ETH_MESSAGE"] = escape(traces[0]["message"])
    fill["ETH_DATA"] = json.dumps(traces, separators=(",", ":")).replace("<", "\\u003c")
    home = Path(__file__).parent
    fill["ART_STATUS"] = art_status(home)
    html = (home / "template.html").read_text(encoding="utf-8")
    html = html.replace("@@ETHERNET@@", (home / "ethernet.html").read_text(encoding="utf-8"))
    html = html.replace("@@ART@@", (home / "die-art.html").read_text(encoding="utf-8"))
    html = re.sub(r"@@([A-Z0-9_]+)@@", lambda m: fill[m[1]], html)
    return html.rstrip() + END + "\n"


def uart_replay() -> dict[str, str]:
    """The simulated UART exams: recovered, lost and unidentified messages."""
    counts = Counter()
    for name in ("summary.json", "steady_summary.json"):
        exam = json.loads(artifact("firmware-classifier-replay-uart", UART_REPLAY, name))
        keys = ("full_recovery_count", "lost_count", "classifier_non_uart_count")
        if exam["silent_wrong_count"] or sum(exam[k] for k in keys) != exam["signals"]:
            raise ValueError(f"review the UART replay result in {name}")
        counts.update({k: exam[k] for k in ("signals", *keys)})
    return {"UMSG": f"{counts['signals']:,}", "UFULL": f"{counts['full_recovery_count']:,}",
            "ULOST": f"{counts['lost_count']:,}", "UNONAME": f"{counts['classifier_non_uart_count']:,}"}


def host_transactions() -> dict[str, str]:
    """The word one board wrote to the other, and the number of tests per bus."""
    report = json.loads(artifact("fpga-twoboard-host-txn", HOST_TXN, "regrade-report.json"))
    runs = {r["label"]: r for r in report["results"]}
    bits = runs["swd_read_addr04_cafebabe"]["decoded"]["data_hex"]
    value = sum(int(b, 16) << i for i, b in enumerate(bits))
    wrote = runs["swd_write_addr04_cafebabe"]
    if (len(bits) != 32 or not wrote["decoded"]["ok"] or not wrote["request"].endswith(f"value=0x{value:08X}")
            or any(r["waveform_grade"]["violations"] for r in runs.values())):
        raise ValueError("review the transactions between two boards")
    tests = Counter(r["protocol"] for r in report["results"])
    if set(tests) != {"i2c", "swd"}:
        raise ValueError("the two-board tests cover other buses now")
    return {"SWDWORD": f"0x{value:08X}", "SWDKHZ": f"{report['swd_lanelink_probe']['swclk_hz'] / 1000:g}",
            "HOSTI2C": word(tests["i2c"]), "HOSTSWD": word(tests["swd"])}


def analyzer() -> dict[str, str]:
    """The single-board traces and the logic analyzer's view of some of them."""
    report = json.loads(artifact("fpga-16-protocol-saleae", SALEAE, "all16_s6.json"))
    results = {r["family"]: r for r in report["results"]}
    seen = [r["saleae"]["saleae_pass"] for r in results.values() if r.get("saleae")]
    partial = [k for k, r in results.items() if "prefix" in str(r.get("mode"))]
    infrared = results["nec_ir"]
    if (not all(r["pass"] for r in results.values()) or not all(seen) or partial != ["nec_ir"]
            or not infrared["saleae"]["complete_32bit_frame"]):
        raise ValueError("review the single-board captures")
    return {"TRACES": str(len(results)), "PARTIAL": word(len(partial)), "ANALYZED": word(len(seen)),
            "IRBITS": str(infrared["saleae"]["bits_decoded"]), "IRTRACE": str(infrared["verified_bits_in_rle"])}


def timing_sweep() -> dict[str, str]:
    """Count actual changes of protocol, excluding names held across slots."""
    log = artifact("fpga-timing-tolerance", TOLERANCE, "sweep.jsonl.gz")
    settings = artifact("fpga-timing-tolerance", TOLERANCE, "report.md").decode("utf-8")
    counts = {name: Counter() for name in NAMES}
    cells = Counter()
    link_errors = damaged_readings = 0
    status = None
    with gzip.open(io.BytesIO(log), "rt", encoding="utf-8") as lines:
        header = json.loads(next(lines))
        if header["platform"] != "fpga" or header["clock_ns"] != 20 or header["seed"] != 6021:
            raise ValueError("unexpected sweep")
        for index in range(header["count"]):
            row = json.loads(next(lines))
            if row["type"] != "slot" or row["slot"] != index:
                raise ValueError("missing timing sweep slot")
            cells[row["cell"]] += 1
            kind = row["kind"]
            result, damaged = analyse_slot(row, status)
            link_errors += row["link_errors"]
            damaged_readings += len(damaged)
            status = result["last_status"]
            if kind == result["held"]:
                counts[kind]["held"] += 1
            elif result["accept_ns"] is not None:
                if result["wrong"]:
                    raise ValueError("an interval contains both a right and a wrong name")
                counts[kind]["correct"] += 1
            elif result["wrong"]:
                if kind != "ws2812" or result["wrong"] != ["can"]:
                    raise ValueError("review the WS2812 confusion example")
                counts[kind]["wrong"] += 1
            elif kind != "ws2812":
                raise ValueError("a signal other than WS2812 got no name")
            else:
                counts[kind]["unknown"] += 1
        end = json.loads(next(lines))
        if end["type"] != "end" or end["slots"] != header["count"] or next(lines, None):
            raise ValueError("incomplete timing sweep")
    totals = sum(counts.values(), Counter())
    missed = totals["wrong"] + totals["unknown"]
    # Report columns: bit time in % of nominal, kbit/s, switches, named, not named
    rows = re.findall(r"^\| (\w+) \| ([0-9.]+) \| [0-9.]+ \| \d+ \| \d+ \| (\d+) \|", settings, re.M)
    stretch = min(float(scale) for _, scale, not_named in rows if int(not_named)) / 100
    if len(rows) != len(cells) or sum(int(n) for _, _, n in rows) != missed:
        raise ValueError("the sweep's report and its log disagree")
    table = "".join(
        f"<tr><td>{NAMES[k]}<td>{r['correct'] + r['wrong'] + r['unknown']}"
        f"<td>{r['correct']}<td>{r['wrong']}<td>{r['unknown']}" for k, r in counts.items()
    )
    return {
        "SPEED_TABLE": table, "SWSET": str(len(cells)), "SWOK": f"{totals['correct']:,}",
        "SWN": f"{totals['correct'] + missed:,}", "SWMISS": str(missed), "SWSTRETCH": f"{stretch:.1f}",
        "SWRONG": str(totals["wrong"]), "SWNONE": str(totals["unknown"]), "SWHELD": str(totals["held"]),
        "SWERR": str(link_errors), "SWDAMAGE": word(damaged_readings),
    }


def recorder_preview() -> dict[str, str]:
    """Render three equal-scale windows from the first recorded output enables."""
    boards = {b: (check_s6_record.ARTIFACTS / f"board-{b}.jsonl").read_text(encoding="utf-8").splitlines() for b in "AB"}
    runs = [row for lines in boards.values() for row in map(json.loads, lines) if row["program"] == "as committed"]
    if not all(row["pass"] is True for row in runs):
        raise ValueError("a recorder run failed")
    first = json.loads(boards["A"][0])
    levels = [oe for length, oe, _, _ in first["trace"] for _ in range(length)]
    starts = [i for i, oe in enumerate(levels) if oe and not levels[i - 1]]
    if len(starts) != 3:
        raise ValueError("expected three isolated pulse pairs")
    svg = ['<svg viewBox="0 0 428 96" role="img" aria-label="Pin drive with idle gaps removed, 20 ns per clock">']
    leads = []                          # clocks by which pin A fell before pin B
    for j, start in enumerate(starts):
        x = 21 + j * 139
        points = []
        for label, bit, y, color in (("A", 16, 8, "var(--cy)"), ("B", 64, 39, "var(--or)")):
            path = f"M{x} {y}"
            for i in range(36):
                t = start - 4 + i
                if levels[t] & bit and not levels[t - 1] & bit:
                    points.append(t)
                if (levels[t] ^ levels[t - 1]) & bit:
                    path += f"H{x + 3.5 * i}V{y + (17 if levels[t] & bit else 0)}"
            if j == 0:
                svg.append(f'<text x="0" y="{y + 14}" fill="{color}">{label}</text>')
            svg.append(f'<path d="{path}H{x + 126}" stroke="{color}" stroke-width="2.3" fill="none"/>')
        a, b = points
        leads.append(b - a)
        caption = f"+{b - a}" if b > a else str(b - a).replace("-", "−")
        svg.append(f'<text x="{x + 63}" y="84" text-anchor="middle" fill="currentColor">{caption} clocks</text>')
    if not leads[0] > 0 > leads[1] or leads[2]:
        raise ValueError("review which pin fell first")
    return {"PULSEPAIRS": "".join(svg) + "</svg>", "LEADA": str(20 * leads[0]), "LEADB": str(-20 * leads[1]),
            "RECRUNS": str(len(runs)), "RECBOARDS": word(len(boards))}


def recognition_scores() -> dict[str, str]:
    """Show all trials, including unknowns and transport errors."""
    cards, settings = [], {}
    for run, title in (("framed", "Framed signals"), ("gapless", "UART without pauses")):
        text = artifact("fpga-chip-classifier", CLASSIFIER_DATA, f"{run}-report.md").decode("utf-8")
        settings[run] = len(set(re.findall(r"^\| (\w+ \| [0-9.]+) \|", text, re.M)))
        counts = find(r"^Signals (\d+), named (\d+), wrong name (\d+), unknown (\d+), no answer (\d+)(?:, no edge \d+)?;.*link errors (\d+)$", text)
        total, good, wrong, unknown, missing, errors = map(int, counts)
        if good + wrong + unknown != total or not total or missing:
            raise ValueError(f"review signal counts for {run}")
        cards.append(
            f'<div class="scoreline"><strong>{title}</strong><span>{good:,} / {total:,} correct</span></div>'
            f'<div class="scale" aria-hidden="true"><span style="width:{100 * good / total:.3f}%"></span></div>'
            f'<p class="dim">{unknown} unknown · {wrong} wrong · {errors} link error{"s" if errors != 1 else ""}</p>'
        )
    return {"SCORES": "".join(cards), "FRAMEDSET": str(settings["framed"]), "GAPSET": word(settings["gapless"])}


def recorder_page() -> str:
    """Regrade the two boards, then embed only the public trace fields."""
    check_s6_record.main()
    folder = check_s6_record.ARTIFACTS
    record = folder.parent.parent / "records" / f"{folder.name}.md"
    if not record.is_file():
        raise ValueError(f"missing recorder evidence {record}")
    rows = []
    for board in "AB":
        for line in (folder / f"board-{board}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            rows.append({key: row[key] for key in ("run", "board", "trace", "expected_crc", "hw_crc", "utc")})
    template = Path(__file__).with_name("recorder.html").read_text(encoding="utf-8")
    if template.count("@@ROWS@@") != 1 or template.count("@@RECORD@@") != 1:
        raise ValueError("recorder replay needs its trace data and evidence link")
    url = f"{REPO}/blob/main/{record.relative_to(ROOT).as_posix()}"
    data = json.dumps(rows, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace("@@RECORD@@", url).replace("@@ROWS@@", data)


def demo_problems() -> list[str]:
    """The demo's default log must be the run its evidence record holds, byte for byte."""
    saved = RECORDS / "fpga-follow-demo" / "artifacts" / DEMO / "run.jsonl"
    served = ROOT / "site" / DEMO_LOG
    record = RECORDS / "fpga-follow-demo" / "records" / f"{DEMO_LINK}.md"
    bad = []
    if not (saved.is_file() and served.is_file() and saved.read_bytes() == served.read_bytes()):
        bad.append(f"site/{DEMO_LOG} is not the run saved with record {DEMO}")
    elif not record.is_file():
        bad.append(f"missing demo evidence record {DEMO_LINK}")
    else:
        meta = json.JSONDecoder().raw_decode(record.read_text(encoding="utf-8").split("<!-- record-meta", 1)[1].lstrip())[0]
        hashes = {item["path"]: item["content_hash"] for item in meta["provenance"]["inputs"]}
        if hashes.get(saved.relative_to(ROOT).as_posix()) != "sha256:" + hashlib.sha256(saved.read_bytes()).hexdigest():
            bad.append(f"record {DEMO_LINK} does not list {saved.relative_to(ROOT).as_posix()}")
    if f'const DEFAULT_LOG = "{DEMO_LOG}";' not in (ROOT / "site/js/main.js").read_text(encoding="utf-8"):
        bad.append(f"the demo does not play {DEMO_LOG} by default")
    if f"/fpga-follow-demo/records/{DEMO_LINK}.md" not in (ROOT / "site/index.html").read_text(encoding="utf-8"):
        bad.append("the demo does not link to its run's record")
    return bad


def check(html: str) -> list[str]:
    """Problems with the page; empty means none."""
    bad = []
    if "-->" in html or html.count("<!--") != 1:
        bad.append("the page must hold one comment, the unclosed one at its end")
    if re.search(r"""(?:src=|srcset=|url\(|@import|<link[^>]*href=)["']?\s*(?:https?:)?//""", html):
        bad.append("the page loads something from another server")
    for path in re.findall(re.escape(f"{REPO}/blob/main/") + r"([^\"#]+)", html):
        if not (ROOT / path).is_file():
            bad.append(f"broken link to {path}")
    for name in re.findall(r'(?:href|src|srcset)="([^":#]+)(?:#[^"]*)?"', html):
        if name not in {*FILES, *TRACK_FILES, "demo/", "demo/captures.html", "demo/recognition.html",
                        "demo/identify.html", "recorder.html", "black-page.html", "tinytapeout.gds", "protocols.html"}:
            bad.append(f"link to a file the site does not have: {name}")
    for anchor in re.findall(r'href="#([^"]+)"', html):
        if f'id="{anchor}"' not in html:
            bad.append(f"link to a section the page does not have: {anchor}")
    return bad


FILES = {"classifier.svg": "docs/submission/classifier-accuracy-vs-time.svg", "die.jpg": "docs/product/img/die.jpg", "instrument.jpg": "site/home/instrument.jpg", "datasheet.pdf": "docs/product/datasheet.pdf",
         "programming-guide.pdf": "docs/product/programming-guide.pdf", "product-brief.pdf": "docs/product/product-brief.pdf"}


# Explicit list so --check covers frames referenced only from controls.
ART_FILES = {"art.js", "art.css", "metal.svg", "straps.svg", "bright.webp",
             "bright-covered.webp", "trace-study.png"}
FRAMES = {f"{mode}-{angle}.webp" for mode in ("owl", "wordmark") for angle in range(120, 151)}
TRACK_FILES = {f"die-art/s6/{Path(frame).stem}.svg" for frame in FRAMES}
ART_FILES.update(FRAMES)
ART_FILES.update("s6/" + name for name in FRAMES | {"bright.webp", "metal.svg"})
FILES.update({f"die-art/{name}": f"site/home/die-art/{name}" for name in sorted(ART_FILES)})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()
    data = ROOT / "site/sample/icepi.json"
    measured = explorer.regrade(data)
    replay = ROOT / "site/sample/recognition.json"
    records = check_recognition(replay)
    recorder = recorder_page()
    timing = performance.render(performance.load())
    programs, catalog = explorer.render(PROTOCOLS, REPO, measured)
    html = page(measured, records, catalog)
    tracks = track_frames(ROOT / "site/home")
    index = re.findall(r'href="protocols[.]html#([a-z0-9_]+)"', html)
    rows = re.findall(r'<details class="item" id="([a-z0-9_]+)"', programs)
    if not rows or index != rows or len(set(rows)) != len(rows):
        raise ValueError("home page and protocol library have different programs")
    def pack(name, contents):
        html = (ROOT / "site" / name).read_text(encoding="utf-8")
        slot = '<script type="application/json" id="archive">'
        if html.count(slot + "</script>") != 1:
            raise ValueError(f"missing recording slot in {name}")
        return html.replace(slot, slot + contents.replace("<", "\\u003c"))

    # All three instruments work from disk in the built site.
    scope = pack("captures.html", data.read_text(encoding="utf-8"))
    recognition = pack("recognition.html", replay.read_text(encoding="utf-8"))
    view = report.build()
    keys = {r["key"] for r in view["rows"]}
    links = set(re.findall(r'href="demo/identify[.]html#([a-z0-9_.]+)"', programs))
    links.discard("scanner")
    if links - keys or len(links) != len(set(k.split(".")[0] for k in measured)) + len(PROTOCOLS):
        raise ValueError("incomplete links to protocol identification")
    identify = pack("identify.html", json.dumps(view, separators=(",", ":")))
    bad = check(html) + demo_problems() + [f"missing {p}" for p in FILES.values() if not (ROOT / p).is_file()]
    for problem in bad:
        print(f"FAIL: {problem}", file=sys.stderr)
    if bad:
        return 1
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "index.html").write_text(html, encoding="utf-8")
        (args.out / "recorder.html").write_text(recorder, encoding="utf-8")
        (args.out / "black-page.html").write_text(timing, encoding="utf-8")
        shutil.copyfile(performance.SUMMARY, args.out / "percussion.json")
        (args.out / "protocols.html").write_text(programs, encoding="utf-8")
        (args.out / "die-art/s6").mkdir(parents=True, exist_ok=True)
        for name, frame in tracks.items():
            (args.out / name).write_text(frame, encoding="ascii")
        for name, source in FILES.items():
            shutil.copyfile(ROOT / source, args.out / name)
        shutil.copytree(ROOT / "site", args.out / "demo", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("home", "tests", "README.md"))
        (args.out / "demo/captures.html").write_text(scope, encoding="utf-8")
        (args.out / "demo/recognition.html").write_text(recognition, encoding="utf-8")
        (args.out / "demo/identify.html").write_text(identify, encoding="utf-8")
    print("PASS: home page built from the committed evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
