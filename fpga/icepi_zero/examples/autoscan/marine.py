"""Passive NMEA 0183 receiver for synthetic digital 8N1 observations.

RMC and MWV sentence layouts: https://gpsd.io/NMEA.html
AIS six-bit armoring and class A field offsets: https://gpsd.io/AIVDM.html
Only complete single-sentence digital records are in scope. No navigation
hardware, vessel data, radio signal or AIS transmission is involved.
"""
from datetime import date
from functools import reduce
from operator import xor
import re
from statistics import median

from .common import Wave

CLOCK = 50_000_000


def _serial(text, baud):
    t = 3
    events = [(0, 1)]
    for char in (text + "\r\n").encode("ascii"):
        for value in (0, *(char >> i & 1 for i in range(8)), 1):
            if value != events[-1][1]:
                events.append((round(CLOCK*t/baud), value))
            t += 1
    return Wave(1, tuple(events))


def fixtures():
    """Fixed synthetic sentences with precomputed checksum bytes."""
    yield "gps", _serial("$GPRMC,121314.00,A,4115.000,N,07045.000,W,5.2,090.5,180426,,,S*5F", 4800)
    yield "wind", _serial("$WIMWV,212.5,R,12.3,N,A*17", 4800)
    # Constructed type 1 test word. MMSI = 0 is deliberately a placeholder.
    # Position 41.25 N, 70.75 W, speed 5.2 kn, course 90.5°, heading 90°.
    yield "ais", _serial("!AIVDM,1,1,,A,1000000P0lJt8MPGVWd3RBlL0000,0*21", 38400)


def _recover(w):
    """Estimate the bit period from the shortest cluster and check every run."""
    if w.n != 1 or not 30 <= len(w.events) <= 821 or not w.events[0][1] or not w.events[-1][1]:
        return
    widths = w.runs()
    cutoff = 1.35*min(widths)
    tick = median(d for d in widths if d < cutoff)
    if not any(abs(tick-CLOCK/rate) <= .05*CLOCK/rate for rate in (4800, 9600, 38400)):
        return
    bits = []
    for (_, level), width in zip(w.events[1:], widths):
        count = round(width/tick)
        if not 1 <= count <= 9 or abs(width/tick-count) > .22:
            return
        bits.extend([level]*count)
    # ASCII LF has its top bit clear. The final rising edge starts the
    # last stop bit, whose trailing idle time is absent in a change log.
    bits.append(1)
    if not 120 <= len(bits) <= 820 or len(bits) % 10:
        return
    text = []
    for i in range(0, len(bits), 10):
        if bits[i] or bits[i+8:i+10] != [0, 1]:
            return
        text.append(chr(sum(b << j for j, b in enumerate(bits[i+1:i+8]))))
    sentence = "".join(text)
    if not re.fullmatch(r"[!$][A-Z]{5},[ -~]+\*[0-9a-fA-F]{2}\r\n", sentence):
        return
    raw = sentence[1:-5]
    if "*" in raw or reduce(xor, raw.encode()) != int(sentence[-4:-2], 16):
        return
    baud = round(CLOCK * (len(bits)-1) / sum(widths))
    return baud, sentence[:-5].split(",")


def _number(field):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", field):
        raise ValueError("expected unsigned decimal")
    return float(field)


def _degrees(coord, hemi, latitude):
    n, limit, signs = (2, 90, "NS") if latitude else (3, 180, "EW")
    if len(hemi) != 1 or hemi not in signs or not re.fullmatch(rf"[0-9]{{{n+2}}}(?:\.[0-9]+)?", coord):
        raise ValueError("invalid coordinate")
    minutes = float(coord[n:])
    value = int(coord[:n]) + minutes/60
    if minutes >= 60 or value > limit:
        raise ValueError("out-of-range coordinate")
    return value if hemi == signs[0] else -value


def _rmc(f):
    if len(f) not in (12, 13, 14) or f[2] != "A":
        return
    if not re.fullmatch(r"[0-9]{6}(?:\.[0-9]+)?", f[1]) or not re.fullmatch("[0-9]{6}", f[9]):
        return
    hour, minute, second = [int(f[1][i:i+2]) for i in (0, 2, 4)]
    if hour > 23 or minute > 59 or second > 59:
        return
    date(2000+int(f[9][4:]), int(f[9][2:4]), int(f[9][:2]))
    lat = _degrees(f[3], f[4], True)
    lon = _degrees(f[5], f[6], False)
    if f[8] and _number(f[8]) >= 360:
        return
    if f[10] or f[11]:
        if f[11] not in ("E", "W") or _number(f[10]) > 180:
            return
    if len(f) > 12 and f[12] not in ("A", "D", "E", "F", "M", "R", "S"):
        return
    if len(f) > 13 and f[13] not in ("S", "C", "U", "V"):
        return
    speed = f", {_number(f[7]):g} kn" if f[7] else ""
    mode = "simulated " if len(f) > 12 and f[12] == "S" else ""
    return f"{f[0][1:]} {mode}fix at {hour:02}:{minute:02}:{second:02} UTC, {lat:.5f}°, {lon:.5f}°{speed}"


def _wind(f):
    if len(f) != 6 or f[5] != "A":
        return
    angle, speed = _number(f[1]), _number(f[3])
    reference = {"R": "relative", "T": "true"}.get(f[2])
    units = {"K": "km/h", "N": "kn", "M": "m/s"}.get(f[4])
    if angle < 360 and reference and units:
        return f"{f[0][1:]} wind angle {angle:g}° {reference}, {speed:g} {units}"


def _ais(f):
    if (len(f) != 7 or f[:3] != ["!AIVDM", "1", "1"] or f[4] not in ("A", "B")
            or not re.fullmatch(r"[0-9]?", f[3]) or len(f[5]) != 28 or f[6] != "0"):
        return
    message = 0
    for c in f[5]:
        symbol = ord(c)-48
        if 48 <= symbol <= 71:
            symbol -= 8
        elif not 0 <= symbol <= 39:
            return
        message = message << 6 | symbol

    def field(start, width, signed=False):
        value = (message >> (168-start-width)) & ((1 << width)-1)
        return value-(1 << width) if signed and value >> (width-1) else value

    kind = field(0, 6)
    if kind not in (1, 2, 3) or field(8, 30) >= 1_000_000_000 or field(145, 3):
        return
    lon = field(61, 28, True)/600000
    lat = field(89, 27, True)/600000
    cog, heading = field(116, 12), field(128, 9)
    if abs(lon) > 180 or abs(lat) > 90 or cog > 3600 or 360 <= heading < 511:
        return
    course = f", course {cog/10:g}°" if cog < 3600 else ""
    return f"AIVDM channel {f[4]}, 168-bit class A type {kind} report, {lat:.5f}°, {lon:.5f}°{course}"


def scan(w):
    packet = _recover(w)
    if not packet:
        return
    baud, fields = packet
    for prefix, suffix, key, read in (("$", "RMC", "gps", _rmc), ("$", "MWV", "wind", _wind),
                                      ("!", "VDM", "ais", _ais)):
        if fields[0][0] != prefix or fields[0][3:] != suffix:
            continue
        try:
            evidence = read(fields)
        except ValueError:
            return
        if evidence:
            yield key, f"{evidence}. {baud:,} baud 8N1 with valid XOR and CR/LF."
