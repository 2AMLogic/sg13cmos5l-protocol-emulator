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
    # Writes while the drivers are disabled can appear on the data latch.
    assert all(v == 0 and data & oe == 0 and oe & ~mask == 0
               for _, v, data, oe in trace.events)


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
    }
