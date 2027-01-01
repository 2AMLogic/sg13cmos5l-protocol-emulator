"""Decode pin captures without using generated waveform tables or assembly."""
from engine import Case, output_only


def spans(t, widths, unit=1):
    edges = t.edges()
    assert edges and edges[0] == (3, 1)
    assert [b[0] - a[0] for a, b in zip(edges, edges[1:])] == [w * unit for w in widths]


def tty(t, tick, expected):
    start = 3 + tick
    assert t.edges()[:2] == [(3, 1), (start, 0)]
    value = sum(t.at(start + (3 + 2*i)*tick//2)[0] << i for i in range(5))
    assert value == expected
    assert t.edges()[-2:] == [(start + 15*tick//2, 0), (start + 17*tick//2, 1)]
    assert t.at(start + 6*tick)[0] == 1


def tones(t, baud, hz):
    # Integrate the expected half-cycle frequency up to each measured crossing.
    edges = t.edges()
    assert edges and edges[0] == (3, 1)
    assert len(edges) - 1 == 2*sum(hz)//baud
    for number, (tick, _) in enumerate(edges[1:], 1):
        elapsed = (tick - 3) / 50_000_000
        half_cycles = sum(2*f*min(1/baud, max(0, elapsed - i/baud)) for i, f in enumerate(hz))
        assert abs(half_cycles - number) < 0.00006


def spectrum(t):
    edges = t.edges()
    widths = [round((b[0]-a[0])*0.07) for a, b in zip(edges, edges[1:])]
    assert len(widths) == 22 and widths[:6] == [2168]*4 + [667, 735]
    byte = 0
    for a, b in zip(widths[6::2], widths[7::2]):
        assert a == b and a in (855, 1710)
        byte = byte*2 + (a == 1710)
    assert byte == 0xA6


def datasette(t):
    edges = [x for x, level in t.edges() if level]
    widths = [round((b-a)*985248/400_000_000) for a, b in zip(edges, edges[1:])]
    assert len(widths) == 20 and widths[:2] == [86, 66]
    bits = []
    for pair in zip(widths[2::2], widths[3::2]):
        assert pair in [(66, 48), (48, 66)]
        bits.append(int(pair[0] == 66))
    assert sum(bits) % 2 == 1 and sum(b << i for i, b in enumerate(bits[:8])) == 0xA6


def pager(t):
    edges = t.edges()
    assert edges[:576] == [(4 + i*20833, 1-i%2) for i in range(576)]
    sync = 0
    for i in range(576, 608):
        sync = (sync << 1) | t.at(4 + i*20833 + 10416)[0]
    assert sync == 0x7CD215D8 and edges[-1] == (4 + 608*20833, 1)


def hdlc(t):
    edges = t.edges()
    assert edges and all((x-3) % 5208 == 0 for x, _ in edges)
    levels = [0] + [t.at(x)[0] for x in range(3+2604, edges[-1][0], 5208)]
    assert set(levels) == {0, 1}
    frame = "".join("1" if a == b else "0" for a, b in zip(levels, levels[1:]))
    assert frame[:8] == frame[-8:] == "01111110"
    assert "111110" in frame[8:-8] and "111111" not in frame[8:-8]
    bits = frame[8:-8].replace("111110", "11111")
    assert len(bits) == 19*8
    data = bytes(int(bits[i:i+8][::-1], 2) for i in range(0, len(bits), 8))
    assert bytes(x >> 1 for x in data[:6]+data[7:13]) == b"CQ    NOCALL"
    assert (data[6], data[13:17]) == (224, b"\x61\x03\xf0\xff")
    residue = 0xffff
    for b in bits:
        feedback = (residue ^ int(b)) & 1
        residue = (residue >> 1) ^ (0x8408 * feedback)
    assert residue == 0xf0b8


def columns(card):
    def check(t):
        expected = [0xA5, 5, 0, 0x43, 11, 0] if card else [0xA5, 0, 0x43, 0]
        assert [v for _, v, _, _ in t.events[1:]] == expected
        for n, start in enumerate((10, 110)):
            i = 1 + n*(3 if card else 2)
            a, b = t.events[i][0], t.events[i+1][0]
            assert start+5 <= a <= start+7 and b-a == (19 if card else 18)
            if card:
                assert t.events[i+2][0] == b+18
    return Case(220, check, {10: (0xA5, 133), 90: (0, 0), 110: (0x43, 139), 190: (0, 0)})


def cases():
    tests = {
        "card": columns(True), "paper": columns(False),
        "bell103": Case(670000, lambda t: tones(t, 300, [1070, 1270]*2)),
        "bell202": Case(170000, lambda t: tones(t, 1200, [1200, 2200, 2200, 1200])),
        "caller_id": Case(500010, lambda t: tones(t, 1200, [2200, 1200]*6)),
        "kansas": Case(500010, lambda t: tones(t, 300, [1200, 2400, 1200])),
        "bbc_tape": Case(167000, lambda t: tones(t, 1200, [1200, 2400]*2)),
        "spectrum": Case(500000, spectrum), "datasette": Case(600000, datasette),
        "ax25": Case(1000000, hdlc), "pocsag": Case(12700000, pager),
        "ita2": Case(11000000, lambda t: tty(t, 1100000, 3)),
        "rtty": Case(5000000, lambda t: tty(t, 500000, 19)),
        "rotary": Case(15000000, lambda t: spans(t, [3, 2, 3, 2, 3], 1000000)),
        "morse": Case(33000010, lambda t: spans(t, [1,1,1,1,3,1,3,1,3,3,1,1,3,3,3,1,3], 1000000)),
        "american_morse": Case(16000000, lambda t: spans(t, [6, 3, 1], 1500000)),
    }
    for key, ms in [("wwvb", 800), ("dcf77", 200), ("msf", 500)]:
        tests[key] = Case(50000010, lambda t, ms=ms: spans(t, [ms, 1000-ms], 50000))
    return {key: output_only(case, 255 if key in ("card", "paper") else 1)
            for key, case in tests.items()}
