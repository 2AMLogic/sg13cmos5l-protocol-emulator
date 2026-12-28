"""Pin decoders and independent device stimuli for the 50 MHz examples.

All times are rising edges since MODE fell. These tests use the externally
visible pins, never the instruction stream, assembler or firmware encoder.
"""
from engine import Case


def _bits(bits):
    value = 0
    for b in bits:
        value = 2 * value + b
    return value


def _single_line(trace):
    assert all(0 <= v <= 1 and data == oe == 0 for _, v, data, oe in trace.events)
    assert len(trace.events) == 1 + len(trace.edges())


def _open_drain(trace, mask):
    # The released-line preload is visible on UIO for two clocks while OE
    # is clear. Once OD is selected only OE toggles and the latch reads zero.
    assert trace.events[:3] == [(0, 0, 0, 0), (3, 0, mask, 0), (5, 0, 0, 0)]
    assert all(v == data == 0 and oe & ~mask == 0 for _, v, data, oe in trace.events[3:])


def _cells(t, rate, count, start=3, port="uo"):
    """Sample cells at their centers and also detect off-grid edges/glitches."""
    changes = t.edges(port=port)
    previous = -1
    for cycle, _ in changes:
        assert cycle >= start
        index = round((cycle - start) * rate / 50_000_000)
        assert previous < index < count
        assert abs((cycle - start) * rate - index * 50_000_000) <= rate / 2
        previous = index
    column = {"uo": 0, "oe": 2}[port]
    return [t.at(start + round((i + 0.5) * 50_000_000 / rate))[column] for i in range(count)]


def _characters(bits, cell_count):
    assert len(bits) % cell_count == 0
    data = []
    for p in range(0, len(bits), cell_count):
        word = bits[p:p + cell_count]
        assert word[0] == 0 and word[-1] == 1
        if cell_count == 11:
            assert sum(word[1:10]) % 2 == 0
        data.append(_bits(word[1:9][::-1]))
    return data


def _lin(t):
    _single_line(t)
    cells = _cells(t, 19_200, 65)
    assert cells[:15] == [1] + [0] * 13 + [1]
    sync, pid, a, b, check = _characters(cells[15:], 10)
    assert (sync, pid & 63, a, b) == (0x55, 0x12, 0x34, 0xCD)
    i = [(pid >> n) & 1 for n in range(8)]
    assert i[6] == i[0] ^ i[1] ^ i[2] ^ i[4]
    assert i[7] == 1 ^ i[1] ^ i[3] ^ i[4] ^ i[5]
    assert (pid + a + b + check) % 255 == 0


def _sent(t):
    _single_line(t)
    fall = [e for e, v in t.edges() if not v]
    rise = [e for e, v in t.edges() if v]
    assert len(fall) == 10 and len(rise) == 11
    assert fall[0] - rise[0] == 150
    assert all(r - f == 750 for f, r in zip(fall, rise[1:]))
    widths = [b - a for a, b in zip(fall, fall[1:])]
    assert widths[0] == 56 * 150 and all(d % 150 == 0 for d in widths)
    nibbles = [d // 150 - 12 for d in widths[1:]]
    assert nibbles[:-1] == [0, 7, 4, 8, 7, 4, 8]
    remainder = [0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5]
    r = 5
    for d in nibbles[1:-1]:
        r = remainder[r] ^ d
    assert nibbles[-1] == remainder[r]


def _dshot(t):
    _single_line(t)
    edges = t.edges()
    assert len(edges) == 32
    frame = 0
    for i in range(16):
        (start, level), (stop, after) = edges[2*i:2*i+2]
        assert level == 1 and after == 0
        assert abs(3 * (start - edges[0][0]) - i * 250) <= 1
        high = stop - start
        assert high in (31, 62, 63)
        frame = (frame << 1) | int(high > 45)
    assert frame >> 5 == 0 and frame & 0x10
    assert (frame ^ frame >> 4 ^ frame >> 8 ^ frame >> 12) & 15 == 0


def _spdif(t):
    _single_line(t)
    halves = _cells(t, 6_144_000, 384)
    for i in range(6):
        word = halves[64*i:64*i+64]
        assert _bits(word[:8]) == [232, 228, 226, 228, 226, 228][i]
        data = []
        for p in range(8, 64, 2):
            assert word[p] != word[p-1], "missing biphase mark boundary"
            data.append(word[p] ^ word[p+1])
        assert _bits(data[23::-1]) == [0xA50000, 0x5A0000][i % 2]
        assert data[24:27] == [1, 0, 0] and sum(data) % 2 == 0


def _wiegand(t, width):
    _open_drain(t, 3)
    pulses = [(e, oe) for e, _, _, oe in t.events if oe]
    assert len(pulses) == width
    assert len(t.edges(0, "oe")) + len(t.edges(1, "oe")) == 2 * width
    bits = []
    for i, (e, active) in enumerate(pulses):
        assert active in (1, 2) and e == pulses[0][0] + i * 50_000
        assert t.at(e + 2499)[2] == active and t.at(e + 2500)[2] == 0
        bits.append(active - 1)
    assert _bits(bits[1:-1]) == {26: 0xA53CC3, 34: 0x5AA53CC3}[width]
    assert sum(bits[:width//2]) % 2 == 0 and sum(bits[width//2:]) % 2 == 1


def _atr(t):
    _open_drain(t, 1)
    # Inverse convention has active low start, data ONE low, MSB first.
    active = _cells(t, 9600, 25, start=5, port="oe")
    assert active[0] == 0
    for pos, expected in [(1, 0x3F), (13, 0x00)]:
        c = active[pos:pos+12]
        assert c[0] == 1 and c[10:] == [0, 0]
        assert _bits(c[1:9]) == expected and sum(c[1:10]) % 2 == 0


def _rc5(t):
    _single_line(t)
    pulses = t.edges()
    assert len(pulses) == 2 * 14 * 32
    bits = []
    for i in range(14):
        burst = pulses[i*64:(i+1)*64]
        h = round(burst[0][0] * 36_000 / (32 * 50_000_000))
        assert h in (2*i, 2*i+1)
        bits.append(h % 2)
        for n in range(32):
            (rise, hi), (fall, lo) = burst[2*n:2*n+2]
            assert (hi, lo) == (1, 0) and fall - rise == 463
            assert abs(rise - (h * 32 + n) * 50_000_000 / 36_000) < 120
            assert rise - burst[0][0] == n * 1389
    assert bits[:3] == [1, 1, 0] and _bits(bits[3:8]) == 5 and _bits(bits[8:]) == 21


def _ft12(t):
    _single_line(t)
    cells = _cells(t, 19_200, 166)
    assert cells[0] == 1
    frame = _characters(cells[1:], 11)
    assert frame[0] == frame[3] == 0x68 and frame[-1] == 0x16
    assert frame[1] == frame[2] == len(frame) - 6
    assert frame[4:-2] == [8, 1, 1, 1, 3, 1, 7, 0, 1]
    assert sum(frame[4:-2]) % 256 == frame[-2]


def _outputs(t):
    """Discard clock-only or direction changes, keeping reported bytes."""
    assert t.events and t.events[0] == (0, 0, 0, 0)
    assert t.at(2) == (0, 0, 0)
    return [(b[0], b[1]) for a, b in zip(t.events, t.events[1:]) if a[1] != b[1]]


def _lin_reader(period, pid):
    # A short low pulse must not be mistaken for break. The protected ID
    # follows one break, one delimiter and one 0x55 sync character.
    start = 511
    line = [0] * 13 + [1] + [0, 1] * 5 + [0] + [(pid >> i) & 1 for i in range(8)] + [1]
    rx = {1: (0, 1), 5: (0, 0), 355: (0, 1)}
    rx.update({start + i * period: (0, level) for i, level in enumerate(line)})

    def check(t):
        assert len(t.events) == 3 and all(data == oe == 0 for _, _, data, oe in t.events)
        reports = _outputs(t)
        assert len(reports) == 2
        (rise, count), (end, received) = reports
        assert 0 <= rise - start - 15 * period <= 30
        # The sync start is timed in complete 25-clock polling intervals.
        assert count == (period + 24) // 25
        assert abs(end - start - 32.5 * period) < period / 4
        assert received == pid

    return Case(start + len(line) * period, check, rx)


def _quadrature():
    # Forward, reverse back through zero, then skip one state.
    phases = [1, 3, 2, 0, 2, 3, 1, 0, 2, 3, 0]
    rx = {19 + i * 50: (value | 0xAC, 0) for i, value in enumerate(phases)}

    def check(t):
        counts = _outputs(t)
        assert [v for _, v in counts] == [1, 2, 3, 4, 3, 2, 1, 0, 255, 254]
        for i, (e, _) in enumerate(counts):
            assert 0 <= e - (19 + i * 50) <= 18
        assert all(data == oe == 0 for _, _, data, oe in t.events[:-2])
        assert 519 <= t.events[-2][0] < t.events[-1][0] < 538
        assert t.events[-2][2:] == (1, 0) and t.events[-1][2:] == (1, 1)

    return Case(580, check, rx)


def _mdio(word):
    # The PHY drives only the second turnaround bit and the following data.
    rx = {1: (0, 1)}
    if word is not None:
        rx[945] = (0, 0)
        for b in range(16):
            rx[965 + b * 20] = (0, (word >> (15 - b)) & 1)

    def check(t):
        n = 48 if word is None else 64
        assert t.edges(1, "uio") == [(9 + 10 * i, 1 - i % 2) for i in range(2 * n)]
        assert t.edges(0, "oe") == [(5, 1), (916, 0)]
        assert t.edges(1, "oe") == [(5, 1)]
        assert all(v < 4 and oe < 4 for _, _, v, oe in t.events)
        # Once released for turnaround, MDIO's undriven output remains low.
        assert all(e == 3 or (e < 916 and (e - 19) % 20 == 0)
                   for e, _ in t.edges(0, "uio"))
        header = [t.at(9 + 20 * i)[1] & 1 for i in range(46)]
        assert header[:32] == [1] * 32
        assert header[32:36] == [0, 1, 1, 0]
        assert _bits(header[36:41]) == 1 and _bits(header[41:46]) == 2
        if word is None:
            assert _outputs(t) == [(961, 255)]
        else:
            assert _outputs(t) == [(1114, word >> 8), (1274, word & 255)]

    return Case(1300, check, rx)


def _read_clock(t, initial, expected):
    # Idle-high clock on UIO1 only. DATA/SLO must stay high impedance.
    assert all(v in (0, 2) and oe in (0, 2) for _, _, v, oe in t.events)
    assert t.edges(1, "oe") == [(initial + 1, 1)]
    assert t.edges(1, "uio") == [(initial, 1), *expected]


def _ssi():
    frames = [(1534, 0xD23A), (3865, 0x6AF4)]
    rx = {1: (0, 1)}
    for start, value in frames:
        for b in range(16):
            rx[start + 50 * b + 1] = (0, value >> (15 - b) & 1)
        rx[start + 801] = (0, 0)
        rx[start + 1550] = (0, 1)

    def check(t):
        edges = []
        data = []
        for start, value in frames:
            edges += [(start - 25 + i * 25, i % 2) for i in range(34)]
            data += [(start + 367, value >> 8), (start + 767, value & 255)]
        _read_clock(t, 4, edges)
        assert edges[34][0] - edges[33][0] >= 1500
        assert _outputs(t) == data

    return Case(5500, check, rx)


def _remainder(value, polynomial):
    # Binary polynomial long division, independent of the chip's CRC engine.
    while value.bit_length() >= polynomial.bit_length():
        value ^= polynomial << (value.bit_length() - polynomial.bit_length())
    return value


def _biss(ack, corrupt=False):
    sample = (0x539D << 2) | 3  # Position and good nE/nW.
    crc = _remainder(sample << 6, 0x43) ^ 0x3F
    message = (sample << 6) | (crc ^ int(corrupt))
    rx = {1: (0, 1), 58: (0, 0)}
    start = 57 + 25 * ack
    rx[start + 1] = (0, 1)
    rx[start + 26] = (0, 0)
    for b in range(24):
        rx[start + 51 + b * 25] = (0, message >> (23 - b) & 1)

    def check(t):
        edges = []
        for i in range(ack + 28):
            edges += [(20 + 25 * i, 0), (32 + 25 * i, 1)]
        _read_clock(t, 10, edges)
        samples = [(start + 50 + (8 * j + 7) * 25 + 11, (message >> (16 - 8*j)) & 255)
                   for j in range(3)]
        status = (edges[-1][0] + 7 + int(corrupt), 0x5A if corrupt else 0xA5)
        assert _outputs(t) == samples + [status]

    return Case(950, check, rx)


def _biss_timeout(t):
    edges = [(20 + i * 25 + 12 * half, half) for i in range(10) for half in (0, 1)]
    _read_clock(t, 10, edges)
    assert _outputs(t) == [(269, 255)]


def _hub75(t):
    # Address changes six clocks after blanking the preceding row. Check
    # the address and RGB lines during blanking and latching as well as shift.
    for e, out, bus, oe in t.events:
        row = max(0, (e - 6) // 431)
        assert row < 16 and bus < 32 and bus & 15 == row
        assert oe == (31 if e >= 5 else 0)
        column = (e - 10 - 431 * row) // 5
        if not 0 <= column < 32:
            assert out & 63 == 0
    clocks, latches, enables = [], [], [(3, 1)]
    for row in range(16):
        first = 12 + 431 * row
        for x in range(32):
            e = first + 5 * x
            clocks += [(e, 1), (e + 3, 0)]
            value, bus, oe = t.at(e)
            assert (bus, oe) == (16 + row, 31)
            # Upper pixels red/green/blue/off. Lower order reversed.
            assert value & 7 == (1, 2, 4, 0)[x // 8]
            assert (value >> 3) & 7 == (4, 2, 1, 0)[x // 8]
            for sample in (e - 2, e - 1, e + 1, e + 2):
                assert t.at(sample)[0] & 63 == value & 63
        lat = first + 160
        latches += [(lat, 1), (lat + 4, 0)]
        enables += [(lat + 7, 0), (lat + 259, 1)]
        assert t.at(lat) == (128, row + 16, 31)
        assert t.at(lat + 7) == t.at(lat + 258) == (0, row, 31)
    assert t.edges(6) == clocks and t.edges(7) == latches
    assert t.edges(4, "uio") == enables
    assert all(bus & 16 or v == 0 for _, v, bus, _ in t.events)


def _bus_cases():
    return {
        "lin_sync": _lin_reader(2604, 0x92),
        "lin_sync.fast": _lin_reader(2500, 0xE2),
        "quadrature": _quadrature(),
        "mdio": _mdio(0xB64C),
        "mdio.missing": _mdio(None),
        "ssi": _ssi(),
        "biss_c": _biss(1),
        "biss_c.latency": _biss(5),
        "biss_c.corrupt": _biss(3, True),
        "biss_c.timeout": Case(950, _biss_timeout, {1: (0, 1), 58: (0, 0)}),
        "hub75": Case(7000, _hub75),
    }


def _sd_card(fault=None):
    from binascii import crc_hqx

    # Card drives R1 after four turnaround cycles and DAT0 four clocks later.
    # Both input pins change during CLK low and are stable at its rising edge.
    reply = 0x11 << 32 | 0x900
    r1 = reply << 8 | (_remainder(reply << 7, 0x89) << 1) | 1
    if fault == "r1":
        r1 ^= 2
    rx = {1: (0, 3)}
    for i in range(48):
        rx[535 + 10 * i] = (0, 1 | ((r1 >> (47 - i)) & 1) << 1)
    if fault != "r1":
        payload = bytes(range(256)) * 2
        data = bytearray(payload + crc_hqx(payload, 0).to_bytes(2, "big"))
        if fault == "data":
            data[211] ^= 0x10
        rx[1055] = (0, 2)
        for i in range(4112):
            rx[1065 + 10 * i] = (0, 2 | (data[i // 8] >> (7 - i % 8) & 1))
        rx[42_185] = (0, 3)

    def check(t):
        # CMD17 + block number + CRC7 + end, CMD and DAT not driven during RX.
        assert t.edges(2, "oe") == [(10, 1)] and t.edges(1, "oe") == [(10, 1), (495, 0)]
        assert all(oe in (0, 4, 6) and v & ~7 == 0 for _, _, v, oe in t.events)
        command = _bits((t.at(19 + 10*i)[1] >> 1) & 1 for i in range(48))
        assert command >> 40 == 0x51 and command >> 8 & 0xFFFFFFFF == 123
        assert command & 1 and _remainder(command >> 1, 0x89) == 0
        cmd = t.edges(1, "uio")
        assert cmd[:2] == [(9, 1), (14, 0)]
        assert all(e == 9 or e % 10 == 4 for e, _ in cmd if e < 495)
        # CMD is high impedance throughout reception. Its raw output latch
        # clears on the first receive clock, marks eight low half-cycles while
        # reading the R1 header, then marks the response end bit.
        released = [(499, 0)] + [(554 + 5*i, 1 - i % 2) for i in range(16)]
        released += [(1014, 1), (1018 if fault == "r1" else 1019, 0)]
        assert [(e, level) for e, level in cmd if e >= 495] == released
        clocks = 100 if fault == "r1" else 100 + 4 + 1 + 4096 + 16 + 1 + 8
        assert t.edges(2, "uio") == [(19 + i * 5, 1 - i % 2) for i in range(clocks * 2)]
        # DAT0 remains an input. Check the undriven output latch separately:
        # low clock writes set it during the data phase or on R1 rejection.
        if fault == "r1":
            assert t.edges(0, "uio") == [(1018, 1)]
            assert _outputs(t) == [(1020, 0xE1)]
        else:
            assert all((v & 1) == int(e >= 1024 and (v & 4) == 0) for e, _, v, _ in t.events)
            assert _outputs(t) == [(1018, 1), (1066, 2), (42_203, 0x5A if fault else 0xA5)]

    return Case(1100 if fault == "r1" else 42_300, check, rx)


def _adb_reply(value):
    # Fixture responds 200 µs after the host stop, start=1 and stop=0.
    start = 96_755
    rx = {1: (0, 1)}
    for i in range(18):
        bit = ((value << 1 | 1 << 17) >> (17 - i)) & 1
        fall = start + i * 5000
        rx[fall] = (0, 0)
        rx[fall + (3500 if i == 17 else 1750 if bit else 3250)] = (0, 1)

    def check(t):
        assert all(v == 0 and oe < 2 for _, _, v, oe in t.events)
        pulses = t.edges(0, "oe")
        assert len(pulses) == 20
        assert pulses[:2] == [(5, 1), (40_005, 0)]
        assert pulses[-2:] == [(83_255, 1), (86_755, 0)]
        command = []
        for i in range(8):
            (fall, driven), (rise, released) = pulses[2 + i * 2:4 + i * 2]
            assert fall == 43_255 + i * 5000 and (driven, released) == (1, 0)
            assert rise - fall in (1750, 3250)
            command.append(int(rise - fall == 1750))
        assert _bits(command) == 0x2C
        received = _outputs(t)
        assert [v for _, v in received] == [value >> 8, value & 255]
        for i, (edge, _) in enumerate(received, 1):
            offset = edge - start - 8 * i * 5000
            assert 2490 <= offset < 3300

    return Case(187_000, check, rx)


def _dht22_reply(corrupt=False):
    # 55.5% RH, -16.8 C, MSB first. The fifth byte is the low-byte sum.
    data = [2, 43, 128, 168]
    data += [(sum(data) & 255) ^ int(corrupt)]
    rx = {1: (0, 1), 56_505: (0, 0), 60_505: (0, 1)}
    e = 64_505
    ends = []
    for v in data:
        for i in reversed(range(8)):
            rx[e] = (0, 0)
            rx[e + 2500] = (0, 1)
            e += 2500 + (3500 if v & (1 << i) else 1300)
        ends.append(e)
    rx[e] = (0, 0)
    rx[e + 2500] = (0, 1)

    def check(t):
        assert all(v == 0 and oe < 2 for _, _, v, oe in t.events)
        assert t.edges(0, "oe") == [(5, 1), (55_005, 0)]
        received = _outputs(t)
        assert [v for _, v in received] == data + [0x5A if corrupt else 0xA5]
        for (edge, _), end in zip(received, ends):
            assert end < edge < end + 1000
        assert 0 < received[-1][0] - received[-2][0] < 8

    return Case(e + 3000, check, rx)


def _host_cases():
    return {
        "sd_1bit": _sd_card(),
        "sd_1bit.bad_data": _sd_card("data"),
        "sd_1bit.bad_r1": _sd_card("r1"),
        "adb": _adb_reply(0xAE21),
        "adb.alternate": _adb_reply(0x39FF),
        "dht22": _dht22_reply(),
        "dht22.corrupt": _dht22_reply(True),
    }


def cases():
    return {
        "lin": Case(169_300, _lin),
        "sent": Case(37_600, _sent),
        "dshot600": Case(1_350, _dshot),
        "spdif": Case(3_135, _spdif),
        "wiegand26": Case(1_300_120, lambda t: _wiegand(t, 26)),
        "wiegand34": Case(1_700_120, lambda t: _wiegand(t, 34)),
        "iso7816": Case(130_220, _atr),
        "rc5": Case(1_244_600, _rc5),
        "ft12": Case(432_310, _ft12),
        **_bus_cases(),
        **_host_cases(),
    }
