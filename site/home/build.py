#!/usr/bin/env python3
"""Build the project's home page from the committed test logs (issue #898).

    python3 site/home/build.py --out DIR    write the whole site to DIR
    python3 site/home/build.py --check      build in memory and check it (used by lint)

Every result on the page is counted here from the evidence, not typed in. The page
uses board pair 2 only, and says why: pair 1's link was faulty. Nothing is loaded
from another server.

DIR gets index.html, the layout picture, a render of the workbench-io board (cropped
from docs/images/main-board-top.png in that repository), the three product PDFs and
`demo/` (the scene in `site/`). The `viewer` job of `.github/workflows/gds.yaml` builds into
`gh-pages/`, and then the Tiny Tapeout viewer action adds its three files there and
publishes everything together. That action APPENDS a page that redirects to its 3D
viewer to index.html. The page therefore ends in an unclosed comment, which makes
browsers ignore whatever follows it. Standard library only.
"""

from __future__ import annotations

import argparse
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
REPO = "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator"
WORKBENCH = "https://github.com/2AMLogic/workbench-io"
PAGES = "https://2amlogic.github.io/sg13cmos5l-protocol-emulator/"
NAMES = {"uart": "UART", "can": "CAN", "i2c": "I²C", "spi": "SPI", "ws2812": "WS2812"}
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
    fill = {
        "N": f"{len(ten) + len(one):,}", "N10": f"{len(ten):,}", "N1": f"{len(one):,}", "QUIET": f"{len(quiet):,}",
        "CAN": acked, "HOLD": "1", "SIM": str(sum(int(r[0]) for r in rows)), "E1": f"{int(err1):,}", "E2": err2,
        "DROP1": drop1, "FAIL1": fail1, "TRY1": try1,
        "TBL": table, "NAMES": json.dumps(NAMES, ensure_ascii=False), "DATA": json.dumps(data, separators=(",", ":")),
        "REPO": REPO, "WB": WORKBENCH, "REL": f"{REPO}/releases/latest", "B": f"{REPO}/blob/main/",
        "V": f"{REPO}/blob/main/verification/records/", "FD": FOLLOW, "CR": CAN, "TR": TRACK,
        "VIEW": "https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&amp;model=" + quote(PAGES + "tinytapeout.oas", safe=""),
    }
    html = (Path(__file__).parent / "template.html").read_text(encoding="utf-8")
    html = re.sub(r"@@([A-Z0-9]+)@@", lambda m: fill[m[1]], html)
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
    for name in re.findall(r'(?:href|src)="([^":]+)"', html):
        if name not in {*FILES, "demo/", "tinytapeout.gds"}:
            bad.append(f"link to a file the site does not have: {name}")
    return bad


FILES = {"die.jpg": "docs/product/img/die.jpg", "instrument.jpg": "site/home/instrument.jpg", "datasheet.pdf": "docs/product/datasheet.pdf",
         "programming-guide.pdf": "docs/product/programming-guide.pdf", "product-brief.pdf": "docs/product/product-brief.pdf"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()
    html = page()
    bad = check(html) + [f"missing {p}" for p in FILES.values() if not (ROOT / p).is_file()]
    for problem in bad:
        print(f"FAIL: {problem}", file=sys.stderr)
    if bad:
        return 1
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "index.html").write_text(html, encoding="utf-8")
        for name, source in FILES.items():
            shutil.copyfile(ROOT / source, args.out / name)
        shutil.copytree(ROOT / "site", args.out / "demo", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("home", "tests", "README.md"))
    print("PASS: home page built from the committed evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
