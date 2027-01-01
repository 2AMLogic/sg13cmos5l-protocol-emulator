"""Recognition tests for the original contest buses and two more differential links."""
from bisect import bisect_left
from statistics import median
from typing import NamedTuple
import re
from zlib import crc32

from .sensors import cells, differences, near, number, remainder


def audio(w):
    """32-clock slots. Report only width and alignment supported by the data."""
    if w.n != 3:
        return
    rises = w.edges(0, 1)
    select = w.edges(1)
    if len(select) < 3 or len(rises) < 96:
        return
    starts = [bisect_left(rises, t) for t in select]
    period = (rises[-1]-rises[0])/(len(rises)-1)
    if (set(differences(starts)) != {32} or not 7 <= period <= 26 or
            any(abs(dt-period) > 2 for dt in differences(rises)) or
            any(w.bit(t) for t in select + w.edges(2))):
        return
    slots = [[w.bit(t, 2) for t in rises[i:i+32]] for i in starts if i+32 <= len(rises)]
    used = {j for bits in slots for j, bit in enumerate(bits) if bit}
    if not used or max(used) > 24:
        return
    prefix = f"{len(slots)} slots × 32 clocks at {50/period:.3f} MHz. "
    if 0 in used and max(used) == 15:
        yield "left16", prefix + "Data on the word-select edge and 16 trailing zeros."
    elif 0 not in used and max(used) == 24:
        yield "i2s24", prefix + "One-clock delay, bit 24 active and seven trailing zeros."
    elif 0 not in used and max(used) == 16:
        yield "i2s", prefix + "One-clock delay, bit 16 active and 15 trailing zeros."
    elif 0 not in used and max(used) < 16:
        yield "audio_slots", prefix + "Quiet boundary bits leave word length or alignment ambiguous."


def i2c(w):
    # Count rising clocks between a START and the following STOP or restart.
    # Exclude the clock-high setup of the next control transition.
    controls = [(t, w.bit(t, 1)) for t in w.edges(1) if w.bit(t) and w.bit(t-1)]
    rises = w.edges(0, 1)
    if len(controls) < 2 or controls[0][1] or not controls[-1][1]:
        return
    addresses, total = [], 0
    for (start, kind), (end, _) in zip(controls, controls[1:]):
        if kind:
            continue
        clocks = rises[bisect_left(rises, start):bisect_left(rises, end)-1]
        if not clocks or len(clocks) % 9 or min(differences(clocks)) < 40:
            return
        total += len(clocks)//9
        address = number(w.bit(t, 1) for t in clocks[:7])
        sign = "read" if w.bit(clocks[7], 1) else "write"
        ack = "NACK" if w.bit(clocks[8], 1) else "ACK"
        addresses.append(f"0x{address:02X} {sign}, {ack}")
    if addresses:
        yield "i2c", f"START and STOP with {total} nine-clock groups. First address {addresses[0]}."


def spi(w):
    select = w.edges(w.n-1)
    if not select or w.events[-1][1] >> (w.n-1) == 0:
        return
    falls = w.edges(w.n-1, 0)
    releases = w.edges(w.n-1, 1)
    lengths = []
    transitions = w.edges()
    for a, b in zip(falls, releases[-len(falls):]):
        clock = transitions[bisect_left(transitions, a):bisect_left(transitions, b)]
        if len(clock) < 4 or len(clock) % 2:
            return
        widths = differences(clock)
        if min(widths) < 1 or max(widths)-min(widths) > max(2, .05*min(widths)):
            return
        lengths.append(len(clock)//2)
    if (lengths and sum(lengths)*2 == len(transitions) and
            any(v >= 8 and v % 8 == 0 for v in lengths) and w.edges(1)):
        yield "spi", f"Clock bursts inside active-low select. Bit counts {', '.join(map(str, lengths[:6]))}."


def differential(w):
    # Use both rails, including the common-mode idle or packet terminator.
    idle = w.events[0][1]
    if len(w.events) < 16 or any(v == 3 for _, v in w.events):
        return
    events = w.events[1:]
    if not idle:
        # Differential Manchester burst, 10 Mbit/s, preamble/SFD and FCS.
        if len(events) < 500 or events[0][1] != 2:
            return
        end = next((t for t, v in events if v == 0), None)
        t0 = events[0][0]
        if end is None:
            return
        preamble_step = (events[56][0] - events[1][0])/55
        if not 4.75 < preamble_step < 5.25:
            return
        count = round(((end-t0)/preamble_step-5)/8)
        if not 72 <= count <= 1526:
            return
        step = (end-t0)/(count*8+5)
        if not near(step, 5):
            return
        # Integrate half-cell run lengths, tolerating one tick of
        # quantization at either end. Require a center edge in every bit.
        # Estimate the rounding phase from the alternating preamble.
        phase = median(t-t0-(j+.5)*step for j, (t, _) in enumerate(events[1:57])) / 2
        halves = []
        for (a, v), (b, _) in zip(events, events[1:]):
            if not v:
                break
            n = round(2*(b-t0-phase)/step)-round(2*(a-t0-phase)/step)
            if n < 1 or n > 12:
                return
            halves.extend([v]*n)
        if len(halves) != count*16+10:
            return
        bits = []
        for a, b in zip(halves[:-10:2], halves[1:-10:2]):
            if {a, b} != {1, 2}:
                return
            bits.append(int(b == 1))
        frame = bytes(number(bits[i:i+8][::-1]) for i in range(0, len(bits), 8))
        if (frame[:8] == b"\x55"*7 + b"\xd5" and
                crc32(frame[8:-4]) == int.from_bytes(frame[-4:], "little")):
            yield "eth_10bt", f"Manchester preamble, D5 delimiter and verified Ethernet FCS over {len(frame)-12} bytes."
        return

    # Normalize by measuring the first token from sync to SE0, including
    # bit stuffing. Complementary PID halves disambiguate the speed.
    end = next((i for i, (_, v) in enumerate(events) if v == 0), -1)
    if end < 8 or end+1 >= len(events) or events[end+1][1] != idle:
        return
    t0, stop = events[0][0], events[end][0]
    nominal = 50/(1.5 if idle == 2 else 12)
    for n in range(32, 36):
        step = (stop-t0)/n
        if abs(step/nominal-1) > .032 or abs(events[end+1][0]-stop-2*step) > 2:
            continue
        last, bits = idle, []
        for i in range(16):
            v = w.at(t0+(i+.5)*step)
            bits.append(int(v == last))
            last = v
        pid = number(bits[8:][::-1])
        if bits[:8] == [0]*7+[1] and (pid >> 4 ^ pid & 15) == 15:
            yield ("usb_ls" if idle == 2 else "usb_fs"), f"NRZI sync, PID 0x{pid:02X} and SE0 at {50/step:.2f} Mbit/s."
            return


def multichannel(w):
    if w.n == 2:
        yield from i2c(w)
        yield from differential(w)
        clock = w.edges(0, 0)
        if clock and len(clock) % 11 == 0 and all(1300 < t < 2700 for t in w.runs(0, 0)):
            frames = [[w.bit(t, 1) for t in clock[i:i+11]] for i in range(0, len(clock), 11)]
            if all(not f[0] and f[10] and sum(f[1:10]) % 2 for f in frames):
                yield "ps2", f"{len(frames)} falling-edge frames of 11 bits with odd parity."
        data = "".join(str(w.bit(t)) for t in w.edges(1, 1))
        if re.match(r"1{50,}01111001111001111{50,}0{2,}", data):
            yield "swd", "Line reset, LSB-first 0xE79E switch sequence, second reset and idle clocks."
    elif w.n in (3, 4):
        yield from spi(w)
        if w.n == 3:
            yield from audio(w)
        else:
            tms = "".join(str(w.bit(t, 1)) for t in w.edges(0, 1))
            if re.match(r"1{5,}0+110{5,}110100+110", tms):
                yield "jtag", "TMS reset, run-idle, instruction register scan followed by a data register scan."


class _CanMatch(NamedTuple):
    crc_ok: bool
    evidence: str


def can_frame(w, widths):
    """Try possible integer run lengths, then verify framing and CRC.

    Even a zero-byte base frame contains 34 unstuffed bits before the
    delimiter. The first six complete runs (at most 30 bits) therefore
    belong to the stuffed region. Fit the clock to their total span so
    that the jitter of interior edges cancels.
    """
    if len(widths) < 6 or w.events[0][1] != 1:
        return
    sample = widths[:6]
    peak = max(sample)
    if peak < 44 or peak > 5500:
        return
    damaged = None
    for longest in range(1, 6):
        counts = [round(span*longest/peak) for span in sample]
        if min(counts) < 1:
            continue
        step = sum(sample)/sum(counts)
        if 44 <= step <= 1100:
            match = _base_frame(widths, step)
            if match:
                if match.crc_ok:
                    return match
                damaged = match
    return damaged


def _base_frame(widths, step):
    # Stuffing ends after the CRC sequence, including any terminal stuff
    # bit. The next bit must be a recessive delimiter. A long recessive
    # run can include the delimiter, idle and a fractional inter-frame gap.
    bits, prev, run, size = [], None, 0, None
    for i in range(min(len(widths)+1, 120)):
        level = i % 2
        last = i == len(widths)
        if last and not level:
            return
        cells = 6 if last else widths[i]/step
        count = round(cells)
        if level and cells >= 6:
            count = 6
        elif not 1 <= count <= 6 or abs(cells-count) > .2:
            return
        for j in range(count):
            if run == 5:
                if prev == level:
                    return
                run, prev = 1, level
                continue
            if len(bits) == size:
                if not level:
                    return
                if remainder(number(bits), 0xC599):
                    # A corrupt frame can also look like a short run of
                    # valid UART characters. With a matching CAN tail,
                    # abstain instead of naming a different protocol.
                    ack = (i+2 == len(widths) and count-j == 1
                           and abs(widths[i+1]/step-1) <= .2)
                    if last or ack:
                        return _CanMatch(False, "CAN-like framing but bad CRC-15")
                    return
                # A recording has no end timestamp. An unacknowledged
                # transmission can merge trailing high CRC bits into idle.
                proof = (f"CRC-15 fits if the final high lasts at least {j} bit cells"
                         if last and j else "valid CRC-15")
                return _CanMatch(True, f"Stuffed base frame, ID 0x{number(bits[1:12]):03X}, "
                                 f"{number(bits[15:19])} bytes and {proof}.")
            run = run+1 if level == prev else 1
            prev = level
            bits.append(level)
            if len(bits) == 19:
                dlc = number(bits[15:19])
                if bits[12:15] != [0, 0, 0] or dlc > 8:
                    return
                size = 34+8*dlc


def crc16_ok(data):
    crc = 0xFFFF
    for v in data:
        crc ^= v
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc == 0


def serial_bytes(w, period, size=10, packet=False):
    starts = w.edges(0, 0)
    data, finish = [], 0
    for t in starts:
        if t < finish-period*.2:
            continue
        if data and packet and t > finish+period*30:
            break
        bits = cells(w, t, period, size)
        if bits[0] or not all(bits[9:]):
            return []
        data.append(number(bits[1:9][::-1]))
        finish = t+size*period
    return data


def serial(w, widths):
    """Specific wire formats first. Generic asynchronous serial is a fallback."""
    if len(widths) < 3:
        return
    smallest = min(widths)
    if not 44 <= smallest <= 46_000:
        return
    if (len(widths) > 30 and near(widths[0], 4700, .14) and 340 <= widths[1] <= 700
            and near(smallest, 200) and near(widths[2], 1800)):
        yield "dmx512", "Lighting break and mark, null start code, 250 kbaud slot timing."
        return
    # Derive the cell duration from the short runs only. Idle gaps between
    # characters need not be integer multiples of the bit period.
    fits = [x/round(x/smallest) for x in widths if x < 9.25*smallest]
    period = median(fits)
    if len(widths) >= 9 and 19500 < period < 22000 and max(widths[:9]) < 2.1*period:
        half = []
        for i, x in enumerate(widths):
            n = round(x/period)
            if n > 2:
                break
            half.extend([i % 2]*n)
        if half and half[-1] == 0 and len(half) % 2:
            half.append(1)
        if (len(half) in (18, 34) and half[:2] == [0, 1] and
                all(a != b for a, b in zip(half[::2], half[1::2]))):
            yield "dali", f"Manchester start and {len(half)//2-1} bits at {25_000_000/period:,.0f} bit/s."
            return
    if not any(abs(rate*period/50_000_000-1) <= .045 for rate in
               (1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 115200, 230400, 312500, 460800, 1000000)):
        return
    low = widths[::2]
    if any(x/period > 9.15 or abs(x/period-round(x/period)) > .12 for x in low):
        return
    rtu = serial_bytes(w, period, 11, True)
    if len(rtu) >= 5 and rtu[0] <= 247 and crc16_ok(rtu):
        yield "modbus_rtu", f"8N2 framing, address {rtu[0]}, function {rtu[1]}, valid Modbus CRC-16."
        return
    data = serial_bytes(w, period)
    if len(data) < 2:
        return
    if near(period, 1600, .04) and len(data) >= 3 and data[0] >> 4 in (8, 9, 11):
        i = 0
        while i < len(data):
            if data[i] >> 4 in (8, 9, 11):
                i += 1
            if i+2 > len(data) or max(data[i:i+2]) > 127:
                break
            i += 2
        if i == len(data):
            yield "midi", f"31.25 kbaud, channel status 0x{data[0]:02X} with 7-bit data pairs."
            return
    # An 8N1 pattern alone conveys no application identity.
    yield "uart", f"{len(data)} 8N1-compatible characters near {50_000_000/period:,.0f} baud."


def single(w):
    widths = w.runs()
    if len(widths) < 3:
        return
    if w.events[0][1] == 0:
        up = w.edges(0, 1)
        high = widths[::2]
        pitch = differences(up)
        if (len(high) == len(up) and len(up) % 24 == 0 and all(49 <= x <= 76 or x > 2400 for x in pitch)
                and all(14 <= x <= 26 or 30 <= x <= 52 for x in high)):
            yield "ws2812", f"Short and long high pulses in {len(high)//24} groups of 24 bits."
        return
    can = can_frame(w, widths)
    if can:
        if can.crc_ok:
            yield "can_2a", can.evidence
        return
    if len(widths) >= 67 and near(widths[0], 450000, .15):
        unit = widths[0]/16
        if (near(widths[1], unit*8) and all(near(x, unit) for x in widths[2:67:2])
                and all(near(x, unit) or near(x, 3*unit) for x in widths[3:67:2])):
            bits = [v > 2*unit for v in widths[3:67:2]]
            data = [number(bits[i:i+8][::-1]) for i in range(0, 32, 8)]
            if data[0] ^ data[1] == data[2] ^ data[3] == 255:
                yield "nec_ir", f"Infrared leader, complemented address 0x{data[0]:02X} and command 0x{data[2]:02X}."
                return
    yield from serial(w, widths)


def scan(w):
    if w.n == 1:
        yield from single(w)
    else:
        yield from multichannel(w)
