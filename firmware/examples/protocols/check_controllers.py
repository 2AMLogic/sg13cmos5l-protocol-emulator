"""Exercise controller programs with external pin fixtures at 50 MHz.

No firmware generator is imported here. Tests drive the pad/peer inputs,
decode returned reports and check the timing and direction of bus pins.
"""
from engine import Case, Trace


def _enabled(mask=255):
    """Output latches stay low at reset. Enable the result pins on edge 5."""
    return [(0, 0, 0, 0), (5, 0, 0, mask)]


def _check(t, expected):
    """Compare all pins through idle periods as well as active bus phases."""
    changes = []
    for state in expected:
        if not changes or state[1:] != changes[-1][1:]:
            changes.append(state)
    assert t.events == changes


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
        expected = _enabled() + [(7, 128, 0, 255), (257, initial, 0, 255)]
        # Sampled vector follows the new timestamp by exactly one cycle.
        old = initial
        for tick, vector in readings:
            sample = 257 + 500 * tick
            expected += [(sample + 5, old, tick, 255), (sample + 6, vector, tick, 255)]
            old = vector
        _check(t, expected)


    return Case(6500, check, inputs)


def _banks(select, raw, pressed, mask, clear=False):
    # Pad changes its response 1 us into each 5 us slot. Drive unused inputs high.
    start = 207 if clear else 7
    inputs = {start + i * 250 + 50: (value | (255 ^ mask), 0) for i, value in enumerate(raw)}

    def check(t):
        expected = _enabled(mask)
        if clear:
            expected += [(7, 1, 0, mask), (107, 3, 0, mask)]
        previous = 0
        for i, code in enumerate(select):
            slot = start + 250 * i
            # Keep the previous report while the selector settles.
            expected.extend([(slot, code, previous, mask), (slot + 101, code, pressed[i], mask),
                             (slot + 103, code | 128, pressed[i], mask),
                             (slot + 113, code, pressed[i], mask)])
            previous = pressed[i]
        expected.append((start + 250 * len(select), 1, previous, mask))
        _check(t, expected)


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
        expected = _enabled()
        if chain:
            expected.append((7, 1, 0, 255))
        else:
            expected += [(7, 3, 0, 255), (607, 1, 0, 255)]
        last = 0
        for i, value in enumerate(report):
            for n in range(16):
                edge = start + (16 * i + n) * half
                expected.append((edge, n % 2, last, 255))
            # The byte is stable two cycles before VALID and held until
            # the next byte. No extra pulse is allowed at the chain break.
            rising = start + (15 + 16 * i) * half
            expected += [(rising + 3, 1, value, 255), (rising + 5, 5, value, 255),
                         (rising + 17, 1, value, 255)]
            last = value
        _check(t, expected)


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
        # Preload before enabling the strobe and switching the bus to
        # open drain. The data latch then remains low, even on release.
        expected = [(0, 0, 0, 0), (3, 0, 1, 0), (5, 0, 1, 2), (6, 0, 0, 2)]
        for i, bit in enumerate(bits + [1]):
            edge = 104 + 200 * i
            expected += [(edge, 0, 0, 3), (edge + (50 if bit else 150), 0, 0, 2)]
        strobes = t.edges(1, "uio")
        assert len(strobes) == 2 * len(report)
        for i, byte in enumerate(report):
            valid = strobes[2 * i][0]
            # Final bit 1 is already high at the midpoint. For a zero,
            # wait for its late rising edge before reporting the byte.
            final = response + (8 * i + 7) * 200
            ready = final + (100 if byte & 1 else 150)
            assert 5 <= valid - ready <= 16
            expected += [(valid - 2, byte, 0, 2), (valid, byte, 2, 2), (valid + 1, byte, 0, 2)]
        _check(t, expected)


    return Case(response + 1600 * len(report) + 300, check, inputs)


def _link(rate, sent, received):
    inputs = {7 + round((2 * i + 1) * 25_000_000 / rate) + 20: (bit, 0)
              for i, bit in enumerate(_bits([received]))}
    finish = 7 + round(400_000_000 / rate)

    def check(t):
        expected = _enabled() + [(7, 1, 0, 255)]
        for n, level in enumerate(_bits([sent])):
            for clk in (0, 1):
                # The accumulated timing error is at most half of one 20 ns cycle.
                half_cycles = 2 * n + 1 + clk
                edge = 7 + round(half_cycles * 25_000_000 / rate)
                expected.append((edge, 2 * level + clk, 0, 255))
        expected.append((finish + 6, expected[-1][1], received, 255))
        _check(t, expected)


    return Case(finish + 50, check, inputs)


def _mouse(xb, yb):
    def check(t):
        assert [row[0] for row in t.events] == [0] + [3 + i * 2500 for i in range(9)]
        assert t.events[0] == (0, 0, 0, 0)
        assert all(not (value & 192 or out or oe) for _, value, out, oe in t.events)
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
        assert edge == 243 + 25 * i
        assert t.at(edge - 8)[0] == (1 << clk) | (value << (1 - clk))
        assert t.at(edge + 8)[0] == value << (1 - clk)
        bits.append(value)
    length, sender, target, command, checksum = bytes(
        int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
    assert (length, sender, target, command) == (0, 0, 0x20, 1)
    assert checksum == length ^ sender ^ target ^ command

    # Account for every rising edge as well. During sync, B pulses
    # four times while A is held low. Data must be stable for the
    # final eight cycles before each strobe and nine cycles after it.
    expected = [(0, 0, 0, 0), (3, 3, 0, 0), (103, 2, 0, 0)]
    for i in range(4):
        expected += [(115 + i * 25, 0, 0, 0), (128 + i * 25, 2, 0, 0)]
    expected.append((215, 3, 0, 0))
    for edge, clk, value in falls[6:-3]:
        line = value << (1 - clk)
        expected.extend([(edge - 16, 1 << clk, 0, 0), (edge - 8, 1 << clk | line, 0, 0),
                         (edge, line, 0, 0)])
    # End of packet uses two A pulses with B held low, then both high.
    end = 227 + 25 * 40
    expected += [(end, 3, 0, 0), (end + 12, 1, 0, 0)]
    for i in (1, 2):
        expected += [(end + 25 * i, 0, 0, 0), (end + 25 * i + 12, 1, 0, 0)]
    expected.append((end + 75, 3, 0, 0))
    _check(t, expected)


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
        expected = _enabled() + [(7, 7, 0, 255), (107, 3, 0, 255)]
        count = 5 if ack else 1
        previous = 0
        for i in range(count):
            first = 607 + 2500 * i
            for n in range(8):
                fall = first + 200 * n
                cmd = (command[i] >> n & 1) << 1
                expected += [(fall, cmd, previous, 255), (fall + 100, cmd | 1, previous, 255)]
            previous = report[i]
            # Return CMD to idle, strobe the result, wait for ACK with CLK high.
            expected += [(first + 1505, 1, previous, 255), (first + 1507, 11, previous, 255),
                         (first + 1519, 3, previous, 255)]
        expected.append((12147 if ack else 3033, 7, previous, 255))
        _check(t, expected)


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
        # SDA and SCL are low only when the corresponding driver is
        # enabled. The preloaded high levels must disappear before START.
        expected = [(0, 0, 0, 0), (3, 0, 3, 0), (4, 0, 0, 0), (257, 0, 0, 1)]
        # 0x52, read, release for peripheral ACK. Release for every
        # received byte and ACK all but the final byte.
        levels = [1, 0, 1, 0, 0, 1, 0, 1, 1]
        for i in range(len(report)):
            levels.extend([1] * 8 + [int(i == 5)])
        value, sda_drive = 0, 1
        for i, level in enumerate(levels + [0]):  # prepare SDA low for STOP
            fall = 507 + 500 * i
            expected.append((fall, value, 0, 2 | sda_drive))
            if i >= 9 and i % 9 == 8:
                value = report[i // 9 - 1]
                expected.append((fall + 1, value, 0, 2 | sda_drive))
            sda_drive = 1 - level
            expected += [(fall + 10, value, 0, 2 | sda_drive),
                         (fall + 250, value, 0, sda_drive)]
        expected.append((1007 + 500 * len(levels), value, 0, 0))
        _check(t, expected)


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
