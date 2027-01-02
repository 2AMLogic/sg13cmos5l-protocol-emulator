"""Test-only wire encoders for the independent roster replay (#891).

No training generator or reference-model encoder. Reuse #864's independent
source for four kinds and its run-length writer, event writer and CAN helpers.
Return (wires, bit time, capture length, parameters), in nanoseconds. These
are complete, clean transactions, without the training channel's cuts.
"""

from __future__ import annotations

from classifier import independent_source as ind


def _lsb(value, width=8):
    return [(value >> i) & 1 for i in range(width)]


def _msb(value, width=8):
    return _lsb(value, width)[::-1]


def _runs(runs, bit, **params):
    return [ind._wire(runs)], bit, round(sum(t for t, _ in runs)), params


def _reflected_crc(bits, initial, poly):
    reg = initial
    for b in bits:
        reg = (reg >> 1) ^ (poly if (reg ^ b) & 1 else 0)
    return reg


def _serial(kind, rng):
    if kind == "midi":
        bit, stop = 32_000, 1
        # Channel voice, explicit status on every control change.
        data = [v for _ in range(rng.randint(3, 9))
                for v in (0xB0 | rng.randrange(16), rng.randrange(120), rng.randrange(128))]
        runs = [(rng.randint(1, 10) * bit, 1)]
    elif kind == "dmx512":
        bit, stop = 4_000, 2
        data = [0] + list(rng.randbytes(rng.randint(32, 128)))
        runs = [(50_000, 1), (rng.randint(100_000, 200_000), 0), (rng.randint(13_000, 40_000), 1)]
    else:
        bit, stop = 1e9 / rng.choice((4800, 9600, 19200, 38400)), 2
        # Modbus function 06, write a single holding register.
        data = [rng.randint(1, 247), 6, 0, rng.randrange(64), *rng.randbytes(2)]
        crc = _reflected_crc([b for v in data for b in _lsb(v)], 0xFFFF, 0xA001)
        data.extend((crc & 255, crc >> 8))
        runs = [(max(2_000_000, 44 * bit), 1)]
    for byte in data:
        runs.extend((bit, b) for b in [0, *_lsb(byte), *([1] * stop)])
    runs.append((max(2_000_000, 44 * bit) if kind == "modbus_rtu" else bit, 1))
    return _runs(runs, bit, octets=data)


def _can(rng):
    bit = 1e9 / rng.choice((100_000, 125_000, 250_000, 500_000, 800_000))
    ident, data = rng.randrange(2048), rng.randbytes(rng.randint(1, 8))
    body = [0, *_msb(ident, 11), 0, 0, 0, *_msb(len(data), 4)]
    for octet in data:
        body.extend(_msb(octet))
    # Include the delimiter in look-back so a final run of five is stuffed.
    frame = ind._stuff(body + _msb(ind._crc15(body), 15) + [1]) + [0] + [1] * 11
    return _runs([(bit, b) for b in [1] * 14 + frame], bit, identifier=ident, data=list(data))


def _i2c(rng):
    low, high = rng.choice(((6000, 5000), (1800, 1200), (9000, 6000)))
    bit = low + high
    scl, sda = [], [(bit, 0)]  # START
    t = bit + high
    data = [2 * rng.randrange(8, 120), *rng.randbytes(rng.randint(1, 7))]
    for octet in data:
        for b in _msb(octet) + [0]:  # write, every byte ACKed
            scl.extend(((t, 0), (t + low, 1)))
            sda.append((t + 200, b))
            t += bit
    scl.extend(((t, 0), (t + low, 1)))
    sda.extend(((t + 200, 0), (t + bit, 1)))  # STOP
    return [ind._events(1, scl), ind._events(1, sda)], bit, t + 2 * bit, dict(octets=data)


def _ps2(rng):
    half = rng.randint(32_000, 47_000)
    t, clock, line = 100_000, [], []
    data = list(rng.randbytes(3))
    for v in data:
        for b in [0, *_lsb(v), 1 ^ (v.bit_count() & 1), 1]:
            line.append((t - 12_000, b))
            clock.extend(((t, 0), (t + half, 1)))
            t += 2 * half
        t += 180_000
    return [ind._events(1, clock), ind._events(1, line)], 2 * half, t, dict(octets=data)


def _clocked(kind, rng):
    # One row per rising-edge sample. Signals change at the preceding fall.
    bit = 2 * rng.randint(80, 640)
    if kind == "i2s":
        bit = 1e9 / (64 * rng.choice((32_000, 44_100, 48_000)))
        data = [rng.randrange(65536) for _ in range(8)]
        rows = [(i % 2, b) for i, word in enumerate(data) for b in [0] + _msb(word, 16) + [0] * 15]
        params = dict(samples=data)
    elif kind == "swd":
        # JTAG-to-SWD, line reset, DP read at address 0, turnaround,
        # ACK OK, DPIDR LSB first with even parity and turnaround.
        value = rng.choice((0x2BA01477, 0x0BC11477))
        stream = [1] * 56 + _lsb(0xE79E, 16) + [1] * 56 + [0] * 8
        stream += _lsb(0xA5) + [1, 1, 0, 0] + _lsb(value, 32) + [value.bit_count() & 1, 1] + [0] * 12
        rows = [(b,) for b in stream]
        params = dict(idcode=value)
    else:
        # TAP reset selects IDCODE. Idle -> Select-DR -> Capture-DR ->
        # Shift-DR. Shift in a fresh scan word while reading IDCODE.
        idcode, scan = 0x4BA00477, rng.getrandbits(32)
        rows = [(v, 0, 0) for v in [1] * 6 + [0, 1, 0, 0]]
        rows += [(int(i == 31), a, b) for i, (a, b) in enumerate(zip(_lsb(scan, 32), _lsb(idcode, 32)))]
        rows += [(1, 0, 0), (0, 0, 0), (0, 0, 0)]
        params = dict(idcode=idcode, scan=scan)
    clock = [(5 * bit, 0)] + [(bit / 2, b) for _ in rows for b in (1, 0)]
    wires = [ind._wire(clock)]
    for col in zip(*rows):
        wires.append(ind._wire([(4.5 * bit, col[0])] + [(bit, b) for b in col]))
    return wires, bit, round((len(rows) + 6) * bit), params


def _onewire(rng):
    # Single device, READ ROM. The two low drives in a read-zero
    # overlap, so the resolved wire has one continuous low pulse.
    rom = [0x28, *rng.randbytes(6)]
    rom.append(_reflected_crc([b for v in rom for b in _lsb(v)], 0, 0x8C))
    slot = rng.randint(70_000, 95_000)
    runs = [(150_000, 1), (520_000, 0), (34_000, 1), (130_000, 0), (400_000, 1)]
    for i, v in enumerate([0x33, *rom]):
        for b in _lsb(v):
            low = (5000 if b else 62_000) if i == 0 else (3000 if b else 42_000)
            runs.extend(((low, 0), (slot - low, 1)))
    return _runs(runs, slot, rom=rom)


def _nec(rng):
    unit = rng.randint(540_000, 580_000)
    addr, cmd = rng.randbytes(2)
    runs = [(2 * unit, 1), (16 * unit, 0), (8 * unit, 1)]
    for v in (addr, 255 - addr, cmd, 255 - cmd):
        for b in _lsb(v):
            runs.extend(((unit, 0), ((2 * b + 1) * unit, 1)))
    return _runs(runs + [(unit, 0), (4 * unit, 1)], unit, address=addr, command=cmd)


def _dali(rng):
    half = rng.randint(402_000, 431_000)
    word = rng.randrange(64) << 9 | rng.randrange(255)  # direct arc power command
    cells = [level for b in [1, *_msb(word, 16)] for level in (b ^ 1, b)]
    return _runs([(half, b) for b in [1] * 8 + cells + [1] * 4], half * 2, word=word)


def _ethernet(rng):
    # One minimum Ethernet II frame, broadcast destination, unicast source,
    # experimental EtherType. FCS is sent low octet first.
    body = b"\xff" * 6 + b"\x02" + rng.randbytes(5) + b"\x88\xb5" + rng.randbytes(46)
    bits = [b for v in body for b in _lsb(v)]
    fcs = _reflected_crc(bits, 0xFFFFFFFF, 0xEDB88320) ^ 0xFFFFFFFF
    bits = [1, 0] * 31 + [1, 1] + bits + _lsb(fcs, 32)
    half = 50
    lead = rng.randint(10_000, 30_000)
    legs = []
    for sign in (0, 1):
        cells = [(half, level ^ sign) for b in bits for level in (1 - b, b)]
        legs.append(ind._wire([(lead, 0)] + cells + [(500, 1 - sign), (10_000, 0)]))
    return legs, None, lead + len(bits) * 100 + 10_500, dict(fcs=fcs)


def _usb(kind, rng):
    # Interrupt IN poll to an endpoint with no data (NAK). D+ idles low
    # at low speed, high at full speed. Durations in local bit cells.
    ls = kind == "usb_ls"
    bit = 1e9 / (1_500_000 if ls else 12_000_000)
    addr, ep = rng.randint(1, 127), rng.randint(1, 15)
    body = _lsb(addr, 7) + _lsb(ep, 4)
    token = _lsb(0x69) + body + _lsb(_reflected_crc(body, 31, 0x14) ^ 31, 5)
    idle = (0, 1) if ls else (1, 0)
    states = [idle] * rng.randint(6, 24)
    for packet in (token, _lsb(0x5A)):
        state, ones = idle, 0
        for b in _lsb(0x80) + packet:
            if not b:
                state = state[::-1]
            states.append(state)
            ones = ones + 1 if b else 0
            if ones == 6:
                state = state[::-1]
                states.append(state)
                ones = 0
        states.extend([(0, 0)] * 2 + [idle] * 4)
    legs = [ind._wire([(bit, b) for b in wire]) for wire in zip(*states)]
    return legs, bit if ls else None, round(len(states) * bit), dict(address=addr, endpoint=ep)


def traffic(kind, rng):
    if kind in ("uart", "spi", "ws2812", "noise"):
        raw = ind.traffic(kind, rng, "test")
        end = max((t for _, edges in raw.wires for t, _ in edges), default=0)
        duration = raw.duration_ns or end + round(12 * raw.bit_time_ns) + 100_000
        return raw.wires, raw.bit_time_ns, duration, raw.params
    if kind in ("midi", "dmx512", "modbus_rtu"):
        return _serial(kind, rng)
    if kind in ("i2s", "swd", "jtag"):
        return _clocked(kind, rng)
    if kind in ("usb_ls", "usb_fs"):
        return _usb(kind, rng)
    if kind == "idle":
        return [(rng.randrange(2), []) for _ in range(rng.randint(1, 4))], None, rng.randint(1_000, 800_000), {}
    if kind == "stuck":
        # Short burst ending with a falling edge, then stuck low.
        times = sorted(rng.sample(range(1000, 50_000), rng.choice((1, 3, 5, 7))))
        edges = [(t, i % 2) for i, t in enumerate(times)]
        return [(1, edges)], None, times[-1] + rng.randint(100_000, 900_000), {}
    return {"can_2a": _can, "i2c": _i2c, "ps2": _ps2, "onewire": _onewire, "nec_ir": _nec,
            "dali": _dali, "eth_10bt": _ethernet}[kind](rng)
