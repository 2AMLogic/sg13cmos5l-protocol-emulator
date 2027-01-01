"""Recognize a 50 MHz trace from a JSON object containing only n and events."""
import argparse
import json
from pathlib import Path

from .common import Wave
from . import detect, structure


def analyze(data):
    """No label, sender, duration, training record or expected answer."""
    if (not isinstance(data, dict) or set(data) != {"n", "events"} or type(data["n"]) is not int
            or not isinstance(data["events"], list)
            or any(not isinstance(pair, list) or len(pair) != 2 for pair in data["events"])):
        raise ValueError("expected only an integer n and an events array of [tick, levels] pairs")
    wave = Wave(data["n"], tuple(map(tuple, data["events"])))
    return dict(answers=detect.identify(wave), timing=structure.test(wave))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="anonymous JSON trace, starting with [0, initial levels]")
    args = parser.parse_args(argv)
    try:
        result = analyze(json.loads(args.file.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
