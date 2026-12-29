#!/usr/bin/env python3
"""Build the on-chip classifier's images from its programs and its tables.

    python3 firmware/tools/gen_classifier.py [--check]

Sources: firmware/asm/classifier/*.asm, verification/classifier/on_chip.py (the
integer model and its log and histogram tables) and on_chip_tables.json (the
trained tables and limits). Outputs: firmware/build/classifier_measure.hex for
engine 2, classifier_decide.hex for engine 3, and classifier_listen.hex, an
engine 0 program that starts the other three again after every pause.

Two directives are filled in here: `.tables` becomes a page's data words, `.tests 4` becomes four copies of the table test.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "firmware/tools"), str(ROOT / "verification/classifier")]
import on_chip  # noqa: E402
import pages  # noqa: E402

ASM, BUILD = ROOT / "firmware/asm/classifier", ROOT / "firmware/build"
TABLES = ROOT / "verification/classifier/on_chip_tables.json"
ROW1, ROW3, END, FIRST = 233, 249, 222, 2
DEPTH, PER_PAGE = 4, 11
CODES = {"uart": 0x02, "can": 0x04, "i2c": 0x05, "spi": 0x06, "ws2812": 0x80, "unknown": 0xC0}
BASE = on_chip.SHORTEST

# One test of a table at R3: index R0 doubles, plus 1 if measurement > limit.
TEST = """test{i}:  WCTL  PM_ADDR, R3
        SHF   R0, LEFT
        RCTL  R1, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        WCTL  PM_ADDR, R1
        RCTL  R1, PM_DATA_HI
        ADD   R2, R1
        LDI   R1, 0x80
        AND   R2, R1
        LDI   R1, 1
        BZ    no{i}
        ADD   R0, R1
no{i}:   ADD   R3, R1
"""


def words(values):
    return "".join(f"        .word {v:#06x}\n" for v in values)


def measure_pages():
    text = {n: (ASM / f"{n}.asm").read_text() for n in ("front", "look", "rare")}
    equ, _ = pages._constants([("front", text["front"])])
    assert equ["LIST"] == on_chip.LIST
    data = [0] * (equ["LISTA"] + equ["LIST"])
    data[equ["M"]] = (on_chip.NO_GAP - BASE) << 8
    data[equ["NEXT"]] = on_chip.LOOKS[0] << 8
    text["rare"] = text["rare"].replace(".tables\n", words(data))
    log = []
    for i in range(256):
        high = on_chip.HIGH[i] if i >= 32 else on_chip.BIN[i] + equ["ROW"] + 4
        log.append(high << 8 | max(on_chip.LOW[i] - BASE, 0))
    return [*text.items(), ("log", words(log))]


def table_words(trees, row, depth=DEPTH):
    out = []
    for features, limits, leaves in trees:
        assert len(features) == depth and len(leaves) == 1 << depth
        # the first test read is the top bit of the index
        for f, limit in reversed(list(zip(features, limits))):
            assert 0 <= limit <= 126, limit
            out.append((row + f) << 8 | 127 - limit)
        for leaf in leaves:
            a, b, c = leaf[0] + 16, leaf[1] + 16, (leaf[2] if len(leaf) > 2 else 0) + 32
            assert 0 <= a < 32 and 0 <= b < 32 and 0 <= c < 64
            out.append((c >> 3) << 13 | a << 8 | b << 3 | c & 7)
    return out


def check_range(trees):
    """Every total any row can reach must fit a signed byte."""
    for c in range(len(trees[0][2][0])):
        low = sum(min(l[c] for l in t[2]) for t in trees)
        high = sum(max(l[c] for l in t[2]) for t in trees)
        if low < -128 or high > 127:
            raise ValueError(f"class {c}: totals from {low} to {high} do not fit a byte")


def settings(tables, classes, page, leaves, row, first):
    """The eight words decide.asm reads for one wire or for several."""
    n = len(tables["trees"])
    assert 1 <= tables["limit"] <= 127
    names = [*classes[:-1], *["unknown"] * (4 - len(classes[:-1]))]
    return [page << 8 | leaves, row << 8 | first, (-16 * n & 255) << 8 | -32 * n & 255, tables["limit"] << 8,
            *(CODES[c] << 8 for c in names)]


def decide_pages(tables):
    single, multi = tables["single"], tables["multi"]
    assert (len(single["trees"]), len(multi["trees"])) == (2 * PER_PAGE, 9)
    check_range(single["trees"])
    check_range(multi["trees"])
    body = "".join(TEST.replace("{i}", str(i)) for i in range(DEPTH))
    out = [("decide", (ASM / "decide.asm").read_text().replace(".tests 4\n", body))]
    for i in (0, PER_PAGE):
        w = [0] * FIRST + table_words(single["trees"][i:i + PER_PAGE], ROW1)
        assert len(w) == END
        out.append((f"one{i // PER_PAGE + 1}", words(w)))
    answer = (ASM / "answer.asm").read_text()
    w = table_words(multi["trees"], ROW3)
    first = END - len(w)
    code = len(pages.link([out[0], ("answer", answer.replace(".tables\n", ""))])[1]["answer"].words)
    w = [0] * (first - code) + w
    w += settings(single, on_chip.SINGLE_CLASSES, 1, 16, ROW1, FIRST)
    w += settings(multi, on_chip.MULTI_CLASSES, 3, 16, ROW3, first)
    return [*out, ("answer", answer.replace(".tables\n", words(w)))]


def listen_pages():
    """Engine 0's program that restarts the others; it needs front.asm's variables and their starting values."""
    equ, _ = pages._constants([("front", (ASM / "front.asm").read_text())])
    values = {**{n: equ[n] for n in ("LISTA", "M", "NEXT")}, "FIRST_M": on_chip.NO_GAP - BASE, "FIRST_LOOK": on_chip.LOOKS[0]}
    return [("listen", "".join(f".equ {n} {v}\n" for n, v in values.items()) + (ASM / "listen.asm").read_text())]


def images(tables=None):
    tables = tables or json.loads(TABLES.read_text())
    return {"classifier_measure": pages.link(measure_pages()), "classifier_decide": pages.link(decide_pages(tables)),
            "classifier_listen": pages.link(listen_pages())}


def main(argv):
    bad = 0
    for name, (image, programs) in images().items():
        text, path = "".join(f"{w:04X}\n" for w in image), BUILD / f"{name}.hex"
        if "--check" in argv:
            if not path.exists() or path.read_text() != text:
                print(f"{path}: does not match its sources", file=sys.stderr)
                bad = 1
        else:
            path.write_text(text)
        print(f"{path.name}: " + ", ".join(f"{n} {len(p.words)}" for n, p in programs.items()) + " words")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
