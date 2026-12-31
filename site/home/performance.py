"""Build an interactive timing report. Publish only aggregate measurements.

python3 site/home/performance.py --verify PATH   regrade a local bench folder
python3 site/home/performance.py --preview PATH  make a local copy with playback
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[1]
SUMMARY = HOME / "percussion.json"
Q = 27720
BARS = 30


def measure(folder):
    """Regrade private firmware and bridge replies locally. Keep them out of the site."""
    if not __debug__:
        raise RuntimeError("enable assertions")
    sys.path.insert(0, str(ROOT / "fpga/icepi_zero/examples"))
    from capture_examples import digest, stimulus, unpack
    from engine import Case, simulate
    case = Case(Q * 4 + 3, None)
    rows = json.loads((folder / "test/replies.json").read_text())
    actual = []
    words_used = []
    hits = 0
    for number, entry in enumerate(rows, 1):
        firmware = folder / "firmware" / f"bar-{number:02}.hex"
        words = [int(w, 16) for w in firmware.read_text().split()]
        words_used.append(len(words))
        raw = entry["raw"]
        if (number != entry["number"] or digest(words) != entry["program"]
                or raw["first"] or raw["last"] != case.cycles):
            raise ValueError("bar metadata mismatch")
        trace = unpack(raw, words, stimulus(case, 0))
        if trace != simulate(words, case) or trace.events[0] != (0, 0, 0, 0):
            raise ValueError("board and instruction simulator disagree")
        for rise, fall in zip(trace.events[1::2], trace.events[2::2], strict=True):
            tick, mask, uio, enable = rise
            if tick < 3 or uio or enable or not mask or fall != (tick + 8, 0, 0, 0):
                raise ValueError("invalid trigger")
            actual.append((number, tick, tick + 8, mask))
            hits += mask.bit_count()
    sheet = folder / "timing.csv"
    with sheet.open(newline="") as f:
        expected = [tuple(map(int, r[:4])) for r in list(csv.reader(f))[1:]]
    if expected != actual:
        raise ValueError("timing export differs from hardware")
    return dict(words=words_used, hits=hits, instants=len(actual),
                csv_sha256=sha256(sheet.read_bytes()).hexdigest(),
                wav_sha256=sha256((folder / "readback.wav").read_bytes()).hexdigest())


def load():
    info = json.loads(SUMMARY.read_text())
    if (info.keys() != {"words", "hits", "instants", "csv_sha256", "wav_sha256"} or
            len(info["words"]) != BARS or any(type(x) is not int or not 1 <= x <= 1024 for x in info["words"]) or
            not 0 < info["instants"] <= info["hits"] <= 8 * info["instants"] or
            any(len(bytes.fromhex(info[key])) != 32 for key in ("csv_sha256", "wav_sha256"))):
        raise ValueError("unexpected timing summary")
    return dict(info, q=Q)


def render(info, *, local=False):
    page = (HOME / "black-page.html").read_text(encoding="utf8")
    slot = '<script type="application/json" id="local-data"></script>'
    if page.count(slot) != 1 or page.count("@@PUBLIC@@") != 1 or page.count("@@LOCAL@@") != 1:
        raise ValueError("timing template must contain one empty local data slot")
    return page.replace("@@PUBLIC@@", json.dumps(info)).replace("@@LOCAL@@", "1" if local else "0")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--verify", type=Path)
    g.add_argument("--preview", type=Path)
    opts = p.parse_args()
    folder = (opts.verify or opts.preview).resolve()
    info = load()
    if dict(measure(folder), q=Q) != info:
        raise ValueError("hardware results differ from saved summary")
    if opts.preview:
        # The offline entry references a recording outside the public site.
        if folder.is_relative_to(ROOT):
            raise ValueError("keep the local study outside the repository")
        target = folder / "entry" / "black-page.html"
        if not (target.parent / "index.html").is_file():
            raise ValueError("build the entry into the local study's entry/ directory first")
        if not (folder / "readback.wav").is_file():
            raise ValueError("missing local audio")
        player = render(info, local=True)
        csv_text = json.dumps((folder / "timing.csv").read_bytes().decode()).replace("<", "\\u003c")
        target.write_text(player.replace('id="local-data">', 'id="local-data">' + csv_text))
    print(f"Verified {len(info['words'])} programs and {info['hits']} rising pins")


if __name__ == "__main__":
    main()
