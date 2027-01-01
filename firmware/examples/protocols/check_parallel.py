"""Observe parallel-port handshakes and decode the two IBM wire formats."""
from engine import Case


def cases():
    return {
        "centronics": _printer([55, 405, 835, 1230]),
        "centronics.busy": _printer([180, 900, 1560, 2370]),
        "epp": _epp(0xAC, 28, 49, 76, 111),
        "epp.stall": _epp(0x35, 77, 158, 237, 364),
        "ti_link": _ti_link(),
        "ibm3270": _terminal(coax=True),
        "ibm5250": _terminal(coax=False),
    }


def _printer(ready):
    inputs = {1: (3, 0)}
    for t in ready:
        inputs[t] = (2, 0)          # release BUSY
        inputs[t + 75] = (3, 0)     # working
        inputs[t + 176] = (1, 0)    # nACK
        inputs[t + 278] = (3, 0)

    def check(trace):
        assert trace.events and trace.events[0] == (0, 0, 0, 0)
        strobe = trace.edges(0, "oe")
        assert len(strobe) == 8
        assert all(u == 0 and oe in (0, 1) for _, _, u, oe in trace.events)
        for i, (earliest, value) in enumerate(zip(ready, b"OK\r\n")):
            pulse, active = strobe[2 * i]
            assert active and earliest + 57 <= pulse <= earliest + 59
            assert strobe[2 * i + 1] == (pulse + 50, 0)
            assert all(trace.at(t)[0] == value for t in range(pulse - 50, earliest + 279))
        assert trace.events[-1][0] > ready[-1] + 278
        assert trace.events[-1][1:] == (0, 0, 0)

    return Case(ready[-1] + 320, check, inputs)


def _epp(data, ready, address_ack, turnaround, data_ack):
    inputs = {
        1: (1, 0),
        ready: (0, 0),
        address_ack: (1, 0),
        turnaround: (0, 0),
        data_ack - 3: (0, data),
        data_ack: (1, data),
        data_ack + 12: (0, 0),
    }

    def check(trace):
        assert trace.events and trace.events[0] == (0, 0, 0, 0)

        def strobe(bit, start, stop):
            events = trace.edges(bit)
            assert len(events) == 3 and events[0] == (5, 1)
            asserted, released = events[1][0], events[2][0]
            assert 4 <= asserted - start <= 6
            assert 3 <= released - stop <= 6
            return asserted, released

        addr, end = strobe(1, ready, address_ack)
        read, finish = strobe(2, turnaround, data_ack)
        # Enter write mode while still floating, preload the address
        # latch, then drive it. Release the bus before selecting read.
        write = trace.edges(0)
        direction = trace.edges(0, "oe")
        assert len(write) == 3 and len(direction) == 2
        selected, released = write[1][0], write[2][0]
        enabled, floating = direction[0][0], direction[1][0]
        assert selected < enabled < addr < end < floating < released < read
        # The address latch holds through the read even after all eight
        # drivers float. Read nibbles are visible only while VALID is high.
        for t, pins, latch, oe in trace.events:
            assert latch == (0x31 if t > selected else 0)
            assert oe == (255 if enabled <= t < floating else 0)
            if not pins & 8:
                assert pins >> 4 == 0
        assert trace.at(selected) == (6, 0, 0)
        assert trace.at(enabled - 1) == (6, 0x31, 0)
        assert trace.at(enabled) == (6, 0x31, 255)
        assert trace.at(released) == (7, 0x31, 0)
        assert trace.at(addr - 1) == (6, 0x31, 255)
        for t in range(addr, end):
            assert trace.at(t) == (4, 0x31, 255)
        assert trace.at(end) == (6, 0x31, 255)
        assert trace.at(end + 4)[2] == 0
        for t in range(read, finish):
            assert trace.at(t)[::2] == (3, 0)
        assert trace.at(finish)[::2] == (7, 0)
        valid = trace.edges(3)
        assert len(valid) == 4 and valid[0][0] > finish
        assert [trace.at(t)[0] >> 4 for t, high in valid if high] == [data & 15, data >> 4]

    return Case(data_ack + 80, check, inputs)


def _ti_link():
    # The peer delays each acknowledgement independently and keeps its
    # line low until the sender has released the other one.
    ready = 50
    inputs = {1: (0, 2)}
    timing = []
    for i, first in enumerate([2, 1, 1, 2, 1, 1, 2, 2]):
        ack = ready + 165 + 37 * (i % 3)
        release = ack + 258 + 10 * i
        inputs[ready] = (0, 3)
        inputs[ready + 9] = (0, 3 ^ first)
        inputs[ack] = (0, 0)
        inputs[ack + 8] = (0, first)
        timing.append((ready, ack))
        ready = release
    inputs[ready] = (0, 3)

    def check(trace):
        assert len(trace.events) == 18
        assert trace.events[0] == (0, 0, 0, 0)
        value = 0
        for i, (start, ack) in enumerate(timing):
            drive, v, io, oe = trace.events[2 * i + 1]
            t, *released = trace.events[2 * i + 2]
            assert 5 <= drive - start <= 8 and 3 <= t - ack <= 5
            assert not (v or io) and oe in (1, 2)
            assert released == [0, 0, 0]
            value |= (oe == 2) << i
        assert value == 0xC9
        assert trace.events[-1][1:] == (1, 0, 0)
        assert ready < trace.events[-1][0] <= ready + 8

    return Case(ready + 20, check, inputs)


def _terminal(*, coax):
    period = 25_000_000 / 2_358_700 if coax else 25
    length = 46 if coax else 48
    end = 3 + round(length * period)

    def check(trace):
        assert trace.events and trace.events[0] == (0, 0, 0, 0)
        assert trace.edges(1) == [(3, 1), (end, 0)]
        for t, v, io, oe in trace.events[1:]:
            assert v < 4 and not (io or oe)
            phase = round((t - 3) / period)
            assert abs(t - 3 - phase * period) <= 0.5
        assert trace.events[-1][1:] == (0, 0, 0)
        phases = [trace.at(3 + round((i + 0.5) * period))[0] & 1 for i in range(length)]
        assert phases[:10] == [1, 0] * 5
        assert phases[10:16] == [1, 1, 1, 0, 0, 0]
        if coax:
            assert phases[-6:] == [0, 1, 0, 0, 0, 0]
            phases = phases[:-6]
        bits = []
        for first, second in zip(phases[16::2], phases[17::2]):
            assert first != second
            bits.append(first)
        assert bits[0] == 1 and sum(bits) % 2 == 0
        if coax:
            assert len(bits) == 12 and bits[1:-1] == [0] * 10
        else:
            assert len(bits) == 16 and bits[-3:] == [0, 0, 0]
            word = sum(bit << i for i, bit in enumerate(bits))
            assert word >> 1 & 255 == 16
            assert word >> 9 & 7 == 3

    return Case(end + 10, check)
