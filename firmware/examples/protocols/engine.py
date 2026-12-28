"""Firmware examples for the existing 50 MHz core. One edge = 20 ns."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "firmware/tools"), str(ROOT / "verification")]
import pages  # noqa: E402
from reference_models import isa  # noqa: E402


@dataclass(frozen=True)
class Example:
    key: str
    name: str
    rate: str
    role: str
    pins: str
    program: str | list[str]
    source: str

    @property
    def sources(self):
        return [self.program] if isinstance(self.program, str) else self.program

    def words(self):
        return pages.link([(f"p{i}", src) for i, src in enumerate(self.sources)])[0]


@dataclass
class Trace:
    """Pin states after each change. Edge 0 is the mode-drop edge."""
    events: list[tuple[int, int, int, int]]

    def at(self, edge):
        if edge < 0:
            raise ValueError("negative sample time")
        return self.events[bisect_right(self.events, (edge, 256)) - 1][1:]

    def edges(self, bit=0, port="uo"):
        column = {"uo": 1, "uio": 2, "oe": 3}[port]
        return [(b[0], b[column] >> bit & 1)
                for a, b in zip(self.events, self.events[1:])
                if (a[column] ^ b[column]) & (1 << bit)]


@dataclass
class Case:
    cycles: int
    check: Callable[[Trace], None]
    inputs: dict[int, tuple[int, int]] = field(default_factory=dict)


def output_only(case, mask=1):
    """Require unused outputs to stay low and the bidirectional bus released."""
    def check(trace):
        assert all(not (value & ~mask or io or oe) for _, value, io, oe in trace.events)
        case.check(trace)
    return Case(case.cycles, check, case.inputs)


def _wait(n):
    blocks, tail = divmod(n, 256)
    return "WAIT 255\n" * blocks + (f"WAIT {tail - 1}\n" if tail else "")


def delay(n, label):
    """Exactly n cycles. Large intervals consume R2, R3 and change flags."""
    if n < 0 or not isinstance(n, int):
        raise ValueError(f"invalid delay {n}")
    if n <= 5 * 256:
        return _wait(n)
    # One SUB and one BNZ on every iteration, including the final one.
    count = min(256, (n - 2) // 258)
    length, tail = divmod(n - 2, count)
    return (f"LDI R2, 1\nLDI R3, {count % 256}\n{label}: "
            + _wait(length - 2) + f"SUB R3, R2\nBNZ {label}\n" + _wait(tail))


def _hold(n, label):
    if n < 100_000:
        return delay(n, label)
    # A further outer loop keeps multi-second pulses compact. The inner
    # delay always leaves the decrement constant in R2.
    count = min(256, (n - 1) // 50_000)
    length, tail = divmod(n - 1, count)
    return (f"LDI R1, {count % 256}\n{label}_outer: "
            + delay(length - 2, label) + f"SUB R1, R2\nBNZ {label}_outer\n" + _wait(tail))


def wave(runs, *, od=0, direction=0):
    """Assemble fixed output runs into up to four pages, preserving edge times.

    The first output is at edge 3. For UIO, preload the latch first, then
    enable the requested drivers at edge 5. A final HALT holds the last level.
    """
    if (od & direction) or not 0 <= (od | direction) <= 255 or (od and direction):
        raise ValueError("select one byte-wide open-drain or push-pull mask")
    levels = []
    for v, n in runs:
        if not 0 <= v <= 255 or not isinstance(n, int) or n <= 0:
            raise ValueError(f"invalid run {v}, {n}")
        if levels and v == levels[-1][0]:
            levels[-1][1] += n
        else:
            levels.append([v, n])
    if not levels:
        raise ValueError("empty waveform")
    port = "UIO_OUT" if od or direction else "UO_OUT"
    def output(v):
        return f"LDI R0, {v}\nOUT {port}, R0\n"
    program = output(levels[0][0])
    if od or direction:
        program += f"LDI R0, {od or direction}\nWCTL {'UIO_OD' if od else 'UIO_DIR'}, R0\n"
    result = []
    pos = 0
    while True:
        start = pos
        size = program.count("\n")
        parts = [program]
        split = None
        while pos < len(levels) - 1:
            n = levels[pos][1] - 2
            if n >= 5 and size <= 252:
                split = pos
            part = _hold(n, f"pause{pos}") + output(levels[pos + 1][0])
            if size + part.count("\n") > 255:
                break
            parts.append(part)
            size += part.count("\n")
            pos += 1
        if pos == len(levels) - 1:
            result.append("".join(parts) + "HALT\n")
            break
        if split is None or len(result) >= 3:
            raise ValueError("waveform exceeds program memory or lacks a 7-cycle page break")
        page = len(result) + 1
        jump = f"LDI R0, page(p{page})\nWCTL PM_PAGE, R0\nLDI R0, 0\nWCTL RUN, R0\n"
        result.append("".join(parts[:split - start + 1]) + jump)
        program = _hold(levels[split][1] - 7, f"pause{split}") + output(levels[split + 1][0])
        pos = split + 1
    return result[0] if len(result) == 1 else result


def simulate(words, case):
    """Run the repo ISS. Skip only idle edges inside WAIT instructions."""
    machine = isa.Machine(words, cyc=16 * len(words) + 2)
    events = [(0, 0, 0, 0)]
    changes = iter(sorted(case.inputs.items()))
    change = next(changes, None)
    pins = (0, 0)
    while machine.edge < case.cycles and not machine.halted:
        while change and change[0] <= machine.edge + 1:
            pins = change[1]
            change = next(changes, None)
        row = machine.step(*pins)
        values = (row.uo_out, row.uio_out & ~machine.uio_od, row.uio_oe)
        if values != events[-1][1:]:
            events.append((machine.edge, *values))
        if machine._remaining > 1 and not machine.ext.pending:
            skipped = min(machine._remaining - 1, case.cycles - machine.edge)
            machine._remaining -= skipped
            machine.edge += skipped
            machine.ext.t += skipped
        if len(machine.events) > 8192:
            machine.events.clear()
            machine.c_src_log.clear()
    return Trace(events)
