"""Independent instrument checks. Only public pin events are observable here."""
from engine import Case


def _pins(trace, outputs, *, data=0, enables=0):
    """Check the mode-drop state and keep unused pins quiet throughout."""
    assert trace.events and trace.events[0] == (0, 0, 0, 0)
    for _, uo, uio, oe in trace.events:
        assert not (uo & ~outputs or uio & ~data or oe & ~enables)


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
        _pins(trace, 255, enables=3)
        dav = trace.edges(0, "oe")
        assert len(dav) == 12
        # DIO remains clear during startup and the initial NDAC check.
        assert all(trace.at(t) == (0, 0, 0) for t in range(8))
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
        # EOI brackets the final DAV pulse. Keep LF on DIO until EOI
        # releases, then return all eight data pins to idle.
        eoi = trace.edges(1, "oe")
        assert len(eoi) == 2
        assert dav[-3][0] < eoi[0][0] < strobes[-1] < dav[-1][0] < eoi[1][0]
        assert trace.at(eoi[0][0] - 1) == (10 ^ 255, 0, 0)
        assert trace.at(eoi[0][0])[0] == trace.at(eoi[1][0])[0] == (10 ^ 255)
        assert trace.events[-1][1:] == (255, 0, 0)

    return Case(strobes[-1] + 40, check, inputs)


def _hpil(trace):
    # Decode a sequence of balanced pulses separated by the idle level.
    _pins(trace, 3)
    groups = []
    pulses = []
    start = 0
    for (t, level, *_), (end, *_) in zip(trace.events, trace.events[1:]):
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
    _pins(trace, 3)
    bits = []
    for (t, ds, *_), (end, nxt, *_) in zip(trace.events, trace.events[1:]):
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
        _pins(trace, 0x8F, enables=int(request))
        # Data is cleared between VALID pulses. The request is released
        # before any completed nibble can be presented.
        assert all(v == 0 or (v & 128 and not oe) for _, v, _, oe in trace.events)
        if request:
            req = trace.edges(0, "oe")
            assert len(req) == 2 and req[0][1] == 1
            assert 500_000 <= req[1][0] - req[0][0] < 7_500_000
            assert start <= req[1][0] < start + half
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
        "irig_b": _irig(500_000),
        "irig_a": _irig(50_000),
        "ltc": Case(2_000_003, _ltc),
        "endat": Case(575, _endat),
        "teds": _teds(),
        "teds.absent": _teds(absent=True),
        "camac": Case(166, _camac, {25: (0x5A, 0), 74: (0xF0, 0), 123: (0x81, 0)}),
        "nim": Case(132, _nim, {3: (2, 0), 12: (0, 0), 16: (1, 0), 34: (3, 0),
                                74: (2, 0), 103: (3, 0), 118: (1, 0)}),
        "camera": Case(1_500_080, _camera, {47: (1, 0), 68: (0, 0)}),
        "sdi12": _uart("sdi12"),
        "hart": _uart("hart"),
        "nmea0183": _uart("nmea0183"),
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


def _camac(trace):
    _pins(trace, 15, data=255, enables=255)
    assert trace.edges() == trace.edges(1) == [(3, 1), (8, 0), (158, 1)]
    # The read latch starts clear and is enabled during the idle bus
    # interval, before asserting B and N1 for the first command.
    assert all(oe == (255 if t >= 5 else 0) for t, _, _, oe in trace.events)
    assert trace.at(7) == (15, 0, 255)
    for bit, start in [(2, 28), (3, 43)]:
        strobes = trace.edges(bit)
        assert strobes[:1] == [(3, 1)]
        assert strobes[1::2] == [(start + i * 50, 0) for i in range(3)]
        assert strobes[2::2] == [(start + i * 50 + 10, 1) for i in range(3)]
    # Each distinct input byte must be latched in the second half of
    # S1. No changes are allowed during S2 or between commands.
    changes = [(curr[0], curr[2]) for prev, curr in zip(trace.events, trace.events[1:])
               if curr[2] != prev[2]]
    assert [value for _, value in changes] == [0xA5, 0x0F, 0x7E]
    for sample, (t, _) in enumerate(changes):
        assert 5 <= t - (28 + sample * 50) < 10


def _nim(trace):
    _pins(trace, 1)
    assert len(trace.events) == 5
    for i, start in enumerate([34, 103]):
        t = trace.events[1 + i * 2][0]
        assert start + 4 <= t <= start + 7
        assert trace.events[1 + i * 2:3 + i * 2] == [(t, 1, 0, 0), (t + 9, 0, 0, 0)]


def _camera(trace):
    _pins(trace, 3)
    assert len(trace.events) == 5
    t = trace.events[1][0]
    assert 51 <= t <= 53
    assert trace.edges() == [(t, 1), (t + 1_500_000, 0)]
    assert trace.edges(1) == [(t + 500_000, 1), (t + 1_000_000, 0)]


def _uart(protocol):
    # Observe the transmitted symbols and the direction of the line driver.
    # The first and last symbols must last a full bit, like the interior ones.
    sdi = protocol == "sdi12"
    baud, width, parity, size = {
        "sdi12": (1200, 7, 0, 3),
        "hart": (1200, 8, 1, 10),
        "nmea0183": (4800, 8, None, 18),
    }[protocol]
    length = width + 2 + int(parity is not None)
    start = 1_050_003 if sdi else 50_003
    period = 50_000_000 / baud
    end = start + round(size * length * period)

    def check(trace):
        _pins(trace, 3)
        assert trace.edges(1) == [(3, 1), (end, 0)]
        assert trace.at(end) == (int(not sdi), 0, 0)
        if sdi:
            assert trace.edges()[:3] == [(3, 1), (600_003, 0), (start, 1)]
        else:
            assert trace.edges()[:2] == [(3, 1), (start, 0)]
        for t, _ in trace.edges():
            if t >= start:
                slot = round((t - start) / period)
                assert t == start + round(slot * period)
        payload = bytearray()
        for i in range(size):
            symbol = [int(trace.at(start + round((length * i + j + 0.5) * period))[0] & 1) ^ sdi
                      for j in range(length)]
            assert (symbol[0], symbol[-1]) == (0, 1)
            if parity is not None:
                assert sum(symbol[1:-1]) % 2 == parity
            payload.append(sum(b << j for j, b in enumerate(symbol[1:1 + width])))
        if sdi:
            assert payload == b"0M!"
        elif protocol == "hart":
            assert payload[:-1] == b"\xff" * 5 + b"\x02\x80\x00\x00"
            assert payload[-1] == 0x82
        else:
            assert payload == b"$GPHDT,90.0,T*0C\r\n"

    return Case(end + 10, check)


def _irig(period):
    # P0 and Pr, 42 seconds in BCD with a separator at bit 5, then P1.
    # Slightly jitter both edges of each pulse independently.
    symbols = [2, 2, 0, 1, 0, 0, 0, 0, 0, 1, 2]
    inputs = {}
    starts = []
    for i, symbol in enumerate(symbols):
        t = 350 + i * period + 30 * (i % 3)
        starts.append(t)
        inputs[t] = (1, 0)
        inputs[t + (2, 5, 8)[symbol] * period // 10 - 10 * (i % 4)] = (0, 0)

    def check(trace):
        _pins(trace, 0x83)
        valid = trace.edges(7)
        assert len(valid) == 2 * len(symbols)
        for i, start in enumerate(starts):
            t, level = valid[i * 2]
            assert level and 0 < t - start - period * 65 // 100 < 300
            assert trace.at(t) == (128 | symbols[i], 0, 0)
            release = valid[i * 2 + 1][0]
            assert 0 < release - t - period // 4 < 10
            assert trace.at(release) == (0, 0, 0)

    return Case(starts[-1] + period, check, inputs)


def _ltc(trace):
    # All cells have a boundary edge. A half-cell edge codes a one.
    _pins(trace, 1)
    transitions = {t - 3 for t, _ in trace.edges()}
    assert all(t % 12_500 == 0 and 0 <= t < 2_000_000 for t in transitions)
    bits = []
    for start in range(0, 2_000_000, 25_000):
        assert start in transitions
        bits.append(int(start + 12_500 in transitions))
    assert bits[64:] == [0, 0] + [1] * 12 + [0, 1]
    assert sum(bits) % 2 == 0 and bits[59] == 1
    bits[59] = 0
    groups = [sum(b << i for i, b in enumerate(bits[t:t + 8])) for t in range(0, 64, 8)]
    assert groups == [7, 0, 6, 5, 4, 3, 2, 1]


def _endat(trace):
    _pins(trace, 7)
    clock = trace.edges()
    assert clock == [(3, 1)] + [(53 + j * 25, j % 2) for j in range(20)]
    assert trace.edges(2) == [(153, 1), (453, 0)]
    # Change DATA only on falling clock edges and clear it on turnaround.
    assert all(153 <= t <= 453 and (t, 0) in clock for t, _ in trace.edges(1))
    data = [trace.at(t)[0] >> 1 & 1 for t, high in clock if high and 153 < t < 453]
    assert data[:3] == [0, 0, 0]
    assert data[3:] == [1 - b for b in data[:3]]
    assert trace.events[-1][1:] == (1, 0, 0)


def _teds(absent=False):
    inputs = {1: (0, 1)}
    if not absent:
        inputs.update({26_505: (0, 0), 32_505: (0, 1)})
        record = 23 | 4242 << 14 | 1 << 29 | 4 << 34 | 0x524106 << 40
        for i in range(64):
            # While the reader pulls low the input is zero. In the released
            # portion the simulated sensor can hold it low for a zero bit.
            t = 134_008 + i * 3500
            inputs[t] = (0, 0)
            inputs[t + (350 if record >> i & 1 else 2400)] = (0, 1)

    def check(trace):
        _pins(trace, 0x81, enables=1)
        # Capture data only during the released portion of a read slot.
        assert all(v == 0 or (v & 128 and not oe) for _, v, _, oe in trace.events)
        bus = trace.edges(0, "oe")
        assert bus[:2] == [(5, 1), (25_005, 0)]
        if absent:
            assert len(bus) == 2 and not trace.edges(7)
            return
        assert len(bus) == 180 and bus[-2:] == [(358_008, 1), (383_008, 0)]
        slots = [t for t, low in bus[2:-2] if low]
        assert slots[0] == 50_005
        assert all(3500 <= b - a <= 3502 for a, b in zip(slots, slots[1:]))
        widths = [end - t for (t, _), (end, _) in zip(bus[2:-2:2], bus[3:-2:2])]
        assert set(widths[:24]) == {250, 3100} and set(widths[24:]) == {300}
        command = sum((n < 750) << i for i, n in enumerate(widths[:24]))
        assert command.to_bytes(3, "little") == b"\xcc\xc3\x00"
        sample = trace.edges(7)
        assert len(sample) == 128
        bits = 0
        for i, t in enumerate(slots[24:]):
            edge = sample[2 * i][0]
            assert 600 < edge - t < 750
            assert sample[2 * i + 1] == (edge + 26, 0)
            bits |= (trace.at(edge)[0] & 1) << i
        assert bits & 0x3FFF == 23
        assert bits >> 14 & 0x7FFF == 4242
        assert bits >> 29 & 31 == 1 and bits >> 34 & 63 == 4
        assert bits >> 40 == 0x524106

    return Case(385_000, check, inputs)
