"""Independent 10BASE-T receiver: differential samples in, frames out.

Written from IEEE 802.3 clause 7 (Manchester), clause 14 (TP_IDL) and clause
3 (frame format). It imports nothing from the firmware or its generator, and
the FCS is checked with zlib. Time is in picoseconds.
"""
import struct
import zlib

HALF_BIT_PS = 50_000


class DecodeError(ValueError):
    pass


def decode(changes, tolerance_ps=5_000):
    """Decode one burst.

    `changes` is [(time_ps, td_p, td_n), ...], one entry per change of the
    pair, starting at the idle-to-active change and ending at the return to
    idle (both lines equal). Returns (octets from the destination address to
    the FCS, worst edge error in ps).
    """
    if len(changes) < 3 or changes[-1][1] != changes[-1][2]:
        raise DecodeError("burst does not return to idle")
    for time, pos, neg in changes[:-1]:
        if pos == neg:
            raise DecodeError(f"no differential voltage at {time} ps")

    start = changes[0][0]
    worst, halves = 0, []
    for index, (time, pos, _) in enumerate(changes[:-1]):
        ideal = round((time - start) / HALF_BIT_PS) * HALF_BIT_PS
        worst = max(worst, abs(time - start - ideal))
        count = round((changes[index + 1][0] - time) / HALF_BIT_PS)
        last = index == len(changes) - 2
        if count < 1 or (count > 2 and not last):
            raise DecodeError(f"{count} half-bits without a transition at {time} ps")
        halves += [pos] * count
    if worst > tolerance_ps:
        raise DecodeError(f"edge {worst} ps from its ideal position")

    # TP_IDL: positive for at least 250 ns after the last bit.
    idle = 0
    while halves and halves[-1] == 1:
        halves.pop()
        idle += 1
    if (len(halves) % 2) == 1:      # the last bit was a 1: low, then high
        halves.append(1)
        idle -= 1
    if idle * HALF_BIT_PS < 250_000:
        raise DecodeError(f"TP_IDL is only {idle * 50} ns")

    bits = []
    for first, second in zip(halves[::2], halves[1::2]):
        if first == second:
            raise DecodeError("bit without a mid-bit transition")
        bits.append(second)
    if len(bits) % 8:
        raise DecodeError(f"{len(bits)} bits is not a whole number of octets")
    octets = bytes(sum(bits[i + j] << j for j in range(8)) for i in range(0, len(bits), 8))
    if octets[:8] != b"\x55" * 7 + b"\xd5":
        raise DecodeError(f"bad preamble {octets[:8].hex()}")
    octets = octets[8:]
    if len(octets) < 64:
        raise DecodeError(f"runt frame of {len(octets)} octets")
    if struct.unpack("<I", octets[-4:])[0] != zlib.crc32(octets[:-4]):
        raise DecodeError("bad FCS")
    return octets, worst


def udp_payload(octets):
    """Check the IPv4 header and return (destination port, payload)."""
    if octets[12:14] != b"\x08\x00" or octets[14] != 0x45:
        raise DecodeError("not IPv4")
    total = sum(struct.unpack("!10H", octets[14:34]))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    if total != 0xFFFF:
        raise DecodeError("bad IPv4 header checksum")
    if octets[23] != 17:
        raise DecodeError("not UDP")
    _, port, length, _ = struct.unpack("!4H", octets[34:42])
    if struct.unpack("!H", octets[16:18])[0] != 20 + length:
        raise DecodeError("IPv4 and UDP lengths disagree")
    return port, octets[42:34 + length]
