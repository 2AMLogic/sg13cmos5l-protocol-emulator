"""Bus timing, framing, parity and check fields for the sensors and buses."""
from statistics import median

PINS = {
    "lin": "o0", "sent": "o0", "dshot600": "o0", "spdif": "o0",
    "wiegand26": "p0 p1", "wiegand34": "p0 p1", "iso7816": "p0",
    "rc5": "o0", "ft12": "o0", "lin_sync": "r0", "quadrature": "i0 i1",
    "mdio": "b1 b0", "ssi": "b1 b0", "biss_c": "b1 b0",
    "hub75": "o6 o7 b4 b0 b1 b2 b3 o0 o1 o2 o3 o4 o5",
    "sd_1bit": "b2 b1 b0", "adb": "b0", "dht22": "b0",
}

ALIASES = {"lin_sync": "lin"}


def number(bits):
    n = 0
    for bit in bits:
        n = 2*n + bit
    return n


def differences(ticks):
    return [b-a for a, b in zip(ticks, ticks[1:])]


def near(x, center, tolerance=0.065):
    return abs(x-center) <= max(1, tolerance * center)


def grid(widths, center):
    return bool(widths) and all(near(x, center) for x in widths)


def remainder(x, poly):
    while x.bit_length() >= poly.bit_length():
        x ^= poly << (x.bit_length()-poly.bit_length())
    return x


def cells(w, start, step, length):
    return [w.bit(start+(i+0.5)*step) for i in range(length)]


def lin(w, falls):
    # Measure the rate from the eight alternating transitions of sync.
    edges = w.edges()
    for t in falls[:3]:
        i = edges.index(t)
        times = edges[i:i+13]
        if len(times) < 13 or not 28000 < times[1]-t < 50000:
            continue
        period = (times[12]-times[2])/10
        if (not near(period, 2604, .12) or not grid(differences(times[2:]), period)
                or times[1]-t < 12.5*period or times[2]-times[1] < .9*period):
            continue
        if edges[-1] < times[12]+5.5*period:
            continue
        bits = cells(w, times[12], period, 10)
        d = bits[1:9]
        if (bits[0] == 0 and bits[-1] == 1 and d[6] == d[0] ^ d[1] ^ d[2] ^ d[4]
                and d[7] == 1 ^ d[1] ^ d[3] ^ d[4] ^ d[5]):
            yield "lin", f"Break, 0x55 sync at {50_000_000/period:,.0f} baud and protected ID 0x{number(d[::-1]):02X}."
            return


def slow_frames(w, down):
    if len(down) == 10 and near(down[1]-down[0], 8400):
        tick = (down[1]-down[0])/56
        gaps = differences(down)[1:]
        digits = [round(x/tick)-12 for x in gaps]
        if (len(w.runs(0, 0)) == 10 and grid(w.runs(0, 0), 5*tick)
                and all(0 <= d <= 15 and abs(g/tick-d-12) < .2 for d, g in zip(digits, gaps))):
            table = (0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5)
            crc = 5
            for d in digits[1:-1]:
                crc = table[crc] ^ d
            if table[crc] == digits[-1]:
                yield "sent", f"56-tick calibration, {tick/50:.2f} µs ticks and six data nibbles with a valid CRC-4."

    low, high = w.runs(0, 0), w.runs(0, 1)[-42:]
    if (len(low) == 28 and near(low[0], 40000) and near(low[9], 3500)
            and grid(differences(down[1:10]), 5000) and grid(differences(down[10:]), 5000)
            and all(near(x, 1750) or near(x, 3250, .10) for x in low[1:])):
        cmd = number(x < 2500 for x in low[1:9])
        data = number(x < 2500 for x in low[11:27])
        yield "adb", f"800 µs attention pulse, command 0x{cmd:02X}, turnaround and reply 0x{data:04X}."

    if (len(low) == 43 and len(high) == 42 and near(low[0], 55000, .15)
            and near(low[1], 4000) and near(high[1], 4000)
            and grid(low[2:], 2500) and all(near(t, 1300) or near(t, 3500) for t in high[2:])):
        bits = [v > 2400 for v in high[2:]]
        data = [number(bits[i:i+8]) for i in range(0, 40, 8)]
        check = "passed" if sum(data[:4]) % 256 == data[4] else "failed"
        yield "dht22", f"Host start, 80 µs handshake, 40 pulse-coded bits. Byte sum {check}."

    if len(down) >= 3 and near(down[2]-down[0], 62500) and len(low) >= 3:
        step = (down[2]-down[0])/12
        frame = [1-b for b in cells(w, down[0], step, 24)]
        if (number(frame[1:9]) == 0x3F and all(frame[i] and not sum(frame[i+10:i+12])
                and sum(frame[i+1:i+10]) % 2 == 0 for i in (0, 12))):
            yield "iso7816", "Inverse-convention TS 0x3F, even parity and a two-cell guard interval."

    if len(down) >= 12 and 2350 < min(low, default=0) < 2900:
        step = min(low)
        size = round((w.edges()[-1] - down[0])/step/11)
        if not 6 <= size <= 261:
            return
        step = median(g/round(g/step) for g in low)
        if not near(step, 2604):
            return
        words = [cells(w, down[0] + 11*i*step, step, 11) for i in range(size)]
        data = [number(word[1:9][::-1]) for word in words]
        if (data[0] == data[3] == 0x68 and data[1] == data[2] == size-6 and data[-1] == 0x16
                and sum(data[4:-2]) % 256 == data[-2]
                and all(word[0] == 0 and word[10] and sum(word[1:10]) % 2 == 0 for word in words)):
            yield "ft12", f"0x68 header, repeated length {size-6}, even parity, checksum and 0x16 trailer."


def fast_frames(w):
    up, high = w.edges(0, 1), w.runs(0, 1)
    periods = differences(up)
    if (len(up) == len(high) == 16 and grid(periods, 50/0.6)
            and all(near(t, 31.25, .12) or near(t, 62.5, .12) for t in high)):
        word = number(t > 45 for t in high)
        if (word ^ word >> 4 ^ word >> 8 ^ word >> 12) & 15 == 0:
            yield "dshot600", f"16 duty-coded symbols, {50_000/median(periods):.0f} kbit/s, valid XOR nibble. Word 0x{word:04X}."
    if len(up) == len(high) == 14*32 and grid(high, 463):
        unit = median(periods)
        phase = [round((t-up[0])/(32*unit)) - 2*i for i, t in enumerate(up[::32])]
        if (near(unit, 1389) and phase[0] == 0 and set(phase) <= {0, -1}
                and all(grid(differences(up[i:i+32]), unit) for i in range(0, len(up), 32))):
            yield "rc5", f"14 Manchester bits with 32 carrier pulses per mark at {50_000/unit:.1f} kHz."

    # Recover the biphase half-cell grid from intervals. A preamble may
    # occupy three half-cells without a transition. Match two subframes.
    runs = w.runs()
    if len(runs) >= 65 and all(7 <= v <= 26 for v in runs):
        spans = [round(v / (50/6.144)) for v in runs]
        halves = [w.bit(t) for t, n in zip(w.edges(), spans) for _ in range(n)]
        halves += [w.bit(w.events[-1][0])]*2
        if len(halves) < 128:
            return
        for i in (0, 64):
            frame = halves[i:i+64]
            if number(frame[:8]) not in ((232, 226, 23, 29) if i == 0 else (228, 27)):
                return
            if any(frame[j] == frame[j-1] for j in range(8, 64, 2)):
                return
            if sum(frame[j] ^ frame[j+1] for j in range(8, 64, 2)) % 2:
                return
        yield "spdif", "Left and right subframe preambles, biphase boundaries and even parity."


def paired(w):
    # The two Wiegand lines idle high. Only one goes low per symbol.
    pulses = w.events[1::2]
    if (len(pulses) in (26, 34) and w.events[0][1] == 3 and w.events[-1][1] == 3
            and all(v in (1, 2) for _, v in pulses) and all(v == 3 for _, v in w.events[::2])
            and grid(differences([t for t, _ in pulses]), 50000)
            and grid([b-a for (a, _), (b, _) in zip(pulses, w.events[2::2])], 2500)):
        data = [v == 1 for _, v in pulses]
        half = len(data)//2
        if sum(data[:half]) % 2 == 0 and sum(data[half:]) % 2 == 1:
            yield f"wiegand{len(data)}", f"{len(data)} separate D0/D1 pulses. Even then odd parity, value 0x{number(data[1:-1]):X}."

    rises = w.edges(0, 1)
    pitch = differences(rises)
    if len(rises) in (48, 64) and grid(pitch, 20):
        bits = [w.bit(t, 1) for t in rises]
        if bits[:36] == [1]*32 + [0, 1, 1, 0]:
            reply = "missing turnaround" if bits[47] else "turnaround present"
            yield "mdio", f"32 high bits, read opcode, PHY {number(bits[36:41])}, register {number(bits[41:46])}, {reply}."
    if len(rises) >= 29 and grid(pitch[1:], 25):
        bits = [w.bit(t+4, 1) for t in rises[1:-1]]
        prefix = bits[:-26]
        if len(prefix) >= 2 and prefix == [1]+[0]*(len(prefix)-1) and bits[-26:-24] == [1, 0]:
            word = number(bits[-24:])
            good = remainder(word ^ 63, 0x43) == 0
            yield "biss_c", f"{len(prefix)-1} ACK clocks, start and CDS, 18 data bits. CRC-6 {'passed' if good else 'failed'}."
    if (len(rises) == 35 and grid(pitch[1:17]+pitch[18:], 50) and pitch[17] > 1400
            and all(w.bit(t+3, 1) == 0 for t in (rises[17], rises[-1])) and len(w.edges(1)) > 3):
        yield "ssi", f"Two 16-bit position bursts with trailing low and {pitch[17]/50:.1f} µs between clock groups."


def scan(w):
    if w.n == 1:
        down = w.edges(0, 0)
        yield from lin(w, down)
        yield from slow_frames(w, down)
        yield from fast_frames(w)
    elif w.n == 2:
        yield from paired(w)
    elif w.n == 3:
        rises = w.edges(0, 1)
        if len(rises) >= 100 and grid(differences(rises), 10):
            cmd = number(w.bit(t, 1) for t in rises[:48])
            if cmd >> 40 == 0x51 and cmd & 1 and remainder(cmd >> 1, 0x89) == 0:
                yield "sd_1bit", f"CMD17, block {cmd >> 8 & 0xFFFFFFFF}, valid CRC-7 and {len(rises)} clock pulses."
    elif w.n == 13:
        latches = w.edges(1, 1)
        clocks = w.edges(0, 1)
        if (len(latches) >= 2 and len(clocks) == 32*len(latches) and
                all(clocks[32*i+31] < t and grid(differences(clocks[32*i:32*i+32]), 5)
                    and w.bit(t, 2) and w.at(t) >> 3 & 15 == i % 16 for i, t in enumerate(latches))):
            yield "hub75", f"32 RGB shifts per latch, blanking and {len(latches)} sequential row addresses."
