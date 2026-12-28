"""Read the synthetic frames from public pins, including timing and framing."""
from engine import Case, output_only


def serial(baud, payload_hex, parity=False, knx=False, gap=0):
    bit = round(50_000_000 / baud)
    frame = 10 + int(parity)

    def check(t):
        assert t.at(2) == (0, 0, 0) and t.at(3)[0] == int(not knx)
        assert all(u in (0, 1) and io == oe == 0 for _, u, io, oe in t.events)
        if knx:
            e = t.edges()
            assert len(e) % 2 == 0 and e
            assert all(b[0]-a[0] == 1750 for a, b in zip(e[::2], e[1::2]))
        assert all((n-3) % bit == 0 for n, v in t.edges() if v or not knx)
        result = []
        for k in range(len(payload)):
            first = 3 + (1 + k*(frame+gap))*bit
            if gap:
                assert t.at(first + frame*bit)[0] == 1
                assert not any(first+frame*bit <= n < first+(frame+gap)*bit for n, _ in t.edges())
            if knx:
                bits = [1 - t.at(first + i*bit + 875)[0] for i in range(frame)]
            else:
                bits = [t.at(first + i*bit + bit//2)[0] for i in range(frame)]
            assert (bits[0], bits[-1]) == (0, 1)
            if parity:
                assert sum(bits[1:-1]) % 2 == 0
            result.append(sum(v << i for i, v in enumerate(bits[1:9])))
        assert bytes(result) == payload

    payload = bytes.fromhex(payload_hex)
    return Case((2+len(payload)*(frame+gap))*bit, check)


def track(t):
    strobes = [n for n, v in t.edges(1) if not v]
    assert t.at(3)[0] == 3 and t.at(130010)[0] == 3
    assert len(strobes) == 25
    assert all(b-a == 5000 for a, b in zip(strobes, strobes[1:]))
    # Data changes only at the cell boundary. Both strobe edges
    # belong to the same data bit, with 25% setup and hold.
    assert t.edges(1)[1:] == [(n+offset, level) for n in strobes
                              for offset, level in [(0, 0), (2500, 1)]]
    assert all((n-3) % 5000 == 0 for n, _ in t.edges())
    symbols = []
    for i in range(0, 25, 5):
        bits = [1 - (t.at(n)[0] & 1) for n in strobes[i:i+5]]
        assert sum(bits) % 2 == 1
        symbols.append(sum(v << k for k, v in enumerate(bits[:4])))
    assert symbols == [11, 1, 2, 15, 7]


def aiken(t):
    edges = [n-3 for n, _ in t.edges()]
    assert edges and all(n % 2500 == 0 for n in edges)
    assert [n for n in edges if n % 5000 == 0] == list(range(0, 40001, 5000))
    assert sum(1 << (n//5000) for n in edges if n % 5000) == 0xA6


def x10(t):
    e = t.edges()
    assert len(e) == 48
    slots = [0]*44
    for (n, _), (m, _) in zip(e[::2], e[1::2]):
        pos = (n-3)*120/50_000_000
        assert m-n == 50000 and abs(pos-round(pos)) < 0.000002 and 0 <= pos < 44
        slots[round(pos)] = 1
    assert slots[:22] == slots[22:]
    slots = slots[:22]
    assert slots[:4] == [1, 1, 1, 0]
    assert all(a != b for a, b in zip(slots[4::2], slots[5::2]))
    assert slots[4::2] == [0,1,1,0,0,1,1,0,0]


def manchester(half, count, expected):
    def check(t):
        assert all((n-3) % half == 0 for n, _ in t.edges())
        assert all(u in (0, 1) and io == oe == 0 for _, u, io, oe in t.events)
        payload = 0
        for i in range(count):
            n = 3 + i*half*2 + half//2
            a, b = t.at(n)[0], t.at(n+half)[0]
            assert a != b
            payload = (payload << 1) | a
        assert payload == expected
    return Case(2*half*count+10, check)


def pa_header(t):
    assert t.at(25603) == (0, 0, 0)
    assert all((n-3) % 800 == 0 for n, _ in t.edges())
    pairs = {(1, 0): "1", (0, 1): "0", (1, 1): "+", (0, 0): "-"}
    bits = [t.at(403+800*i)[0] for i in range(32)]
    assert set(bits) <= {0, 1}
    assert "".join(pairs[p] for p in zip(bits[::2], bits[1::2])) == "101010101+-10-+0"


def microlan(present):
    def check(t):
        assert t.at(28500) == (0, 0, 0)
        assert t.at(28520)[0] == (0 if present else 255)
        transitions = t.edges(port="oe")
        assert all(v == 0 and oe in (0, 1) for _, _, v, oe in t.events)
        assert all(out == 0 for _, out, _, _ in t.events[:-1])
        assert t.events[-1][1:] == (1 if present else 255, 0, 0)
        assert transitions[:2] == [(4, 1), (25004, 0)]
        if not present:
            assert len(transitions) == 2 and t.at(80000)[0] == 255
            return
        assert len(transitions) == 18 and t.at(80000)[0] == 1
        value = 0
        for i, ((n, _), (m, _)) in enumerate(zip(transitions[2::2], transitions[3::2])):
            assert 50000 <= n-3500*i <= 50010 and m-n in [300, 3000]
            value |= int(m - n == 300) << i
        assert value == 0xcc
    signals = {0: (0, 1)}
    if present:
        signals.update({27000: (0, 0), 33000: (0, 1)})
    return Case(80000, check, signals)


def vehicle(pwm):
    def check(t):
        e = t.edges()
        assert e and e[0] == (3, 1)
        widths = [b[0]-a[0] for a, b in zip(e, e[1:])]
        if pwm:
            assert len(widths) == 97 and widths[:2] == [1600, 800]
            assert e[-1][1] == 0 and 80000-e[-2][0] >= 3600
            assert widths[-1] in (400, 800)
            assert all(a+b == 1200 and a in (400, 800) for a, b in zip(widths[2::2], widths[3::2]))
            bits = [int(w == 400) for w in widths[2::2]]
        else:
            assert len(widths) == 49 and widths[0] == 10000
            assert all(w in (3200, 6400) for w in widths[1:])
            bits = [int(w == 6400) ^ (i % 2) for i, w in enumerate(widths[1:])]
        message = int("".join(map(str, bits)), 2).to_bytes(6, "big")
        assert message == bytes.fromhex("61 6a f1 01 00 0a" if pwm else "68 6a f1 01 00 17")
    return Case(80000 if pwm else 340000, check)


def cases():
    tests = {
        "track2": Case(135000, track), "aiken": Case(41000, aiken),
        "x10": Case(18400000, x10), "knx": serial(9600, "bc", True, True),
        "bacnet": serial(38400, "55 ff 00 02 01 00 00 73"),
        "profibus": Case(25610, pa_header),
        "io_link": serial(230400, "a2 00", True), "mbus": serial(2400, "10 40 01 41 16", True),
        "opentherm": manchester(25000, 34, (1 << 33) | (0x80190000 << 1) | 1),
        "ebus": serial(2400, "aa"), "microlan": microlan(True), "microlan.absent": microlan(False),
        "psi5": manchester(200, 13, 0b00_1010011010_1),
        "vpw": vehicle(False), "pwm": vehicle(True), "kline": serial(10400, "68 6a f1 01 00 c4", gap=60),
    }
    return {key: case if key.startswith("microlan") else output_only(case, 3 if key == "track2" else 1)
            for key, case in tests.items()}
