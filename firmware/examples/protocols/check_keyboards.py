"""Pin-level transactions with independent, externally clocked peers."""
from engine import Case


def _open_drain(t, pins):
    assert all(not (drive & level & pins) for _, _, level, drive in t.events)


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
        _open_drain(t, 128)
        handshake = t.edges(7, "oe")
        assert len(handshake) == (5 if eoi else 3)
        assert handshake[0] == (8, 1)
        ready = handshake[1][0]
        assert 1000 <= ready < 1070
        if eoi:
            confirm = handshake[2][0]
            assert 10000 <= confirm - ready < 10020
            assert handshake[3] == (confirm + 4000, 0)
            assert t.edges(1, "uio") == [(confirm, 1)]
        else:
            assert not t.edges(1, "uio")
        ack = handshake[-1][0]
        assert end <= ack < end + 75
        assert t.edges(2, "uio") == [(ack, 1)]
        assert t.at(ack) == (data, 6 if eoi else 4, 134)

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
        assert not t.edges(0, "oe") and not t.edges(7, "oe")
        assert not t.edges(2, "uio")
        assert len(t.edges(1, "uio")) == 1
        when = t.edges(1, "uio")[0][0]
        assert 40000 <= when < 40080
        assert t.at(when) == (code, 2, 6)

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
        _open_drain(t, 129)
        assert t.edges(0, "oe") == [(9, 1), (6509, 0)]
        assert t.edges(7, "oe")[0] == (6009, 1)
        # Host drives only during request and data, sampled on rising edges.
        levels = [1 - (t.at(11500 + i * 4000)[2] >> 7) for i in range(10)]
        assert sum(b << i for i, b in enumerate(levels[:8])) == 0xF4
        assert sum(levels[:9]) % 2 == 1 and levels[9] == 1
        assert t.edges(7, "oe")[-1][0] < 47500
        if parity_ok:
            assert t.at(99000) == (0xFA, 2, 6)
            assert t.at(97999)[1] == 0
        else:
            assert t.at(99000) == (0, 4, 6)
            assert not t.edges(1, "uio")

    return Case(99000, check, inputs)


def _sun():
    inputs = {}
    replies = [(450000, 0xFF), (870000, 0x04)]
    for start, byte in replies:
        for bit, value in enumerate([0] + [byte >> n & 1 for n in range(8)] + [1]):
            inputs[start + round(bit * 50_000_000 / 1200)] = (128 * (1 - value), 0)

    def check(t):
        # Inverted reset frame, start followed by the low bit of 01.
        assert t.edges() == [(506, 1), (42173, 0), (83839, 1), (375506, 0)]
        assert not t.edges(2)
        events = t.edges(1)
        assert len(events) == 4
        for i, (start, byte) in enumerate(replies):
            valid = events[i * 2][0]
            assert events[i * 2 + 1] == (valid + 100, 0)
            assert 395833 <= valid - start < 395960
            assert t.at(valid) == (2, byte, 255)

    return Case(1270000, check, inputs)


def _lk201(mask):
    def check(t):
        assert t.edges(1) == [(208841, 1)]
        assert t.at(507)[0] == 1
        for frame, expected in enumerate([0x13, 0x80 | mask]):
            levels = [t.at(508 + round((frame * 10 + i + 0.5) * 50_000_000 / 4800))[0] & 1
                      for i in range(10)]
            assert levels[0] == 0 and levels[9] == 1
            assert sum(b << bit for bit, b in enumerate(levels[1:9])) == expected
        for edge, _ in t.edges()[1:]:
            periods = round((edge - 508) * 4800 / 50_000_000)
            assert abs((edge - 508) * 4800 - periods * 50_000_000) <= 2400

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
        _open_drain(t, 1)
        pulse = t.edges(0, "oe")
        assert len(pulse) == 2
        when = pulse[0][0]
        assert 25500 < when < 26100
        assert pulse == [(when, 1), (when + 4500, 0)]
        assert t.at(when) == (code, 2, 3)
        assert t.at(when + 4500) == (code, 2, 2)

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
        _open_drain(t, 1)
        assert t.edges(0, "oe")[0] == (107, 1)
        command = 0
        for i in range(8):
            sample = 18000 + i * 20000
            command = command * 2 + (1 - (t.at(sample)[2] & 1))
        assert command == 0x14
        release = t.edges(0, "oe")[-1]
        assert 158000 < release[0] < 170000 and release[1] == 0
        assert t.at(295499) == (0, 0, 2)
        assert t.at(296000) == (9, 2, 2)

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
