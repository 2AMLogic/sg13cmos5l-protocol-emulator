"""The only observation available to the passive profile recognizers."""
from bisect import bisect_right
from dataclasses import dataclass
from math import inf


@dataclass(frozen=True)
class Wave:
    """Connected wires, least significant first. One tick is 20 ns.

    events[0] is (0, idle levels). No source, label, trial length, capture
    offset, expected payload, pin names or clock settings travel with it.
    """
    n: int
    events: tuple

    def __post_init__(self):
        if not 1 <= self.n <= 24 or not self.events or self.events[0][0] != 0:
            raise ValueError("expected a wire count and initial levels")
        prev, level = -1, -1
        for t, v in self.events:
            if type(t) is not int or type(v) is not int or not (t > prev and 0 <= v < 1 << self.n) or v == level:
                raise ValueError("expected ordered integer changes within wire count")
            prev, level = t, v

    def at(self, tick):
        return self.events[max(0, bisect_right(self.events, (tick, inf))-1)][1]

    def bit(self, tick, bit=0):
        return self.at(tick) >> bit & 1

    def edges(self, bit=0, level=None):
        mask = 1 << bit
        return [t for (_, before), (t, v) in zip(self.events, self.events[1:])
                if (before ^ v) & mask and (level is None or (v >> bit & 1) == level)]

    def runs(self, bit=0, level=None):
        ticks = self.edges(bit)
        return [b-a for a, b in zip(ticks, ticks[1:]) if level is None or self.bit(a, bit) == level]


def project(spec, events, inputs):
    """Patch the external wires of interest to consecutive logic analyzer channels.

    b is a resolved digital bidirectional pin, including the scripted
    peripheral when released. For output-only examples the idle termination
    is high. r reads just the external stimulus. e exposes output enable.
    p resolves an output with an external pull-up and no attached input driver.
    """
    pins = [(s[0], int(s[1])) for s in spec.split()]
    if not pins or len(set(pins)) != len(pins) or any(i > 7 or k not in 'oirbep' for k, i in pins):
        raise ValueError(spec)
    tx = {t: (o, b, e) for t, o, b, e in events}
    rx = {int(t): pair for t, pair in inputs.items()}
    ui, io = 0, 0 if rx else 255
    o = b = e = 0
    out = []
    for t in sorted({0} | tx.keys() | rx.keys()):
        ui, io = rx.get(t, (ui, io))
        o, b, e = tx.get(t, (o, b, e))
        values = dict(o=o, b=(b & e) | (io & ~e), e=e, i=ui, r=io, p=(b | ~e))
        v = sum((values[k] >> i & 1) << j for j, (k, i) in enumerate(pins))
        if not out or out[-1][1] != v:
            out.append((t, v))
    return Wave(len(pins), tuple(out))


def examples(pins):
    """Development helpers can also exercise the independent RTL pin files."""
    import json
    from pathlib import Path

    records = Path(__file__).resolve().parents[4] / "firmware/examples/protocols/records"
    for path in sorted(records.glob("*.json")):
        for name, row in json.loads(path.read_text()).items():
            base = name.split(".")[0]
            if base in pins:
                yield name, project(pins[base], row["events"], row["inputs"])
