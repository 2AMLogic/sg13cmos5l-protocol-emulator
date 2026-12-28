"""Independent instrument checks. Only public pin events are observable here."""
from engine import Case


def _gpib(strobes):
    # Released NRFD admits a byte. The listener holds off more data until
    # it has released NDAC and rearmed. No idle polling in the test driver.
    inputs = {}
    for t in strobes:
        inputs[t - 5] = (1, 0)
        inputs[t + 4] = (0, 0)
        inputs[t + 12] = (2, 0)
        inputs[t + 20] = (0, 0)

    def check(trace):
        dav = trace.edges(0, "oe")
        assert len(dav) == 12
        assert all(io == 0 and not oe & ~3 for _, _, io, oe in trace.events)
        assert [t for t, active in dav if active] == strobes
        data = []
        for idx, t in enumerate(strobes):
            released, active = dav[2 * idx + 1]
            assert not active and 15 <= released - t <= 18
            b, _, flags = trace.at(t)
            assert flags == (3 if idx == 5 else 1)
            # Data valid for at least 2 us on first transfer, 500 ns thereafter.
            setup = 100 if idx == 0 else 25
            assert all(trace.at(i)[0] == b for i in range(t - setup, released + 1))
            data.append(b ^ 255)
        assert bytes(data) == b"*IDN?\n"
        assert trace.events[-1][1:] == (255, 0, 0)

    return Case(strobes[-1] + 40, check, inputs)


def _hpil(trace):
    # Decode a sequence of balanced pulses separated by the idle level.
    groups = []
    pulses = []
    start = 0
    for (t, level, io, oe), (end, *_) in zip(trace.events, trace.events[1:]):
        assert not (io or oe)
        if level:
            assert level in (1, 2) and end - t == 50
            if not pulses:
                start = t
            pulses.append(level)
        elif pulses:
            assert end - t == 400
            groups.append((start, pulses))
            pulses = []
    assert trace.events[-1][1:] == (0, 0, 0)
    groups.append((start, pulses))
    assert len(groups) == 22
    frames = []
    for index, (start, pulses) in enumerate(groups):
        if index % 11 == 0:
            frames.append(0)
            assert pulses in ([1, 2, 1, 2], [2, 1, 2, 1])
        else:
            assert pulses in ([1, 2], [2, 1])
            assert start - groups[index - 1][0] == (600 if index % 11 == 1 else 500)
        frames[-1] = 2 * frames[-1] + int(pulses[0] == 1)
    assert frames == [0b100_10010000, 0b000_01011010]


def _spacewire(trace):
    # Recover bit clock by XOR. Check the ECSS first-NULL sequence and
    # parity over the previous code and next character's type bit.
    bits = []
    for (t, ds, io, oe), (end, nxt, *_rest) in zip(trace.events, trace.events[1:]):
        assert not (io or oe)
        assert ds ^ nxt in (1, 2)
        if bits:
            assert end - t == 5
        bits.append(nxt & 1)
    assert len(bits) == 32 and bits[:9] == [0, 1, 1, 1, 0, 1, 0, 0, 0]
    for i in range(0, len(bits), 4):
        assert bits[i + 1] == 1
        assert bits[i + 2:i + 4] == ([1, 1] if i % 8 == 0 else [0, 0])
        if i:
            assert sum(bits[i - 2:i + 2]) % 2 == 1


def _scale(digits, start, half, request):
    t = start
    inputs = {1: (1, 0)}
    complete = []
    for pos, digit in enumerate(digits):
        if not request and pos == 6:
            t += 5500  # 110 us gap between the two 24-bit positions
        for bit in range(4):
            d = (digit >> bit & 1) << 1
            inputs[t - 36] = (1 | d, 0)
            inputs[t] = (d, 0)
            t += half + (pos % 3) * 4
            inputs[t] = (1 | d, 0)
            if bit == 3:
                complete.append(t)
            t += half

    def check(trace):
        if request:
            req = trace.edges(0, "oe")
            assert len(req) == 2 and req[0][1] == 1
            assert 500_000 <= req[1][0] - req[0][0] < 7_500_000
            assert start <= req[1][0] < start + half
        else:
            assert all(oe == 0 for _, _, _, oe in trace.events)
        valid = trace.edges(7)
        assert len(valid) == 2 * len(digits)
        for i, clock in enumerate(complete):
            edge, rising = valid[2 * i]
            assert rising and 0 < edge - clock < 80
            assert trace.at(edge)[0] == 128 + digits[i]
            assert valid[2 * i + 1] == (edge + 10, 0)
        assert trace.events[-1][1:] == (0, 0, 0)

    return Case(t, check, inputs)


def cases():
    return {
        "gpib": _gpib([128, 178, 228, 278, 328, 378]),
        "gpib.stall": _gpib([128, 178, 336, 386, 436, 486]),
        "hpil": Case(11_220, _hpil),
        "spacewire": Case(160, _spacewire),
        # Manufacturer's d1 example, +123.456 mm. Exercise sign and units too.
        "digimatic": _scale([15] * 4 + [0, 1, 2, 3, 4, 5, 6, 3, 0], 500_100, 5500, True),
        "digimatic.inch": _scale([15] * 4 + [8, 0, 0, 3, 6, 0, 2, 4, 1], 525_000, 6000, True),
        # 1.5 in absolute, -0.5 in relative. Units of 1/20480 inch.
        "caliper": _scale([0, 0, 8, 7, 0, 0] + [0, 0, 8, 13, 15, 15], 2750, 278, False),
    }
