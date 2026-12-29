#!/usr/bin/env python3
"""Build the project's home page from the committed test logs (issue #898).

    python3 site/home/build.py --out DIR    write the whole site to DIR
    python3 site/home/build.py --check      build in memory and check it (used by lint)

Test results are counted here from the evidence, and the design facts are read from the
README, the UART program and the sign-off summary; neither is typed in. The page
uses board pair 2 only, and says why: pair 1's link was faulty. Nothing is loaded
from another server.

DIR gets index.html, the interactive die art, the layout picture, a render of the workbench-io board (cropped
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
import hashlib
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "verification" / "records"
FOLLOW = "20261227-211016-b43805c"
CAN = "20261227-190958-20bd873"
TRACK = "20261227-053900-582146c"
CONTEST = "20261226-224403-0e98092"
#: the run the demo plays by default, and the record it belongs to
DEMO = "20261229-065308-daf5f31"
DEMO_LOG = "recorded/follow-sim.jsonl"
REPO = "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator"
WORKBENCH = "https://github.com/2AMLogic/workbench-io"
PAGES = "https://2amlogic.github.io/sg13cmos5l-protocol-emulator/"
NAMES = {"uart": "UART", "can": "CAN", "i2c": "I²C", "spi": "SPI", "ws2812": "WS2812"}
# Name, rate as the README's protocol table gives it, program, row in that table.
PROTOCOLS = [
    ("UART", "1 Mbaud", "uart_tx", 1), ("SPI, all four modes", "12.5 MHz", "spi_mode0_burst3", 3), ("I²C", "400 kHz", "i2c_fast", 4),
    ("WS2812 LEDs", "793.7 kbit/s", "ws2812", 5), ("PS/2 device", "12.2–12.4 kHz", "ps2_device", 6),
    ("SWD debug probe", "5.56 MHz", "swd_probe", 7), ("Low-speed USB, sending", "1.515 Mbit/s", "usb_ls_tx", 8),
    ("CAN 2.0A", "125 kbit/s", "can_2a", 9), ("1-Wire", "15.0–16.6 kbit/s", "onewire_master", 10),
    ("Modbus RTU", "115.2 kbaud", "modbus_rtu", 11), ("DMX512 lighting", "250 kbaud", "dmx512_tx", 12),
    ("DALI lighting", "1,200 bit/s", "dali_master", 13), ("MIDI", "31.25 kbaud", "midi_tx", 14),
    ("NEC infrared", "37.99 kHz", "nec_ir", 15), ("I²S audio, sending", "3.125 MHz", "i2s_tx", 15), ("JTAG", "5.56 MHz", "jtag_probe", 16)]
END = "\n<!-- Anything appended below is ignored; see site/home/build.py."


def slots(archive: tarfile.TarFile, name: str) -> list[dict]:
    member = next(m for m in archive.getmembers() if Path(m.name).name == name)
    rows = [json.loads(line) for line in archive.extractfile(member)]
    return [r for r in rows if r.get("type") == "slot"]


def switches(rows: list[dict]) -> list[dict]:
    """A protocol whose name Board B already held is not a switch."""
    return [r for r in rows if r["kind"] in NAMES and r["held"] != r["kind"]]


def pct(values: list[int], p: int) -> float:
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * p // 100) - 1)] / 100


def find(pattern: str, text: str) -> tuple[str, ...]:
    match = re.search(pattern, text, re.M)
    if not match:
        raise SystemExit(f"build.py: the record no longer holds {pattern!r}")
    return match.groups()


def entry() -> dict[str, str]:
    """The contest sections: facts read from the README, the UART program and the sign-off summary."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8").replace("`", "")
    rows = {int(ln.split("|")[1]): ln for ln in readme.splitlines() if re.match(r"\| \d+ \| \*\*", ln)}
    assert set(rows) == {p[3] for p in PROTOCOLS} | {2}, "the README's protocol table changed"  # row 2 is UART receive
    for name, rate, program, row in PROTOCOLS:
        assert all(x in rows[row] for x in (rate, f"{program}.asm", "SDF")), f"{name}: the README row no longer matches"
    proto = "".join(f'<a href="{REPO}/blob/main/firmware/asm/{p}.asm"><b>{n}</b><span>{r}{" carrier" if n.startswith("NEC") else ""}'
                    f'{" bit clock" if "I²S" in n else ""}</span></a>' for n, r, p, _ in PROTOCOLS)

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

    audit = json.loads((ROOT / "docs/data/silicon_assurance_summary.json").read_text(encoding="utf-8"))
    signoff, head = audit["signoff_provenance"], audit["headline_summary"]
    width, height = signoff["die_bbox_um"][2:]
    return {
        "CORNERS": find(r"x (\d+) corners", head["track1b_multi_engine_sdf"])[0],
        "NP": str(len(PROTOCOLS)), "PROTO": proto, "CODE": "\n".join(code), "CYC": f"{total} cycles",
        "RUN": f"{REPO}/actions/runs/{signoff['ci_run_id']}", "DIE": f"{width / 1000:.2f} × {height / 1000:.2f} mm",
        "CELLS": f"{signoff['stdcell_instance_count']:,}",
        "SLACK": f"{float(find(r'Setup WS [+]([0-9.]+) ns slow', head['track5_sta_timing'])[0]):.1f}",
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


def limits(record: str) -> dict[str, str]:
    """The figures in the page's list of limits."""
    track = (RECORDS / "fpga-protocol-tracking" / "records" / f"{TRACK}.md").read_text(encoding="utf-8")
    assert "no wrong name while a known protocol was playing" in track
    missed, changes = find(r"missed (\d+) of (\d+) changes to UART", track)
    fpga = (ROOT / "fpga/icepi_zero/README.md").read_text(encoding="utf-8")
    sent, arrives = find(r'the WS2812 sender\'s (\d+) ns "0" pulse arrives as about (\d+) ns', fpga)
    high = find(r"\(0: (\d+) high", (ROOT / "fpga/icepi_zero/firmware/ws2812_sender.asm").read_text(encoding="utf-8"))[0]
    assert int(sent) == 20 * int(high), "the WS2812 sender's short pulse changed"
    day = find(r"^- \*\*Timestamp / author\*\*: (\d{4}-\d{2}-\d{2}),", record)[0]
    return {
        "MISS": missed, "CHANGES": changes, "PSENT": sent, "PGOT": arrives,
        "DAY": datetime.date.fromisoformat(day).strftime("%-d %B %Y"),
        "PAIRH": find(r"[Ii]n a further (\w+)-hour test", record)[0],
    }


def art_status(home: Path) -> str:
    """What the page says about the color images. The reference die image and the
    color study can be from different revisions."""
    record = home / "die-art/layout.sha256"
    expected = record.read_text(encoding="ascii").strip() if record.is_file() else ""
    if not re.fullmatch("[a-f0-9]{64}", expected):
        raise SystemExit("Missing or invalid die-art/layout.sha256: rerun site/home/render_art.py")
    actual = hashlib.sha256((ROOT / "art/tt_2am_owl_emblem.gds").read_bytes()).hexdigest()
    return ("The grating pattern matches the chip’s artwork file." if expected == actual
            else "This is a proposed color version of the owl in the layout above.")


def page() -> str:
    follow = RECORDS / "fpga-follow-demo"
    with tarfile.open(follow / "artifacts" / FOLLOW / "logs.tar.gz") as archive:
        slow, fast = (slots(archive, f) for f in ("formal-pair2.jsonl", "pairs-pair2.jsonl"))
        hold = slots(archive, "hold-pair2.jsonl")
    ten, one = switches(slow), switches(fast)
    every = slow + fast + hold
    quiet = [r for r in slow + fast if r["kind"] not in NAMES]
    # The page's sentences are only true while these hold.
    assert all(r["accept_ns"] is not None for r in ten + one + switches(hold)), "a switch was missed"
    assert not any(r["wrong"] or r["dropped"] for r in every), "a wrong or dropped name"
    assert not any(name for r in quiet for _, name in r["names"]), "noise or silence got a name"
    data = {k: [round(r["accept_ns"] / 1e4) for r in ten + one if r["kind"] == k] for k in NAMES}

    record = (follow / "records" / f"{FOLLOW}.md").read_text(encoding="utf-8")
    can = (RECORDS / "fpga-can-handshake" / "records" / f"{CAN}.md").read_text(encoding="utf-8")
    drop1, err1 = find(r"^\| 1 \| can \|.*\| (\d+) \| (\d+) \|$", record)
    hours, drops, err2 = find(r"^\| 2 \| can \| \d+ \| ([\d.]+) \|.*\| (\d+) \| (\d+) \|$", record)
    acked = find(r"^\| Second board running, acknowledged \| \d+ \| (\d+) \|", can)[0]
    fail1, failed = find(r"^\| Second board running, failed \| (\d+) \| (\d+) \|", can)
    try1 = find(r"^\| Rounds run \| (\d+) \|", can)[0]
    assert (drops, failed, f"{float(hours):.0f}") == ("0", "0", "1")
    sim = record[record.index("## Simulation of the same firmware"):]
    rows = re.findall(r"^\| (?:uart|can|i2c|spi|ws2812) \| (\d+) \| (\d+) \| (\d+) \| (\d+) \|", sim, re.M)
    assert len(rows) == 5 and all(r[1:] == ("0", "0", "0") for r in rows)

    table = "".join(f"<tr><td>{NAMES[k]}<td>{len(v):,}<td>{pct(v, 50):.2f}<td>{pct(v, 95):.2f}<td>{max(v) / 100:.2f}"
                    for k, v in data.items())
    interval = {}
    with tarfile.open(follow / "artifacts" / FOLLOW / "logs.tar.gz") as archive:
        for key, name in (("SLOW", "formal-pair2.jsonl"), ("FAST", "pairs-pair2.jsonl")):
            member = next(m for m in archive.getmembers() if Path(m.name).name == name)
            interval[key] = f"{json.loads(archive.extractfile(member).readline())['mean_slot_s']:g}"
    fill = {
        "N": f"{len(ten) + len(one):,}", "N10": f"{len(ten):,}", "N1": f"{len(one):,}", "QUIET": f"{len(quiet):,}",
        "CAN": acked, "HOLD": f"{float(hours):.0f}", "SIM": str(sum(int(r[0]) for r in rows)), "E1": f"{int(err1):,}", "E2": err2,
        "DROP1": drop1, "FAIL1": fail1, "TRY1": try1,
        "TBL": table, "NAMES": json.dumps(NAMES, ensure_ascii=False), "DATA": json.dumps(data, separators=(",", ":")),
        "REPO": REPO, "WB": WORKBENCH, "REL": f"{REPO}/releases/latest", "B": f"{REPO}/blob/main/",
        "V": f"{REPO}/blob/main/verification/records/", "FD": FOLLOW, "CR": CAN, "TR": TRACK,
        "VIEW": "https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&amp;model=" + quote(PAGES + "tinytapeout.oas", safe=""),
    }
    fill.update(entry())
    fill.update(contest())
    fill.update(limits(record))
    fill.update(interval)
    fill["DEMO"] = DEMO
    home = Path(__file__).parent
    fill["ART_STATUS"] = art_status(home)
    html = (home / "template.html").read_text(encoding="utf-8")
    html = html.replace("@@ART@@", (home / "die-art.html").read_text(encoding="utf-8"))
    html = re.sub(r"@@([A-Z0-9_]+)@@", lambda m: fill[m[1]], html)
    return html.rstrip() + END + "\n"


def demo_problems() -> list[str]:
    """The demo's default log must be the run its evidence record holds, byte for byte."""
    saved = RECORDS / "fpga-follow-demo" / "artifacts" / DEMO / "run.jsonl"
    served = ROOT / "site" / DEMO_LOG
    bad = []
    if not (saved.is_file() and served.is_file() and saved.read_bytes() == served.read_bytes()):
        bad.append(f"site/{DEMO_LOG} is not the run saved with record {DEMO}")
    if f'const DEFAULT_LOG = "{DEMO_LOG}";' not in (ROOT / "site/js/main.js").read_text(encoding="utf-8"):
        bad.append(f"the demo does not play {DEMO_LOG} by default")
    if f"/fpga-follow-demo/records/{DEMO}.md" not in (ROOT / "site/index.html").read_text(encoding="utf-8"):
        bad.append("the demo does not link to its run's record")
    return bad


def check(html: str) -> list[str]:
    """Problems with the page; empty means none."""
    bad = []
    if "-->" in html or html.count("<!--") != 1:
        bad.append("the page must hold one comment, the unclosed one at its end")
    if re.search(r"""(?:src=|url\(|@import|<link[^>]*href=)["']?\s*(?:https?:)?//""", html):
        bad.append("the page loads something from another server")
    for path in re.findall(re.escape(f"{REPO}/blob/main/") + r"([^\"#]+)", html):
        if not (ROOT / path).is_file():
            bad.append(f"broken link to {path}")
    for name in re.findall(r'(?:href|src)="([^":#]+)"', html):
        if name not in {*FILES, "demo/", "tinytapeout.gds"}:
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
ART_FILES.update(f"{mode}-{angle}.webp" for mode in ("owl", "wordmark") for angle in range(120, 151))
FILES.update({f"die-art/{name}": f"site/home/die-art/{name}" for name in sorted(ART_FILES)})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()
    html = page()
    bad = check(html) + demo_problems() + [f"missing {p}" for p in FILES.values() if not (ROOT / p).is_file()]
    for problem in bad:
        print(f"FAIL: {problem}", file=sys.stderr)
    if bad:
        return 1
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "index.html").write_text(html, encoding="utf-8")
        (args.out / "die-art").mkdir(exist_ok=True)
        for name, source in FILES.items():
            shutil.copyfile(ROOT / source, args.out / name)
        shutil.copytree(ROOT / "site", args.out / "demo", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("home", "tests", "README.md"))
    print("PASS: home page built from the committed evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
