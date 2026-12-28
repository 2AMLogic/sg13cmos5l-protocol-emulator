"""Independent Low-Speed USB 1.1 reference model (DR 0015 P1 + P2 evidence).

Written strictly from the USB 1.1 specification (Chapters 7 and 8) with zero
imports from `rtl/`, `src/`, `firmware/`, or any cocotb bench:

- **Differential signaling (USB 1.1 section 7.1.7.1, Low-Speed)**:
  `J`   = `(D+ = 0, D- = 1)` (idle state / differential 1)
  `K`   = `(D+ = 1, D- = 0)` (differential 0)
  `SE0` = `(D+ = 0, D- = 0)` (Single-Ended Zero, used in EOP)
  `SE1` = `(D+ = 1, D- = 1)` (illegal Single-Ended One; zero occurrences allowed)
- **Data rate & bit timing (USB 1.1 section 7.1.11, Low-Speed)**:
  Nominal bit rate = `1.50 Mb/s +- 1.50%` (`+-15,000 ppm`). At a 50 MHz core
  clock (`20 ns` cycle), the nominal bit period is `100/3 = 33.3333...` cycles
  (`666.6667 ns`). Both per-span bit rate and full-packet average bit rate must
  lie within `+-1.50%` of nominal.
- **SYNC, NRZI, and bit stuffing (USB 1.1 sections 7.1.8, 7.1.9, 7.1.10)**:
  Idle `J` precedes `SYNC` (`0x80` LSB-first = `0,0,0,0,0,0,0,1` -> `KJKJKJKK`).
  NRZI encodes `0` as a transition and `1` as no transition. A `0` bit is
  stuffed after every six consecutive `1` bits across the entire packet
  (beginning with `SYNC`'s final `1`, and including a trailing stuffed `0`
  before `SE0` if the final CRC bit completes six consecutive `1`s). Seven or
  more consecutive `1` bits (`>= 7` non-transitions, i.e. a single `J`/`K` span
  of `>= 8` bit times after a transition) is a bit-stuffing error.
- **Low-Speed EOP (USB 1.1 section 7.1.13.2, Table 7-2)**:
  `SE0` held for `1.25 .. 2.50` nominal bit times (nominal `2` bit times),
  immediately followed by `J` held for `>= 1.0` bit time.
- **Packet format & two independent CRC implementations (USB 1.1 section 8.3)**:
  * `PID` 4-bit complement check: `pid[7:4] == (~pid[3:0] & 0xF)`.
  * `CRC-5/USB` on Token packets (`OUT`, `IN`, `SOF`, `SETUP`): checked both by
    computing the normal MSB-first `x^5 + x^2 + 1` generator (`init = 0x1F`,
    reflected/inverted readout) over the 11 address/endpoint (or frame-number)
    bits and by verifying the USB 1.1 section 8.3.5.1 constant receiver
    residual `0b01100` (`0x0C`) over all 16 bits.
  * `CRC-16/USB` on Data packets (`DATA0`, `DATA1`): checked both by computing
    the normal MSB-first `x^16 + x^15 + x^2 + 1` generator (`init = 0xFFFF`,
    reflected/inverted readout) over the destuffed payload bits and by
    verifying the USB 1.1 section 8.3.5.2 constant receiver residual `0x800D`
    (`0b1000_0000_0000_1101`) over payload + 16 wire CRC bits.
"""

from __future__ import annotations

import bisect
import random
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

#: Nominal Low-Speed USB bit period in 50 MHz clock cycles (50e6 / 1.5e6).
NOMINAL_CYCLES_PER_BIT_50MHZ: float = 50_000_000.0 / 1_500_000.0  # 33.333333...

#: USB 1.1 section 7.1.11 Low-Speed transmit data-rate tolerance (+-1.50%).
LS_TX_RATE_TOLERANCE_PCT: float = 1.50

#: Low-Speed EOP SE0 window in nominal bit times (1.25 .. 2.50 bit times; nominal 2.0).
EOP_SE0_MIN_BITS: float = 1.25
EOP_SE0_MAX_BITS: float = 2.50

#: Minimum driven/idle J duration after EOP SE0 (in bit times).
EOP_J_MIN_BITS: float = 1.00

#: Minimum idle J duration required before SYNC's J -> K start edge (in bit times).
PRE_SYNC_IDLE_MIN_BITS: float = 1.00

#: USB 1.1 SYNC byte (transmitted LSB-first: seven 0s then one 1 -> KJKJKJKK).
SYNC_BYTE: int = 0x80

#: USB 1.1 Table 8-1 PID low-nibble types and names.
PID_NAMES: Dict[int, str] = {
    0x1: "OUT",
    0x9: "IN",
    0x5: "SOF",
    0xD: "SETUP",
    0x3: "DATA0",
    0xB: "DATA1",
    0x2: "ACK",
    0xA: "NAK",
    0xE: "STALL",
}

TOKEN_PID_TYPES = frozenset({0x1, 0x9, 0x5, 0xD})
DATA_PID_TYPES = frozenset({0x3, 0xB})
HANDSHAKE_PID_TYPES = frozenset({0x2, 0xA, 0xE})

#: USB 1.1 section 8.3.5 polynomials and constant receiver residuals (normal MSB-first).
CRC5_POLY_NORM: int = 0x05
CRC5_RESIDUAL_NORM: int = 0x0C   # 0b01100

CRC16_POLY_NORM: int = 0x8005
CRC16_RESIDUAL_NORM: int = 0x800D  # 0b1000_0000_0000_1101


# ---------------------------------------------------------------------------
# Differential bus state helpers
# ---------------------------------------------------------------------------
def classify_ls_state(d_plus: int, d_minus: int) -> str:
    """Classify `(d_plus, d_minus)` under Low-Speed USB 1.1 section 7.1.7.1."""
    dp = int(bool(d_plus))
    dm = int(bool(d_minus))
    if dp == 0 and dm == 1:
        return "J"
    if dp == 1 and dm == 0:
        return "K"
    if dp == 0 and dm == 0:
        return "SE0"
    return "SE1"


def state_to_pins(state: str) -> Tuple[int, int]:
    """Return `(d_plus, d_minus)` for Low-Speed state `'J'`, `'K'`, `'SE0'`, or `'SE1'`."""
    if state == "J":
        return (0, 1)
    if state == "K":
        return (1, 0)
    if state == "SE0":
        return (0, 0)
    if state == "SE1":
        return (1, 1)
    raise ValueError(f"unknown USB bus state {state!r}")


def make_pid(pid_type: int) -> int:
    """Construct an 8-bit USB PID byte `{ ~pid_type[3:0], pid_type[3:0] }`."""
    low = pid_type & 0x0F
    return low | ((~low & 0x0F) << 4)


def pid_complement_ok(pid_byte: int) -> bool:
    """True iff `pid_byte[7:4] == ~pid_byte[3:0]`."""
    return ((pid_byte ^ (pid_byte >> 4)) & 0x0F) == 0x0F


# ---------------------------------------------------------------------------
# Independent CRC-5/USB and CRC-16/USB (normal MSB-first orientation)
# ---------------------------------------------------------------------------
def _normal_crc_reg(width: int, poly_norm: int, bits: Iterable[int]) -> int:
    """Run the textbook normal MSB-first USB CRC shift register (all-ones init)."""
    mask = (1 << width) - 1
    reg = mask
    top_shift = width - 1
    for b in bits:
        fb = ((reg >> top_shift) & 1) ^ (b & 1)
        reg = ((reg << 1) & mask) ^ (poly_norm if fb else 0)
    return reg


def usb_crc5_bits(bits_11: Sequence[int]) -> List[int]:
    """Return the 5 transmitted CRC-5/USB wire bits (in transmission order) for 11 data bits."""
    if len(bits_11) != 11:
        raise ValueError(f"CRC-5/USB expects 11 token bits, got {len(bits_11)}")
    reg = _normal_crc_reg(5, CRC5_POLY_NORM, bits_11)
    # Transmitted MSB of normal register first, inverted: tx[k] = ~reg[4 - k].
    return [((~reg) >> (4 - k)) & 1 for k in range(5)]


def usb_crc5_int(bits_11: Sequence[int]) -> int:
    """Return the 5-bit integer packed LSB-first from the transmitted CRC-5 wire bits."""
    wbits = usb_crc5_bits(bits_11)
    return sum(b << i for i, b in enumerate(wbits))


def usb_crc5_residual_ok(bits_16: Sequence[int]) -> bool:
    """USB 1.1 section 8.3.5.1 receiver check: normal register ends at 0b01100 (0x0C)."""
    return len(bits_16) == 16 and _normal_crc_reg(5, CRC5_POLY_NORM, bits_16) == CRC5_RESIDUAL_NORM


def usb_crc16_bits(payload_bits: Sequence[int]) -> List[int]:
    """Return the 16 transmitted CRC-16/USB wire bits (in transmission order)."""
    reg = _normal_crc_reg(16, CRC16_POLY_NORM, payload_bits)
    # Transmitted MSB of normal register first, inverted: tx[k] = ~reg[15 - k].
    return [((~reg) >> (15 - k)) & 1 for k in range(16)]


def usb_crc16_int(payload: bytes) -> int:
    """Return the 16-bit integer (low byte transmitted first, LSB-first) for `payload`."""
    pbits = [(byte >> i) & 1 for byte in payload for i in range(8)]
    wbits = usb_crc16_bits(pbits)
    return sum(b << i for i, b in enumerate(wbits))


def usb_crc16_residual_ok(bits_with_crc: Sequence[int]) -> bool:
    """USB 1.1 section 8.3.5.2 receiver check: normal register ends at 0x800D."""
    return len(bits_with_crc) >= 16 and (
        _normal_crc_reg(16, CRC16_POLY_NORM, bits_with_crc) == CRC16_RESIDUAL_NORM
    )


# ---------------------------------------------------------------------------
# Independent bit stuffing / destuffing and NRZI coding
# ---------------------------------------------------------------------------
def usb_stuff_bits(bits: Sequence[int]) -> Tuple[List[int], List[int]]:
    """Insert a `0` after every 6 consecutive `1`s.

    Returns `(stuffed_bits, stuffed_indices)`.
    """
    out: List[int] = []
    stuffed_at: List[int] = []
    ones = 0
    for b in bits:
        bit = b & 1
        out.append(bit)
        if bit == 1:
            ones += 1
            if ones == 6:
                stuffed_at.append(len(out))
                out.append(0)
                ones = 0
        else:
            ones = 0
    return out, stuffed_at


def usb_destuff_bits(wire_bits: Sequence[int]) -> Tuple[List[int], List[int], Optional[str]]:
    """Remove stuffed `0` bits after every 6 consecutive `1`s.

    Returns `(destuffed_bits, stuffed_wire_indices, error_detail_or_None)`.
    """
    destuffed: List[int] = []
    stuffed_at: List[int] = []
    ones = 0
    for idx, b in enumerate(wire_bits):
        bit = b & 1
        if ones == 6:
            if bit != 0:
                return destuffed, stuffed_at, (
                    f"missing stuffed 0 after six consecutive 1s at wire bit {idx} "
                    "(>= 7 consecutive non-transitions)"
                )
            stuffed_at.append(idx)
            ones = 0
            continue
        destuffed.append(bit)
        ones = ones + 1 if bit == 1 else 0
    if ones == 6:
        return destuffed, stuffed_at, (
            "missing trailing stuffed 0 before EOP after six consecutive 1s at final CRC bit"
        )
    return destuffed, stuffed_at, None


def nrzi_encode_ls(wire_bits: Sequence[int], initial_state: str = "J") -> List[str]:
    """Encode `wire_bits` into Low-Speed `'J'`/`'K'` bus states (`0` toggles, `1` holds)."""
    if initial_state not in ("J", "K"):
        raise ValueError(f"initial_state must be 'J' or 'K', got {initial_state!r}")
    cur = initial_state
    states: List[str] = []
    for b in wire_bits:
        if (b & 1) == 0:
            cur = "K" if cur == "J" else "J"
        states.append(cur)
    return states


def nrzi_decode_ls(states: Sequence[str], initial_state: str = "J") -> List[int]:
    """Decode Low-Speed `'J'`/`'K'` bus states into NRZI wire bits (`0` on transition)."""
    prev = initial_state
    bits: List[int] = []
    for st in states:
        if st not in ("J", "K"):
            raise ValueError(f"NRZI stream contains non-differential state {st!r}")
        bits.append(1 if st == prev else 0)
        prev = st
    return bits


# ---------------------------------------------------------------------------
# Reference packet encoder (for self-tests and surgical negative controls)
# ---------------------------------------------------------------------------
def encode_token_bits(pid_byte: int, addr: int, endp: int) -> List[int]:
    """Unstuffed bits of a USB Token packet (`SYNC + PID + ADDR[6:0] + ENDP[3:0] + CRC5`)."""
    if not (0 <= addr < 128 and 0 <= endp < 16):
        raise ValueError(f"token addr={addr}, endp={endp} out of range")
    sync = [(SYNC_BYTE >> i) & 1 for i in range(8)]
    pid = [(pid_byte >> i) & 1 for i in range(8)]
    body = [(addr >> i) & 1 for i in range(7)] + [(endp >> i) & 1 for i in range(4)]
    return sync + pid + body + usb_crc5_bits(body)


def encode_data_bits(pid_byte: int, payload: bytes) -> List[int]:
    """Unstuffed bits of a USB Data packet (`SYNC + PID + payload + CRC16`)."""
    sync = [(SYNC_BYTE >> i) & 1 for i in range(8)]
    pid = [(pid_byte >> i) & 1 for i in range(8)]
    body = [(byte >> i) & 1 for byte in payload for i in range(8)]
    return sync + pid + body + usb_crc16_bits(body)


def render_ls_waveform(
    packets_unstuffed: Sequence[Sequence[int]],
    *,
    bit_period: int = 33,
    idle_bits: int = 5,
    eop_se0_cycles: Optional[int] = None,
    stuff: bool = True,
) -> List[Tuple[int, int, int]]:
    """Render one or more packets as per-cycle `(cycle, d_plus, d_minus)` samples."""
    se0_len = 2 * bit_period if eop_se0_cycles is None else eop_se0_cycles
    states: List[str] = ["J"] * (idle_bits * bit_period)
    for pkt_bits in packets_unstuffed:
        wire_bits = usb_stuff_bits(pkt_bits)[0] if stuff else list(pkt_bits)
        for st in nrzi_encode_ls(wire_bits, initial_state="J"):
            states.extend([st] * bit_period)
        states.extend(["SE0"] * se0_len)
        states.extend(["J"] * (idle_bits * bit_period))
    out: List[Tuple[int, int, int]] = []
    for cyc, st in enumerate(states):
        dp, dm = state_to_pins(st)
        out.append((cyc, dp, dm))
    return out


# ---------------------------------------------------------------------------
# Host model: a low-speed host on a modelled line (issue #913, DR 0031 s.5.3)
# ---------------------------------------------------------------------------
#: USB 2.0 Table 7-5, "Jitter Specification" for a low-speed device on a
#: directly connected host: 71 ns of edge displacement (host source 14 ns,
#: hub with the low-speed device 45 ns, remaining hubs 12 ns). The note to
#: the table makes a directly connected host meet the row by itself.
LS_EDGE_JITTER_NS: float = 71.0
# USB 2.0 s.7.1.4: receiver crossover SE0 excursions shorter than 210 ns.
LS_SE0_CROSSOVER_MAX_NS: float = 210.0

#: USB 2.0 s.7.1.11: a low-speed device's bit rate is 1.50 Mbit/s +-1.5 %.
#: Modelled here as the host's bit period against the device's 50 MHz clock.
LS_HOST_CLOCK_OFFSET_PCT: float = 1.5

#: Nominal low-speed bit period in nanoseconds.
LS_BIT_PERIOD_NS: float = 1_000.0 / 1.5  # 666.666...

#: USB 2.0 s.7.1.13.2.1: a receiver may see as little as 670 ns of EOP SE0.
LS_EOP_SE0_MIN_NS: float = 670.0

#: USB 2.0 s.7.1.4: a receiver may ignore an SE0 shorter than this at a transition.
LS_SE0_GLITCH_NS: float = 210.0


@dataclass
class LsHostPacket:
    """One packet as a host sends it, before NRZI and (optionally) stuffing.

    `bits` are the unstuffed bits in transmission order (SYNC first): use
    `encode_token_bits` or `encode_data_bits`. The remaining fields are the
    knobs a negative control turns.

    stuff:        insert the stuffed 0s (USB 2.0 s.7.1.9) when True.
    dribble_bits: held bit times added after the last bit, before the EOP
                  (s.7.1.9.1: a receiver must accept one).
    eop_se0_ns:   SE0 length of the EOP; None sends no EOP at all (the line
                  simply returns to idle J after the last bit).
    cut_wire_bits: drop the wire bit stream after this many bits (a packet
                  cut off mid-byte), then send the EOP as usual.
    glitch_after_wire_bit: `(wire index, duration ns)` -- an SE0 glitch of
                  that length starting at the transition into that wire bit
                  (the crossover).
    slip_after_wire_bit: `(wire index, delay ns)` -- move the transition
                  into that wire bit late by `delay ns` (an edge displaced
                  past the receiver's window).
    """

    bits: Sequence[int]
    stuff: bool = True
    dribble_bits: int = 0
    eop_se0_ns: Optional[float] = 2.0 * LS_BIT_PERIOD_NS
    cut_wire_bits: Optional[int] = None
    glitch_after_wire_bit: Optional[Tuple[int, float]] = None
    slip_after_wire_bit: Optional[Tuple[int, float]] = None

    def wire_bits(self) -> List[int]:
        wire = usb_stuff_bits(self.bits)[0] if self.stuff else list(self.bits)
        if self.cut_wire_bits is not None:
            wire = wire[: self.cut_wire_bits]
        return wire


@dataclass
class LsHostWaveform:
    """Piecewise-constant `(t_ns, d_plus, d_minus)` levels of a host's packets.

    `levels` starts with idle J at `t_ns = 0` and every later entry is a
    transition. `level_at(t)` is the level a sample at `t` sees.
    """

    levels: List[Tuple[float, int, int]]
    packets: List[LsHostPacket]
    bit_period_ns: float
    edge_jitter_ns: float
    packet_starts_ns: List[float]
    end_ns: float

    def level_at(self, t_ns: float) -> Tuple[int, int]:
        i = bisect.bisect_right([lv[0] for lv in self.levels], t_ns) - 1
        _, dp, dm = self.levels[max(0, i)]
        return dp, dm

    def pin_byte_at(self, t_ns: float) -> int:
        """The level as `uio_in` bits [1:0]: bit 0 = D+, bit 1 = D-."""
        dp, dm = self.level_at(t_ns)
        return (dm << 1) | dp

    def samples_every_ns(self, step_ns: float) -> List[Tuple[float, int, int]]:
        """`(t, d_plus, d_minus)` every `step_ns` to the waveform's end, with
        `t` in units of `step_ns`, for `UsbLsReceiver.decode`."""
        out = []
        n = int(self.end_ns / step_ns)
        for k in range(n + 1):
            out.append((float(k), *self.level_at(k * step_ns)))
        return out


def render_ls_host_waveform(
    packets: Sequence[LsHostPacket],
    *,
    bit_period_ns: float = LS_BIT_PERIOD_NS,
    edge_jitter_ns: float = 0.0,
    jitter_seed: int = 0,
    idle_bits: float = 3.0,
    t0_ns: float = 0.0,
) -> LsHostWaveform:
    """Render `packets` as a low-speed host's line, with edge jitter.

    The host's bit period is `bit_period_ns`: pass 666.667 * (1 +- 0.015) for
    the s.7.1.11 clock offset. Every NRZI transition after a packet's first
    is displaced from its nominal time by a uniform random amount in
    `+-edge_jitter_ns` (seeded, so a bench and its record name the same
    line); two consecutive transitions are then up to `2 * edge_jitter_ns`
    apart from their nominal spacing, the whole Table 7-5 row at
    `LS_EDGE_JITTER_NS`. The idle gap before each packet is `idle_bits`
    nominal bit times.
    """
    rng = random.Random(f"ls-host:{jitter_seed}:{len(packets)}")
    levels: List[Tuple[float, int, int]] = [(0.0, *state_to_pins("J"))]
    starts: List[float] = []
    t = t0_ns + idle_bits * bit_period_ns
    for pkt in packets:
        wire = pkt.wire_bits()
        states = nrzi_encode_ls(wire, initial_state="J")
        starts.append(t)
        prev = "J"
        for i, st in enumerate(states):
            ts = t + i * bit_period_ns
            if i:
                ts += rng.uniform(-edge_jitter_ns, edge_jitter_ns)
            if pkt.slip_after_wire_bit and pkt.slip_after_wire_bit[0] == i:
                ts += pkt.slip_after_wire_bit[1]
            if st != prev:
                levels.append((ts, *state_to_pins(st)))
            if pkt.glitch_after_wire_bit and pkt.glitch_after_wire_bit[0] == i:
                levels.append((ts, 0, 0))
                levels.append((ts + pkt.glitch_after_wire_bit[1], *state_to_pins(st)))
            prev = st
        t_end_bits = t + (len(states) + pkt.dribble_bits) * bit_period_ns
        if pkt.eop_se0_ns is None:
            levels.append((t_end_bits, *state_to_pins("J")))
            t_next = t_end_bits
        else:
            levels.append((t_end_bits, 0, 0))
            levels.append((t_end_bits + pkt.eop_se0_ns, *state_to_pins("J")))
            t_next = t_end_bits + pkt.eop_se0_ns
        t = t_next + idle_bits * bit_period_ns
    return LsHostWaveform(
        levels=levels,
        packets=list(packets),
        bit_period_ns=bit_period_ns,
        edge_jitter_ns=edge_jitter_ns,
        packet_starts_ns=starts,
        end_ns=t,
    )


def expected_ls_bytes(pkt: LsHostPacket) -> List[int]:
    """The bytes a correct receiver reports for `pkt`, in Engine 2's order
    (first received bit in bit 7): SYNC first, de-stuffed, without stuff bits.
    A packet cut mid-byte loses its partial last byte."""
    wire = pkt.wire_bits()
    destuffed, _idx, _err = usb_destuff_bits(wire)
    out = []
    for k in range(len(destuffed) // 8):
        chunk = destuffed[8 * k : 8 * k + 8]
        out.append(sum(b << (7 - j) for j, b in enumerate(chunk)))
    return out


# ---------------------------------------------------------------------------
# Reference decoder / verifier
# ---------------------------------------------------------------------------
@dataclass
class UsbViolation:
    kind: str      # "se1" | "idle" | "bit-rate" | "bit-timing" | "eop" | "stuff" | "framing" | "sync" | "pid" | "length" | "crc5" | "crc16"
    detail: str
    t: float


@dataclass
class UsbPacket:
    t_start: float
    t_eop_start: float
    t_eop_end: float
    pid: int = 0
    pid_name: str = "UNKNOWN"
    addr: Optional[int] = None
    endp: Optional[int] = None
    frame_num: Optional[int] = None
    data: Optional[bytes] = None
    crc: Optional[int] = None
    crc_ok: Optional[bool] = None
    wire_bit_count: int = 0
    destuffed_bit_count: int = 0
    stuffed_bit_indices: List[int] = field(default_factory=list)
    span_durations: List[float] = field(default_factory=list)
    bit_periods: List[float] = field(default_factory=list)
    avg_bit_period: float = 0.0
    rate_error_pct: float = 0.0
    se0_duration: float = 0.0
    post_eop_j_duration: float = 0.0


@dataclass
class UsbDecodeResult:
    packets: List[UsbPacket] = field(default_factory=list)
    violations: List[UsbViolation] = field(default_factory=list)


@dataclass
class _StateSpan:
    state: str
    t_start: float
    t_end: float

    @property
    def duration(self) -> float:
        return self.t_end - self.t_start


def _compress_spans(
    samples: Sequence[Tuple[float, int, int]],
    t_end: Optional[float] = None,
) -> List[_StateSpan]:
    """Convert timestamped `(t, d_plus, d_minus)` samples/transitions into contiguous spans."""
    if not samples:
        return []
    ordered = sorted((float(t), int(bool(dp)), int(bool(dm))) for t, dp, dm in samples)
    if t_end is None:
        if len(ordered) >= 2:
            step = ordered[-1][0] - ordered[-2][0]
            t_end = ordered[-1][0] + (step if step > 0 else 1.0)
        else:
            t_end = ordered[0][0] + 1.0
    spans: List[_StateSpan] = []
    cur_state = classify_ls_state(ordered[0][1], ordered[0][2])
    cur_start = ordered[0][0]
    for t, dp, dm in ordered[1:]:
        if t > t_end:
            break
        st = classify_ls_state(dp, dm)
        if st != cur_state and t > cur_start:
            spans.append(_StateSpan(cur_state, cur_start, t))
            cur_state = st
            cur_start = t
        elif st != cur_state and t == cur_start:
            cur_state = st
    if t_end > cur_start:
        spans.append(_StateSpan(cur_state, cur_start, float(t_end)))
    return spans


def _filter_se0_crossovers(spans: List[_StateSpan], limit: float) -> List[_StateSpan]:
    """Use the onset of a short differential crossover as its edge time."""
    filtered: List[_StateSpan] = []
    for i, span in enumerate(spans):
        if (span.state == "SE0" and span.duration < limit and 0 < i < len(spans) - 1
                and spans[i - 1].state in ("J", "K") and spans[i + 1].state in ("J", "K")):
            continue
        if filtered and filtered[-1].state == span.state:
            # A short SE0 excursion returning to the same level is no edge.
            filtered[-1] = _StateSpan(span.state, filtered[-1].t_start, span.t_end)
        elif filtered and filtered[-1].t_end < span.t_start:
            filtered.append(_StateSpan(span.state, filtered[-1].t_end, span.t_end))
        else:
            filtered.append(span)
    return filtered


class UsbLsReceiver:
    """Independent Low-Speed USB 1.1 waveform decoder and timing/protocol grader."""

    def __init__(
        self,
        nominal_bit_period: float = NOMINAL_CYCLES_PER_BIT_50MHZ,
        *,
        rate_tolerance_pct: float = LS_TX_RATE_TOLERANCE_PCT,
        max_data_payload_bytes: int = 8,
        edge_tolerance: float = 0.0,
        eop_se0_min: Optional[float] = None,
        accept_dribble: bool = False,
        se0_crossover_limit: float = 0.0,
        sample_resolution: float = 0.0,
    ):
        #: Edge displacement (in sample time units) a *receiving* device must
        #: tolerate. 0, the default, is the transmitter grader.
        self.edge_tolerance = float(edge_tolerance)
        #: Receiving-device EOP floor in sample time units (USB 2.0
        #: s.7.1.13.2.1); None keeps the transmitter's 1.25 bit times.
        self.eop_se0_min = None if eop_se0_min is None else float(eop_se0_min)
        #: Receiving-device dribble rule (s.7.1.9.1): ignore one held bit
        #: past a byte boundary before the EOP.
        self.accept_dribble = bool(accept_dribble)
        #: Receiving-device SE0 crossover limit and edge timestamp resolution
        #: in sample time units. Zero keeps the transmitter's strict grading.
        self.se0_crossover_limit = float(se0_crossover_limit)
        self.sample_resolution = float(sample_resolution)
        self.nominal_bit_period = float(nominal_bit_period)
        self.rate_tolerance_pct = float(rate_tolerance_pct)
        self.max_data_payload_bytes = int(max_data_payload_bytes)

    def _rate_err_pct(self, bit_period: float) -> float:
        if bit_period <= 0:
            return 100.0
        return ((self.nominal_bit_period / bit_period) - 1.0) * 100.0

    def _edges_fit_one_clock(self, edges: Sequence[Tuple[int, float]]) -> bool:
        """True if some `t0` and in-range period `T` put every `(k, t)` edge
        within `edge_tolerance` of `t0 + k*T`. For a fixed `T` that is a bound
        of `2 * edge_tolerance` on every pair, so intersect the pairs' ranges.
        """
        rate = self.rate_tolerance_pct / 100.0
        lo = self.nominal_bit_period / (1.0 + rate)
        hi = self.nominal_bit_period / (1.0 - rate)
        slack = 2 * self.edge_tolerance + self.sample_resolution + 1e-9
        for n, (k0, t0) in enumerate(edges):
            for k1, t1 in edges[n + 1:]:
                lo = max(lo, (t1 - t0 - slack) / (k1 - k0))
                hi = min(hi, (t1 - t0 + slack) / (k1 - k0))
        return lo <= hi

    def decode(
        self,
        samples: Sequence[Tuple[float, int, int]],
        *,
        t_end: Optional[float] = None,
    ) -> UsbDecodeResult:
        res = UsbDecodeResult()
        spans = _compress_spans(samples, t_end=t_end)
        if not spans:
            return res
        if self.se0_crossover_limit > 0:
            spans = _filter_se0_crossovers(spans, self.se0_crossover_limit + self.sample_resolution)

        # 1. Zero illegal SE1 states anywhere on the waveform.
        for sp in spans:
            if sp.state == "SE1":
                res.violations.append(
                    UsbViolation("se1", f"illegal SE1 (D+=1, D-=1) for {sp.duration:.3f} units", sp.t_start)
                )

        # 2. Walk spans to find packets: idle J -> (J/K packet body starting on K) -> SE0 -> J.
        min_bit = self.nominal_bit_period / (1.0 + self.rate_tolerance_pct / 100.0)
        i = 0
        n = len(spans)
        while i < n:
            sp = spans[i]
            if sp.state != "K":
                i += 1
                continue

            # Found start of packet (`K` out of idle). Check preceding idle J!
            prev_sp = spans[i - 1] if i > 0 else None
            if prev_sp is None or prev_sp.state != "J":
                res.violations.append(
                    UsbViolation(
                        "idle",
                        f"packet starts on K without preceding idle J (prev={prev_sp.state if prev_sp else 'none'})",
                        sp.t_start,
                    )
                )
            elif prev_sp.duration + self.sample_resolution < PRE_SYNC_IDLE_MIN_BITS * min_bit:
                res.violations.append(
                    UsbViolation(
                        "idle",
                        f"idle J before SYNC held only {prev_sp.duration / self.nominal_bit_period:.3f} bit times "
                        f"(< {PRE_SYNC_IDLE_MIN_BITS:.2f})",
                        prev_sp.t_start,
                    )
                )

            # Collect contiguous differential J/K spans until SE0 / SE1 / end.
            body_spans: List[_StateSpan] = []
            while i < n and spans[i].state in ("J", "K"):
                body_spans.append(spans[i])
                i += 1

            eop_sp = spans[i] if i < n else None
            post_sp = spans[i + 1] if (i + 1) < n else None
            self._grade_packet(body_spans, eop_sp, post_sp, res)
            if eop_sp is not None and eop_sp.state == "SE0":
                i += 1  # consume SE0; leave trailing J in place as pre-idle for any next packet
        return res

    def _grade_packet(
        self,
        body_spans: List[_StateSpan],
        eop_sp: Optional[_StateSpan],
        post_sp: Optional[_StateSpan],
        res: UsbDecodeResult,
    ) -> None:
        t_start = body_spans[0].t_start
        t_body_end = body_spans[-1].t_end
        pkt = UsbPacket(t_start=t_start, t_eop_start=t_body_end, t_eop_end=t_body_end)

        # --- EOP framing check (USB 1.1 section 7.1.13.2) ---
        if eop_sp is None or eop_sp.state != "SE0":
            res.violations.append(
                UsbViolation(
                    "eop",
                    f"packet did not terminate with SE0 EOP (ended at {eop_sp.state if eop_sp else 'EOF'})",
                    t_body_end,
                )
            )
        else:
            pkt.se0_duration = eop_sp.duration
            pkt.t_eop_end = eop_sp.t_end
            se0_bits = eop_sp.duration / self.nominal_bit_period
            se0_min_bits = (EOP_SE0_MIN_BITS if self.eop_se0_min is None
                            else self.eop_se0_min / self.nominal_bit_period)
            resolution_bits = self.sample_resolution / self.nominal_bit_period
            if not (se0_min_bits - resolution_bits <= se0_bits <= EOP_SE0_MAX_BITS + resolution_bits):
                res.violations.append(
                    UsbViolation(
                        "eop",
                        f"EOP SE0 duration {eop_sp.duration:.2f} ({se0_bits:.3f} nominal bit times) "
                        f"outside [{se0_min_bits:.2f}, {EOP_SE0_MAX_BITS:.2f}]",
                        eop_sp.t_start,
                    )
                )
            min_bit = self.nominal_bit_period / (1.0 + self.rate_tolerance_pct / 100.0)
            if post_sp is None or post_sp.state != "J":
                res.violations.append(
                    UsbViolation(
                        "eop",
                        f"EOP SE0 not followed by J (got {post_sp.state if post_sp else 'EOF'})",
                        eop_sp.t_end,
                    )
                )
            else:
                pkt.post_eop_j_duration = post_sp.duration
                if post_sp.duration + self.sample_resolution < EOP_J_MIN_BITS * min_bit:
                    res.violations.append(
                        UsbViolation(
                            "eop",
                            f"post-EOP J duration {post_sp.duration:.2f} (< 1 bit time)",
                            post_sp.t_start,
                        )
                    )

        # --- Quantize each differential span against the nominal 1.50 Mb/s clock ---
        # Because 6-ones bit stuffing bounds any valid differential run to <= 7 bit
        # times (and 7 * 0.05 < 0.5), edge-to-edge quantization against the nominal
        # receiver clock recovers the exact symbol run while grading every span and
        # the full-packet average rate against USB 1.1 section 7.1.11 (+-1.50%).
        ref_period = self.nominal_bit_period

        wire_states: List[str] = []
        for sp in body_spans:
            pkt.span_durations.append(sp.duration)
            nbits = max(1, int(round(sp.duration / ref_period)))
            per_bit = sp.duration / nbits
            pkt.bit_periods.append(per_bit)
            span_rate_err = self._rate_err_pct(per_bit)
            # Both edges of a span may each be displaced by `edge_tolerance`.
            excess = sp.duration - 2 * self.edge_tolerance, sp.duration + 2 * self.edge_tolerance
            if (self._rate_err_pct(excess[1] / nbits) > self.rate_tolerance_pct + 1e-9
                    or self._rate_err_pct(excess[0] / nbits) < -self.rate_tolerance_pct - 1e-9):
                res.violations.append(
                    UsbViolation(
                        "bit-timing",
                        f"span at {sp.t_start:.1f} ({nbits} bit(s), {per_bit:.3f}/bit) deviates "
                        f"{span_rate_err:+.2f}% from nominal (limit +-{self.rate_tolerance_pct:.2f}%)",
                        sp.t_start,
                    )
                )
            wire_states.extend([sp.state] * nbits)

        # A receiving device's edge allowance is per edge, not per span: all of
        # a packet's edges must fit one clock, or adjacent spans could each
        # spend the allowance and cancel in the packet average.
        if self.edge_tolerance > 0:
            edges = [(0, t_start)]
            count = 0
            for sp in body_spans:
                count += max(1, int(round(sp.duration / ref_period)))
                edges.append((count, sp.t_end))
            if eop_sp is None:
                edges.pop()  # the capture ended; that is not an edge
            if not self._edges_fit_one_clock(edges):
                res.violations.append(
                    UsbViolation(
                        "bit-timing",
                        f"no single bit period within +-{self.rate_tolerance_pct:.2f}% places "
                        f"every edge within +-{self.edge_tolerance:.2f} of its cell",
                        t_start,
                    )
                )

        pkt.wire_bit_count = len(wire_states)
        if pkt.wire_bit_count > 0:
            pkt.avg_bit_period = (t_body_end - t_start) / pkt.wire_bit_count
            pkt.rate_error_pct = self._rate_err_pct(pkt.avg_bit_period)
            slack = self.edge_tolerance
            count = pkt.wire_bit_count
            if (self._rate_err_pct((t_body_end - t_start + slack) / count) > self.rate_tolerance_pct + 1e-9
                    or self._rate_err_pct((t_body_end - t_start - slack) / count)
                    < -self.rate_tolerance_pct - 1e-9):
                res.violations.append(
                    UsbViolation(
                        "bit-rate",
                        f"packet bit rate error {pkt.rate_error_pct:+.2f}% "
                        f"(avg period {pkt.avg_bit_period:.3f} vs nominal {self.nominal_bit_period:.3f}) "
                        f"exceeds +-{self.rate_tolerance_pct:.2f}%",
                        t_start,
                    )
                )

        # --- Independent NRZI decoding and 6-ones bit-destuffing ---
        wire_bits = nrzi_decode_ls(wire_states, initial_state="J")
        destuffed, stuffed_idx, stuff_err = usb_destuff_bits(wire_bits)
        # A held bit (a 1) is dribble only if the packet without it is whole
        # bytes; a trailing transition is a 0 and stays in the packet.
        if self.accept_dribble and wire_bits and wire_bits[-1] == 1:
            held = usb_destuff_bits(wire_bits[:-1])
            if held[2] is None and len(held[0]) % 8 == 0:
                destuffed, stuffed_idx, stuff_err = held
        pkt.stuffed_bit_indices = stuffed_idx
        pkt.destuffed_bit_count = len(destuffed)
        if stuff_err is not None:
            res.violations.append(UsbViolation("stuff", stuff_err, t_start))
            res.packets.append(pkt)
            return

        if len(destuffed) < 16 or (len(destuffed) % 8) != 0:
            res.violations.append(
                UsbViolation(
                    "framing",
                    f"destuffed packet length {len(destuffed)} bits is not a byte multiple >= 16",
                    t_start,
                )
            )
            res.packets.append(pkt)
            return

        n_bytes = len(destuffed) // 8
        raw_bytes = [
            sum(destuffed[8 * m + k] << k for k in range(8))
            for m in range(n_bytes)
        ]

        # --- SYNC check (0x80 LSB-first = 0,0,0,0,0,0,0,1) ---
        if raw_bytes[0] != SYNC_BYTE:
            res.violations.append(
                UsbViolation(
                    "sync",
                    f"SYNC byte 0x{raw_bytes[0]:02X} != expected 0x{SYNC_BYTE:02X}",
                    t_start,
                )
            )

        # --- PID 4-bit complement check ---
        pid = raw_bytes[1]
        pkt.pid = pid
        pid_type = pid & 0x0F
        pkt.pid_name = PID_NAMES.get(pid_type, "UNKNOWN")
        if not pid_complement_ok(pid):
            res.violations.append(
                UsbViolation(
                    "pid",
                    f"PID 0x{pid:02X} fails 4-bit complement check "
                    f"(high nibble 0x{pid >> 4:X} != ~0x{pid_type:X} = 0x{(~pid_type) & 0xF:X})",
                    t_start,
                )
            )
            res.packets.append(pkt)
            return

        if pid_type not in PID_NAMES:
            res.violations.append(
                UsbViolation("pid", f"unknown/reserved USB 1.1 PID type 0x{pid_type:X}", t_start)
            )
            res.packets.append(pkt)
            return

        # --- Packet-type-specific field & CRC checks ---
        if pid_type in TOKEN_PID_TYPES:
            if n_bytes != 4:
                res.violations.append(
                    UsbViolation(
                        "length",
                        f"Token packet {pkt.pid_name} has {n_bytes} bytes, expected 4",
                        t_start,
                    )
                )
                res.packets.append(pkt)
                return
            tok_bits_11 = destuffed[16:27]
            crc_bits_5 = destuffed[27:32]
            pkt.crc = sum(crc_bits_5[k] << k for k in range(5))
            if pid_type == 0x5:  # SOF
                pkt.frame_num = sum(tok_bits_11[k] << k for k in range(11))
            else:
                pkt.addr = sum(tok_bits_11[k] << k for k in range(7))
                pkt.endp = sum(tok_bits_11[7 + k] << k for k in range(4))
            want_crc5 = usb_crc5_int(tok_bits_11)
            resid_ok = usb_crc5_residual_ok(tok_bits_11 + crc_bits_5)
            pkt.crc_ok = (pkt.crc == want_crc5) and resid_ok
            if not pkt.crc_ok:
                res.violations.append(
                    UsbViolation(
                        "crc5",
                        f"Token CRC-5 mismatch: got 0x{pkt.crc:02X}, expected 0x{want_crc5:02X} "
                        f"(residual_ok={resid_ok})",
                        t_start,
                    )
                )
        elif pid_type in DATA_PID_TYPES:
            if n_bytes < 4:
                res.violations.append(
                    UsbViolation(
                        "length",
                        f"Data packet {pkt.pid_name} has {n_bytes} bytes, need >= 4 (SYNC+PID+CRC16)",
                        t_start,
                    )
                )
                res.packets.append(pkt)
                return
            payload_bytes = bytes(raw_bytes[2:-2])
            pkt.data = payload_bytes
            if len(payload_bytes) > self.max_data_payload_bytes:
                res.violations.append(
                    UsbViolation(
                        "length",
                        f"Low-Speed {pkt.pid_name} payload has {len(payload_bytes)} bytes "
                        f"(> {self.max_data_payload_bytes}-byte Low-Speed limit)",
                        t_start,
                    )
                )
            pkt.crc = raw_bytes[-2] | (raw_bytes[-1] << 8)
            payload_and_crc_bits = destuffed[16:]
            want_crc16 = usb_crc16_int(payload_bytes)
            resid_ok = usb_crc16_residual_ok(payload_and_crc_bits)
            pkt.crc_ok = (pkt.crc == want_crc16) and resid_ok
            if not pkt.crc_ok:
                res.violations.append(
                    UsbViolation(
                        "crc16",
                        f"{pkt.pid_name} CRC-16 mismatch: got 0x{pkt.crc:04X}, "
                        f"expected 0x{want_crc16:04X} (residual_ok={resid_ok})",
                        t_start,
                    )
                )
        elif pid_type in HANDSHAKE_PID_TYPES:
            if n_bytes != 2:
                res.violations.append(
                    UsbViolation(
                        "length",
                        f"Handshake packet {pkt.pid_name} has {n_bytes} bytes, expected 2",
                        t_start,
                    )
                )

        res.packets.append(pkt)
