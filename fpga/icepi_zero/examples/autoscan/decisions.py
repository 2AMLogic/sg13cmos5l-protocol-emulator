"""Two narrow passive firmware classifiers, with no host fallback."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from . import audio_id, native, observe
from .sources import HERE
from capture_examples import digest, take, unpack, stimulus
from engine import Case
from recognize import isolated

AUDIO = ("i2s16", "i2s24", "left16")
TELETYPE = {"ascii110": 0x32, "ita2": 3, "rtty": 19}


def fixtures(waves):
    from . import tty_id
    for module, keys in ((audio_id, AUDIO), (tty_id, TELETYPE)):
        words = module.program()[0]
        for key in keys:
            w = waves[key]
            is_tty = module is tty_id
            case = Case(w.events[-1][0] + (2_000_000 if is_tty else 1500), None, {1: (0, int(is_tty))})
            case.inputs.update({t+500: (0, v) for t, v in w.events})
            expected = (key, TELETYPE[key]) if is_tty else key
            yield key, module, words, case, expected

        if module is audio_id:
            w = waves["left16"]
            quiet = Case(8000, None, {t+500: (0, v & 3) for t, v in w.events})
            yield "zero", module, words, quiet, None
        else:
            yield "idle", module, words, Case(5_500_000, None, {1: (0, 1)}), (None, None)


def process(waves, report, ser=None):
    names, results = set(), {}
    for key, module, words, case, expected in fixtures(waves):
        payload = stimulus(case, 0)
        if ser is not None:
            report["images"][key] = digest(words)
            report["pages"][key] = take(ser, words, payload, 0, case.cycles)
        names.add(key)
        raw = report["pages"][key]
        if (report["images"][key] != digest(words) or raw["last"] != case.cycles or raw["first"]):
            raise ValueError(f"image or time window mismatch {key}")
        trace = unpack(raw, words, payload)
        answer = module.verdict(trace)
        if answer != expected:
            raise ValueError(f"{key}: expected {expected}, got {answer} from {trace.events[:10]}")
        result = dict(tick=trace.events[-1][0], words=len(words), outputs=[row[1] for row in trace.events[1:]])
        if key in TELETYPE:
            result["char"] = answer[1]
        results[key] = result
        if ser is not None:
            print(key, answer, result, flush=True)
    if names != report["images"].keys() or names != report["pages"].keys():
        raise ValueError("incomplete classifier run")
    return results


def verify(waves, report):
    if not __debug__ or datetime.fromisoformat(report["start"]) > datetime.fromisoformat(report["finish"]):
        raise ValueError("check run timestamps and enable assertions")
    return process(waves, report)


def capture(port, board, sampler, transmitters, bitstream, target):
    if target.exists():
        raise FileExistsError(target)
    measured = sha256(bitstream.read_bytes()).hexdigest()
    if any(r["unit"] != board or r["bitstream"] != measured for r in (sampler, transmitters)):
        raise ValueError("check parent recordings")
    waves = dict(observe.verify(sampler))
    waves.update(native.verify(transmitters))
    report = dict(start=observe.utc(), unit=board, bitstream=measured, images={}, pages={})
    with isolated(port) as ser:
        process(waves, report, ser)
    report["finish"] = observe.utc()
    with target.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True)
    p.add_argument("--unit", choices=("A", "B"), required=True)
    p.add_argument("--sampler", type=Path, required=True)
    p.add_argument("--native", type=Path, required=True)
    p.add_argument("--bitstream", type=Path, default=HERE.parent / "build/replay.bit")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    capture(args.port, args.unit, json.loads(args.sampler.read_text()), json.loads(args.native.read_text()),
            args.bitstream, args.out)
