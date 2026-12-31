"""Passive recognition of digital keying, recorded media and reader signals.

Decoders receive only the selected wires. All intervals come from transitions.
A modulation or a strobed data width does not identify the device using it.
"""
from binascii import crc_hqx
from statistics import median

HZ = 50_000_000
PINS = {key: "o0" for key in (
    "morse", "american_morse", "ita2", "rtty", "bell103", "bell202", "caller_id",
    "kansas", "bbc_tape", "spectrum", "datasette", "wwvb", "dcf77", "msf",
    "pocsag", "ax25", "rotary", "disk_ii", "c1541", "fm", "hp_ir",
)}
PINS.update({
    "paper": "i0 i1 i2 i3 i4 i5 i6 i7 b7",
    "card": "i0 i1 i2 i3 i4 i5 i6 i7 b0 b1 b2 b3 b7",
    "mfm": "i0",
    "ibutton": "b0",
})
# Dallas devices are handled by the shared 1-Wire recognizer.
ALIASES = {
    "ibutton": "onewire", "caller_id": "bell202", "rtty": "ita2",
    "wwvb": "time_code", "dcf77": "time_code", "msf": "time_code",
}


def _near(actual, nominal, tolerance=0.05):
    return abs(actual - nominal) <= nominal * tolerance


def _diff(ticks):
    return [b - a for a, b in zip(ticks, ticks[1:])]


def _cells(widths, nominal, lo, hi, tolerance=0.05, jitter=0.10):
    """Infer a common cell period from quantized run lengths."""
    if not widths:
        return
    counts = [round(d / nominal) for d in widths]
    if min(counts) < lo or max(counts) > hi:
        return
    unit = sum(widths) / sum(counts)
    if _near(unit, nominal, tolerance) and all(
            abs(d - n * unit) <= 1 + jitter * unit for d, n in zip(widths, counts)):
        return counts, unit


def _columns(w):
    # A conditioned reader presents data throughout an active-high strobe.
    # These are parallel transactions. The physical medium is unobservable.
    width = w.n - 1
    rises, falls = w.edges(width, 1), w.edges(width, 0)
    if len(rises) < 2 or len(rises) != len(falls) or rises[0] >= falls[0]:
        return
    pulses = [end - start for start, end in zip(rises, falls)]
    if min(pulses) < 2 or max(pulses) > 1.25 * min(pulses):
        return
    mask = (1 << width) - 1
    data = []
    for start, end in zip(rises, falls):
        if w.at(start) != w.at(end - 1):
            return
        data.append(w.at(start) & mask)
    # Require data to return to a common idle value between column strobes.
    if len({w.at(t) for t in falls}) != 1:
        return
    # No intermediate data changes are legal while the strobe is asserted.
    if any(a & b & (1 << width) for (_, a), (_, b) in zip(w.events, w.events[1:])):
        return
    if not any(data):
        return
    key = "card" if width == 12 else "paper"
    yield key, (f"{len(data)} active-high column strobes with {width} stable data wires, "
                f"first value {data[0]:#x}. Medium unspecified.")


def _slow(w, ticks, gaps):
    """Key-down and key-up timing, including short ambiguous time markers."""
    highs, lows = w.runs(level=1), w.runs(level=0)
    if len(gaps) >= 2 and len(highs) == len(lows) and highs:
        periods = [a+b for a, b in zip(highs, lows)]
        if (all(_near(p, HZ) for p in periods)
                and all(any(_near(d, HZ * ms / 1000) for ms in (100, 200, 500, 800))
                        for d in highs)):
            yield "time_code", (f"1 Hz time-signal envelope with {median(highs) * 1000 / HZ:.0f} ms "
                                "median mark. A station needs additional symbols.")
    if (2 <= len(highs) <= 10 and len(lows) >= len(highs) - 1
            and all(_near(d, 0.060 * HZ, 0.12) for d in highs)
            and all(_near(d, 0.040 * HZ, 0.12) for d in lows)):
        rate = HZ / (median(highs) + median(lows))
        yield "rotary", f"{len(highs)} break pulses at {rate:.1f} pulses/s, near 60% break."

    # In 5-bit teleprinter framing, two starts are 7.5 bit periods apart.
    # Character changes are on whole cells until the extra half stop cell.
    shortest = min(gaps)
    falls = w.edges(level=0)
    if len(falls) >= 2:
        start = falls[0]
        for follower in falls[1:]:
            bit = (follower - start) / 7.5
            if bit > 1_200_000:
                break
            # Require a visible one-cell interval to establish the baud
            # rate. A much slower periodic contact can also span 7½ bits.
            if not _near(shortest, bit, 0.08) or not any(
                    _near(HZ / bit, rate, 0.04) for rate in (45.454545, 50, 75, 100)):
                continue
            if ticks[-1] < follower + bit * 0.9 or not w.bit(start - bit/2):
                continue
            # All transitions belong on whole-cell boundaries within each
            # 7½-cell character, including the next observed partial frame.
            phases = [(e - start) / bit for e in ticks if e >= start]
            slots = [(p + 0.08) % 7.5 - 0.08 for p in phases]
            if any(round(s) > 6 or abs(s-round(s)) > 0.08 for s in slots):
                continue
            if any(w.bit(t + 0.5 * bit) or not w.bit(t + 6.25 * bit)
                   for t in (start + n * 7.5 * bit for n in range(int(phases[-1] / 7.5)))):
                continue
            code = sum(w.bit(start + (i + 1.5) * bit) << i for i in range(5))
            yield "ita2", (f"Five data bits, 1½ stop cells and a new start at "
                           f"{HZ/bit:.1f} baud. First LSB-first code {code:#04x}.")
            return

    if len(highs) < 2 or not lows:
        return
    # Fit the dot duration to the shortest observed element. Demand a
    # discriminating dash length, as uniform pulses also fit many other codes.
    dot = shortest
    if not HZ * 0.018 <= dot <= HZ * 0.26:
        return
    marks = [round(d / dot) for d in highs]
    spaces = [round(d / dot) for d in lows]
    if any(abs(d / dot - round(d / dot)) > 0.2 for d in gaps):
        return
    if (set(marks) == {1, 3} and len(marks) >= 3 and 1 in spaces
            and set(spaces) <= {1, 3, 7}):
        yield "morse", (f"{len(marks)} keyed marks in a 1:3 ratio, unit "
                        f"{1000*dot/HZ:.1f} ms, about {1.2*HZ/dot:.1f} WPM.")
    if (set(marks) <= {1, 3, 6, 9} and set(marks) & {6, 9} and 1 in marks
            and set(spaces) <= {1, 2, 3, 7}):
        yield "american_morse", (f"{max(marks)}-unit long dash plus short marks, "
                                 f"unit {1000*dot/HZ:.1f} ms. American Morse timing candidate.")


def _fsk(gaps):
    """Fit two-tone half periods and check symbol cadence, including phase."""
    if len(gaps) < 5:
        return
    for key, baud, zero, one in (("bell103", 300, 1070, 1270), ("bell202", 1200, 2200, 1200),
                                 ("kansas", 300, 1200, 2400), ("bbc_tape", 1200, 1200, 2400)):
        half = [HZ / (2 * f) for f in (zero, one)]
        if min(gaps) < min(half) * 0.95 or max(gaps) > max(half) * 1.05:
            continue
        # Ignore mixed half-cycles straddling symbol transitions when
        # estimating clock scale. Both pure tones must also be present.
        pure = [[d / h for d in gaps if _near(d, h, 0.04)] for h in half]
        if not all(pure) or sum(map(len, pure)) < len(gaps) / 2:
            continue
        scale = median(pure[0] + pure[1])
        unit = HZ * scale / baud
        # Accumulate elapsed half cycles at the observed crossings. The
        # unknown data tone must continue the previous symbol's phase.
        elapsed = phase = 0
        tones = []
        valid = True
        for count, width in enumerate(gaps, 1):
            elapsed += width / unit
            symbol = max(0, int(elapsed - 0.0001))
            if symbol > len(tones):
                valid = False
                break
            if symbol == len(tones):
                if tones:
                    phase += 2 * tones[-1] / baud
                # At a transition a crossing may be arbitrarily close to
                # the boundary. Keep both tones possible until distinguishable.
                tones.append(0)
            possible = [f for f in (zero, one) if tones[-1] in (0, f)
                        and abs(phase + 2 * f / baud * (elapsed - symbol) - count) < 0.06]
            if not possible:
                valid = False
                break
            if len(possible) == 1:
                tones[-1] = possible[0]
        if valid and zero in tones and one in tones and len(tones) >= 3:
            # A 300-baud cassette bit also fits four identical 1200-baud
            # symbols. Prefer the coarsest supported common symbol duration.
            caveat = " Four identical 1200-baud symbols are indistinguishable." if key == "kansas" else ""
            yield key, (f"Phase-continuous {zero}/{one} Hz FSK, {len(tones)} symbol "
                        f"intervals consistent with {baud} baud." + caveat)
            return


def _cassette(w, gaps):
    # Spectrum ROM: pilot, two unequal sync pulses, then pairs of equal
    # half-waves. Require at least one complete byte after synchronization.
    scale = HZ / 3_500_000
    pilot = 0
    for d in gaps:
        if not _near(d, 2168 * scale):
            break
        pilot += 1
    if pilot >= 3 and len(gaps) >= pilot + 18:
        a, b = gaps[pilot:pilot+2]
        data = gaps[pilot+2:]
        if (_near(a, 667 * scale) and _near(b, 735 * scale)
                and len(data) % 16 == 0 and all(
                    _near(x, y) and any(_near(x, scale * ref) for ref in (855, 1710))
                    for x, y in zip(data[::2], data[1::2]))):
            yield "spectrum", (f"{pilot} pilot half-waves, ROM sync pair and "
                               f"{len(data)//16} byte(s) of paired short/long pulses.")

    # PAL Datasette: long/medium byte marker then complementary
    # short/medium pulse pairs, eight data bits and odd parity.
    periods = _diff(w.edges(level=1))
    if len(periods) < 20:
        return
    unit = HZ * 8 / 985_248
    codes = []
    for d in periods:
        code = next((k for k in (48, 66, 86) if _near(d, k * unit)), None)
        if code is None:
            return
        codes.append(code)
    for i in range(len(codes)-19):
        if codes[i:i+2] != [86, 66]:
            continue
        pairs = list(zip(codes[i+2:i+20:2], codes[i+3:i+20:2]))
        if (all(set(p) == {48, 66} for p in pairs)
                and sum(a > b for a, b in pairs) % 2 == 1):
            value = sum((a > b) << n for n, (a, b) in enumerate(pairs[:8]))
            yield "datasette", f"PAL byte marker, complementary pulses and odd parity, byte {value:#04x}."
            return


def _pager(w, ticks, gaps):
    if len(gaps) < 575:
        return
    bit = median(gaps[:575])
    if not any(_near(HZ / bit, baud) for baud in (512, 1200, 2400)):
        return
    # The first 01 of the sync word can continue an alternating preamble.
    # Try the two boundary phases and require the whole batch sync word.
    run = next((i + 1 for i, d in enumerate(gaps) if not _near(d, bit, 0.08)), 0)
    for length in (run, run - 2):
        if length < 576:
            continue
        start = ticks[length-1] + bit
        if ticks[-1] < start + 28 * bit:
            continue
        sync = sum(w.bit(start + (i + 0.5) * bit) << (31-i) for i in range(32))
        if sync == 0x7CD215D8:
            yield "pocsag", (f"{length} alternating preamble bits and POCSAG batch sync "
                             f"{sync:#010x} at {HZ / bit:.0f} bit/s.")
            return


def _ax25(gaps):
    # NRZI transitions mark zeroes. Infer runs of ones from the distance
    # between them, remove stuffing between flags, then check the X.25 FCS.
    if len(gaps) < 20:
        return
    for baud in (1200, 2400, 4800, 9600):
        fit = _cells(gaps, HZ / baud, 1, 7)
        if not fit:
            continue
        lengths, period = fit
        line = "".join("0" + "1"*(n-1) for n in lengths) + "0"
        for packet in line.split("01111110")[1:-1]:
            if "111111" in packet:
                continue
            bits = packet.replace("111110", "11111")
            if len(bits) % 8 or len(bits) < 17 * 8:
                continue
            data = bytes(int(bits[j:j+8][::-1], 2) for j in range(0, len(bits), 8))
            # At least two 7-byte shifted address fields. The first cannot
            # terminate the address list. Additional digipeaters are allowed.
            addresses = data[:6] + data[7:13]
            if data[6] & 1 or any(b & 1 or not 32 <= (b >> 1) <= 126 for b in addresses):
                continue
            residue = 0xFFFF
            for bit in bits:
                feedback = (residue ^ int(bit)) & 1
                residue = (residue >> 1) ^ (0x8408 if feedback else 0)
            if residue == 0xF0B8:
                yield "ax25", (f"NRZI HDLC flags at {HZ/period:.0f} bit/s, shifted "
                               f"AX.25 addresses and a valid FCS over {len(data)-2} bytes.")
                return


def _hp_ir(w):
    rises, falls = w.edges(level=1), w.edges(level=0)
    if len(rises) < 15 * 6 or len(rises) != len(falls):
        return
    period = HZ / 32768
    if not all(_near(b - a, period / 2, 0.10) for a, b in zip(rises, falls)):
        return
    # Six to eight carrier pulses form one burst. Its leading edge marks
    # the beginning of an occupied half-bit slot.
    starts, carrier = [rises[0]], []
    count = 1
    for e, d in zip(rises[1:], _diff(rises)):
        if _near(d, period):
            count += 1
            carrier.append(d)
        elif 6 <= count <= 8 and d > 5 * period:
            starts.append(e)
            count = 1
        else:
            return
    if not 6 <= count <= 8 or len(starts) % 15:
        return
    half = 14 * sum(carrier) / len(carrier)
    for i in range(0, len(starts), 15):
        slots = [(t - starts[i]) / half for t in starts[i:i+15]]
        if any(abs(s - round(s)) > 0.15 for s in slots):
            return
        occupied = [round(s) for s in slots]
        if occupied[:3] != [0, 1, 2] or (i and starts[i] - starts[i-15] < 29.8 * half):
            return
        data = []
        for j, s in enumerate(occupied[3:]):
            if s not in (3+2*j, 4+2*j):
                return
            data.append(s & 1)
        for group in [(11, 6, 5, 4, 3), (10, 7, 6, 5, 2, 1),
                      (9, 7, 6, 4, 2, 0), (8, 7, 3, 1, 0)]:
            if sum(data[11-n] for n in group) % 2:
                return
    yield "hp_ir", (f"{len(starts)//15} IR character(s) with triple start bursts, "
                    f"{14*HZ/half/1000:.2f} kHz carrier and all four parity checks.")


def _flux(counts):
    """A one represents a magnetic reversal. Fill the cells between them."""
    return "1" + "".join("0"*(n-1) + "1" for n in counts)


def _disk_ii(bits):
    # Apple 16-sector format uses 10-cell sync words followed by the
    # D5 AA AD sector data prologue and 342 differentially encoded symbols.
    sync = "1111111100" * 3 + f"{0xD5AAAD:024b}"
    i = bits.find(sync)
    if i < 0:
        return
    i += len(sync)
    data = bits[i:i + 346 * 8]
    if len(data) != 346 * 8 or int(data[-24:], 2) != 0xDEAAEB:
        return
    codes = bytes.fromhex(
        "96 97 9A 9B 9D 9E 9F A6 A7 AB AC AD AE AF B2 B3 "
        "B4 B5 B6 B7 B9 BA BB BC BD BE BF CB CD CE CF D3 "
        "D6 D7 D9 DA DB DC DD DE DF E5 E6 E7 E9 EA EB EC "
        "ED EE EF F2 F3 F4 F5 F6 F7 F9 FA FB FC FD FE FF")
    checksum = 0
    for j in range(343):
        v = codes.find(int(data[8*j:8*j+8], 2))
        if v < 0:
            return
        checksum ^= v
    if checksum == 0:
        yield "disk_ii", ("10-cell self-sync, D5 AA AD data mark, 343 valid 6-and-2 "
                          "symbols, matching XOR checksum and DE AA EB trailer.")


def _c1541(bits, period):
    # At least four sync bytes precede the header block.
    sync = "1" * 32 + "0"
    i = bits.find(sync)
    if i < 0:
        return
    i += len(sync) - 1
    if len(bits) - i < 80:
        return
    gcr = [10, 11, 18, 19, 14, 15, 22, 23, 9, 25, 26, 27, 13, 29, 30, 21]
    nibbles = []
    for j in range(i, i+80, 5):
        v = int(bits[j:j+5], 2)
        if v not in gcr:
            return
        nibbles.append(gcr.index(v))
    head = [hi*16 + lo for hi, lo in zip(nibbles[::2], nibbles[1::2])]
    marker, check, sector, track, id2, id1, pad1, pad2 = head
    if (marker, pad1, pad2) != (8, 15, 15) or check != sector ^ track ^ id2 ^ id1:
        return
    zone = sum(track > last for last in (17, 24, 30))
    if (1 <= track <= 42 and sector < (21, 19, 18, 17)[zone]
            and _near(period, (162.5, 175, 187.5, 200)[zone], 0.03)):
        yield "c1541", (f"GCR 4-to-5 header for track {track} sector {sector}, "
                        f"matching XOR check and {period * 1e6 / HZ:.2f} µs density zone.")


def _id_field(bits, mfm):
    # Missing clocks distinguish an address mark from ordinary payload.
    if mfm:
        prefix = "10" * 8 + f"{0x4489:016b}" * 3
        initial = b"\xa1" * 3
        previous = 1
    else:
        prefix = "10" * 8 + f"{0xF57E:016b}"
        initial = b"\xfe"
        previous = 0
    start = bits.find(prefix)
    if start < 0:
        return
    start += len(prefix)
    need = 16 * (7 if mfm else 6)
    # The final zero in an FM field need not have a following reversal.
    field = (bits[start:start+need] + "0")[:need]
    if len(field) != need:
        return
    for clock, bit in zip(field[::2], field[1::2]):
        want = not mfm or (not previous and bit == "0")
        if (clock == "1") != want:
            return
        previous = int(bit)
    frame = initial + bytes(int(field[j+1:j+16:2], 2) for j in range(0, need, 16))
    if frame[-7] == 0xFE and crc_hqx(frame, 0xFFFF) == 0:
        kind = "Three missing-clock A1 marks" if mfm else "Missing-clock C7/FE mark"
        yield ("mfm" if mfm else "fm"), (f"{kind} and a valid sector ID CRC-16, "
                                        f"cylinder {frame[-6]} head {frame[-5]} sector {frame[-4]}.")


def _magnetic(w, gaps):
    # Disk II, 1541 and FM traces are flux polarity. The MFM read channel
    # supplies a short positive pulse per reversal, so only rises set phase.
    if min(gaps) > 140:
        fit = _cells(gaps, 200, 1, 3)
        if fit:
            bits = _flux(fit[0])
            yield from _disk_ii(bits)
            yield from _id_field(bits, False)
        if len(gaps) >= 32:
            estimate = median(gaps[:31])
            fit = _cells(gaps, estimate, 1, 3)
            if fit:
                yield from _c1541(_flux(fit[0]), fit[1])
    else:
        fit = _cells(_diff(w.edges(level=1)), 50, 2, 4, tolerance=0.1, jitter=0.20)
        highs = w.runs(level=1)
        if fit and highs and max(highs) < fit[1]:
            yield from _id_field(_flux(fit[0]), True)


def scan(w):
    """Yield independently supported profile names and measured evidence."""
    if w.n in (9, 13):
        yield from _columns(w)
        return
    if w.n != 1:
        return
    ticks = w.edges()
    gaps = _diff(ticks)
    if len(gaps) < 2:
        return
    shortest = min(gaps)
    if shortest > HZ / 200:
        yield from _slow(w, ticks, gaps)
    if 9000 < shortest < 25000:
        yield from _fsk(gaps)
        yield from _cassette(w, gaps)
    if len(gaps) >= 575:
        yield from _pager(w, ticks, gaps)
    if 4000 < shortest < 50_000:
        yield from _ax25(gaps)
    if 650 < shortest < 850:
        yield from _hp_ir(w)
    if shortest < 500 and len(gaps) > 30:
        yield from _magnetic(w, gaps)
