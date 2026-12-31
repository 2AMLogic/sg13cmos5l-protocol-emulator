"""Reference measurements derived from the externally applied edges."""
from engine import Case, output_only


def drive(data):
    return {edge: (0, value) for edge, value in data.items()}


def values(want):
    def check(t):
        assert t.at(2) == (0, 0, 0)
        assert [row[1] for row in t.events[1:]] == want
        assert all(io == oe == 0 for _, _, io, oe in t.events)
    return check


def counter(times, spacing=35, expected=None):
    def check(t):
        values(expected if expected is not None else list(range(1, len(times) + 1)))(t)
        for (edge, *_), when in zip(t.events[1:], times):
            assert when <= edge < when + spacing
    return check


def stamps(start, stop, image_words, crc_clocks):
    def check(t):
        assert t.events[:2] == [(0, 0, 0, 0), (5, 0, 0, 192)]
        assert len(t.events) == 12
        raw = [(time, t.at(time)[0]) for bit in (6, 7) for time, state in t.edges(bit, "uio") if state]
        assert len(raw) == 4
        assert all(oe == 192 and not io & 63 for edge, _, io, oe in t.events if edge >= 5)
        assert all(len(t.edges(bit, "uio")) == 4 for bit in (6, 7))
        def read(i, expected):
            low, a = raw[i]
            high, b = raw[i+2]
            assert expected + 6 <= low <= expected + 8 and high - low == 4
            # Each strobe follows its OUT by two clocks. The low-byte
            # read samples the pre-edge counter three clocks before it.
            assert t.edges(6, "uio")[2*i+1] == (high, 0)
            assert t.edges(7, "uio")[2*i+1] == (high+2, 0)
            assert t.at(low-2) == (a, 0, 192) and t.at(high-2) == (b, 64, 192)
            assert t.at(high+2) == (b, 0, 192)
            absolute = a | b << 8
            assert absolute == (16 * image_words + 2 + crc_clocks + low - 4) % 65536
            return absolute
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
    # Two consecutive bytes, a release after three bits, and a clean restart.
    for first, byte, count in [(40, 0xB5, 8), (840, 0x4A, 8), (1750, 0xC0, 3), (2210, 0x96, 8)]:
        for i in range(count):
            data = (byte >> (7-i) & 1) << 1
            inputs[first+100*i] = data
            inputs[first+50+100*i] = data | 1
    inputs.update({1640: 0, 1660: 4, 2050: 0, 2070: 4, 3010: 0, 3030: 4})
    def check(t):
        values([0xB5, 0x4A, 0x96])(t)
        for (time, *_), rise in zip(t.events[1:], (790, 1590, 2960)):
            assert rise <= time <= rise+30
    return Case(3100, check, drive(inputs))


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


def cases(*, crc_clocks=0):
    pulses = drive({t+dt: v for t in (31, 91, 201, 351, 461, 521, 701, 811)
                    for dt, v in ((0, 1), (20, 0))})
    inputs = drive({30: 1, 120: 0, 260: 1, 337: 3, 410: 0, 610: 3, 650: 0})
    wheel = drive({25 + 50*i: state for i, state in enumerate((1, 3, 2, 0, 2, 3, 1, 0, 2))})
    return {
        "photon": Case(850, counter([31, 91, 201, 351, 461, 521, 701, 811]), pulses),
        "coincidence": Case(700, counter([337, 610]), inputs),
        "pulse_width": Case(700, stamps(30, 120, 31, crc_clocks), inputs),
        "reciprocal": Case(700, stamps(30, 260, 34, crc_clocks), inputs),
        "interval": Case(700, stamps(30, 337, 32, crc_clocks), inputs),
        "delay": output_only(Case(200, trigger(30), inputs={30: (0, 1)}), 1),
        "pulse_train": output_only(Case(1450, pulse_train), 1),
        "quad_decode": Case(500, counter(range(25, 450, 50), 30, [1, 2, 3, 4, 3, 2, 1, 0, 255]), wheel),
        "geiger": Case(850, counter([31, 351, 701]), pulses),
        "laser_sync": output_only(Case(700, trigger(337), inputs), 1),
        "lock_in": output_only(Case(300, lock_in), 3),
        "spi_monitor": spi(),
        "manchester": manchester(250),
        "manchester.slow": manchester(500),
        "divider": Case(850, counter([91, 351, 521, 811], 16), pulses),
    }
