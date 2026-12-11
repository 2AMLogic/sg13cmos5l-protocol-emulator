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


class UsbLsReceiver:
    """Independent Low-Speed USB 1.1 waveform decoder and timing/protocol grader."""

    def __init__(
        self,
        nominal_bit_period: float = NOMINAL_CYCLES_PER_BIT_50MHZ,
        *,
        rate_tolerance_pct: float = LS_TX_RATE_TOLERANCE_PCT,
        max_data_payload_bytes: int = 8,
    ):
        self.nominal_bit_period = float(nominal_bit_period)
        self.rate_tolerance_pct = float(rate_tolerance_pct)
        self.max_data_payload_bytes = int(max_data_payload_bytes)

    def _rate_err_pct(self, bit_period: float) -> float:
        if bit_period <= 0:
            return 100.0
        return ((self.nominal_bit_period / bit_period) - 1.0) * 100.0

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
            elif prev_sp.duration < PRE_SYNC_IDLE_MIN_BITS * min_bit:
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
            if not (EOP_SE0_MIN_BITS <= se0_bits <= EOP_SE0_MAX_BITS):
                res.violations.append(
                    UsbViolation(
                        "eop",
                        f"EOP SE0 duration {eop_sp.duration:.2f} ({se0_bits:.3f} nominal bit times) "
                        f"outside [{EOP_SE0_MIN_BITS:.2f}, {EOP_SE0_MAX_BITS:.2f}]",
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
                if post_sp.duration < EOP_J_MIN_BITS * min_bit:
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
            if abs(span_rate_err) > self.rate_tolerance_pct:
                res.violations.append(
                    UsbViolation(
                        "bit-timing",
                        f"span at {sp.t_start:.1f} ({nbits} bit(s), {per_bit:.3f}/bit) deviates "
                        f"{span_rate_err:+.2f}% from nominal (limit +-{self.rate_tolerance_pct:.2f}%)",
                        sp.t_start,
                    )
                )
            wire_states.extend([sp.state] * nbits)

        pkt.wire_bit_count = len(wire_states)
        if pkt.wire_bit_count > 0:
            pkt.avg_bit_period = (t_body_end - t_start) / pkt.wire_bit_count
            pkt.rate_error_pct = self._rate_err_pct(pkt.avg_bit_period)
            if abs(pkt.rate_error_pct) > self.rate_tolerance_pct:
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
