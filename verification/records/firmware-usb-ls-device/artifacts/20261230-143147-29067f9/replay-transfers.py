"""Replay the shared EP0 command scenario from the serial loader defaults.

Run from the repository root. The prepare command writes the HDL host's
command stream and expectations. Compile and run the HDL host in that
directory, then run grade against its external pin trace.
"""
import argparse
import asyncio
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path.cwd() / "verification"))
from usb_ls_device_commands import Command, CommandHost, grade_reply


def prepare(out):
    host = CommandHost()
    asyncio.run(host.scenario())
    commands = []
    skip_reset = False
    recorded = set()
    for line in host.commands:
        op, a, _ = map(int, line.split())
        if op == Command.RESET_START:
            if a:
                break
            skip_reset = True
        if not skip_reset:
            commands.append(line)
            if op == Command.REPLY:
                recorded.add(a)
        if op == Command.RECOVERED:
            skip_reset = False
    commands.append(f"{Command.DONE:d} 0 0\n")
    out.mkdir(parents=True, exist_ok=True)
    (out / "commands.txt").write_text("".join(commands))
    expected = {number: reply for number, reply in host.expected.items() if number in recorded}
    (out / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")


def grade(out):
    states, host_j, released = {}, {}, {}
    for line in (out / "pins.txt").read_text().splitlines():
        event, instant, *args = line.split()
        t = int(instant)
        if event == "P":
            dp, dm, oe, uo, host = (int(v, 2) for v in args)
            assert not (oe and host) and oe & ~3 == 0
            states[t] = dp, dm, oe, uo
        elif event == "J":
            host_j[int(args[0])] = t
        elif event == "R":
            released[int(args[0])] = t
        else:
            raise ValueError(line)
    expected = json.loads((out / "expected.json").read_text())
    assert expected and set(released) == {int(number) for number in expected}
    transitions, enables, configuration = [], [], []
    order = sorted(states)
    for t in order:
        dp, dm, oe, uo = states[t]
        if not transitions or transitions[-1][1:] != (dp, dm):
            transitions.append((t, dp, dm))
        if not enables or enables[-1][1] != oe:
            enables.append((t, oe))
        config = uo & 1
        if t > order[0] + 500_000:
            assert uo == config, f"unexpected dedicated output at {t} ps"
        if not configuration or configuration[-1] != config:
            configuration.append(config)
    assert configuration == [0, 1], configuration
    change_times = [t for t, _, _ in transitions]
    replies = []
    graded = 0
    for number, release in released.items():
        count, reply = grade_reply(number, expected[str(number)], host_j[number], release,
                                   transitions, change_times, enables)
        graded += count
        replies.append(reply)
    assert enables[0][1] == 0 and graded == len(enables) - 1
    report = dict(replies=replies, enable_events=graded, contention=0)
    (out / "bus.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "grade"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.operation == "prepare":
        prepare(args.directory)
    else:
        grade(args.directory)
