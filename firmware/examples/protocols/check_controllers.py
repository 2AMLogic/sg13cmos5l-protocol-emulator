"""Exercise controller programs with external pin fixtures at 50 MHz.

No firmware generator is imported here. Tests drive the pad/peer inputs,
decode returned reports and check the timing and direction of bus pins.
"""
from engine import Case, Trace


def _contacts(trace):
    assert trace.events == [
        (0, 0, 0, 0), (11, 9, 0, 0), (21, 16, 0, 0),
        (26, 20, 0, 0), (36, 0, 0, 0),
    ]


def _neo(trace):
    assert trace.events == [
        (0, 0, 0, 0), (5, 0, 0, 48), (17, 0x21, 0, 48), (18, 0x21, 16, 48),
        (29, 0x84, 16, 48), (30, 0x84, 32, 48), (41, 0, 32, 48), (42, 0, 0, 48),
    ]


def _timers(initial, changes, readings):
    inputs = {1: (initial, 0)}
    for edge, levels in changes:
        inputs[edge] = (levels, 0)

    def check(t):
        assert t.edges(7) == [(7, 1), (257, 0)]
        assert t.at(257) == (initial, 0, 255)
        # Sampled vector follows the new timestamp by exactly one cycle.
        actual = [(edge, vector, tick) for edge, vector, tick, _ in t.events if edge > 257]
        wanted = []
        old = initial
        for tick, vector in readings:
            sample = 257 + 500 * tick
            wanted += [(sample + 5, old, tick), (sample + 6, vector, tick)]
            old = vector
        assert actual == wanted

    return Case(6500, check, inputs)


def _banks(select, raw, pressed, mask, clear=False):
    # Pad changes its response 1 us into each 5 us slot. Drive unused inputs high.
    start = 207 if clear else 7
    inputs = {start + i * 250 + 50: (value | (255 ^ mask), 0) for i, value in enumerate(raw)}

    def check(t):
        if clear:
            assert t.edges(1) == [(107, 1), (207, 0)]
            assert t.at(107)[0] == 3
        pulses = []
        for i, code in enumerate(select):
            slot = start + 250 * i
            assert t.at(slot)[0] == code
            assert t.at(slot + 103) == (code | 128, pressed[i], mask)
            assert t.at(slot + 249)[0] == code
            pulses.extend([(slot + 103, 1), (slot + 113, 0)])
        assert t.edges(7) == pulses
        assert t.at(start + len(select) * 250)[0] == 1

    return Case(start + 250 * len(select) + 40, check, inputs)


def _bits(data):
    return [int(x) for octet in data for x in f"{octet:08b}"]


def _shift_pad(report, chain=False):
    start, half = (25007, 100) if chain else (907, 300)
    bits = _bits(report)
    # A new bit becomes available after latch, or after the previous shift.
    inputs = {start + i * 2 * half + (10 if chain else -100): (value | 0x80, 0)
              for i, value in enumerate(bits)}

    def check(t):
        assert t.edges(1) == ([] if chain else [(7, 1), (607, 0)])
        assert t.edges() == [(7, 1)] + [(start + n * half, n % 2) for n in range(2 * len(bits))]
        pulses = []
        for i, value in enumerate(report):
            rising = start + (15 + 16 * i) * half
            assert t.at(rising + 5) == (5, value, 255)
            pulses.extend([(rising + 5, 1), (rising + 17, 0)])
        assert t.edges(2) == pulses

    return Case(start + len(bits) * half * 2 + 10, check, inputs)


def _joybus(request, report):
    bits = _bits(request)
    stop = 104 + len(bits) * 200
    inputs = {1: (0, 1)}
    # Reply starts between two processor polls. Include the controller stop bit.
    response = stop + 253
    for i, level in enumerate(_bits(report) + [1]):
        edge = response + 200 * i
        inputs[edge] = (0, 0)
        inputs[edge + (50 if level else 150)] = (0, 1)

    def check(t):
        # A low on the open-drain bus requires output enable and a zero latch.
        assert all(not (out & oe & 1) for _, _, out, oe in t.events)
        drive = t.edges(0, "oe")
        assert len(drive) == 2 * (1 + len(bits))
        for i, bit in enumerate(bits + [1]):
            edge = 104 + 200 * i
            assert drive[2*i:2*i + 2] == [(edge, 1), (edge + (50 if bit else 150), 0)]
        strobes = t.edges(1, "uio")
        assert len(strobes) == 2 * len(report)
        for i, byte in enumerate(report):
            valid = strobes[2*i][0]
            assert strobes[2*i:2*i + 2] == [(valid, 1), (valid + 1, 0)]
            assert 100 < valid - (response + (8*i + 7) * 200) < 180
            assert t.at(valid) == (byte, 2, 2)

    return Case(response + 1600 * len(report) + 300, check, inputs)


def _link(rate, sent, received):
    inputs = {7 + round((2 * i + 1) * 25_000_000 / rate) + 20: (bit, 0)
              for i, bit in enumerate(_bits([received]))}
    finish = 7 + round(400_000_000 / rate)

    def check(t):
        edges = t.edges()
        assert edges[0] == (7, 1) and len(edges) == 17
        for n, (edge, state) in enumerate(edges[1:], 1):
            assert abs((edge - 7) * rate - n * 25_000_000) <= rate // 2
            assert state == (n + 1) % 2
            assert t.at(edge)[0] >> 1 == _bits([sent])[(n - 1) // 2]
        assert t.at(finish + 6)[1:] == (received, 255)

    return Case(finish + 50, check, inputs)


def _mouse(xb, yb):
    def check(t):
        assert t.edges(4) == [(3, 1), (2503, 0), (10003, 1)]
        assert t.edges(5) == [(3, 1), (12503, 0), (20003, 1)]
        gray = [0, 1, 3, 2]
        for a, b, delta, period in [(1, xb, 1, 2500), (2, yb, -1, 5000)]:
            phase = count = 0
            for edge, value, _, _ in t.events:
                new = gray.index(((value >> a & 1) << 1) | (value >> b & 1))
                if phase != new:
                    count += 1
                    assert (new - phase) % 4 == delta % 4
                    assert edge == 3 + count * period
                    phase = new
            assert count * period == 20_000

    return Case(20100, check)


def _maple(t: Trace):
    # Interpret each falling edge as a strobe of the opposite wire.
    falls = sorted((e, line, t.at(e)[0] >> (1 - line) & 1)
                   for line in (0, 1) for e, v in t.edges(line) if not v)
    assert len(falls) == 6 + 40 + 3
    assert [(line, bit) for _, line, bit in falls[:6]] == [(0, 1)] + [(1, 0)] * 4 + [(1, 1)]
    assert [(line, bit) for _, line, bit in falls[-3:]] == [(1, 1), (0, 0), (0, 0)]
    assert t.events[-1][1:] == (3, 0, 0)
    bits = []
    for i, (edge, clk, value) in enumerate(falls[6:-3]):
        assert clk == i % 2
        assert edge == falls[6][0] + 25 * i
        assert t.at(edge - 8)[0] == (1 << clk) | (value << (1 - clk))
        assert t.at(edge + 8)[0] == value << (1 - clk)
        bits.append(value)
    length, sender, target, command, checksum = bytes(
        int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
    assert (length, sender, target, command) == (0, 0, 0x20, 1)
    assert checksum == length ^ sender ^ target ^ command


def _playstation(ack=True):
    command, report = [1, 0x42, 0, 0, 0], [0xFF, 0x41, 0x5A, 0xEE, 0x7F]
    inputs = {1: (0x81, 0)}
    for i, byte in enumerate(report):
        start = 607 + 2500 * i
        for bit in range(8):
            inputs[start + 200 * bit + 30] = (1 | ((byte >> bit & 1) << 7), 0)
        if ack and i < 4:
            inputs[start + 1800] = (128, 0)
            inputs[start + 2000] = (129, 0)

    def check(t):
        count = 5 if ack else 1
        assert t.edges(2) == [(7, 1), (107, 0), (12147 if ack else 3033, 1)]
        assert t.edges(0) == [(7, 1)] + [(607 + 2500 * i + 100 * n, n % 2)
                                        for i in range(count) for n in range(16)]
        for i in range(count):
            rising = 707 + 2500 * i
            sent = sum((t.at(rising + 200 * j)[0] >> 1 & 1) << j for j in range(8))
            assert sent == command[i]
            assert t.at(rising + 1407) == (11, report[i], 255)
        assert len(t.edges(3)) == 2 * count

    return Case(12300, check, inputs)


def _nunchuk(ack=True):
    report = [0x65, 0x90, 0x87, 0x38, 0xFF, 0x01] if ack else []
    inputs = {1: (0, 3), 4557: (0, 2 if ack else 3)}
    for i, byte in enumerate(report):
        start = 5007 + 4500 * i
        for j, bit in enumerate(_bits([byte])):
            inputs[start + 50 + 500 * j] = (0, 2 | bit)
        inputs[start + 4050] = (0, 3)

    def check(t):
        # In open-drain mode, OE is the inverse of the driven line state.
        assert all(not (uo & oe) for _, _, uo, oe in t.events)
        clocks = 9 * (1 + len(report))
        assert t.edges(1, "oe") == [(507 + i * 250, 1 - i % 2) for i in range(2 * clocks + 2)]
        assert [(e, v) for e, v in t.edges(0, "oe") if not (t.at(e)[2] & 2)] == [
            (257, 1), (1007 + 500 * clocks, 0)]
        levels = [(t.at(757 + i * 500)[2] & 1) ^ 1 for i in range(clocks)]
        assert levels[:9] == [1, 0, 1, 0, 0, 1, 0, 1, 1]  # 0x52, read, release
        for i, byte in enumerate(report):
            assert levels[9 + i * 9:18 + i * 9] == [1] * 8 + [int(i == 5)]
            assert t.at(9008 + 4500 * i)[0] == byte
        if not ack:
            assert all(not value for _, value, _, _ in t.events)

    return Case(33000 if ack else 5600, check, inputs)


def cases():
    return {
        "atari_joystick": Case(47, _contacts, {
            1: (0, 255), 7: (0, 246), 16: (0, 239), 21: (0, 235), 32: (0, 255)}),
        "atari_paddles": _timers(0, [(1784, 2), (4448, 3)], [(4, 2), (9, 3)]),
        "nes": _shift_pad([0x6A]),
        "snes": _shift_pad([0xC2, 0x5F]),
        "n64_joybus": _joybus([1], [0x81, 0x28, 0xD4, 0x36]),
        "gamecube": _joybus([0x40, 3, 0], [0x12, 0x80, 0x98, 0x78, 0x88, 0x45, 0x04, 0x42]),
        "genesis3": _banks([1, 0], [0x26, 0x12], [0x19, 0x2D], 63),
        "genesis6": _banks(
            [1, 0, 1, 0, 1, 0, 1, 0],
            [0x26, 0x12, 0x26, 0x12, 0x26, 0x10, 0x2C, 0x1F],
            [0x19, 0x2D, 0x19, 0x2D, 0x19, 0x2F, 0x13, 0x20], 63),
        "saturn": _banks([3, 2, 1, 0], [7, 6, 14, 10], [8, 9, 1, 5], 15),
        "dreamcast_maple": Case(1400, _maple),
        "playstation": _playstation(),
        "playstation.no_ack": _playstation(False),
        "gameboy": _link(8192, 0x6A, 0x3D),
        "gameboy_color": _link(262144, 0xB3, 0xA1),
        "pc_engine": _banks([1, 0], [14, 9], [1, 6], 15, True),
        "neo_geo": Case(56, _neo, {1: (0xDE, 2), 14: (0x7B, 1), 31: (255, 3)}),
        "wii_nunchuk": _nunchuk(),
        "wii_nunchuk.no_ack": _nunchuk(False),
        "amiga_mouse": _mouse(3, 0),
        "atari_st_mouse": _mouse(0, 3),
        "pc_gameport": _timers(
            15, [(1971, 14), (2810, 8), (4043, 0)], [(4, 14), (6, 8), (8, 0)]),
        "three_do": _shift_pad([0x81, 0x20, 0x88, 0x40], True),
    }
