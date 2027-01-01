"""Independent readback of flux, infrared and 1-Wire pins at 50 MHz."""
from binascii import crc_hqx

from engine import Case


def _value(bits):
    result = 0
    for bit in bits:
        result = (result << 1) | bit
    return result


def _flux(t, cells, start=5, period=200):
    """Quantize all reversals and reject extra or mistimed transitions."""
    assert all(out < 2 and data == oe == 0 for _, out, data, oe in t.events)
    edges = t.edges()
    assert len(edges) + 1 == len(t.events)
    bits = [0] * cells
    for e, _ in edges:
        index = round((e - start) / period)
        assert 0 <= index < cells and not bits[index]
        assert abs(e - start - period * index) <= 0.5
        bits[index] = 1
    return bits


def _disk_ii(t):
    bits = _flux(t, 60 + 349 * 8)
    assert bits[:60] == ([1] * 8 + [0, 0]) * 6
    field = bytes(_value(bits[i:i+8]) for i in range(60, len(bits), 8))
    assert field[:3] == b"\xd5\xaa\xad" and field[-3:] == b"\xde\xaa\xeb"
    # The entire 0xA5 fill uses only five distinct 6-and-2 codes.
    inverse = {0x96: 0, 0xD6: 32, 0xDA: 35, 0xE5: 41, 0xE6: 42}
    values = []
    running = 0
    for symbol in field[3:-3]:
        assert symbol in inverse
        running ^= inverse[symbol]
        values.append(running)
    assert len(values) == 343 and values[-1] == 0
    assert values[84] < 16 and values[85] < 16
    for j, high in enumerate(values[86:-1]):
        pair = (values[j % 86] >> (2 * (j // 86))) & 3
        assert (high << 2) | ((pair & 1) << 1) | (pair >> 1) == 0xA5


def _c1541(zone):
    # Track, time per cell in 50 MHz clocks.
    track, period = [(1, 162.5), (18, 175), (25, 187.5), (31, 200)][zone]

    def check(t):
        bits = _flux(t, 120, 16, period)
        assert bits[:40] == [1] * 40 and bits[40] == 0
        inverse = {9: 8, 10: 0, 11: 1, 13: 12, 14: 4, 15: 5, 18: 2, 19: 3,
                   21: 15, 22: 6, 23: 7, 25: 9, 26: 10, 27: 11, 29: 13, 30: 14}
        codes = [_value(bits[i:i+5]) for i in range(40, 120, 5)]
        assert all(c in inverse for c in codes)
        header = [inverse[a] * 16 + inverse[b] for a, b in zip(codes[::2], codes[1::2])]
        assert header[0] == 8 and header[2:] == [2, track, 0x4D, 0x32, 15, 15]
        assert header[1] ^ header[2] ^ header[3] ^ header[4] ^ header[5] == 0

    return Case(24_100, check, {1: (zone | 0xF0, 0)})


def _fm(t):
    bits = _flux(t, 13 * 16)
    clocks = [_value(bits[i:i+16:2]) for i in range(0, len(bits), 16)]
    data = [_value(bits[i+1:i+16:2]) for i in range(0, len(bits), 16)]
    assert clocks == [255] * 6 + [0xC7] + [255] * 6
    assert data[:-2] == [0] * 6 + [0xFE, 3, 0, 7, 0]
    check = 0xFFFF
    for bit in bits[97::2]:
        feedback = (check >> 15) ^ bit
        check = ((check * 2) & 0xFFFF) ^ (0x1021 if feedback else 0)
    assert check == 0


def _mfm(period, jitter):
    # Leading clock pulse establishes initial phase. Build an IBM sector ID
    # including the three special A1 sync words and a post-ID gap byte.
    body = b"\xa1\xa1\xa1\xfe\x0b\x01\x07\x02"
    expected = b"\0" * 12 + body + crc_hqx(body, 0xFFFF).to_bytes(2, "big") + b"\x4e"
    cells = [1, 0]
    previous = 0
    for n, byte in enumerate(expected):
        if 12 <= n < 15:
            cells += [int(b) for b in "0100010010001001"]
            previous = 1
            continue
        for k in reversed(range(8)):
            bit = byte >> k & 1
            cells += [int(previous == bit == 0), bit]
            previous = bit
    cells.append(1)
    rx = {}
    for i, bit in enumerate(cells):
        if bit:
            edge = 40 + i * period + jitter * (i % 3 - 1)
            rx[edge] = (0x81, 0)
            rx[edge + 15] = (0x80, 0)

    def check(t):
        assert t.events and t.at(2) == (0, 0, 0)
        assert t.edges(0, "oe") == [(3, 1)]
        assert all(oe == (1 if e >= 3 else 0) and data < 2 for e, _, data, oe in t.events)
        strobes = t.edges(0, "uio")
        assert len(strobes) == 2 * len(expected)
        # Each recovered byte settles one clock before its strobe and holds
        # through the falling edge until the next byte, including gap bytes.
        previous = 0
        changes = []
        for j, byte in enumerate(expected):
            (rise, _), (fall, _) = strobes[2*j:2*j+2]
            # The end of a byte may need the following clock or data pulse.
            end = 40 + (j + 1) * 16 * period
            assert end <= rise <= end + 4 * period and fall - rise == 2
            assert t.at(rise - 1)[0] == t.at(rise)[0] == byte
            if byte != previous:
                changes.append((rise - 1, byte))
                previous = byte
        assert [(b[0], b[1]) for a, b in zip(t.events, t.events[1:]) if a[1] != b[1]] == changes

    return Case(21_000, check, rx)


def _hp_ir(t):
    assert all(v < 2 and data == oe == 0 for _, v, data, oe in t.events)
    edges = t.edges()
    assert len(edges) == 30 * 7 * 2
    bursts = set()
    for i in range(30):
        burst = edges[14*i:14*i+14]
        lead = burst[0][0]
        slot = round((lead - 4) * 32768 / (14 * 50_000_000))
        assert slot not in bursts and 0 <= slot < 60
        assert abs(lead - 4 - slot * 14 * 50_000_000 / 32768) < 20
        bursts.add(slot)
        for k, (edge, level) in enumerate(burst):
            assert level == 1 - k % 2 and edge == lead + k * 763
    for frame, code in [(0, 0xD41), (30, 0xC0A)]:
        assert set(range(frame, frame + 3)) <= bursts
        assert not set(range(frame + 27, frame + 30)) & bursts
        bits = []
        for k in range(frame + 3, frame + 27, 2):
            assert (k in bursts) != (k + 1 in bursts)
            bits.append(int(k in bursts))
        assert _value(bits) == code
        for group in [(11, 6, 5, 4, 3), (10, 7, 6, 5, 2, 1),
                      (9, 7, 6, 4, 2, 0), (8, 7, 3, 1, 0)]:
            assert sum(bits[11 - n] for n in group) % 2 == 0


def _ibutton(fault=None):
    rx = {1: (0, 1)}
    # Synthetic temperature iButton, family 10h. Compute the ROM check byte.
    data = [0x10, 0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC]
    crc = 0
    for v in data:
        crc ^= v
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    data.append(crc ^ int(fault == "crc"))
    if fault != "absent":
        rx[26_505] = (0, 0)
        rx[32_505] = (0, 1)
        for n in range(64):
            if not (data[n // 8] & (1 << (n % 8))):
                start = 78_005 + n * 3500
                rx[start + 200] = (0, 0)
                rx[start + 2400] = (0, 1)

    def check(t):
        assert t.events and t.events[0] == (0, 0, 0, 0)
        assert t.at(2) == (0, 0, 0)
        assert all(v == 0 and oe < 2 for _, _, v, oe in t.events)
        pulses = t.edges(0, "oe")
        assert pulses[:2] == [(5, 1), (25_005, 0)]
        results = [(b[0], b[1]) for a, b in zip(t.events, t.events[1:]) if a[1] != b[1]]
        if fault == "absent":
            assert len(pulses) == 2 and results == [(28_509, 255)]
            return
        assert len(pulses) == 2 + 2 * (8 + 64)
        command = 0
        for n in range(72):
            (drive, _), (release, _) = pulses[2 + 2*n:4 + 2*n]
            assert drive == 50_005 + n * 3500
            if n < 8:
                assert release - drive in (300, 3000)
                command |= int(release - drive == 300) << n
            else:
                assert release - drive == 300
        assert command == 0x33
        assert [v for _, v in results] == data + [0x5A if fault else 0xA5]
        for j, (edge, _) in enumerate(results[:-1]):
            assert edge == 78_005 + (8 * j + 7) * 3500 + 665

    return Case(30_000 if fault == "absent" else 302_500, check, rx)


def cases():
    return {
        "disk_ii": Case(570_420, _disk_ii),
        "c1541": _c1541(0),
        "c1541.track18": _c1541(1),
        "c1541.track25": _c1541(2),
        "c1541.track31": _c1541(3),
        "mfm": _mfm(50, 0),
        "mfm.fast": _mfm(47, 3),
        "mfm.slow": _mfm(53, 3),
        "fm": Case(41_620, _fm),
        "hp_ir": Case(1_282_000, _hp_ir),
        "ibutton": _ibutton(),
        "ibutton.crc": _ibutton("crc"),
        "ibutton.absent": _ibutton("absent"),
    }
