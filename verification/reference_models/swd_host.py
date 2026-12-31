"""Independent reactive ARM ADIv5 SWD host (probe) driver and target grader.

Written from the Arm Debug Interface v5 architecture specification (ARM IHI
0031, section B4, "SWD") and pyOCD's observable SWJ connection sequence
(`pyocd/probe/swj.py`), keeping `verification/reference_models/swd.py`
byte-for-byte untouched. Nothing here imports from `rtl/`, `firmware/`, or any
bench.

Role
----
Where `reference_models.swd.SwdTarget` acts as a target grading an SWD probe,
`SwdHostDriver` acts as an independent **probe (host)** driving `SWCLK` and
`SWDIO` against an SWD target under test (either the RTL running
`firmware/build/swd_target.hex` through `UioPads`, or `SwdTarget` itself in
simulator-free cross-check self-tests) while grading the target's pad
ownership, turnaround discipline, ACK encoding, and read-data parity.

What is driven and graded
-------------------------
* **Host-write discipline**: `SWDIO` changes only while `SWCLK == 0` and stays
  driven and stable across every host-owned `SWCLK` rising edge.
* **Connection (`SwjConnectOp`)**: `reset1_clocks` (`>= 50`) `SWCLK` cycles
  with `SWDIO = 1`, the 16-bit JTAG-to-SWD switch code (`0xE79E` LSB-first),
  `reset2_clocks` (`>= 50`) `SWCLK` cycles with `SWDIO = 1`, and `idle_clocks`
  (`>= 2`) cycles with `SWDIO = 0`. Callers may pass intentionally invalid
  counts/codes to verify that a target stays dormant on malformed handshakes.
* **In-SWD line reset (`LineResetOp`)**: `reset_clocks` (`>= 50`) `SWCLK`
  cycles with `SWDIO = 1` followed by `idle_clocks` (`>= 2`) low cycles, used
  to recover from an ADIv5 protocol error (`ACK_NONE`).
* **Transactions (`SwdTransferOp`)**:
  - 8-bit request LSB-first (`start=1, APnDP, RnW, A2, A3, parity, stop=0,
    park=1`, or `raw_request_byte` for negative-control framing/parity tests).
  - 1 host-to-target turnaround cycle (`SWDIO` released by host while `SWCLK`
    is low after `park`).
  - 3 ACK slots sampled at `SWCLK` rising edges (`OK = 1,0,0`, `WAIT = 0,1,0`,
    `FAULT = 0,0,1`, `NONE = 1,1,1` when target stays silent, else `BAD`).
  - On `ACK_OK` read: 32 data bits LSB-first + 1 even parity bit sampled at
    `SWCLK` rising edges, followed by 1 target-to-host return turnaround cycle
    with both drivers released, and even-parity verification.
  - On `ACK_OK` write: 1 target-to-host return turnaround cycle with both
    drivers released, then 32 write-data bits LSB-first + 1 even parity bit
    (inverted when `corrupt_write_parity=True`).
  - On `ACK_WAIT`: 1 return turnaround cycle; automatically retries up to
    `max_wait_retries` times (recording every attempt's ACK in `ack_history`).
  - On `ACK_FAULT`: 1 return turnaround cycle, no data phase.
  - On `ACK_NONE` / `ACK_BAD`: 1 return turnaround + 33 backoff clocks with
    `SWDIO` released (34 clocks total), then trailing low idle clocks.
* **Target pad-ownership checks** (when `target_oe` is observed):
  - `target-drove-during-host-phase`: target asserted `SWDIO` OE during reset,
    switch, idle, request, or write-data rises.
  - `target-drove-on-silent-ack`: target asserted `SWDIO` OE while returning
    `1,1,1` (`ACK_NONE` must come from passive pull-up, never active drive).
  - `target-not-driving-response`: target failed to assert `SWDIO` OE during a
    non-`NONE` ACK or read-data rise.
  - `target-held-return-turnaround`: target still drove `SWDIO` at the
    target-to-host return turnaround rising edge (after the final ACK/parity
    rise).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generator, List, Optional, Sequence, Tuple, Union

from reference_models.swd import (
    ACK_BAD,
    ACK_FAULT,
    ACK_NONE,
    ACK_OK,
    ACK_WAIT,
    IDLE_AFTER_SWITCH_MIN,
    RESET_MIN_CYCLES,
    SWITCH_CODE,
    TRAILING_IDLE_MIN,
    Violation,
    read_value_parity,
    request_parity,
)


def make_request_byte(apn_dp: int, rn_w: int, a2: int, a3: int) -> int:
    """Encode an 8-bit ADIv5 SWD request frame (LSB transmitted first)."""
    par = request_parity(apn_dp & 1, rn_w & 1, a2 & 1, a3 & 1)
    return (
        1
        | ((apn_dp & 1) << 1)
        | ((rn_w & 1) << 2)
        | ((a2 & 1) << 3)
        | ((a3 & 1) << 4)
        | (par << 5)
        | (0 << 6)
        | (1 << 7)
    )


# Canonical ADIv5 request bytes
REQ_DP_DPIDR_R = make_request_byte(0, 1, 0, 0)     # 0xA5
REQ_DP_ABORT_W = make_request_byte(0, 0, 0, 0)     # 0x81
REQ_DP_CTRL_R = make_request_byte(0, 1, 1, 0)      # 0x8D
REQ_DP_CTRL_W = make_request_byte(0, 0, 1, 0)      # 0xA9
REQ_DP_RESEND_R = make_request_byte(0, 1, 0, 1)    # 0x95
REQ_DP_SELECT_W = make_request_byte(0, 0, 0, 1)    # 0xB1
REQ_DP_RDBUFF_R = make_request_byte(0, 1, 1, 1)    # 0xBD
REQ_AP_CSW_R = make_request_byte(1, 1, 0, 0)       # 0xE1
REQ_AP_CSW_W = make_request_byte(1, 0, 0, 0)       # 0xC5
REQ_AP_TAR_R = make_request_byte(1, 1, 1, 0)       # 0xF5
REQ_AP_TAR_W = make_request_byte(1, 0, 1, 0)       # 0x8B
REQ_AP_DRW_R = make_request_byte(1, 1, 1, 1)       # 0x9F
REQ_AP_DRW_W = make_request_byte(1, 0, 1, 1)       # 0xBB


@dataclass(frozen=True)
class SwjConnectOp:
    reset1_clocks: int = RESET_MIN_CYCLES
    switch_code: int = SWITCH_CODE
    reset2_clocks: int = RESET_MIN_CYCLES
    idle_clocks: int = IDLE_AFTER_SWITCH_MIN


@dataclass(frozen=True)
class LineResetOp:
    reset_clocks: int = RESET_MIN_CYCLES
    idle_clocks: int = IDLE_AFTER_SWITCH_MIN


@dataclass(frozen=True)
class SwdTransferOp:
    apn_dp: int = 0
    rn_w: int = 1
    a2: int = 0
    a3: int = 0
    write_data: int = 0
    raw_request_byte: Optional[int] = None
    corrupt_write_parity: bool = False
    max_wait_retries: int = 0
    trailing_idle: int = TRAILING_IDLE_MIN
    label: str = ""

    @property
    def request_byte(self) -> int:
        if self.raw_request_byte is not None:
            return self.raw_request_byte & 0xFF
        return make_request_byte(self.apn_dp, self.rn_w, self.a2, self.a3)


HostOp = Union[SwjConnectOp, LineResetOp, SwdTransferOp]


@dataclass
class TransferResult:
    label: str
    request_byte: int
    rn_w: int
    ack: str
    ack_bits: Tuple[int, int, int]
    ack_history: List[str] = field(default_factory=list)
    read_data: Optional[int] = None
    read_parity_bit: Optional[int] = None
    read_parity_ok: Optional[bool] = None
    write_data_sent: Optional[int] = None
    target_drove_ack: bool = False


@dataclass
class HostReport:
    transfers: List[TransferResult] = field(default_factory=list)
    violations: List[Violation] = field(default_factory=list)
    swclk_rises: int = 0

    @property
    def ok(self) -> bool:
        return not self.violations


def _decode_ack(bits: Tuple[int, int, int]) -> str:
    if bits == (1, 0, 0):
        return ACK_OK
    if bits == (0, 1, 0):
        return ACK_WAIT
    if bits == (0, 0, 1):
        return ACK_FAULT
    if bits == (1, 1, 1):
        return ACK_NONE
    return ACK_BAD


class SwdHostDriver:
    """Coroutine-backed discrete-time SWD host driver.

    At each simulation tick `t_ns`, call:
        `swclk, swdio_drive = driver.tick(t_ns, swdio_in, target_oe=...)`
    where `swclk` is `0` or `1`, and `swdio_drive` is `0`, `1`, or `None`
    (released so the target or board pull-up controls `SWDIO`).
    """

    def __init__(
        self,
        ops: Sequence[HostOp],
        *,
        half_period_ns: float = 1600.0,
    ) -> None:
        if half_period_ns <= 0.0:
            raise ValueError(f"half_period_ns must be > 0, got {half_period_ns}")
        self.ops = list(ops)
        self.half_period_ns = float(half_period_ns)
        self.report = HostReport()
        self.done = False
        self._swclk = 0
        self._swdio: Optional[int] = 0
        self._last_in = 1
        self._last_target_oe: Optional[bool] = None
        self._now_ns = 0.0
        self._gen: Optional[Generator[None, None, None]] = self._run()

    def _v(self, kind: str, detail: str) -> None:
        self.report.violations.append(Violation(self._now_ns, kind, detail))

    def _hold(self, duration_ns: float) -> Generator[None, None, None]:
        start = self._now_ns
        while self._now_ns - start < duration_ns - 1e-9:
            yield

    def _clock_host_bit(self, bit: int, *, phase: str) -> Generator[None, None, None]:
        self._swclk = 0
        self._swdio = bit & 1
        yield from self._hold(self.half_period_ns)
        if self._last_target_oe:
            self._v(
                "target-drove-during-host-phase",
                f"target drove SWDIO before {phase} rising edge",
            )
        self._swclk = 1
        self.report.swclk_rises += 1
        yield  # sample right after rise settles
        if self._last_target_oe:
            self._v(
                "target-drove-during-host-phase",
                f"target drove SWDIO during {phase} high phase",
            )
        yield from self._hold(self.half_period_ns)
        self._swclk = 0

    def _clock_turnaround(self, *, kind: str, check_released_at_rise: bool) -> Generator[None, None, None]:
        self._swclk = 0
        self._swdio = None
        yield from self._hold(self.half_period_ns)
        oe_at_rise = self._last_target_oe
        if check_released_at_rise and oe_at_rise:
            self._v(
                "target-held-return-turnaround",
                f"target still drove SWDIO at {kind} rising edge",
            )
        self._swclk = 1
        self.report.swclk_rises += 1
        yield from self._hold(self.half_period_ns)
        self._swclk = 0

    def _clock_target_sample(self) -> Generator[None, None, Tuple[int, Optional[bool]]]:
        """Clock one target-owned response slot; sample SWDIO in the low phase
        just before the rising edge (matching IHI 0031 B4.3.1 so zero-delay
        targets that advance on the rising edge and RTL targets that advance
        shortly after the rising edge both read identically)."""
        self._swclk = 0
        self._swdio = None
        yield from self._hold(self.half_period_ns)
        bit = self._last_in
        oe = self._last_target_oe
        self._swclk = 1
        self.report.swclk_rises += 1
        yield from self._hold(self.half_period_ns)
        self._swclk = 0
        return bit, oe

    def _run_connect(self, op: SwjConnectOp) -> Generator[None, None, None]:
        for _ in range(op.reset1_clocks):
            yield from self._clock_host_bit(1, phase="reset1")
        for i in range(16):
            yield from self._clock_host_bit((op.switch_code >> i) & 1, phase="switch")
        for _ in range(op.reset2_clocks):
            yield from self._clock_host_bit(1, phase="reset2")
        for _ in range(op.idle_clocks):
            yield from self._clock_host_bit(0, phase="idle")

    def _run_line_reset(self, op: LineResetOp) -> Generator[None, None, None]:
        for _ in range(op.reset_clocks):
            yield from self._clock_host_bit(1, phase="line-reset")
        for _ in range(op.idle_clocks):
            yield from self._clock_host_bit(0, phase="idle")

    def _run_transfer(self, op: SwdTransferOp) -> Generator[None, None, None]:
        req_byte = op.request_byte
        rn_w = (req_byte >> 2) & 1
        ack_history: List[str] = []
        attempt = 0

        while True:
            attempt += 1
            for i in range(8):
                yield from self._clock_host_bit((req_byte >> i) & 1, phase="request")

            # Host -> target turnaround: target takes SWDIO on/after this rise
            yield from self._clock_turnaround(kind="host-to-target turnaround", check_released_at_rise=False)

            ack_list: List[int] = []
            oe_list: List[Optional[bool]] = []
            for _ in range(3):
                b, oe = yield from self._clock_target_sample()
                ack_list.append(b)
                oe_list.append(oe)

            ack_bits = (ack_list[0], ack_list[1], ack_list[2])
            ack = _decode_ack(ack_bits)
            ack_history.append(ack)
            any_oe = any(x is True for x in oe_list)
            all_oe = all(x is True for x in oe_list) if all(x is not None for x in oe_list) else any_oe

            if ack == ACK_NONE:
                if any_oe:
                    self._v(
                        "target-drove-on-silent-ack",
                        f"target asserted SWDIO OE during 1,1,1 ACK on {op.label or hex(req_byte)}",
                    )
                # 1 return turnaround + 33 backoff clocks with SWDIO released
                for _ in range(34):
                    yield from self._clock_turnaround(kind="ack-backoff", check_released_at_rise=True)
                for _ in range(op.trailing_idle):
                    yield from self._clock_host_bit(0, phase="trailing-idle")
                self.report.transfers.append(
                    TransferResult(
                        label=op.label,
                        request_byte=req_byte,
                        rn_w=rn_w,
                        ack=ack,
                        ack_bits=ack_bits,
                        ack_history=ack_history,
                        target_drove_ack=any_oe,
                    )
                )
                return

            if any(x is not None for x in oe_list) and not all_oe:
                self._v(
                    "target-not-driving-response",
                    f"target did not drive all 3 ACK slots ({oe_list}) for ACK={ack}",
                )

            if ack == ACK_BAD:
                for _ in range(34):
                    yield from self._clock_turnaround(kind="ack-backoff", check_released_at_rise=True)
                for _ in range(op.trailing_idle):
                    yield from self._clock_host_bit(0, phase="trailing-idle")
                self.report.transfers.append(
                    TransferResult(
                        label=op.label,
                        request_byte=req_byte,
                        rn_w=rn_w,
                        ack=ack,
                        ack_bits=ack_bits,
                        ack_history=ack_history,
                        target_drove_ack=any_oe,
                    )
                )
                return

            if ack == ACK_WAIT:
                yield from self._clock_turnaround(kind="return-turnaround", check_released_at_rise=True)
                if attempt <= op.max_wait_retries:
                    for _ in range(2):
                        yield from self._clock_host_bit(0, phase="retry-idle")
                    continue
                for _ in range(op.trailing_idle):
                    yield from self._clock_host_bit(0, phase="trailing-idle")
                self.report.transfers.append(
                    TransferResult(
                        label=op.label,
                        request_byte=req_byte,
                        rn_w=rn_w,
                        ack=ack,
                        ack_bits=ack_bits,
                        ack_history=ack_history,
                        target_drove_ack=any_oe,
                    )
                )
                return

            if ack == ACK_FAULT:
                yield from self._clock_turnaround(kind="return-turnaround", check_released_at_rise=True)
                for _ in range(op.trailing_idle):
                    yield from self._clock_host_bit(0, phase="trailing-idle")
                self.report.transfers.append(
                    TransferResult(
                        label=op.label,
                        request_byte=req_byte,
                        rn_w=rn_w,
                        ack=ack,
                        ack_bits=ack_bits,
                        ack_history=ack_history,
                        target_drove_ack=any_oe,
                    )
                )
                return

            # ACK_OK
            if rn_w == 1:
                data_bits: List[int] = []
                data_oes: List[Optional[bool]] = []
                for _ in range(32):
                    b, oe = yield from self._clock_target_sample()
                    data_bits.append(b)
                    data_oes.append(oe)
                par_bit, par_oe = yield from self._clock_target_sample()
                data_oes.append(par_oe)
                if any(x is False for x in data_oes):
                    self._v(
                        "target-not-driving-response",
                        "target released SWDIO before completing 33 read response slots",
                    )
                yield from self._clock_turnaround(kind="return-turnaround", check_released_at_rise=True)
                word = sum(b << i for i, b in enumerate(data_bits))
                par_ok = par_bit == read_value_parity(word)
                if not par_ok:
                    self._v(
                        "target-read-parity",
                        f"read word {word:#010x} had parity {par_bit}, expected {read_value_parity(word)}",
                    )
                for _ in range(op.trailing_idle):
                    yield from self._clock_host_bit(0, phase="trailing-idle")
                self.report.transfers.append(
                    TransferResult(
                        label=op.label,
                        request_byte=req_byte,
                        rn_w=rn_w,
                        ack=ack,
                        ack_bits=ack_bits,
                        ack_history=ack_history,
                        read_data=word,
                        read_parity_bit=par_bit,
                        read_parity_ok=par_ok,
                        target_drove_ack=any_oe,
                    )
                )
                return

            # ACK_OK write
            yield from self._clock_turnaround(kind="return-turnaround", check_released_at_rise=True)
            val = op.write_data & 0xFFFFFFFF
            par = read_value_parity(val)
            if op.corrupt_write_parity:
                par ^= 1
            for i in range(32):
                yield from self._clock_host_bit((val >> i) & 1, phase="write-data")
            yield from self._clock_host_bit(par, phase="write-parity")
            for _ in range(op.trailing_idle):
                yield from self._clock_host_bit(0, phase="trailing-idle")
            self.report.transfers.append(
                TransferResult(
                    label=op.label,
                    request_byte=req_byte,
                    rn_w=rn_w,
                    ack=ack,
                    ack_bits=ack_bits,
                    ack_history=ack_history,
                    write_data_sent=val,
                    target_drove_ack=any_oe,
                )
            )
            return

    def _run(self) -> Generator[None, None, None]:
        self._swclk = 0
        self._swdio = 1
        yield from self._hold(self.half_period_ns)
        for op in self.ops:
            if isinstance(op, SwjConnectOp):
                yield from self._run_connect(op)
            elif isinstance(op, LineResetOp):
                yield from self._run_line_reset(op)
            elif isinstance(op, SwdTransferOp):
                yield from self._run_transfer(op)
            else:
                raise TypeError(f"unsupported op {op!r}")
        self._swclk = 0
        self._swdio = 0
        self.done = True

    def tick(
        self,
        t_ns: float,
        swdio_in: int,
        *,
        target_oe: Optional[bool] = None,
    ) -> Tuple[int, Optional[int]]:
        self._now_ns = float(t_ns)
        self._last_in = int(swdio_in) & 1
        self._last_target_oe = target_oe
        if self._gen is not None and not self.done:
            try:
                next(self._gen)
            except StopIteration:
                self.done = True
                self._gen = None
        return self._swclk, self._swdio
