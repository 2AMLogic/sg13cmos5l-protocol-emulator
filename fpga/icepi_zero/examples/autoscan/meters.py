"""Passive, bounded instrument and industrial profiles on a 50 MHz analyzer.

The wire order is part of the probe setup. All timing is relative to observed
edges. In particular, terminal idle has unknown duration in a change log.
"""
from functools import reduce
from operator import xor


PINS = {
    "gpib": "o0 o1 o2 o3 o4 o5 o6 o7 i0 i1 p0 p1",  # DIO, NRFD, NDAC, DAV, EOI
    "hpil": "o0 o1", "spacewire": "o0 o1",
    "digimatic": "i0 i1 p0", "caliper": "i0 i1",  # CLK, DATA, optional /REQ
    "camac": "o0 o1 o2 o3 i0 i1 i2 i3 i4 i5 i6 i7",  # B, N, S1, S2, R
    "nim": "i0 i1 o0", "camera": "o0 o1",
    "sdi12": "o0 o1", "hart": "o0 o1", "nmea0183": "o0 o1",  # TX, driver enable
    "irig_a": "i0", "irig_b": "i0", "ltc": "o0",
    "endat": "o0 o1 o2", "teds": "b0",
    "microlan": "b0", "track2": "o0 o1",
    **dict.fromkeys(("aiken", "x10", "knx", "bacnet", "profibus", "io_link",
                     "mbus", "opentherm", "ebus", "psi5", "vpw", "pwm", "kline"), "o0"),
}

# The physical package and TEDS semantics cannot be inferred from a ROM
# operation. An unanswered reset cannot even establish the bus family.
ALIASES = {"teds": "onewire", "microlan": "onewire"}
CLOCK = 50_000_000


def _near(width, nominal, tolerance=0.05):
    return abs(width - nominal) <= max(1, nominal * tolerance)


def _lsb(bits):
    return sum(bit << i for i, bit in enumerate(bits))


def _diff(ticks):
    return [b - a for a, b in zip(ticks, ticks[1:])]


def _pulses(w, bit=0, active=1):
    """Complete asserted intervals, rejecting a partial final pulse."""
    starts = w.edges(bit, active)
    if not starts:
        return []
    ends = [t for t in w.edges(bit, 1-active) if t > starts[0]]
    return list(zip(starts, ends)) if len(ends) == len(starts) else []


def _stable(w, mask, begin, end):
    value = w.at(begin) & mask
    return all(v & mask == value for t, v in w.events if begin < t <= end)


def _gpib(w):
    ready = _pulses(w, 8)
    taken = _pulses(w, 9)
    dav = _pulses(w, 10, 0)
    eoi = _pulses(w, 11, 0)
    if not (len(ready) == len(taken) == len(dav) >= 2 and len(eoi) == 1):
        return
    if not dav[-2][1] < eoi[0][0] < dav[-1][0] < dav[-1][1] < eoi[0][1]:
        return
    previous = -1
    data = bytearray()
    for (a, b), (c, d), (e, f) in zip(ready, dav, taken):
        # Ready, DAV, busy, acceptance, DAV release, rearm. Backpressure
        # may extend either of the listener's waits without a fixed clock.
        if not previous < a < c < b < e < d < f or not _stable(w, 255, c-2, d):
            return
        data.append((~w.at(c)) & 255)
        previous = f
    return f"{len(data)} three-wire handshakes, EOI on final byte, DIO starts {data[:6].hex(' ')}"


def _camac(w):
    busy = _pulses(w, 0, 0)
    s1, s2 = _pulses(w, 2, 0), _pulses(w, 3, 0)
    if len(busy) != 1 or _pulses(w, 1, 0) != busy or not len(s1) == len(s2) >= 2:
        return
    prev, end = busy[0]
    for (a, b), (c, d) in zip(s1, s2):
        if not prev < a < b < c < d < end or not _stable(w, 0xff0, a, b):
            return
        if not all(_near(t, 10, .25) for t in (b-a, d-c)) or not 2 <= c-b <= 10:
            return
        prev = d
    if all(_near(t, 50, .12) for t in _diff([a for a, _ in s1])):
        return f"Busy and station select enclose {len(s1)} S1/S2 cycles, first R byte {(~w.at(s1[0][0]) >> 4) & 255:02x}"


def _hpil(w):
    groups = []
    pulses = []
    if w.events[-1][1] or w.events[0][1]:
        return
    for (a, v), (b, _) in zip(w.events[1:], w.events[2:]):
        if v:
            if v == 3 or not _near(b-a, 50, .12):
                return
            pulses.append(v)
        else:
            if not _near(b-a, 400, .15):
                return
            groups.append(pulses)
            pulses = []
    groups.append(pulses)
    if len(groups) % 11:
        return
    frames = []
    for i, pairs in enumerate(groups):
        if len(pairs) != (4 if i % 11 == 0 else 2):
            return
        if pairs != [pairs[0], 3-pairs[0]] * (len(pairs)//2):
            return
        if i % 11 == 0:
            frames.append(0)
        frames[-1] = frames[-1] * 2 + int(pairs[0] == 1)
    return f"{len(frames)} bipolar 11-bit frames, doubled first pair, first word {frames[0]:03x}"


def _spacewire(w):
    # Data XOR strobe changes on every recovered bit. NULL is ESC + FCT.
    if len(w.events) < 17 or (len(w.events) - 1) % 8:
        return
    bits = []
    for (a, prev), (b, value) in zip(w.events, w.events[1:]):
        if prev ^ value not in (1, 2) or (bits and not _near(b-a, 5)):
            return
        bits.append(value & 1)
    average = (w.events[-1][0] - w.events[1][0]) / (len(bits)-1)
    if abs(average - 5) > .25:
        return
    for i in range(0, len(bits), 4):
        if bits[i+1:i+4] != ([1, 1, 1] if i % 8 == 0 else [1, 0, 0]):
            return
        if i and sum(bits[i-2:i+2]) % 2 != 1:
            return
    return f"{len(bits)//8} startup NULLs, data/strobe clock, ESC/FCT with odd cross-character parity"


def _scale(w):
    samples = _pulses(w, 0, 0)
    if len(samples) != (52 if w.n == 3 else 48):
        return
    if any(not _stable(w, 2, a-1, b-1) for a, b in samples):
        return
    bits = [w.bit(a, 1) for a, _ in samples]
    if w.n == 2:
        gaps = _diff([a for a, b in samples])
        if not (2000 < gaps[23] < 15000 and all(_near(d, CLOCK/90000, .25)
                                                for i, d in enumerate(gaps) if i != 23)):
            return
        if not all(180 < b-a < 400 for a, b in samples):
            return
        words = [_lsb(bits[i:i+24]) for i in (0, 24)]
        signed = [(x ^ 0x800000)-0x800000 for x in words]
        return f"Two 24-bit falling-edge words {signed[0]} and {signed[1]}, {gaps[23]/50:.1f} µs apart at boundary"
    req = _pulses(w, 2, 0)
    if len(req) != 1 or not samples[0][0] <= req[0][1] < samples[0][1]:
        return
    if not (450_000 < req[0][1]-req[0][0] < 8_000_000 and
            all(2000 < d < 10000 for d in _diff(w.edges()[1:]))):
        return
    fields = [_lsb(bits[i:i+4]) for i in range(0, 52, 4)]
    if fields[:4] != [15]*4 or fields[4] not in (0, 8) or fields[12] > 1:
        return
    digits, decimals = fields[5:11], fields[11]
    if max(digits) <= 9 and decimals <= 6:
        number = int("".join(map(str, digits))) * (-1 if fields[4] else 1)
        return f"REQ and 13 nibbles, FFFF prefix, {number / 10**decimals:.{decimals}f} {('mm', 'in')[fields[12]]}"


def _nim(w):
    overlaps = [t for (_, a), (t, b) in zip(w.events, w.events[1:])
                if a & 3 != 3 and b & 3 == 3]
    fired = _pulses(w, 2)
    if len(fired) == len(overlaps) >= 2 and all(
        1 <= a-t <= 10 and w.at(a) & 3 == 3 and 5 <= b-a <= 15
        for t, (a, b) in zip(overlaps, fired)
    ):
        return f"{len(fired)} positive input overlaps, one short output gate per coincidence"


def _camera(w):
    focus, shutter = _pulses(w), _pulses(w, 1)
    if not w.events[0][1] and len(focus) == len(shutter) == 1:
        a, d = focus[0]
        b, c = shutter[0]
        # Reject arbitrary nested spikes. In this profile shutter and
        # focus each settle for milliseconds on either side of the shot.
        if all(CLOCK/1000 <= t <= CLOCK for t in (b-a, c-b, d-c)) and _near(d-c, b-a, .25):
            return f"Focus surrounds shutter closure of {(c-b)/50000:.2f} ms, compatible with a camera remote"


def _endat(w):
    clocks = _pulses(w, 0, 0)
    tx = _pulses(w, 2)
    if len(clocks) < 9 or len(tx) != 1:
        return
    falling = [a for a, _ in clocks]
    if not all(_near(t, 25, .15) for t in _diff(w.edges()[1:])):
        return
    if tx[0] != (falling[2], falling[8]) or any(t not in falling[2:9] for t in w.edges(1)):
        return
    command = [w.bit(b, 1) for _, b in clocks[2:8]]
    if all(a != b for a, b in zip(command[:3], command[3:])):
        return f"Two latch clocks, mode {_lsb(command[:3][::-1]):03b}, inverse triplet and turnaround"


def _irig(w, cell):
    pulses = _pulses(w)
    if len(pulses) < 11 or not all(_near(t, cell) for t in _diff([a for a, _ in pulses])):
        return
    symbols = []
    for a, b in pulses:
        symbol = round((b-a)/cell*10)
        if symbol not in (2, 5, 8) or not _near(b-a, symbol*cell/10, .12):
            return
        symbols.append(symbol)
    if symbols[:2] != [8, 8] or symbols[10] != 8 or 8 in symbols[2:10] or symbols[6] != 2:
        return
    bits = [int(s == 5) for s in symbols]
    low, high = _lsb(bits[2:6]), _lsb(bits[7:10])
    if low <= 9 and high <= 5:
        return f"{CLOCK//cell} pulses/s, twin markers, BCD seconds {high}{low} and P1"


def _onewire_session(lows):
    # Timing limits have margin for a sampling clock a few percent off rate.
    (a, b), (c, d), *slots = lows
    if not (23000 <= b-a <= 50000 and 650 <= c-b <= 3200 and
            2800 <= d-c <= 12500 and slots[0][0]-b >= 23000):
        return
    if len(slots) % 8 or any(not 2850 <= t <= 6500 for t in _diff([s for s, _ in slots])):
        return
    if any(ns-e < 40 for (_, e), (ns, _) in zip(slots, slots[1:])):
        return
    bits = []
    for i, (start, end) in enumerate(slots):
        duration = end-start
        # ROM command slots are all writes. A device returning a zero
        # in a read slot can release sooner than a master writing zero.
        minimum_zero = 2850 if i < 8 else 1000
        if not (40 <= duration <= 800 or minimum_zero <= duration <= 6200):
            return
        bits.append(int(duration <= 800))
    data = bytes(_lsb(bits[i:i+8]) for i in range(0, len(bits), 8))
    op = data[0]
    rom = {0x33: "Read ROM", 0x55: "Match ROM", 0xcc: "Skip ROM", 0xf0: "Search ROM",
           0xec: "Alarm Search", 0xa5: "Resume", 0x69: "Overdrive Match ROM", 0x3c: "Overdrive Skip ROM"}
    if op not in rom:
        return
    result = f"Reset, {(d-c)/50:.0f} µs presence and {len(bits)} slots, {rom[op]}"
    if op == 0x33 and len(data) == 9:
        result += f", family {data[1]:02x}, ROM CRC {_dallas_crc(data[1:])}"
    elif len(data) == 11 and data[:2] == b"\xcc\xbe":
        result += f", scratchpad read, CRC {_dallas_crc(data[2:])}"
    elif len(data) == 11 and data[:3] == b"\xcc\xc3\0":
        result += ", 64-bit application register read compatible with basic TEDS"
    return result


def _dallas_crc(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)
    return "bad" if crc else "valid"


def _onewire(w):
    lows = _pulses(w, active=0)
    breaks = [i for i, (a, b) in enumerate(lows) if b-a >= 23000]
    if not breaks or breaks[0] or any(b-a > 50000 for a, b in lows):
        return
    descriptions = []
    for start, end in zip(breaks, breaks[1:] + [len(lows)]):
        if start == len(lows)-1 and descriptions:
            break  # A trailing reset can terminate a read.
        if end-start < 10:
            return
        description = _onewire_session(lows[start:end])
        if not description:
            return
        descriptions.append(description)
    if len(descriptions) == 1:
        return descriptions[0]
    return f"{len(descriptions)} 1-Wire exchanges. {descriptions[0]} in first exchange."


def _uart(w, baud, data=8, parity=None, invert=False, start=0, gap=False):
    """Recover each start edge independently, tolerating oscillator drift.

    Validate every transition on the local character grid, not just the
    sampled value. Where available a second wire marks the driven interval.
    """
    bit = CLOCK / baud
    size = 2 + data + int(parity is not None)
    active = int(invert)
    edges = [t for t in w.edges() if t >= start]
    if not edges:
        return
    if w.bit(edges[0]) != active:
        edges = edges[1:]  # line first acquired its idle level
    if not edges:
        return
    stop = None
    if w.n == 2:
        tx = _pulses(w, 1)
        if len(tx) != 1 or tx[0][0] >= edges[0] or tx[0][1] <= edges[-1]:
            return
        stop = tx[0][1]
    result = bytearray()
    i = 0
    while i < len(edges):
        t = edges[i]
        if w.bit(t) != active:
            return
        # Locate the next character, with at most a 2.5% grid error
        # across a full 10/11 bit word, plus sampling quantization.
        last = -1
        while i < len(edges) and edges[i]-t < (size-.5)*bit:
            slot = round((edges[i]-t)/bit)
            if slot <= last or abs(edges[i]-t - slot*bit) > bit*.28:
                return
            last = slot
            i += 1
        following = edges[i] if i < len(edges) else stop
        if following:
            wait = following-t - size*bit
            if gap:
                if not 0.0045*CLOCK <= wait <= 0.021*CLOCK:
                    return
            elif abs(wait) > .32*bit:
                return
        cells = [w.bit(t + round((j+.5)*bit)) ^ active for j in range(size)]
        if cells[0] or not cells[-1] or parity is not None and sum(cells[1:-1]) % 2 != parity:
            return
        result.append(_lsb(cells[1:data+1]))
    return bytes(result)


def _sdi12(w):
    lows = w.edges(0, 0)
    highs = w.edges(0, 1)
    if not lows or len(highs) < 2:
        return
    brk = lows[0] - highs[0]
    if not .0116*CLOCK <= brk <= .1*CLOCK or highs[1]-lows[0] < .008*CLOCK:
        return
    frame = _uart(w, 1200, 7, 0, True, highs[1])
    if frame and frame.endswith(b"!") and (frame[:-1].isalnum() or frame == b"?!"):
        return f"{brk/50000:.1f} ms break, mark and inverted 1200 baud 7E1 command {frame.decode()}"


def _hart(w):
    frame = _uart(w, 1200, parity=1)
    if not frame:
        return
    packet = frame.lstrip(b"\xff")
    count = len(frame) - len(packet)
    if count < 5 or len(packet) < 5 or packet[0] not in (0x02, 0x82) or reduce(xor, packet):
        return
    index = 6 if packet[0] & 128 else 2  # long or short address
    if len(packet) >= index+3 and packet[index+1] == len(packet)-index-3:
        return f"1200 baud 8O1, {count} preambles, master command {packet[index]}, byte count and XOR valid"


def _nmea(w):
    text = _uart(w, 4800)
    if not text or not (12 <= len(text) <= 82 and text.startswith(b"$")
                        and text[-5] == 42 and text.endswith(b"\r\n")):
        return
    body = text[1:-5]
    if not (body[:5].isalpha() and body[5:6] == b"," and all(32 <= n < 127 for n in body)):
        return
    if text[-4:-2].upper() == f"{reduce(xor, body):02X}".encode():
        return f"4800 baud ASCII {body[:5].decode()} sentence with matching XOR and CR/LF"


def _crc(data, reflected=False):
    crc = 255
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if reflected:  # BACnet MS/TP header
                crc = (crc >> 1) ^ (0x81 if crc & 1 else 0)
            else:  # J1850
                crc = ((crc << 1) & 255) ^ (0x1d if crc & 128 else 0)
    return crc ^ 255


def _bacnet(w):
    frame = _uart(w, 38400)
    if (frame and len(frame) == 8 and frame[:3] == b"\x55\xff\0" and
            frame[3] < 128 and frame[4] < 128 and frame[5:7] == b"\0\0" and
            frame[7] == _crc(frame[2:7], reflected=True)):
        return f"38.4 kbaud MS/TP token from {frame[4]} to {frame[3]}, zero length and valid header CRC"


def _mbus(w):
    frame = _uart(w, 2400, parity=0)
    if (frame and len(frame) == 5 and frame[0] == 0x10 and frame[4] == 0x16 and
            frame[3] == (frame[1]+frame[2]) & 255):
        return f"2400 baud 8E1 short frame to address {frame[2]}, 10/16 delimiters and valid sum"


def _iolink(w):
    frame = _uart(w, 230400, parity=0)
    if not frame or len(frame) != 2 or frame[0] & 0xe0 != 0xa0 or frame[1] >= 64:
        return
    # IO-Link Interface and System Specification v1.1.4, A.1.6 equation A.1
    # https://io-link.com/fileadmin/user_upload/Downloads/Package_2024/IOL-Interface-Spec_10002_V114_Jun24.pdf#page=233
    seeded = frame[0] ^ 0x52
    ck = _lsb((seeded & mask).bit_count() % 2 for mask in (3, 12, 48, 192, 85, 170))
    if frame[1] == ck:
        return f"COM3 8E1 TYPE_0 page read at offset {frame[0] & 31}, six-bit checksum valid"


def _kline(w):
    frame = _uart(w, 10400, gap=True)
    if frame and len(frame) >= 5 and frame[:2] == b"\x68\x6a" and sum(frame[:-1]) & 255 == frame[-1]:
        return f"10.4 kbaud diagnostic request from {frame[2]:02x}, spaced bytes and valid sum"


def _ebus(w):
    if _uart(w, 2400) == b"\xaa":
        return "One 2400 baud 8N1 SYN (AA), compatible with eBUS but insufficient to identify a device"


def _track(w):
    samples = _pulses(w, 1, 0)
    if len(samples) < 15 or len(samples) % 5:
        return
    if any(not _near(t, 5000, .15) for t in _diff([a for a, b in samples])):
        return
    if any(not _near(b-a, 2500, .2) or not _stable(w, 1, a-50, b+50) for a, b in samples):
        return
    chars = []
    for i in range(0, len(samples), 5):
        bits = [1 - w.bit(t) for t, _ in samples[i:i+5]]
        if sum(bits) % 2 != 1:
            return
        chars.append(_lsb(bits[:4]))
    if chars[0] == 11 and chars[-2] == 15 and not reduce(xor, chars):
        return f"{len(chars)} inverted five-bit symbols, start and end sentinels, odd parity and valid LRC"


def _biphase(w, half, word=False):
    # A full cell is zero. Two successive half cells encode a one.
    # LTC ends on the midpoint of its last sync bit with no closing edge.
    widths = w.runs()
    if not widths or any(not (_near(t, half) or _near(t, 2*half)) for t in widths):
        return
    if word:
        if not _near(widths[-1], half):
            return
        widths.append(half)
    bits = []
    i = 0
    while i < len(widths):
        if _near(widths[i], half):
            if i+1 >= len(widths) or not _near(widths[i+1], half):
                return
            bits.append(1)
            i += 2
        else:
            bits.append(0)
            i += 1
    return bits


def _aiken(w):
    data = _biphase(w, 2500)
    if data and len(data) >= 8 and len(set(data)) == 2:
        return f"{len(data)} F2F cells at nominal 10 kbit/s, {sum(data)} paired midpoint transitions"


def _ltc(w):
    bits = _biphase(w, 12500, word=True)
    if not bits or len(bits) != 80 or bits[64:] != [0, 0]+[1]*12+[0, 1] or sum(bits) % 2:
        return
    fields = []
    for i, width, limit in ((0, 2, 25), (16, 3, 60), (32, 3, 60), (48, 2, 24)):
        units = _lsb(bits[i:i+4])
        value = units + 10*_lsb(bits[i+8:i+8+width])
        if units > 9 or value >= limit:
            return
        fields.append(value)
    return "25 fps biphase word, LTC sync, phase correction and BCD " + ":".join(
        f"{x:02d}" for x in reversed(fields))


def _x10(w):
    pulses = _pulses(w)
    if len(pulses) < 24 or any(not _near(b-a, 50000, .12) for a, b in pulses):
        return
    # Learn the mains half-cycle from the adjacent bursts in the start code.
    slot = (pulses[2][0] - pulses[0][0])/2
    if not any(_near(slot, CLOCK/hz) for hz in (100, 120)):
        return
    frame = [0] * 44
    for t, _ in pulses:
        pos = (t-pulses[0][0])/slot
        i = round(pos)
        if not 0 <= i < len(frame) or abs(pos-i) > .1 or frame[i]:
            return
        frame[i] = 1
    if (frame[:4] == [1, 1, 1, 0] and frame[:22] == frame[22:] and
            all(a != b for a, b in zip(frame[4:22:2], frame[5:22:2]))):
        return f"Repeated 1110 start and nine complementary pairs, {CLOCK/slot:.1f} half-cycles/s"


def _knx(w):
    pulses = _pulses(w)
    if not 3 <= len(pulses) <= 10 or any(not _near(b-a, 1750, .1) for a, b in pulses):
        return
    # Active pulses represent zero, including start. Non-pulsed slots are ones.
    bits = [1]*10
    for t, _ in pulses:
        phase = (t-pulses[0][0]) * 9600/CLOCK
        pos = round(phase)
        if pos > 9 or abs(phase-pos) > .25 or not bits[pos]:
            return
        bits[pos] = 0
    if sum(bits) % 2 == 0:
        return f"TP1-compatible 9600 baud pulse train, 35 µs active zeros and even parity, byte {_lsb(bits[1:9]):02x}"


def _halves(w, half, count, leading=()):
    # Infer only the missing idle half at each end of the observed burst.
    cells = list(leading)
    for (start, level), (end, _) in zip(w.events[1:], w.events[2:]):
        length = round((end-start)/half)
        if not 1 <= length <= 3 or not _near(end-start, half*length):
            return
        cells.extend([level]*length)
    if len(cells) == count-1:
        cells.append(w.events[-1][1])
    if len(cells) == count and not w.events[-1][1]:
        return cells


def _manchester(w, half, count, leading=()):
    levels = _halves(w, half, 2*count, leading)
    if levels and all(a != b for a, b in zip(levels[::2], levels[1::2])):
        return levels[::2]


def _opentherm(w):
    bits = _manchester(w, 25000, 34)
    if bits and bits[0] == bits[-1] == 1 and not any(bits[5:9]) and sum(bits) % 2 == 0:
        return f"1 kbit/s Manchester, start and stop, even parity, data ID {_lsb(bits[9:17][::-1])}"


def _psi5(w):
    bits = _manchester(w, 200, 13, (0,))
    if bits and bits[:2] == [0, 0] and sum(bits) % 2 == 0:
        return f"125 kbit/s Manchester, two start zeros, sensor word {_lsb(bits[2:-1])}, even parity"


def _pa(w):
    levels = _halves(w, 800, 32)
    if levels:
        names = {(1, 0): "1", (0, 1): "0", (1, 1): "+", (0, 0): "-"}
        symbols = "".join(names[p] for p in zip(levels[::2], levels[1::2]))
        if symbols == "101010101+-10-+0":
            return "31.25 kbit/s Manchester preamble and PA start delimiter with both non-data polarities"


def _vehicle(w, pwm):
    widths = w.runs()
    if not widths or not w.bit(w.events[1][0]) or w.events[-1][1]:
        return
    if pwm:
        if len(widths) < 3 or not _near(widths[0], 1600) or not _near(widths[1], 800):
            return
        if any(not _near(a+b, 1200) for a, b in zip(widths[2::2], widths[3::2])):
            return
        cells = widths[2::2]
        short = 400
    else:
        if not _near(widths[0], 10000):
            return
        cells = widths[1:]
        short = 3200
    if len(cells) % 8 or not 24 <= len(cells) <= 96:
        return
    if any(not (_near(t, short) or _near(t, short*2)) for t in cells):
        return
    if pwm:
        bits = [int(_near(t, short)) for t in cells]
    else:
        bits = [int(_near(t, short*2)) ^ (i % 2) for i, t in enumerate(cells)]
    data = bytes(_lsb(bits[i:i+8][::-1]) for i in range(0, len(bits), 8))
    if _crc(data[:-1]) == data[-1]:
        encoding = "PWM duty cycles" if pwm else "alternating VPW sense"
        return f"J1850 start, {encoding}, {len(data)} bytes with valid CRC {data[-1]:02x}"


_PROFILES = {
    1: {"irig_a": lambda w: _irig(w, 50000), "irig_b": lambda w: _irig(w, 500000),
        "ltc": _ltc, "onewire": _onewire, "aiken": _aiken, "x10": _x10, "knx": _knx,
        "bacnet": _bacnet, "profibus": _pa, "io_link": _iolink, "mbus": _mbus,
        "opentherm": _opentherm, "ebus": _ebus, "psi5": _psi5, "kline": _kline,
        "vpw": lambda w: _vehicle(w, False), "pwm": lambda w: _vehicle(w, True)},
    2: {"hpil": _hpil, "spacewire": _spacewire, "caliper": _scale, "track2": _track,
        "camera": _camera, "sdi12": _sdi12, "hart": _hart, "nmea0183": _nmea},
    3: {"digimatic": _scale, "nim": _nim, "endat": _endat},
    12: {"gpib": _gpib, "camac": _camac},
}


def scan(w):
    """Yield every matching profile and its observable evidence."""
    for key, decoder in _PROFILES.get(w.n, {}).items():
        evidence = decoder(w)
        if evidence:
            yield key, evidence
