"""Reference measurements derived from the externally applied edges."""
from engine import Case


def drive(data):
    return {edge: (0, value) for edge, value in data.items()}


def values(want):
    def check(t):
        assert [row[1] for row in t.events[1:]] == want
        assert all(io == oe == 0 for _, _, io, oe in t.events)
    return check


def counter(times, spacing=35):
    def check(t):
        values(list(range(1, len(times) + 1)))(t)
        for (edge, *_), when in zip(t.events[1:], times):
            assert when <= edge < when + spacing
    return check


def stamps(start, stop):
    def check(t):
        raw = [(time, t.at(time)[0]) for bit in (6, 7) for time, state in t.edges(bit, "uio") if state]
        assert len(raw) == 4
        assert all(oe == 192 and not io & 63 for edge, _, io, oe in t.events if edge >= 5)
        def read(i, expected):
            low, a = raw[i]
            high, b = raw[i+2]
            assert expected + 6 <= low <= expected + 8 and high - low == 4
            return a | b << 8
        delta = (read(1, stop) - read(0, start)) % 65536
        assert abs(delta - (stop - start)) <= 2
    return check


def trigger(when):
    def check(t):
        assert len(t.edges()) == 2
        (a, up), (b, down) = t.edges()
        assert (up, down) == (1, 0) and b - a == 10
        assert when + 50 <= a <= when + 53
    return check


def pulse_train(t):
    assert t.edges() == [(e, v) for start in (3, 503, 1003) for e, v in ((start, 1), (start+200, 0))]


def lock_in(t):
    for bit, offset in enumerate((0, 25)):
        assert t.edges(bit) == [(offset+3+50*i, 1-i%2) for i in range(6)]


def spi():
    inputs = {1: 4, 30: 0}
    for i in range(8):
        data = (0xB5 >> (7-i) & 1) << 1
        inputs[40+100*i] = data
        inputs[90+100*i] = data | 1
    inputs.update({840: 0, 860: 4})
    def check(t):
        values([0xB5])(t)
        assert 790 <= t.events[1][0] <= 820
    return Case(900, check, drive(inputs))


def manchester(half):
    start = 23
    data = [1, 0, 1, 1]
    inputs = {start: 1}
    for i, bit in enumerate(data):
        inputs[start + (2*i+1)*half] = 1-bit
        inputs[start + (2*i+2)*half] = bit

    def check(t):
        values([1, 2, 5, 11])(t)
        for i, (edge, *_rest) in enumerate(t.events[1:]):
            assert start + (2*i+2)*half < edge < start + (2*i+3)*half
    return Case(start + 9*half, check, drive(inputs))


def cases():
    pulses = drive({t+dt: v for t in (31, 91, 201, 351, 461, 521, 701, 811)
                    for dt, v in ((0, 1), (20, 0))})
    inputs = drive({30: 1, 120: 0, 260: 1, 337: 3, 410: 0, 610: 3, 650: 0})
    wheel = drive({25 + 50*i: state for i, state in enumerate((1, 3, 2, 0, 2, 3, 1, 0, 2))})
    return {
        "photon": Case(850, counter([31, 91, 201, 351, 461, 521, 701, 811]), pulses),
        "coincidence": Case(700, counter([337, 610]), inputs),
        "pulse_width": Case(700, stamps(30, 120), inputs),
        "reciprocal": Case(700, stamps(30, 260), inputs),
        "interval": Case(700, stamps(30, 337), inputs),
        "delay": Case(200, trigger(30), inputs={30: (0, 1)}),
        "pulse_train": Case(1450, pulse_train),
        "quad_decode": Case(500, values([1, 2, 3, 4, 3, 2, 1, 0, 255]), wheel),
        "geiger": Case(850, counter([31, 351, 701]), pulses),
        "laser_sync": Case(700, trigger(337), inputs),
        "lock_in": Case(300, lock_in),
        "spi_monitor": spi(),
        "manchester": manchester(250),
        "manchester.slow": manchester(500),
        "divider": Case(850, values([1, 2, 3, 4]), pulses),
    }
