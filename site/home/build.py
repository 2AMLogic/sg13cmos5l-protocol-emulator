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
import hashlib
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path
from urllib.parse import quote

import explorer

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "verification" / "records"
FOLLOW = "20261227-211016-b43805c"
CAN = "20261227-190958-20bd873"
TRACK = "20261227-053900-582146c"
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
    """The contest sections: facts read from the README, the UART program and the candidate layout and timing records."""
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

    # The older assurance summary belongs to the four-SRAM layout. Read
    # the five-SRAM candidate from its actual flow and corner sweep instead.
    timing = RECORDS / "librelane-corner-timing"
    artifacts = timing / "artifacts/20261228-203000-222e0d4"
    run = json.loads((artifacts / "gds-run-commit-id.json").read_text())
    metrics = json.loads((artifacts / "final-metrics.json").read_text())
    sweep = (timing / "records/20261228-203500-222e0d4.md").read_text()
    if not run["commit"].startswith("222e0d44c") or metrics["design__instance__count__macros"] != 6:
        raise ValueError("review candidate identity, memory count and owl macro")
    for check in ("setup", "hold"):
        margins = [float(v) for k, v in metrics.items() if k.startswith(f"timing__{check}__ws__corner:")]
        if len(margins) != 3 or min(margins) <= 0:
            raise ValueError(f"expected three positive {check} margins")
    width, height = map(float, metrics["design__die__bbox"].split()[2:])
    slow = find(r"^\| .slow_1p08V_125C. \| ([0-9.]+) \|", sweep)[0]
    return {
        "NP": str(len(PROTOCOLS)), "PROTO": proto, "CODE": "\n".join(code), "CYC": f"{total} cycles",
        "RUN": run["workflow_url"], "DIE": f"{width / 1000:.2f} × {height / 1000:.2f} mm",
        "REV": run["commit"][:9], "CELLS": f"{metrics['design__instance__count__stdcell']:,}",
        "USED": f"{metrics['design__instance__utilization']:.1%}",
        "SLACK": slow, "MARGIN": f"{metrics['timing__setup__ws']:.4f}",
        "THM": find(r"^\| Lean 4 theorems .*\| (\d+) \|$", readme)[0],
        "LEC": find(r"^\| Equivalence against .*\| (\d+ of \d+) port bundles", readme)[0],
        "BUG": find(r"^\| Planted .*\| (\d+ of \d+) \|$", readme)[0],
    }


def page(measured) -> str:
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
    fill = {
        "N": f"{len(ten) + len(one):,}", "N10": f"{len(ten):,}", "N1": f"{len(one):,}", "QUIET": f"{len(quiet):,}",
        "CAN": acked, "HOLD": "1", "SIM": str(sum(int(r[0]) for r in rows)), "E1": f"{int(err1):,}", "E2": err2,
        "DROP1": drop1, "FAIL1": fail1, "TRY1": try1,
        "TBL": table, "NAMES": json.dumps(NAMES, ensure_ascii=False), "DATA": json.dumps(data, separators=(",", ":")),
        "REPO": REPO, "WB": WORKBENCH, "REL": f"{REPO}/releases/latest", "B": f"{REPO}/blob/main/",
        "V": f"{REPO}/blob/main/verification/records/", "FD": FOLLOW, "CR": CAN, "TR": TRACK,
        "VIEW": "https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&amp;model=" + quote(PAGES + "tinytapeout.oas", safe=""),
    }
    fill["FPGAPROGS"] = str(len({name.split(".")[0] for name in measured}))
    fill["FPGACASES"] = str(len(measured))
    fill.update(entry())
    home = Path(__file__).parent
    # The reference die image and the color study can be from different revisions.
    expected = (home / "die-art/layout.sha256").read_text(encoding="ascii").strip()
    if not re.fullmatch("[a-f0-9]{64}", expected):
        raise SystemExit("Invalid artwork digest in die-art/layout.sha256")
    actual = hashlib.sha256((ROOT / "art/tt_2am_owl_emblem.gds").read_bytes()).hexdigest()
    fill["ART_STATUS"] = ("The grating pattern matches the chip’s artwork file." if expected == actual
                          else "This is a proposed color version of the owl in the layout above.")
    html = (home / "template.html").read_text(encoding="utf-8")
    html = html.replace("@@ART@@", (home / "die-art.html").read_text(encoding="utf-8"))
    html = re.sub(r"@@([A-Z0-9_]+)@@", lambda m: fill[m[1]], html)
    return html.rstrip() + END + "\n"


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
        if name not in {*FILES, "demo/", "demo/captures.html", "tinytapeout.gds", "protocols.html"}:
            bad.append(f"link to a file the site does not have: {name}")
    for anchor in re.findall(r'href="#([^"]+)"', html):
        if f'id="{anchor}"' not in html:
            bad.append(f"link to a section the page does not have: {anchor}")
    return bad


FILES = {"die.jpg": "docs/product/img/die.jpg", "instrument.jpg": "site/home/instrument.jpg", "datasheet.pdf": "docs/product/datasheet.pdf",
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
    data = ROOT / "site/sample/icepi.json"
    measured = explorer.regrade(data)
    html = page(measured)
    programs = explorer.render(PROTOCOLS, REPO, measured)
    scope = (ROOT / "site/captures.html").read_text(encoding="utf-8")
    # In the built site, this standalone scope works from disk too.
    slot = '<script type="application/json" id="archive">'
    if scope.count(slot + "</script>") != 1:
        raise ValueError("missing scope archive slot")
    scope = scope.replace(slot, slot + data.read_text(encoding="utf-8").replace("<", "\\u003c"))
    bad = check(html) + [f"missing {p}" for p in FILES.values() if not (ROOT / p).is_file()]
    for problem in bad:
        print(f"FAIL: {problem}", file=sys.stderr)
    if bad:
        return 1
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "index.html").write_text(html, encoding="utf-8")
        (args.out / "protocols.html").write_text(programs, encoding="utf-8")
        (args.out / "die-art").mkdir(exist_ok=True)
        for name, source in FILES.items():
            shutil.copyfile(ROOT / source, args.out / name)
        shutil.copytree(ROOT / "site", args.out / "demo", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("home", "tests", "README.md"))
        (args.out / "demo/captures.html").write_text(scope, encoding="utf-8")
    print("PASS: home page built from the committed evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
