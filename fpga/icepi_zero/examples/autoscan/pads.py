"""Passive peripheral recognition on anonymous 50 MHz logic traces.

Order is the probe arrangement. No decoded result bus, valid strobe,
software trigger or code identity is observed. Some buses identify only
a signalling family. Evidence describes the observed transaction, not
the make or model of hardware at the other end.
"""
from statistics import median

PINS = {
    "atari_joystick": "r0 r1 r2 r3 r4",
    "neo_geo": "i0 i1 i2 i3 i4 i5 i6 i7 r0 r1",
    "atari_paddles": "o7 i0 i1",
    "pc_gameport": "o7 i0 i1 i2 i3",
    "nes": "o0 o1 i0",
    "snes": "o0 o1 i0",
    "three_do": "o0 i0",
    "n64_joybus": "b0",
    "gamecube": "b0",
    "genesis3": "o0 i0 i1 i2 i3 i4 i5",
    "genesis6": "o0 i0 i1 i2 i3 i4 i5",
    "saturn": "o0 o1 i0 i1 i2 i3",
    "pc_engine": "o0 o1 i0 i1 i2 i3",
    "dreamcast_maple": "o0 o1",
    "playstation": "o0 o1 o2 i7 i0",
    "gameboy": "o0 o1 i0",
    "gameboy_color": "o0 o1 i0",
    "wii_nunchuk": "b1 b0",
    "amiga_mouse": "o0 o1 o2 o3 o4 o5",
    "atari_st_mouse": "o0 o1 o2 o3 o4 o5",
    "commodore_iec": "b0 b7",
    "ibm_xt": "b0 b7",
    "ibm_at": "b0 b7",
    "sun_type4": "o0 i7",
    "lk201": "o0",
    "amiga_keyboard": "b7 b0",
    "mac_m0110": "b7 b0",
    "centronics": "p0 i0 i1 o0 o1 o2 o3 o4 o5 o6 o7",
    "epp": "o0 o1 o2 i0 b0 b1 b2 b3 b4 b5 b6 b7",
    "ti_link": "b0 b1",
    "ibm3270": "o0 o1",
    "ibm5250": "o0 o1",
}

ALIASES = {
    "wii_nunchuk": "i2c",  # common I²C detector, even for address NACK
    "atari_joystick": "contact_bank",
    "neo_geo": "contact_bank",
    "amiga_mouse": "quadrature_mouse",
    "atari_st_mouse": "quadrature_mouse",
}


def _near(observed, nominal, tolerance=0.12):
    return abs(observed - nominal) <= 1 + tolerance * nominal


def _intervals(edges):
    return [b - a for a, b in zip(edges, edges[1:])]


def _word(bits, *, lsb=False):
    digits = bits if lsb else reversed(bits)
    return sum(bit << i for i, bit in enumerate(digits))


def _lows(w, bit=0):
    """Pair each falling edge with its return high. Ignore a leading idle rise."""
    edges = w.edges(bit)
    if edges and w.bit(edges[0], bit):
        edges = edges[1:]
    if len(edges) % 2:
        return []
    return list(zip(edges[::2], edges[1::2]))


def _train(pulses, low, period, tolerance=0.12):
    return (bool(pulses)
            and all(_near(b - a, low, tolerance) for a, b in pulses)
            and all(_near(step, period, tolerance) for step in _intervals([a for a, _ in pulses])))


def _directions(levels):
    # A physical pad cannot close opposing contacts at the same time.
    return bool(levels & 3 and levels & 12)


def _contacts(w):
    idle = (1 << w.n) - 1
    levels = [v for _, v in w.events]
    if levels[0] == 0:  # fixture may begin unpowered
        levels = levels[1:]
    if len(levels) < 3 or levels[-1] != idle or not all(map(_directions, levels)):
        return
    active = {idle ^ v for v in levels if v != idle}
    if len(active) >= 2 and any(bits & 15 for bits in active) and any(bits >> 4 for bits in active):
        return "contact_bank", (f"{w.n} lines return to idle high across {len(active)} contact patterns. "
                                "No opposing direction pair closes together.")


def _rc(w):
    # Both banks have a single trigger. Each comparator crosses once in
    # one direction. The PC timers can expire simultaneously.
    rises, falls = w.edges(0, 1), w.edges(0, 0)
    if len(rises) != 1 or len(falls) != 1 or not 15 <= falls[0] - rises[0] <= 2500:
        return
    start = falls[0]
    target = 1 if w.n == 3 else 0
    delays = []
    for bit in range(1, w.n):
        changes = [t for t in w.edges(bit) if t >= rises[0]]
        if len(changes) != 1 or w.bit(changes[0], bit) != target:
            return
        delays.append(changes[0] - start)
    if min(delays) <= 0 or max(delays) > 150000:
        return
    us = ", ".join(f"{d / 50:.1f}" for d in delays)
    key = "atari_paddles" if target else "pc_gameport"
    return key, f"One trigger followed by {len(delays)} {'rising' if target else 'falling'} thresholds at {us} µs."


def _mux(w):
    # Decode *stable banks*, ignoring changing inputs while select settles.
    mask = 1 if w.n == 7 else 3
    edges = [(a, v & mask) for (_, prev), (a, v) in zip(w.events, w.events[1:]) if (v ^ prev) & mask]
    select = [v for _, v in edges]
    if len(select) < 3 or select[-1] != 1:
        return
    if not all(20 <= b - a <= 75000 for (a, _), (b, _) in zip(edges, edges[1:])):
        return
    data = []
    for (a, _), (b, _) in zip(edges, edges[1:]):
        if w.at((a + b) // 2) != w.at(b - 1):
            return
        data.append(w.at(b - 1) // (mask + 1))
    if w.n == 6:
        if select == [1, 3, 1, 0, 1] and _directions(data[2]):
            return "pc_engine", f"CLR pulses while SEL is high. Direction and button banks read {data[2]:X}, {data[3]:X}."
        if select == [3, 2, 1, 0, 1] and data[0] & 7 == 7 and _directions(data[1]):
            return "saturn", f"Four select codes count down. The shoulder bank reserves three high bits, directions {data[1]:X}."
        return
    if select not in ([1, 0, 1], [1, 0] * 4 + [1]):
        return
    if not _directions(data[0]) or data[1] & 15 != data[0] & 3:
        return
    if len(data) == 2:
        # Select edges and the responding bank changes occur separately.
        if any((w.at(t-1) ^ w.at(t)) != 1 for t, _ in edges):
            return
        return "genesis3", "TH low grounds the middle pair and retains Up and Down. Two six-bit banks."
    if (data[2:4] == data[:2] and data[4] == data[0] and data[5] & 15 == 0 and data[7] & 15 == 15
            and data[6] >> 4 == data[0] >> 4 and data[5] >> 4 == data[7] >> 4 == data[1] >> 4):
        return "genesis6", f"Third TH low gives 0000, then extended buttons {data[6] & 15:X}, then 1111."


def _mouse(w):
    # On the two DE9 conventions, pins 1 and 4 exchange roles. Either
    # arrangement is evidence of two quadrature axes, not of a manufacturer.
    if not (w.edges(4, 0) or w.edges(5, 0)):
        return
    states = (0, 1, 3, 2)
    for xb, yb in ((0, 3), (3, 0)):
        counts = []
        for a, b in ((1, xb), (2, yb)):
            phases = [states.index((v >> a & 1) * 2 + (v >> b & 1)) for _, v in w.events]
            turns = {(right - left) % 4 for left, right in zip(phases, phases[1:]) if left != right}
            if turns not in ({1}, {3}):
                break
            steps = sum(x != y for x, y in zip(phases, phases[1:]))
            if steps < 3:
                break
            counts.append(steps if turns == {1} else -steps)
        if len(counts) == 2:
            return "quadrature_mouse", f"Two Gray-code axes move {counts[0]:+d} and {counts[1]:+d} steps with a button press."


def _shift_pad(w):
    pulses = _lows(w)
    if w.n == 2:
        if not pulses or len(pulses) % 16 or not _train(pulses, 100, 200):
            return
        starts = w.edges(0, 1)
        if not starts or pulses[0][0] - starts[0] < 23000:
            return
        bits = [w.bit(end, 1) for _, end in pulses]
        for i in range(0, len(bits), 16):
            if bits[i:i + 3] != [1, 0, 0] or any(bits[i + 14:i + 16]):
                return
        return "three_do", f"Long clock-high delimiter and {len(bits) // 16} chained 16-bit reports with 100 prefix and 00 tail."
    if len(pulses) not in (8, 16) or not _train(pulses, 300, 600):
        return
    latch = w.edges(1)
    if len(latch) != 2 or not w.bit(latch[0], 1) or not _near(latch[1] - latch[0], 600, .25):
        return
    if not 0 < pulses[0][0] - latch[1] < 1500 or any(w.bit(t, 0) == 0 for t in w.edges(2)):
        return
    bits = [w.bit(a, 2) for a, _ in pulses]
    if len(bits) == 16 and bits[-4:] != [1] * 4:
        return
    key = "nes" if len(bits) == 8 else "snes"
    return key, f"A {(latch[1] - latch[0]) / 50:.1f} µs latch precedes {len(bits)} shifts, raw report {_word(bits):X}."


def _link(w):
    pulses = _lows(w)
    if len(pulses) != 8:
        return
    for key, rate in (("gameboy", 8192), ("gameboy_color", 262144)):
        period = 50_000_000 / rate
        if not _train(pulses, period / 2, period, .06):
            continue
        # Outgoing data changes at falling edges. Incoming data settles
        # during the low phase, both lines are sampled on rising edges.
        if any(t >= pulses[0][0] and w.bit(t, 0) for t in w.edges(1) + w.edges(2)):
            continue
        tx, rx = [_word([w.bit(b, lane) for _, b in pulses]) for lane in (1, 2)]
        measured = 50_000 / median(_intervals([a for a, _ in pulses]))
        return key, f"Eight full-duplex clocks at {measured:.2f} kHz exchange {tx:02X} and {rx:02X}."


def _joybus(w):
    lows = _lows(w)
    if len(lows) not in (42, 90):
        return
    command_size = 8 if len(lows) == 42 else 24
    bits = []
    for i, (start, end) in enumerate(lows):
        duration = end - start
        if not (_near(duration, 50, .23) or _near(duration, 150)):
            return
        bits.append(int(duration < 100))
        if i and i != command_size + 1 and not _near(start - lows[i - 1][0], 200):
            return
    if not (bits[command_size] and bits[-1] and 50 < lows[command_size + 1][0] - lows[command_size][1] < 1000):
        return
    command = _word(bits[:8])
    if command_size == 8 and command == 1:
        return "n64_joybus", "One and three µs lows encode a status request, turnaround and a 32-bit reply."
    if command_size == 24 and command == 0x40 and _word(bits[8:16]) <= 7:
        return "gamecube", f"Joybus poll in mode {_word(bits[8:16])} has two stop pulses and a 64-bit reply."


def _playstation(w):
    select = _lows(w, 2)
    if len(select) != 1:
        return
    begin, end = select[0]
    pulses = _lows(w)
    if len(pulses) < 8 or len(pulses) % 8 or not begin < pulses[0][0] < pulses[-1][1] < end:
        return
    tx, rx = [], []
    acks = _lows(w, 4)
    for i in range(0, len(pulses), 8):
        chunk = pulses[i:i + 8]
        period = median(_intervals([a for a, _ in chunk]))
        if not 90 <= period <= 220 or not _train(chunk, period / 2, period):
            return
        tx.append(_word([w.bit(b, 1) for _, b in chunk], lsb=True))
        rx.append(_word([w.bit(b, 3) for _, b in chunk], lsb=True))
        if i + 8 < len(pulses):
            if not any(chunk[-1][1] < a < b < pulses[i + 8][0] for a, b in acks):
                return
    if tx[0] != 1 or rx[0] != 255:
        return
    if len(tx) == 1 and not acks:
        return "playstation", "ATT selects a pad and sends address 01 LSB first. No ACK arrives before deselect."
    if (len(tx) >= 5 and tx[1] == 0x42 and rx[2] == 0x5A and len(acks) == len(tx) - 1
            and len(rx) == 3 + 2 * (rx[1] & 15)):
        return "playstation", f"Read command and ID {rx[1]:02X}, sync 5A and {len(acks)} separate ACK pulses."


def _maple(w):
    falls = sorted((t, clk, w.bit(t, 1 - clk)) for clk in (0, 1) for t in w.edges(clk, 0))
    if len(falls) < 49 or (len(falls) - 17) % 32:
        return
    # Four pulses on B while A is held low start the frame. Two on A
    # while B is low end it. During data the role alternates every bit.
    if [(c, v) for _, c, v in falls[:6]] != [(0, 1)] + [(1, 0)] * 4 + [(1, 1)]:
        return
    if [(c, v) for _, c, v in falls[-3:]] != [(1, 1), (0, 0), (0, 0)]:
        return
    data = falls[6:-3]
    if not all(_near(d, 25) for d in _intervals([t for t, _, _ in data])):
        return
    for i, (t, clk, value) in enumerate(data):
        if clk != i % 2 or w.bit(t - 4, 1 - clk) != value or w.bit(t + 4, 1 - clk) != value:
            return
    payload = [_word([v for _, _, v in data[i:i + 8]]) for i in range(0, len(data), 8)]
    checksum = 0
    for byte in payload:
        checksum ^= byte
    if checksum == 0 and len(payload) == 5 + 4 * payload[0]:
        return "dreamcast_maple", f"Alternating clock lines, command {payload[3]:02X}, {payload[0]} payload words and valid byte XOR."


def _iec(w):
    # Listener releases DATA on the first CLK rise. Eight following
    # high phases carry data, then the listener asserts DATA for ACK.
    clock = w.edges()
    if len(clock) != 18 or not w.bit(clock[0]):
        return
    if min(_intervals(clock[1:])) < 2800:
        return
    ready = [t for t in w.edges(1) if clock[0] < t < clock[1]]
    if len(ready) not in (1, 3) or not w.bit(ready[0], 1):
        return
    if len(ready) == 3 and (ready[1] - ready[0] < 9500 or ready[2] - ready[1] < 2800):
        return
    if any(w.bit(t) for t in w.edges(1) if clock[1] < t < clock[-1]):
        return
    if not any(clock[-1] < t < clock[-1] + 50000 for t in w.edges(1, 0)):
        return
    value = _word([w.bit(t, 1) for t in clock[2::2]], lsb=True)
    flag = "EOI handshake" if len(ready) == 3 else "ready handshake"
    return "commodore_iec", f"Listener {flag}, eight slow clocks, byte {value:02X} LSB first and a DATA acknowledgement."


def _pc_keyboard(w):
    pulses = _lows(w)
    if len(pulses) == 10:
        if not _train(pulses, 2000, 4000, .28):
            return
        bits = [w.bit(a, 1) for a, _ in pulses]
        if bits[:2] == [0, 1] and w.bit(sum(pulses[0]) // 2, 1):
            code = _word(bits[2:], lsb=True)
            return "ibm_xt", f"XT double start 0 then 1, followed by scan code {code:02X} without parity."
        return
    if len(pulses) != 23:
        return
    inhibit, sending, reply = pulses[0], pulses[1:12], pulses[12:]
    if inhibit[1] - inhibit[0] < 4800 or w.bit(inhibit[1], 1):
        return
    if not all(_train(chunk, 2000, 4000, .28) for chunk in (sending, reply)):
        return
    # The host sends on clock lows and the keyboard responds on highs.
    tx = [w.bit(b, 1) for _, b in sending]
    rx = [w.bit(a, 1) for a, _ in reply]
    if sum(tx[:9]) % 2 != 1 or tx[9:] != [1, 0] or rx[0] or not rx[-1]:
        return
    cmd, response = _word(tx[:8], lsb=True), _word(rx[1:9], lsb=True)
    parity = "odd parity" if sum(rx[1:10]) % 2 else "bad reply parity"
    return "ibm_at", f"Host inhibits clock, sends {cmd:02X} with ACK, then receives {response:02X} with {parity}."


def _amiga(w):
    pulses = _lows(w)
    if len(pulses) != 8 or not _train(pulses, 1000, 3000, .2):
        return
    if any(w.bit(a, 1) != w.bit(b, 1) for a, b in pulses):
        return
    end = pulses[-1][1]
    ack = [(a, b) for a, b in _lows(w, 1) if a > end]
    if len(ack) != 1 or not 4000 <= ack[0][1] - ack[0][0] < 50000:
        return
    data = [1 - w.bit(b, 1) for _, b in pulses]
    code = _word(data[-1:] + data[:-1])
    return "amiga_keyboard", f"Eight inverted bits with up/down last give {code:02X}. Host ACK lasts {(ack[0][1] - ack[0][0])/50:.1f} µs."


def _mac(w):
    pulses = _lows(w)
    if len(pulses) != 16 or not _train(pulses[:8], 9000, 20000) or not _train(pulses[8:], 8000, 16500):
        return
    if w.bit(pulses[0][0] - 1, 1) or not any(pulses[7][1] < t < pulses[8][0] for t in w.edges(1, 1)):
        return
    cmd = _word([w.bit(b, 1) for _, b in pulses[:8]])
    response = _word([w.bit(b, 1) for _, b in pulses[8:]])
    if cmd in (0x10, 0x14, 0x16, 0x36) and response & 1:
        return "mac_m0110", f"Two keyboard clock cadences, MSB-first command {cmd:02X}, turnaround and response {response:02X}."


def _uart(w, lane, baud, inverted=False):
    """Identify complete 8N1 characters. Each new start re-synchronizes the sampler."""
    period = 50_000_000 / baud
    start_level = int(inverted)
    frames = []
    for t in w.edges(lane):
        if frames:
            delta = (t - frames[-1][0]) / period
            if delta < 9.5:
                if abs(delta - round(delta)) > .26:
                    return []
                continue
        if w.bit(t, lane) != start_level:
            if frames:
                return []
            continue
        bits = [w.bit(t + (n + .5) * period, lane) ^ start_level for n in range(10)]
        if bits[0] or not bits[9]:
            return []
        frames.append((t, _word(bits[1:9], lsb=True)))
    return frames


def _sun(w):
    host = _uart(w, 0, 1200, True)
    if len(host) != 1 or host[0][1] != 1:
        return
    reply = _uart(w, 1, 1200, True)
    if len(reply) < 2 or reply[0][0] < host[0][0] + 390000:
        return
    if (reply[0][1], reply[1][1]) == (0xFF, 0x04):
        return "sun_type4", "Inverted 1200 baud reset command 01 receives FF and keyboard type 04."


def _lk201(w):
    frames = _uart(w, 0, 4800)
    if len(frames) == 2 and frames[0][1] in (0x11, 0x13) and frames[1][1] & 0xF0 == 0x80:
        return "lk201", f"Two 4800 baud 8N1 bytes form an LK201 LED command with lamp mask {frames[1][1] & 15:X}."


def _centronics(w):
    strobes = _lows(w)
    acks = _lows(w, 2)
    if not strobes or len(strobes) != len(acks):
        return
    last = -1
    for (a, b), (start, end) in zip(strobes, acks):
        if not last < a < b < start < end or not 20 <= b - a <= 5000:
            return
        if w.bit(a, 1) or not any(a < t < start for t in w.edges(1, 1)):
            return
        if w.at(a - 10) >> 3 != w.at(a) >> 3 or w.at(a) >> 3 != w.at(start) >> 3:
            return
        last = end
    widths = [b - a for a, b in strobes]
    return "centronics", f"{len(strobes)} parallel bytes, BUSY on every strobe and active-low ACK. Median strobe {median(widths)/50:.2f} µs."


def _epp(w):
    address = _lows(w, 1)
    read = _lows(w, 2)
    if len(address) != 1 or len(read) != 1:
        return
    a, b = address[0]
    c, d = read[0]
    if b >= c or w.bit(a) or not w.bit(c) or not any(b < t < c for t in w.edges(0, 1)):
        return
    for start, end in (address[0], read[0]):
        if w.bit(start, 3) or not w.bit(end, 3) or not any(start < t < end for t in w.edges(3, 1)):
            return
        if w.bit(start) != w.bit(end):
            return
    if w.at(a) >> 4 != w.at(b) >> 4:
        return
    return "epp", f"WAIT interlocks both strobes. Address write {w.at(a) >> 4:02X} turns around to data read {w.at(d) >> 4:02X}."


def _ti(w):
    values = [value for _, value in w.events]
    if 3 not in values:
        return
    active = values[values.index(3):]
    if len(active) < 33 or (len(active) - 1) % 32:
        return
    bits = []
    for i in range(0, len(active) - 1, 4):
        # Tip or ring low, both low, opposite line low, then idle.
        a, b, c, d = active[i + 1:i + 5]
        if a not in (1, 2) or b != 0 or c != 3 - a or d != 3:
            return
        bits.append(int(a == 1))
    return "ti_link", f"{len(bits)} complete tip/ring handshakes. First byte {_word(bits[:8], lsb=True):02X} LSB first."


def _terminal(w):
    # One externally enabled transmitter. Recover the half-bit clock
    # from the quiesce train, then require the deliberate sync violation.
    enable = w.edges(1)
    if len(enable) != 2 or not w.bit(enable[0], 1):
        return
    start, end = enable
    for key, cells, rate in (("ibm3270", 46, 2_358_700), ("ibm5250", 48, 1_000_000)):
        half = (end - start) / cells
        if not _near(half, 25_000_000 / rate, .07):
            continue
        if any(abs((t - start) / half - round((t - start) / half)) > .2 for t in w.edges()):
            continue
        levels = [w.bit(start + (i + .5) * half) for i in range(cells)]
        if levels[:16] != [1, 0] * 5 + [1] * 3 + [0] * 3:
            continue
        suffix = [0, 1, 0, 0, 0, 0] if key == "ibm3270" else [0, 1] * 3
        if levels[-6:] != suffix:
            continue
        pairs = list(zip(levels[16:-6:2], levels[17:-6:2]))
        if any(a == b for a, b in pairs):
            continue
        bits = [a for a, _ in pairs]
        if bits[0] == 1 and sum(bits) % 2 == 0:
            return key, f"Five quiesce ones, deliberate sync violation and {len(bits)} biphase bits at {25/half:.3f} Mbit/s with even parity."


_BY_WIDTH = {
    1: (_joybus, _lk201),
    2: (_shift_pad, _maple, _iec, _pc_keyboard, _amiga, _mac, _sun, _ti, _terminal),
    3: (_rc, _shift_pad, _link),
    5: (_contacts, _rc, _playstation),
    6: (_mux, _mouse),
    7: (_mux,),
    10: (_contacts,),
    11: (_centronics,),
    12: (_epp,),
}


def scan(w):
    """Emit all supported matches. The shared I²C scanner handles Nunchuk polls."""
    for probe in _BY_WIDTH.get(w.n, ()):
        hit = probe(w)
        if hit is not None:
            yield hit
