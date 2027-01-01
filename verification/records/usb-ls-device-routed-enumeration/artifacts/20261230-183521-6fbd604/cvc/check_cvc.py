"""Recheck the closed replies in the saved CVC traces. Run from the repository root."""
import gzip
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path.cwd() / "verification"))
from usb_ls_device_commands import grade_reply, write_commands


def regrade(text, expected):
    states, host_j, releases = {}, {}, {}
    for line in text.splitlines():
        tag, timestamp, *args = line.split()
        t = int(timestamp)
        if tag == "P":
            dp, dm, oe, _, host = (int(v, 2) for v in args)
            assert not (oe and host) and not oe & ~3
            states[t] = dp, dm, oe
        elif tag == "J":
            host_j[int(args[0])] = t
        elif tag == "R":
            releases[int(args[0])] = t
    assert list(releases) == list(map(int, expected))[:len(releases)]
    transitions, enables = [], []
    for t, (dp, dm, oe) in sorted(states.items()):
        if not transitions or transitions[-1][1:] != (dp, dm):
            transitions.append((t, dp, dm))
        if not enables or enables[-1][1] != oe:
            enables.append((t, oe))
    times = [edge[0] for edge in transitions]
    repeated = []
    for number, release in releases.items():
        window = (host_j[number], release, transitions, times, enables)
        try:
            grade_reply(number, expected[str(number)], *window)
        except AssertionError:
            # Check whether the complete packet, including its CRC, matches
            # the first descriptor chunk that the host acknowledges at 5.
            if number not in (6, 8):
                raise
            assert expected[str(number)] != expected["3"]
            _, reply = grade_reply(number, expected["3"], *window)
            assert reply["pid"] == "DATA1" and reply["data"] == "1201000200000008"
            repeated.append(number)
    return list(releases), repeated, list(host_j)[-1]


def main():
    if not __debug__:
        raise SystemExit("Run without -O so that the decoder checks are active.")
    with TemporaryDirectory() as folder:
        path = Path(folder)
        write_commands(path)
        commands = hashlib.sha256((path / "commands.txt").read_bytes()).hexdigest()
        expected = json.loads((path / "expected.json").read_bytes())
    saved = Path(__file__).resolve().parent
    for leg in ("slow", "typ", "fast"):
        meta = json.loads((saved / (leg + ".json")).read_bytes())
        pins = gzip.decompress((saved / (leg + ".pins.txt.gz")).read_bytes())
        assert hashlib.sha256(pins).hexdigest() == meta["trace_sha256"]
        assert commands == meta["command_sha256"]
        closed, repeats, last = regrade(pins.decode(), expected)
        if leg == "fast":
            assert last == 21 and "packet 21 unexpected response" in meta["diagnostic"]
            assert len(closed) == 11 and repeats == [6, 8]
        else:
            assert last == 2 and "packet 2 missing response" in meta["diagnostic"]
            assert not closed and not repeats
        print(leg, "closed replies", len(closed), "incorrect repeats", repeats, "abort", last)


if __name__ == "__main__":
    main()
