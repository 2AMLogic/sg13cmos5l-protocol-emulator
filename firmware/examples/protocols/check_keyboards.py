"""Pin-level transactions with independent, externally clocked peers."""
from engine import Case


def _start(release, direction):
    """After reset, preload while tri-stated, select open drain, then enable."""
    return [(0, 0, 0, 0), (3, 0, release, 0), (4, 0, 0, 0), (6, 0, 0, direction)]


def _check(t, expected):
    """Require the complete pin state, including the idle lines, at every change.

    A range allows for the phase of polling relative to an external edge.
    Pulses from the host have fixed lengths even in those cases.
    """
    assert len(t.events) == len(expected)
    for (edge, *actual), (when, *pins) in zip(t.events, expected):
        assert actual == pins
        if isinstance(when, range):
            assert edge in when
        else:
            assert edge == when


def _iec(eoi):
    # The talker holds CLK low until ready, then releases it. The extra
    # hold before the final byte allows the listener's EOI handshake.
    start = 17000 if eoi else 4000
    data = 0x87 if eoi else 0x6A
    inputs = {1: (0, 128), 1000: (0, 129)}
    for i in range(8):
        edge = start + 6000 * i
        line = (data >> i & 1) * 128
        inputs[edge] = (0, 128)
        inputs[edge + 900] = (0, line)
        inputs[edge + 3000] = (0, line | 1)
    end = start + 48000
    inputs[end] = (0, 128)

    def check(t):
        handshake = t.edges(7, "oe")
        assert len(handshake) == (5 if eoi else 3)
        ready, ack = handshake[1][0], handshake[-1][0]
        assert 1000 <= ready < 1070
        assert end <= ack < end + 75
        expected = _start(128, 6) + [(8, 0, 0, 134), (ready, 0, 0, 6)]
        if eoi:
            # 200 us timeout plus three cycles to assert, then 80 us low.
            confirm = ready + 10003
            expected.extend([(confirm, 0, 2, 134), (confirm + 4000, 0, 2, 6)])
        status = 2 if eoi else 0
        expected.extend([(ack - 3, data, status, 6), (ack, data, status | 4, 134)])
        _check(t, expected)


    return Case(end + 300, check, inputs)


def _xt(code):
    inputs = {1: (0, 129)}
    for i, bit in enumerate([0, 1] + [code >> n & 1 for n in range(8)]):
        fall = 2000 + 4000 * i
        inputs[fall - 400] = (0, bit * 128 + 1)
        inputs[fall] = (0, bit * 128)
        inputs[fall + 2000] = (0, bit * 128 + 1)
    inputs[2200] = (0, 128)  # first start bit released after only 4 us

    def check(t):
        valid = t.edges(1, "uio")
        assert len(valid) == 1
        when = valid[0][0]
        assert 40000 <= when < 40080
        _check(t, _start(129, 6) + [(when - 2, code, 0, 6), (when, code, 2, 6)])


    return Case(40200, check, inputs)


def _at(parity_ok):
    inputs = {1: (0, 129)}
    for i in range(11):
        fall = 9500 + 4000 * i
        if i == 10:
            inputs[fall - 500] = (0, 1)
        inputs[fall] = (0, 128 if i < 10 else 0)
        inputs[fall + 2000] = (0, 129 if i < 10 else 1)
    inputs[52200] = (0, 129)
    # Response FA has six set bits and requires a high parity bit.
    for i, bit in enumerate([0, 0, 1, 0, 1, 1, 1, 1, 1, int(parity_ok), 1]):
        fall = 56000 + 4000 * i
        inputs[fall - 500] = (0, 128 * bit + 1)
        inputs[fall] = (0, 128 * bit)
        inputs[fall + 2000] = (0, 128 * bit + 1)

    def check(t):
        expected = _start(129, 6) + [
            (9, 0, 0, 7), (6009, 0, 0, 135), (6509, 0, 0, 134)]
        # F4, odd parity, stop. Host changes DATA 17 us after detecting
        # a falling clock, well before the keyboard's rising-edge sample.
        previous = 0
        for i, bit in enumerate([0, 0, 1, 0, 1, 1, 1, 1, 0, 1]):
            if bit != previous:
                setup = 9500 + i * 4000 + 850
                expected.append((range(setup, setup + 70), 0, 0, 6 if bit else 134))
                previous = bit
        if parity_ok:
            valid = t.edges(1, "uio")
            assert len(valid) == 1
            when = valid[0][0]
            assert 98000 <= when < 98080
            expected.extend([(when - 2, 0xFA, 0, 6), (when, 0xFA, 2, 6)])
        else:
            expected.append((range(92000, 92080), 0, 4, 6))
        _check(t, expected)


    return Case(99000, check, inputs)


def _sun():
    inputs = {}
    replies = [(450000, 0xFF), (870000, 0x04)]
    for start, byte in replies:
        for bit, value in enumerate([0] + [byte >> n & 1 for n in range(8)] + [1]):
            inputs[start + round(bit * 50_000_000 / 1200)] = (128 * (1 - value), 0)

    def check(t):
        # Inverted reset frame, start followed by the low bit of 01.
        expected = [(0, 0, 0, 0), (3, 0, 0, 255)]
        for bit, level in [(0, 1), (1, 0), (2, 1), (9, 0)]:
            edge = 506 + round(bit * 50_000_000 / 1200)
            expected.append((edge, level, 0, 255))
        pulses = t.edges(1)
        assert len(pulses) == 4
        for i, (start, byte) in enumerate(replies):
            valid = pulses[i * 2][0]
            assert 395833 <= valid - start < 395960
            expected.extend([(valid - 2, 0, byte, 255), (valid, 2, byte, 255),
                             (valid + 100, 0, byte, 255)])
        _check(t, expected)


    return Case(1270000, check, inputs)


def _lk201(mask):
    def check(t):
        expected = [(0, 0, 0, 0), (8, 1, 0, 0)]
        for frame, byte in enumerate([0x13, 0x80 | mask]):
            bits = [0] + [byte >> n & 1 for n in range(8)] + [1]
            for i, bit in enumerate(bits):
                if bit != expected[-1][1]:
                    edge = 508 + round((frame * 10 + i) * 50_000_000 / 4800)
                    expected.append((edge, bit, 0, 0))
        expected.append((508 + round(20 * 50_000_000 / 4800), 3, 0, 0))
        _check(t, expected)


    return Case(209000, check, {1: (mask | 0xA0, 0), 1000: (0, 0)})


def _amiga(code):
    inputs = {1: (0, 129)}
    for i, bit in enumerate([6, 5, 4, 3, 2, 1, 0, 7]):
        data = 1 - (code >> bit & 1)
        fall = 2500 + 3000 * i
        inputs[fall - 1000] = (0, 128 | data)
        inputs[fall] = (0, data)
        inputs[fall + 1000] = (0, 128 | data)
    inputs[25500] = (0, 129)

    def check(t):
        pulse = t.edges(0, "oe")
        assert len(pulse) == 2
        when = pulse[0][0]
        # Eight clocks complete at 24500. Allow one polling interval
        # and decoding, then require a 30 us turnaround and a 90 us ACK.
        assert 24500 <= when - 1502 < 24580
        _check(t, _start(1, 2) + [(when - 1502, code, 0, 2),
                                  (when, code, 2, 3), (when + 4500, code, 2, 2)])


    return Case(31000, check, inputs)


def _mac():
    inputs = {1: (0, 129)}
    for i in range(8):
        fall = 5000 + 20000 * i
        inputs[fall] = (0, 1)
        inputs[fall + 9000] = (0, 129)
    for i, bit in enumerate([0, 0, 0, 0, 1, 0, 0, 1]):
        fall = 172000 + 16500 * i
        inputs[fall - 2000] = (0, 128 | bit)
        inputs[fall] = (0, bit)
        inputs[fall + 8000] = (0, 128 | bit)

    def check(t):
        expected = _start(1, 2) + [(107, 0, 0, 3)]
        # Model command 14, MSB first. Only drive zeros, and only
        # transition inside one poll interval of the falling edge.
        previous = 0
        for i, bit in enumerate([0, 0, 0, 1, 0, 1, 0, 0]):
            if bit != previous:
                fall = 5000 + 20000 * i
                expected.append((range(fall, fall + 255), 0, 0, 2 if bit else 3))
                previous = bit
        # Release 120 us after the last rise. Keep DATA released all
        # the way through the response and export the model before valid.
        expected.append((range(160000, 160255), 0, 0, 2))
        valid = t.edges(1, "uio")
        assert len(valid) == 1
        when = valid[0][0]
        assert 295500 <= when < 295765
        expected.extend([(when - 2, 9, 0, 2), (when, 9, 2, 2)])
        _check(t, expected)


    return Case(298000, check, inputs)


def cases():
    return {
        "commodore_iec": _iec(False),
        "commodore_iec.eoi": _iec(True),
        "ibm_xt": _xt(0x1E),
        "ibm_xt.release": _xt(0x9E),
        "ibm_at": _at(True),
        "ibm_at.bad_parity": _at(False),
        "sun_type4": _sun(),
        "lk201": _lk201(5),
        "lk201.compose_hold": _lk201(10),
        "amiga_keyboard": _amiga(0x20),
        "amiga_keyboard.release": _amiga(0xA0),
        "mac_m0110": _mac(),
    }
