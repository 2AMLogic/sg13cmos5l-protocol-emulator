"""Additional transmitters and two receiver checks at native 50 MHz timing."""
from datetime import datetime
import json
from hashlib import sha256
from pathlib import Path

from .common import project
from .sources import ROOT
from .observe import CLOCK, digest, isolated, stimulus, take, unpack, utc
from . import audio_tx, links_tx, tty
import asm
from engine import Case
from lab import inventory

AUDIO = "o6 o5 o7"
NATIVE = {"i2s16": AUDIO, "i2s24": AUDIO, "left16": AUDIO, "ascii110": "o0", **links_tx.PINS, "sent": "o0"}


def stock(key):
    path = ROOT / "firmware/asm" / (key+".asm")
    words = asm.assemble_file(path).words
    if words != [int(x, 16) for x in (ROOT / "firmware/build" / (key+".hex")).read_text().split()]:
        raise ValueError(f"stale {key}")
    return words


def senders():
    yield "i2s16", stock("i2s_tx"), 8110, None
    yield from audio_tx.programs()
    yield from links_tx.programs()
    yield from tty.programs()
    examples, cases = inventory()
    yield "sent", examples["sent"].words(), cases["sent"].cycles, None


def run(exchange, extra=True):
    """Always produce the receive stimuli from that board's measured transmit edges."""
    results = {}
    for key, words, cycles, _ in senders():
        tx = exchange(key, words, Case(cycles, None))
        results[key] = project(NATIVE[key], tx.events, {})
        if key == "i2s16":
            # 1-BCLK delayed MSB. Use the first (partial) frame to acquire WS.
            assert all(not ((v & 31) or b or e) for _, v, b, e in tx.events)
            rises = tx.edges(6)
            assert len(rises) > 950 and all(b[0]-a[0] == 8 for a, b in zip(rises, rises[1:]))
            rx = exchange("i2s_rx", stock("i2s_rx"), Case(9000, None, {
                t+500: (v >> 3, 0) for t, v, _, _ in tx.events}))
            strobes = [(t, v, b) for t, v, b, _ in rx.events if b]
            assert [b for _, _, b in strobes] == [16, 32, 64, 128]*7
            assert [v for _, v, _ in strobes] == [w & 255 for w in words[196:224]]
            assert all(rx.at(t+1) == (v, b, 240) and rx.at(t+2)[1] == 0 for t, v, b in strobes)
        elif key == "sent":
            inventory()[1][key].check(tx)
            if extra:
                from . import sent_rx
                line = results[key]
                case = Case(line.events[-1][0]+2500, None, {1: (0, 1)})
                case.inputs.update({t+500: (0, v) for t, v in line.events})
                sent_rx.check(exchange("sent_rx", sent_rx.program()[0], case))
        else:
            module = links_tx if key in links_tx.PINS else tty if key in tty.PINS else audio_tx
            module.check(key, tx)
    return results


def verify(report):
    if not __debug__:
        raise RuntimeError("enable assertions")
    if (report["clock"] != CLOCK or report["unit"] not in ("A", "B") or
            datetime.fromisoformat(report["start"]) > datetime.fromisoformat(report["finish"])):
        raise ValueError("invalid native run")
    tests = {}
    def read(key, words, case):
        packet = report["pages"][key]
        tests[key] = digest(words)
        if packet["first"] or packet["last"] != case.cycles:
            raise ValueError(f"wrong {key} duration")
        return unpack(packet, words, stimulus(case, 0))
    waves = run(read)
    if tests != report["images"] or tests.keys() != report["pages"].keys():
        raise ValueError("native images changed")
    return waves


def capture(port, unit, bitstream, target, extra=True):
    if target.exists():
        raise FileExistsError(target)
    report = dict(clock=CLOCK, unit=unit, images={}, start=utc(), pages={},
                  bitstream=sha256(bitstream.read_bytes()).hexdigest())
    with isolated(port) as ser:
        def record(key, words, case):
            payload = stimulus(case, 0)
            report["images"][key] = digest(words)
            raw = take(ser, words, payload, 0, case.cycles)
            report["pages"][key] = raw
            trace = unpack(raw, words, payload)
            print(key, len(words), "words", len(trace.events)-1, "changes", flush=True)
            return trace
        run(record, extra=extra)
    report["finish"] = utc()
    if extra:
        verify(report)
    with target.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--unit", choices=("A", "B"), required=True)
    parser.add_argument("--bitstream", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    capture(args.port, args.unit, args.bitstream, args.out)
