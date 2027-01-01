#!/usr/bin/env python3
"""Board A seeded random protocol hopper, flash packager, live/sim orchestrator,
and independent reference-model truth-log verifier (Issue #887, Epic #863 Phase 1).

Key invariants:
  - `src/` and `rtl/` are 100% unmodified (`tt_um_2amlogic_protocol_emulator`).
  - Uses explicit 64-bit SplitMix64 (`splitmix64-v1`) so any `(seed, config)`
    reproduces identical protocol/silence/noise choices and switch intervals
    across platforms, while distinct seeds diverge.
  - Supports BOTH on-chip self-reload via `#866`'s `firmware/asm/supervisor.asm`
    from SPI flash (`reload_mode = "supervisor"`, packing `supervisor.hex`,
    `board_a_director.hex`, `uart_sender.hex`, `can_sender.hex`, and
    `board_a_noise.hex` via `mkflash.py`) AND laptop USB-UART reload via
    `host_bridge.v` (`reload_mode = "host-bridge"`).
  - Board B's FPGA wrapper remains permanently in ONE fixed, protocol-blind
    one-way lane configuration (`BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT = 0x08`)
    and is never told when or to what protocol Board A switches.
  - Board A pulses its dedicated switch-marker output (`uo_out_pad[3]`, Header
    Pin 23) once per switch via `CMD_PULSE_MARKER` (`0x05`); that pin connects
    ONLY to the logic analyzer and never to Board B.
"""

from __future__ import annotations

import hashlib
import json
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import contextmanager, suppress
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
from uuid import uuid4

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent

if str(REPO_ROOT / "verification") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "verification"))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import mkflash  # noqa: E402
from reference_models.can_2a import IFS_BITS, CanReceiver, encode_frame as encode_can_frame  # noqa: E402
from reference_models.uart import UartDecoder, UartFrameError  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

PRNG_NAME = "splitmix64-v1"
TRUTH_LOG_SCHEMA = "board-a-truth-log/v1"
TRACE_TIME_TOLERANCE_NS = 20  # one 50 MHz analyzer sample
LIVE_MARKER_TOLERANCE_NS = 5_000_000  # host/USB dispatch jitter

CLK_PERIOD_NS = 20.0
UART_BAUD = 1_000_000
UART_BIT_NS = 1_000.0  # 50 cycles * 20 ns
UART_XOR_MASK = 0x5A
CAN_BIT_NS = 8_000.0  # 400 cycles * 20 ns (125 kbit/s)
# uart_sender's first IN is at the end of STOP, then 199 more every 5 clocks.
# The physical B lane passes through two flip-flops before that last IN.
UART_REPLY_DEADLINE_NS = 10 * UART_BIT_NS + (199 * 5 - 2) * CLK_PERIOD_NS
CAN_LANE_SYNC_NS = 2 * CLK_PERIOD_NS  # ui_ext_meta -> ui_ext_sync on A
# can_sender's first rx_sof IN is 813 clocks after EOF (two intermission
# bits plus rx_arm setup). The last of 250 polls is 249 * 20 clocks later.
# SOF here is measured on the already synchronized combined CAN bus.
CAN_REPLY_AFTER_EOF_NS = (813 + 249 * 20) * CLK_PERIOD_NS
CAN_REQ_ID = 0x321
# Longest stretch without a falling edge on the request lane while the sender
# is alive. uart_sender: the reply deadline, a late reply's ten bits and the
# ten-bit idle window after a framing error, plus 2 us. can_sender: up to 15
# recessive bits closing a frame, the reply wait and the 12-bit idle window,
# with slack (35 bit times in all beside the reply wait).
UART_SENDER_QUIET_NS = UART_REPLY_DEADLINE_NS + 20 * UART_BIT_NS + 2_000
CAN_SENDER_QUIET_NS = CAN_REPLY_AFTER_EOF_NS + 35 * CAN_BIT_NS
CAN_REP_ID = 0x322
# Consecutive edge spacings of one board_a_noise.asm burst, in 50 MHz clocks.
NOISE_EDGE_CYCLES = (41, 42) * 5 + (140, 36) + (37,) * 7 + (265,)
# supervisor.asm reads and CRC-checks 256 words in under 60,000 clocks.
# Host reload uses a four-byte marker ACK, nine-byte EXEC at 1 Mbaud, then
# shifts the pre-staged 27-word image and runs its 67-clock lead-in.
SUPERVISOR_NOISE_ONSET_NS = 60_000 * CLK_PERIOD_NS
HOST_NOISE_ONSET_NS = 150_000
BAD_ECHO_REQUEST = 0xCA  # reached well after the old 0.6 ms sampling window

# Host-bridge command & flag constants for Issue #887 one-way lane harness
SYNC_REQ = 0xA5
SYNC_RSP = 0x5A
CMD_PULSE_MARKER = 0x05

BENCH_ONEWAY_LANES = 0x08
BENCH_LANE_MUX_DIRECT = 0x00      # Board B fixed mapping; Board A I2C/SPI/PS2/1-Wire/SWD
BENCH_LANE_MUX_UART_CROSS = 0x10  # Board A UART/MIDI/Modbus/DALI & W1->W2 noise
BENCH_LANE_MUX_CAN_SHARED = 0x20  # Board A CAN 2.0A shared wired-AND stand-in
BENCH_LANE_MUX_MUTE = 0x30        # Board A forced idle-high silence

BOARD_B_FIXED_BENCH_CFG = BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT  # 0x08
JUMPER_UNPLUGGED = 0x00
JUMPER_ONEWAY_ALL4 = 0x3C  # bits 5:2 = 4'b1111 (all 4 A->B and 4 B->A lanes plugged)
MARKER_HOLD_RESET = 0x40  # CMD_PULSE_MARKER request flag for host-bridge reloads
STOP_MARKER_FLAGS = BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE | MARKER_HOLD_RESET
MARKER_SUPERVISOR = 0x80  # dispatch low three bits as the supervisor flash slot

# Board A SPI flash slot assignments for `supervisor.asm` self-reload
FLASH_SLOT_SILENCE_STOP = 0
FLASH_SLOT_DIRECTOR = 1
FLASH_SLOT_UART_SENDER = 2
FLASH_SLOT_CAN_SENDER = 3
FLASH_SLOT_NOISE_SENDER = 4


# ===========================================================================
# 1. Explicit Platform-Independent 64-Bit Seeded PRNG (`splitmix64-v1`)
# ===========================================================================


class SplitMix64:
    """Deterministic 64-bit SplitMix64 PRNG (`splitmix64-v1`)."""

    def __init__(self, seed: int) -> None:
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError(f"seed must be a non-negative integer, got {seed!r}")
        self.seed = seed
        self._state = seed & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def next_unit_float(self) -> float:
        """Uniform float in `[0.0, 1.0)` with 53-bit IEEE-754 mantissa precision."""
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def uniform(self, lo: float, hi: float) -> float:
        if hi < lo:
            raise ValueError(f"uniform bounds inverted: lo={lo}, hi={hi}")
        return lo + (hi - lo) * self.next_unit_float()


@dataclass(frozen=True)
class HopScheduleConfig:
    seed: int
    num_slots: int = 12
    protocols: Tuple[str, ...] = ("uart", "can")
    include_silence: bool = True
    include_noise: bool = True
    silence_weight: float = 0.20
    noise_weight: float = 0.20
    mean_interval_s: float = 60.0   # 60 s default live demo (~10 s for long/video runs)
    jitter_pct: float = 0.25        # +-25% -> 45..75 s around 60 s; 7.5..12.5 s around 10 s
    avoid_immediate_repeat: bool = True
    ensure_all_kinds: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise ValueError(f"seed must be int >= 0, got {self.seed!r}")
        if self.num_slots < 1:
            raise ValueError(f"num_slots must be >= 1, got {self.num_slots}")
        if not self.protocols:
            raise ValueError("protocols must be non-empty")
        if self.mean_interval_s <= 0.0:
            raise ValueError(f"mean_interval_s must be > 0, got {self.mean_interval_s}")
        if not (0.0 <= self.jitter_pct < 1.0):
            raise ValueError(f"jitter_pct must be in [0.0, 1.0), got {self.jitter_pct}")


@dataclass(frozen=True)
class HopSlot:
    slot: int
    slot_kind: str            # "protocol" | "silence" | "noise"
    protocol: Optional[str]   # e.g. "uart", "can", or None for silence/noise
    start_t_ns: int
    duration_ns: int
    start_cycle: int
    duration_cycles: int
    lane_mux: str             # "uart_cross" | "can_shared" | "direct" | "mute"
    bench_flags: int
    flash_slot: int

    @property
    def slot_label(self) -> str:
        return self.protocol if self.slot_kind == "protocol" and self.protocol else self.slot_kind

    def truth_switch(self, seed: int, start: float, end: float) -> dict[str, Any]:
        """Serialize this slot with the two marker times observed by the analyzer."""
        return {
            "type": "slot_switch", "seed": seed, "slot": self.slot,
            "slot_kind": self.slot_kind, "protocol": self.protocol,
            "switch_t_ns": int(round(start)), "switch_cycle": int(round(start / CLK_PERIOD_NS)),
            "planned_duration_ns": self.duration_ns, "observed_window_ns": int(round(end - start)),
            "lane_mux": self.lane_mux, "flash_slot": self.flash_slot,
        }


def lane_mux_for_slot(slot_kind: str, protocol: Optional[str]) -> Tuple[str, int, int]:
    """Return `(lane_mux_name, bench_flags, flash_slot)` for a Board A slot."""
    if slot_kind == "silence":
        return ("mute", BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE, FLASH_SLOT_SILENCE_STOP)
    if slot_kind == "noise":
        return (
            "uart_cross",
            BENCH_ONEWAY_LANES | BENCH_LANE_MUX_UART_CROSS,
            FLASH_SLOT_NOISE_SENDER,
        )
    if protocol in ("uart", "midi", "modbus", "dali"):
        return (
            "uart_cross",
            BENCH_ONEWAY_LANES | BENCH_LANE_MUX_UART_CROSS,
            FLASH_SLOT_UART_SENDER,
        )
    if protocol == "can":
        return (
            "can_shared",
            BENCH_ONEWAY_LANES | BENCH_LANE_MUX_CAN_SHARED,
            FLASH_SLOT_CAN_SENDER,
        )
    # SPI, I2C, PS/2, 1-Wire, SWD all use 1-to-1 W0..W3 wired-AND
    return ("direct", BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT, 2)


def generate_hop_schedule(cfg: HopScheduleConfig) -> List[HopSlot]:
    """Deterministically generate a seeded sequence of protocol/silence/noise slots
    and randomized switch intervals."""
    rng = SplitMix64(cfg.seed)

    special_w = (cfg.silence_weight if cfg.include_silence else 0.0) + (
        cfg.noise_weight if cfg.include_noise else 0.0
    )
    proto_total_w = max(0.05, 1.0 - special_w)
    per_proto_w = proto_total_w / len(cfg.protocols)

    candidates: List[Tuple[str, Optional[str], float]] = [
        ("protocol", p, per_proto_w) for p in cfg.protocols
    ]
    if cfg.include_silence and cfg.silence_weight > 0.0:
        candidates.append(("silence", None, cfg.silence_weight))
    if cfg.include_noise and cfg.noise_weight > 0.0:
        candidates.append(("noise", None, cfg.noise_weight))

    chosen: List[Tuple[str, Optional[str]]] = []
    if cfg.ensure_all_kinds and cfg.num_slots >= len(candidates):
        # Seeded Fisher-Yates shuffle of one of each candidate, then weighted draws
        base = [(k, p) for (k, p, _w) in candidates]
        for idx in range(len(base) - 1, 0, -1):
            j = rng.next_u64() % (idx + 1)
            base[idx], base[j] = base[j], base[idx]
        chosen.extend(base)

    while len(chosen) < cfg.num_slots:
        prev = chosen[-1] if chosen else None
        pool = [
            c
            for c in candidates
            if not (cfg.avoid_immediate_repeat and len(candidates) > 1 and (c[0], c[1]) == prev)
        ]
        total_w = sum(c[2] for c in pool)
        pick = rng.uniform(0.0, total_w)
        acc = 0.0
        selected = (pool[-1][0], pool[-1][1])
        for kind, proto, weight in pool:
            acc += weight
            if pick <= acc:
                selected = (kind, proto)
                break
        chosen.append(selected)

    lo_s = cfg.mean_interval_s * (1.0 - cfg.jitter_pct)
    hi_s = cfg.mean_interval_s * (1.0 + cfg.jitter_pct)

    slots: List[HopSlot] = []
    cur_t_ns = 0
    for idx, (kind, proto) in enumerate(chosen):
        dur_s = rng.uniform(lo_s, hi_s)
        dur_ns = max(20, int(round(dur_s * 1_000_000_000.0)))
        # Snap to 20 ns 50 MHz clock grid while staying strictly inside [lo_ns, hi_ns]
        lo_ns = int(round(lo_s * 1_000_000_000.0))
        hi_ns = int(round(hi_s * 1_000_000_000.0))
        dur_cycles = max(1, int(round(dur_ns / CLK_PERIOD_NS)))
        snapped_ns = int(round(dur_cycles * CLK_PERIOD_NS))
        if snapped_ns < lo_ns:
            dur_cycles += 1
            snapped_ns = int(round(dur_cycles * CLK_PERIOD_NS))
        elif snapped_ns > hi_ns and dur_cycles > 1:
            dur_cycles -= 1
            snapped_ns = int(round(dur_cycles * CLK_PERIOD_NS))
        if lo_ns <= snapped_ns <= hi_ns:
            dur_ns = snapped_ns

        mux_name, b_flags, f_slot = lane_mux_for_slot(kind, proto)
        slots.append(
            HopSlot(
                slot=idx,
                slot_kind=kind,
                protocol=proto,
                start_t_ns=cur_t_ns,
                duration_ns=dur_ns,
                start_cycle=int(round(cur_t_ns / CLK_PERIOD_NS)),
                duration_cycles=max(1, int(round(dur_ns / CLK_PERIOD_NS))),
                lane_mux=mux_name,
                bench_flags=b_flags,
                flash_slot=f_slot,
            )
        )
        cur_t_ns += dur_ns

    return slots


# ===========================================================================
# 2. Packet Helpers & Board A Multi-Slot Flash Image Packager
# ===========================================================================


def encode_pulse_marker(bench_flags: int) -> bytes:
    """Encode `CMD_PULSE_MARKER` (`0x05`): updates `bench_cfg` and pulses
    `uo_out_pad[3]` (`SW_MARKER`) once for 64 clocks (`1.28 us` @ `50 MHz`)."""
    return bytes([SYNC_REQ, CMD_PULSE_MARKER, bench_flags & 0xFF])


def _slot_marker_flags(slot: HopSlot, reload_mode: str) -> int:
    if reload_mode == "supervisor":
        return slot.bench_flags | MARKER_SUPERVISOR | slot.flash_slot
    return slot.bench_flags | MARKER_HOLD_RESET


def decode_pulse_marker(rsp: bytes) -> Tuple[int, int]:
    if len(rsp) != 4 or rsp[0] != SYNC_RSP or rsp[1] != 0x85:
        raise ValueError(f"invalid PULSE_MARKER response: {rsp.hex()}")
    return rsp[2], rsp[3]


def _read_hex_words(path: Path) -> List[int]:
    words: List[int] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].split("//", 1)[0].strip()
        if line:
            words.append(int(line, 16))
    return words


def build_board_a_flash_image(*, include_noise_slot: bool = True) -> bytes:
    """Build Board A's DR 0030 SPI flash binary for self-reload via `#866`'s
    unmodified `firmware/asm/supervisor.asm`:
      - Slot 0 (`0x0000..0x01FF`, 512 B): `firmware/build/supervisor.hex`
      - Slot 1 (`0x0400..0x07FF`, 1024 B): `fpga/icepi_zero/firmware/board_a_director.hex`
      - Slot 2 (`0x0800..0x0BFF`, 1024 B): `firmware/build/uart_sender.hex`
      - Slot 3 (`0x0C00..0x0FFF`, 1024 B): `firmware/build/can_sender.hex`
      - Slot 4 (`0x1000..0x13FF`, 1024 B): `fpga/icepi_zero/firmware/board_a_noise.hex`
    """
    sup_words = _read_hex_words(REPO_ROOT / "firmware" / "build" / "supervisor.hex")
    dir_words = _read_hex_words(SCRIPT_DIR / "firmware" / "board_a_director.hex")
    uart_words = _read_hex_words(REPO_ROOT / "firmware" / "build" / "uart_sender.hex")
    can_words = _read_hex_words(REPO_ROOT / "firmware" / "build" / "can_sender.hex")
    noise_words = _read_hex_words(SCRIPT_DIR / "firmware" / "board_a_noise.hex")

    boot_512 = mkflash.build(sup_words)
    if mkflash.check(boot_512):
        raise ValueError(f"supervisor boot slot failed mkflash.check: {mkflash.check(boot_512)}")

    slot_1 = mkflash.build_image(dir_words)
    slot_2 = mkflash.build_image(uart_words)
    slot_3 = mkflash.build_image(can_words)
    for label, sl in (("director", slot_1), ("uart_sender", slot_2), ("can_sender", slot_3)):
        errs = mkflash.check_image(sl)
        if errs:
            raise ValueError(f"{label} image slot failed mkflash.check_image: {errs}")

    out = bytearray(boot_512)
    out.extend(b"\xff" * (mkflash.SLOT_BYTES - len(boot_512)))  # pad 0x0200..0x03FF with 0xFF
    out.extend(slot_1)
    out.extend(slot_2)
    out.extend(slot_3)

    if include_noise_slot:
        slot_4 = mkflash.build_image(noise_words)
        errs = mkflash.check_image(slot_4)
        if errs:
            raise ValueError(f"board_a_noise slot failed mkflash.check_image: {errs}")
        out.extend(slot_4)

    return bytes(out)


def write_readmemh_bytes(flash_bytes: bytes, out_path: Path, total_bytes: int = 16384) -> None:
    """Write byte-per-line hex file for `$readmemh` initialization of external SPI flash."""
    if len(flash_bytes) > total_bytes:
        raise ValueError(f"flash image {len(flash_bytes)} B exceeds {total_bytes} B")
    padded = flash_bytes + b"\xff" * (total_bytes - len(flash_bytes))
    out_path.write_text("\n".join(f"{b:02x}" for b in padded) + "\n", encoding="utf-8")


# ===========================================================================
# 3. Logic-Analyzer Trace Parser & Independent Reference-Model Lane Decoder
# ===========================================================================


class AnalyzerTransitions:
    """Compact storage for integer-nanosecond binary analyzer transitions."""

    def __init__(self) -> None:
        self.samples = array("Q")

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, index: int | slice) -> Any:
        if isinstance(index, slice):
            return [(v >> 1, v & 1) for v in self.samples[index]]
        sample = self.samples[index]
        return sample >> 1, sample & 1

    def append(self, edge: Tuple[float, int]) -> None:
        t_ns, level = edge
        self.samples.append((int(t_ns) << 1) | level)


@dataclass
class LaTraceCapture:
    a2b: Dict[int, Signal]
    b2a: Dict[int, Signal]
    marker_rising_ns: List[int]
    marker_pulses: int
    contention_errors: int
    marker_reach_b_errors: int
    trace_sha256: str
    end_ns: int
    marker: Signal


def parse_la_trace(la_path: Path) -> LaTraceCapture:
    """Read timestamped lane and marker transitions in analyzer time (ns)."""
    metadata: Dict[str, int] = {}
    digest = hashlib.sha256()

    def rows() -> Any:
        with la_path.open("rb") as stream:
            for raw in stream:
                digest.update(raw)
                line = raw.decode("utf-8").strip()
                if line.startswith("# SUMMARY"):
                    for tok in line.split()[2:]:
                        key, _, value = tok.partition("=")
                        if key in ("end_ns", "marker_pulses", "contention_errors", "marker_reach_b_errors"):
                            metadata[key] = int(value)
                    continue
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) not in (4, 6):
                    raise ValueError(f"invalid analyzer row: {line!r}")
                t_ns = int(parts[0])
                a2b, b2a = (int(v, 16) for v in parts[1:3])
                marker = int(parts[3], 2)
                if not (t_ns >= 0 and 0 <= a2b <= 15 and 0 <= b2a <= 15 and marker in (0, 1)):
                    raise ValueError(f"invalid analyzer sample: {line!r}")
                yield t_ns, a2b, b2a, marker

    def lane_bank(value: int, direction: str) -> Dict[int, Signal]:
        bank = {k: Signal((value >> k) & 1, name=f"{direction}[{k}]") for k in range(4)}
        for sig in bank.values():
            sig.transitions = AnalyzerTransitions()
        return bank

    stream = rows()
    first = next(stream, None)
    if first is None:
        raise ValueError(f"LA trace {la_path} contains no sample rows")
    start, a_init, b_init, marker_init = first
    if marker_init:
        raise ValueError("capture must include an initial sample before the first marker")
    a2b = lane_bank(a_init, "a2b")
    b2a = lane_bank(b_init, "b2a")
    rising: List[int] = []
    marker = Signal(0, name="SW_MARKER")
    previous = first

    # Coalesce multiple rows at the same analyzer tick before interpreting edges.
    def record(sample: Tuple[int, int, int, int]) -> None:
        t_ns, a_val, b_val, new_marker = sample
        for k in range(4):
            a2b[k].add(t_ns, (a_val >> k) & 1)
            b2a[k].add(t_ns, (b_val >> k) & 1)
        if new_marker and not marker.current():
            if t_ns == start:
                raise ValueError("capture does not include a sample before the first marker")
            rising.append(t_ns)
        marker.add(t_ns, new_marker)

    for row in stream:
        if row[0] < previous[0]:
            raise ValueError("analyzer timestamps went backwards")
        if row[0] > previous[0]:
            record(previous)
        previous = row
    record(previous)
    if metadata.get("end_ns", -1) < previous[0] or marker.current():
        raise ValueError("capture must end with the marker low and declare its end_ns")
    if metadata.get("marker_pulses", len(rising)) != len(rising):
        raise ValueError("analyzer marker count disagrees with transition rows")

    return LaTraceCapture(
        a2b, b2a, rising, len(rising), metadata.get("contention_errors", 0),
        metadata.get("marker_reach_b_errors", 0), digest.hexdigest(), metadata["end_ns"], marker,
    )


def _slice_signal(sig: Signal, t0: float, t1: float) -> Signal:
    """Return a windowed `Signal` over `[t0, t1)` preserving exact transition timestamps."""
    start = bisect_right(sig.transitions, t0, key=lambda edge: edge[0])
    stop = bisect_left(sig.transitions, t1, key=lambda edge: edge[0])
    initial = sig.transitions[start - 1][1] if start else sig.initial
    sub = Signal(initial, name=sig.name)
    sub.transitions = sig.transitions[start:stop]
    return sub


def _decode_uart_frames_resilient(
    sig: Signal, t0: float, t1: float, *, capture_end: Optional[float] = None,
) -> Tuple[List[Any], List[Tuple[float, float]], List[float]]:
    """Decode bounded frames, retaining framing errors and unfinished starts."""
    dec = UartDecoder(UART_BAUD)
    good_frames: List[Any] = []
    framing_errors: List[Tuple[float, float]] = []
    incomplete: List[float] = []
    cursor = t0
    start = bisect_left(sig.transitions, t0, key=lambda edge: edge[0])
    available = t1 if capture_end is None else capture_end
    for idx in range(start, len(sig.transitions)):
        t_ns, level = sig.transitions[idx]
        if t_ns >= t1:
            break
        if level != 0 or t_ns < cursor:
            continue
        center = t_ns + 0.5 * UART_BIT_NS
        if center < available and _level_at(sig, center):
            # A receiver re-arms when a candidate START is high at its
            # center. The pulse owns no subsequent DATA or STOP interval.
            framing_errors.append((t_ns, sig.transitions[idx + 1][0]))
            cursor = center
            continue
        if t_ns + 10 * UART_BIT_NS > available:
            incomplete.append(t_ns)
            break
        frame = _slice_signal(sig, t_ns - 1, t_ns + 10 * UART_BIT_NS)
        try:
            good_frames.extend(dec.decode(frame, t_ns - 1, max_frames=1))
        except UartFrameError:
            framing_errors.append((t_ns, t_ns + 10 * UART_BIT_NS))
        cursor = t_ns + 9.5 * UART_BIT_NS
    return good_frames, framing_errors, incomplete


def _decode_can_frames(
    sig: Signal, t0: float, t1: float, *, peer_tail: Optional[Signal] = None,
    capture_end: Optional[float] = None,
) -> Tuple[List[Any], List[Any], List[float]]:
    """Decode bounded CAN frames and retain the SOF of a frame cut off by the window."""
    receiver = CanReceiver(CAN_BIT_NS)
    frames: List[Any] = []
    violations: List[Any] = []
    incomplete: List[float] = []
    cursor = t0
    start = bisect_left(sig.transitions, t0, key=lambda edge: edge[0])
    for idx in range(start, len(sig.transitions)):
        t_ns, level = sig.transitions[idx]
        if t_ns >= t1:
            break
        if level or t_ns < cursor:
            continue
        limit = t_ns + 140 * CAN_BIT_NS
        end = min(t1, limit)
        window = _slice_signal(sig, t_ns - 1, end)
        # After a switch A's mux no longer represents the CAN bus. Only B's
        # own in-flight transmission can continue on its fixed directional lane.
        if (end == t1 and capture_end is not None and capture_end > end
                and peer_tail is not None and not _level_at(peer_tail, t_ns)):
            end = min(capture_end, limit)
            tail = _slice_signal(peer_tail, t1, end)
            window.add(t1, tail.initial)
            for edge, value in tail.transitions:
                window.add(edge, value)
        result = receiver.decode(window, t_ns, end)
        frame = result.frames[0] if result.frames else None
        # The receiver may search later falling edges after failing to decode
        # the SOF. Do not let one of those edges hide the unfinished start.
        if (frame is None or frame.t_start != t_ns or
                frame.t_end > end + TRACE_TIME_TOLERANCE_NS or
                (frame.ack_slot_level is None and frame.stuff_error_at is None)):
            if end < limit:
                incomplete.append(t_ns)
                break
            continue
        cursor = frame.t_end
        frames.append(frame)
        violations.extend(v for v in result.violations if frame.t_start <= v.t_ns < frame.t_end)
    return frames, sorted(violations, key=lambda v: v.t_ns), incomplete


def _events_between(events: Sequence[Any], t0: float, t1: float, key: Any) -> Sequence[Any]:
    return events[bisect_left(events, t0, key=key):bisect_left(events, t1, key=key)]


def _level_at(sig: Signal, t_ns: float) -> int:
    first = bisect_right(sig.transitions, t_ns, key=lambda edge: edge[0])
    return sig.transitions[first - 1][1] if first else sig.initial


def _wire_activity(sig: Signal, start: float, end: float) -> Tuple[bool, int]:
    """Return the entry level and edge count without expanding packed transitions."""
    if start >= end:
        return True, 0
    edges = sig.transitions
    first = bisect_right(edges, start, key=lambda edge: edge[0])
    stop = bisect_left(edges, end, key=lambda edge: edge[0])
    level = edges[first - 1][1] if first else sig.initial
    return bool(level), max(0, stop - first)


def _peer_drain_end(sig: Signal, protocol: Optional[str], start: float, end: float) -> float:
    """Only exempt a frame with a start before this marker and an end after it."""
    if protocol == "uart":
        length = 10 * UART_BIT_NS
        frames, _, _ = _decode_uart_frames_resilient(sig, start - 2 * length, min(end, start + length))
        for frame in frames:
            if frame.t_start < start < frame.t_start + length:
                return frame.t_start + length
    elif protocol == "can":
        length = 140 * CAN_BIT_NS
        frames, _, _ = _decode_can_frames(sig, start - 2 * length, min(end, start + length))
        for frame in frames:
            if frame.crc_ok and frame.t_start < start < frame.t_end:
                return frame.t_end
    return start


def _check_noise(
    sig: Signal, start: float, end: float, onset_budget_ns: float = SUPERVISOR_NOISE_ONSET_NS,
) -> Tuple[bool, int]:
    edges = sig.transitions
    first = bisect_left(edges, start, key=lambda edge: edge[0])
    stop = bisect_left(edges, end, key=lambda edge: edge[0])
    # The outgoing mux can release the previous CAN slot's dominant lane on
    # the marker edge. The new noise image still has to start with a fall.
    if first < stop and edges[first] == (start, 1):
        first += 1
    count = stop - first
    if count <= len(NOISE_EDGE_CYCLES) or edges[first][1] != 0:
        return False, count
    previous = edges[first][0]
    if not 0 <= previous - start <= onset_budget_ns + TRACE_TIME_TOLERANCE_NS:
        return False, count
    for index in range(first + 1, stop):
        edge = edges[index][0]
        cycles = NOISE_EDGE_CYCLES[(index - first - 1) % len(NOISE_EDGE_CYCLES)]
        if abs(edge - previous - cycles * CLK_PERIOD_NS) > 2 * TRACE_TIME_TOLERANCE_NS:
            return False, count
        previous = edge
    return end - previous <= max(NOISE_EDGE_CYCLES) * CLK_PERIOD_NS + 40, count


def _can_ack_sample(frame: Any) -> float:
    # ACK is the second of the ten unstuffed tail bits.
    return frame.t_end - 8.5 * CAN_BIT_NS


def _can_receiver_samples(bus: Signal, frame: Any) -> List[Tuple[float, int, float]]:
    """Where the reference receiver really read each wire bit, including resynchronisation."""
    window = _slice_signal(bus, frame.t_start - 1, frame.t_end)
    return CanReceiver(CAN_BIT_NS)._sample_bits(window, frame.t_start, frame.t_end - 0.5 * CAN_BIT_NS)


def _can_attribution_bus(bus: Signal, peer: Signal, frame: Any, mute_ns: float) -> Signal:
    """The bus as received, following B's own lane once A mutes at the marker."""
    if frame.t_end <= mute_ns:
        return bus
    window = _slice_signal(bus, frame.t_start - 1, mute_ns)
    tail = _slice_signal(peer, mute_ns, frame.t_end)
    window.add(mute_ns, tail.initial)
    for edge, value in tail.transitions:
        window.add(edge, value)
    return window


def _can_ack_receiver_sample(bus: Signal, frame: Any) -> float:
    """Receiver ACK sample of a frame whose ACK slot was actually observed."""
    return _can_receiver_samples(bus, frame)[-9][0]  # ACK is followed by eight more tail bits.


def _sender_gap(sig: Signal, start: float, end: float, startup_ns: float, quiet_ns: float) -> Optional[float]:
    """Start of the first stretch in which a live sender would have retried."""
    first = bisect_left(sig.transitions, start, key=lambda edge: edge[0])
    stop = bisect_left(sig.transitions, end, key=lambda edge: edge[0])
    previous, budget = start, startup_ns + quiet_ns
    for t_ns, level in sig.transitions[first:stop]:
        if level:
            continue
        if t_ns - previous > budget:
            return previous
        previous, budget = t_ns, quiet_ns
    return previous if end - previous > budget else None


def _can_peer_body_matches(bus: Signal, peer: Signal, frame: Any, *, recessive: bool = False) -> bool:
    """Check B's lane at each body bit's midpoint and where the receiver read it."""
    if not frame.crc_ok or not (0 <= frame.dlc <= 8 and len(frame.data) == frame.dlc):
        return False
    body, _ = encode_can_frame(frame.can_id, bytes(frame.data), rtr=bool(frame.rtr))
    samples = _can_receiver_samples(bus, frame)
    return len(samples) >= len(body) and all(
        _level_at(peer, t) == (1 if recessive else bit)
        for i, (bit, (sample_t, _, _)) in enumerate(zip(body, samples))
        for t in (frame.t_start + (i + 0.5) * CAN_BIT_NS, sample_t))


def decode_slot_exchanges_from_signals(
    *,
    seed: int,
    slot_idx: int,
    slot_kind: str,
    protocol: Optional[str],
    a2b: Mapping[int, Signal],
    b2a: Mapping[int, Signal],
    w_start_ns: float,
    w_end_ns: float,
    previous_protocol: Optional[str] = None,
    peer_start_ns: Optional[float] = None,
    capture_end_ns: Optional[float] = None,
    noise_onset_budget_ns: float = SUPERVISOR_NOISE_ONSET_NS,
) -> List[Dict[str, Any]]:
    """Independently decode one marker-delimited slot window `[w_start_ns, w_end_ns)`
    using `verification/reference_models/{uart,can_2a}.py`."""
    exchanges: List[Dict[str, Any]] = []
    peer = b2a[1]
    peer_start = (peer_start_ns if peer_start_ns is not None
                  else _peer_drain_end(peer, previous_protocol, w_start_ns, w_end_ns))

    if slot_kind in ("silence", "noise"):
        stop = w_end_ns - TRACE_TIME_TOLERANCE_NS
        a_edges = b_edges = 0
        a_idle = b_idle = True
        for lane in range(4):
            if slot_kind != "noise" or lane != 2:
                idle, count = _wire_activity(a2b[lane], w_start_ns, stop)
                a_idle &= idle and not count
                a_edges += count
            start = peer_start if lane == 1 else w_start_ns
            idle, count = _wire_activity(b2a[lane], start, w_end_ns)
            b_idle &= idle and not count
            b_edges += count
        noise_ok, noise_edges = (True, 0)
        if slot_kind == "noise":
            noise_ok, noise_edges = _check_noise(a2b[2], w_start_ns, stop, noise_onset_budget_ns)
        violations = []
        if not a_idle:
            violations.append("unexpected_sender_activity")
        if not noise_ok:
            violations.append("invalid_noise_stimulus")
        if not b_idle:
            violations.append("unexpected_peer_activity")
        return [{
            "type": "exchange",
            "seed": seed,
            "slot": slot_idx,
            "slot_kind": slot_kind,
            "protocol": None,
            "t_ns": int(round(w_start_ns)),
            "cycle": int(round(w_start_ns / CLK_PERIOD_NS)),
            "sent_value": f"noise_edges:{noise_edges}" if slot_kind == "noise" else None,
            "expected_reply": None,
            "reply_value": f"unexpected_b_edges:{b_edges}" if not b_idle else None,
            "a_stimulus_edges": a_edges + noise_edges,
            "violations": violations,
            "verdict": "wrong" if violations else "none_expected",
        }]

    if protocol == "uart":
        dec = UartDecoder(UART_BAUD)
        reqs, req_errors, _ = _decode_uart_frames_resilient(a2b[2], w_start_ns, w_end_ns)
        reps, rep_errors, incomplete = _decode_uart_frames_resilient(
            peer, peer_start, w_end_ns, capture_end=capture_end_ns,
        )
        first_req = reqs[0].t_start if reqs else w_end_ns
        for rep in _events_between(reps, peer_start, first_req, lambda r: r.t_start):
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, rep.t_start, None, None, [f"0x{rep.data:02x}"],
                ["unsolicited_peer_frame"], "wrong", reply_starts=[rep.t_start],
                reply_ends=[rep.t_start + 10 * UART_BIT_NS],
            ))
        for error, end in _events_between(rep_errors, peer_start, first_req, lambda pair: pair[0]):
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, error, None, None, [],
                ["unsolicited_peer_framing_error"], "wrong", reply_starts=[error],
                reply_ends=[end],
            ))
        for start in _events_between(incomplete, peer_start, first_req, lambda t: t):
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, start, None, None, [],
                ["incomplete_reply"], "wrong", reply_starts=[start],
            ))
        for error, _ in req_errors:
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, error, None, None, [], ["sender_framing_error"], "wrong",
            ))
        for idx, req in enumerate(reqs):
            next_ns = reqs[idx + 1].t_start if idx + 1 < len(reqs) else w_end_ns
            reply_start = req.t_start + 9.5 * UART_BIT_NS
            candidates = _events_between(reps, req.t_start, next_ns, lambda r: r.t_start)
            framing = _events_between(rep_errors, req.t_start, next_ns, lambda pair: pair[0])
            unfinished = _events_between(incomplete, req.t_start, next_ns, lambda t: t)
            errors = ["framing_error"] * len(framing) + ["incomplete_reply"] * len(unfinished)
            deadline = req.t_start + UART_REPLY_DEADLINE_NS
            timings = sorted([(r.t_start, r.t_start + 10 * UART_BIT_NS) for r in candidates] + list(framing))
            starts = [start for start, _ in timings]
            if any(t > deadline for t in starts + list(unfinished)):
                errors.append("late_reply")
            expected = req.data ^ UART_XOR_MASK
            values = [f"0x{r.data:02x}" for r in candidates]
            if not dec.check_frame(req) or errors or len(candidates) > 1:
                verdict = "wrong"
            elif candidates:
                reply = candidates[0]
                valid = reply.t_start >= reply_start and dec.check_frame(reply) and reply.data == expected
                verdict = "ok" if valid else "wrong"
                if valid and reply.t_start + 9.5 * UART_BIT_NS > w_end_ns:
                    verdict = "interrupted"  # A switched before it could sample STOP
            else:
                interrupted = idx + 1 == len(reqs) and deadline >= w_end_ns
                verdict = "interrupted" if interrupted else "timeout"
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, req.t_start, req.data, expected, values,
                errors, verdict, reply_starts=starts + list(unfinished),
                reply_ends=[end for _, end in timings],
            ))
    elif protocol == "can":
        frames, violations, incomplete = _decode_can_frames(
            a2b[2], peer_start, w_end_ns, peer_tail=peer, capture_end=capture_end_ns,
        )
        # An unfinished A transmission may end at its switch. B is still
        # transmitting on its own lane, so an unfinished B SOF is a failure.
        incomplete_replies = [t for t in incomplete if not _level_at(peer, t)]
        # Inspect idle gaps on the combined bus for traffic on B alone.
        # Reconcile the two sources before matching replies to requests.
        gaps = list(zip([peer_start] + [f.t_end for f in frames],
                        [f.t_start for f in frames] + [w_end_ns]))
        for start, end in gaps:
            peer_frames, peer_violations, unfinished = _decode_can_frames(
                peer, start, end, peer_tail=peer,
                capture_end=capture_end_ns if end == w_end_ns else None,
            )
            for frame in peer_frames:
                # A can mute before its two input flip-flops forward B's
                # SOF. Feed that last directional frame into the same request
                # matcher, including its protocol violations and payload.
                if end == w_end_ns and frame.t_start >= end - CAN_LANE_SYNC_NS and not incomplete:
                    frames.append(frame)
                    violations.extend(_events_between(
                        peer_violations, frame.t_start, frame.t_end, lambda v: v.t_ns,
                    ))
                elif frame.crc_ok:
                    exchanges.append(exchange_record(
                        seed, slot_idx, protocol, frame.t_start, None, None,
                        ["0x" + bytes(frame.data).hex()] if frame.data else [],
                        ["peer_frame_missing_from_bus"], "wrong",
                        reply_starts=[frame.t_start], reply_ends=[frame.t_end],
                    ))
            # The combined-bus decode already retained any unfinished B SOF.
            # For an unfinished A request, a B edge after its SOF may be
            # that request's ACK. Still check for full peer frames in gaps.
            if end == w_end_ns and not incomplete_replies:
                for t in unfinished:
                    if incomplete and t >= incomplete[0]:
                        continue
                    if t >= end - CAN_LANE_SYNC_NS:
                        incomplete_replies.append(t)
                        continue
                    exchanges.append(exchange_record(
                        seed, slot_idx, protocol, t, None, None, [],
                        ["peer_frame_missing_from_bus", "incomplete_reply"], "wrong", reply_starts=[t],
                    ))

        reqs = [f for f in frames if f.can_id == CAN_REQ_ID and not f.rtr and f.dlc == 1
                and _level_at(peer, f.t_start + 0.5 * CAN_BIT_NS)]
        first_req = reqs[0].t_start if reqs else w_end_ns
        for frame in _events_between(frames, peer_start, first_req, lambda f: f.t_start):
            values = ["0x" + bytes(frame.data).hex()] if frame.data else []
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, frame.t_start, None, None, values,
                ["unsolicited_can_frame"], "wrong", reply_starts=[frame.t_start], reply_ends=[frame.t_end],
            ))
        for start in _events_between(incomplete_replies, peer_start, first_req, lambda t: t):
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, start, None, None, [],
                ["incomplete_reply"], "wrong", reply_starts=[start],
            ))
        for idx, req in enumerate(reqs):
            next_ns = reqs[idx + 1].t_start if idx + 1 < len(reqs) else w_end_ns
            replies = _events_between(frames, req.t_end, next_ns, lambda f: f.t_start)
            unfinished = _events_between(incomplete_replies, req.t_end, next_ns, lambda t: t)
            last_end = max(next_ns, replies[-1].t_end) if replies else next_ns
            errors = [v.kind for v in _events_between(violations, req.t_start, last_end, lambda v: v.t_ns)]
            errors.extend(["incomplete_reply"] * len(unfinished))
            # The combined bus must stay recessive for three bit periods after
            # EOF. The half-open interval admits SOF exactly at the boundary.
            intermission_end = min(req.t_end + IFS_BITS * CAN_BIT_NS, w_end_ns)
            idle, edges = _wire_activity(a2b[2], req.t_end, intermission_end)
            starts = [r.t_start for r in replies] + list(unfinished)
            if not idle or edges or any(t < intermission_end for t in starts):
                errors.append("can_intermission")
            req_bus = _can_attribution_bus(a2b[2], peer, req, w_end_ns)
            b_ack = not _level_at(peer, _can_ack_receiver_sample(req_bus, req))
            if not _can_peer_body_matches(req_bus, peer, req, recessive=True):
                errors.append("peer_on_request_body")
            if (req.ack_slot_level == 0) != b_ack:
                errors.append("request_ack_direction")
            expected = (req.data[0] + 1) & 0xFF
            deadline = req.t_end + CAN_REPLY_AFTER_EOF_NS
            if any(t > deadline for t in unfinished):
                errors.append("late_reply")
            # A stuff error ends a frame before its payload or ACK is known.
            values = ["0x" + bytes(r.data).hex() if r.data else "empty"
                      for r in replies if r.stuff_error_at is None]
            for reply in replies:
                if reply.t_start > deadline:
                    errors.append("late_reply")
                if reply.stuff_error_at is not None:
                    continue  # its "stuff" violation is already recorded
                reply_bus = _can_attribution_bus(a2b[2], peer, reply, w_end_ns)
                # B must release ACK both mid-bit and where the receiver reads it.
                reply_acks = (_can_ack_sample(reply), _can_ack_receiver_sample(reply_bus, reply))
                if reply.dlc > 8:
                    errors.append(f"invalid_can_dlc_{reply.dlc}")
                elif reply.dlc != 1:
                    errors.append(f"unexpected_reply_dlc_{reply.dlc}")
                elif not _can_peer_body_matches(reply_bus, peer, reply):
                    errors.append("missing_peer_reply_body")
                if not all(_level_at(peer, t) for t in reply_acks):
                    errors.append("peer_drove_reply_ack")
            if errors or len(replies) > 1:
                verdict = "wrong"
            elif replies:
                reply = replies[0]
                # A mutes at the marker, so a later ACK sample cannot see it.
                ack_observed = (reply.t_end <= w_end_ns
                                or _can_ack_receiver_sample(a2b[2], reply) < w_end_ns)
                valid = (b_ack and (not ack_observed or reply.ack_slot_level == 0) and not reply.rtr
                         and reply.can_id == CAN_REP_ID and reply.data == [expected])
                verdict = "ok" if valid else "wrong"
                if valid and reply.t_end > w_end_ns:
                    verdict = "interrupted"
            else:
                interrupted = idx + 1 == len(reqs) and b_ack and deadline >= w_end_ns
                verdict = "interrupted" if interrupted else "timeout"
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, req.t_start, req.data[0], expected, values, errors, verdict,
                reply_starts=starts,
                reply_ends=[r.t_end for r in replies],
            ))
    else:
        raise ValueError(f"unsupported protocol {protocol!r}")

    # A complete analyzer window still needs evidence of a conversation.
    if not any(e["sent_value"] is not None and e["verdict"] != "interrupted" for e in exchanges):
        exchanges.append(exchange_record(
            seed, slot_idx, protocol, w_start_ns, None, None, [], [], "missing_request",
        ))
    else:
        # One completed exchange does not show the rest of the slot was observed.
        gap = _sender_gap(
            a2b[2], w_start_ns, w_end_ns, noise_onset_budget_ns,
            UART_SENDER_QUIET_NS if protocol == "uart" else CAN_SENDER_QUIET_NS,
        )
        if gap is not None:
            exchanges.append(exchange_record(
                seed, slot_idx, protocol, gap, None, None, [], ["sender_gap"], "incomplete_observation",
            ))
    return sorted(exchanges, key=lambda exchange: exchange["t_ns"])


def exchange_record(
    seed: int, slot: int, protocol: str, t_ns: float, sent: Optional[int],
    expected: Optional[int], replies: Sequence[str], errors: Sequence[str], verdict: str,
    *, reply_starts: Sequence[float] = (), reply_ends: Sequence[float] = (),
) -> Dict[str, Any]:
    return {
        "type": "exchange",
        "seed": seed,
        "slot": slot,
        "slot_kind": "protocol",
        "protocol": protocol,
        "t_ns": int(round(t_ns)),
        "cycle": int(round(t_ns / CLK_PERIOD_NS)),
        "sent_value": f"0x{sent:02x}" if sent is not None else None,
        "expected_reply": f"0x{expected:02x}" if expected is not None else None,
        "reply_value": replies[0] if replies else (errors[0] if errors else None),
        "reply_values": list(replies),
        "reply_start_ns": [round(t) for t in reply_starts],
        "reply_end_ns": [round(t) for t in reply_ends],
        "violations": list(errors),
        "verdict": verdict,
    }


def _trace_slot_windows(la: LaTraceCapture, slot_count: int) -> List[Tuple[float, float]]:
    # A final marker closes the last slot. The analyzer's last edge alone
    # cannot distinguish an ended capture from a quiet (or disconnected) wire.
    if slot_count < 1 or len(la.marker_rising_ns) != slot_count + 1:
        raise ValueError(f"expected {slot_count + 1} marker edges including the end marker, "
                         f"found {len(la.marker_rising_ns)}")
    return list(zip(la.marker_rising_ns, la.marker_rising_ns[1:]))


def verify_truth_log_against_la_trace(truth_jsonl_path: Path, la_trace_path: Path) -> Dict[str, Any]:
    """Compare saved timestamps and grades with an independent pass over the wire trace."""
    def timestamp_matches(row: Mapping[str, Any], ns_key: str, cycle_key: str, t_ns: float) -> bool:
        # Cycles are nominal 50 MHz equivalents of the analyzer time.
        return (abs(row[ns_key] - round(t_ns)) <= TRACE_TIME_TOLERANCE_NS
                and abs(row[cycle_key] - round(t_ns / CLK_PERIOD_NS)) <= 1)

    try:
        la = parse_la_trace(la_trace_path)
        if la.contention_errors or la.marker_reach_b_errors:
            raise ValueError("analyzer recorded contention or a marker leak")
        count = 0
        missing_request = incomplete = False
        with truth_jsonl_path.open(encoding="utf-8") as stream:
            records = (json.loads(line) for line in stream if line.strip())
            hdr = next(records, {})
            if hdr.get("type") != "truth_header":
                raise ValueError("missing truth_header on line 1")
            if hdr.get("trace_sha256", la.trace_sha256) != la.trace_sha256:
                raise ValueError("analyzer recording differs from the one saved with the truth log")
            tolerance = (LIVE_MARKER_TOLERANCE_NS if hdr["platform"] == "fpga"
                         else TRACE_TIME_TOLERANCE_NS)

            for slot, start, end, exchanges in decode_trace_slots(hdr, la):
                sw = next(records, {})
                if (sw.get("type"), sw.get("slot"), sw.get("slot_kind"), sw.get("protocol"),
                        sw.get("planned_duration_ns")) != (
                    "slot_switch", slot.slot, slot.slot_kind, slot.protocol, slot.duration_ns,
                ):
                    raise ValueError(f"slot {slot.slot}: switch metadata disagrees with the schedule")
                if (not timestamp_matches(sw, "switch_t_ns", "switch_cycle", start)
                        or abs(sw["observed_window_ns"] - (end - start)) > TRACE_TIME_TOLERANCE_NS):
                    raise ValueError(f"slot {slot.slot}: switch timestamps disagree with the analyzer")
                if abs(end - start - slot.duration_ns) > tolerance:
                    raise ValueError(f"slot {slot.slot}: measured interval {end-start:.0f} ns "
                                     f"differs from scheduled {slot.duration_ns} ns")
                for observed in exchanges:
                    saved = next(records, {})
                    if saved.get("type") != "exchange":
                        raise ValueError(f"slot {slot.slot}: missing exchange in the truth log")
                    if not timestamp_matches(saved, "t_ns", "cycle", observed["t_ns"]):
                        raise ValueError(f"slot {slot.slot}: exchange timestamps disagree with the analyzer")
                    for field in ("reply_start_ns", "reply_end_ns"):
                        # Older v1 logs did not store reply timestamps. Still
                        # re-grade their values and deadlines from the recording.
                        if field in observed and (field in saved or hdr.get("reply_timing")):
                            times = saved[field]
                            if (len(times) != len(observed[field]) or any(
                                abs(s - t) > TRACE_TIME_TOLERANCE_NS for s, t in zip(times, observed[field])
                            )):
                                raise ValueError(f"slot {slot.slot}: reply timestamps disagree with the analyzer")
                    time_fields = {"t_ns", "cycle", "reply_start_ns", "reply_end_ns"}
                    if any(saved.get(k) != v for k, v in observed.items() if k not in time_fields):
                        raise ValueError(f"slot {slot.slot}: exchange disagrees with wire decode")
                    count += 1
                    missing_request |= observed["verdict"] == "missing_request"
                    incomplete |= observed["verdict"] == "incomplete_observation"

            if next(records, None) is not None:
                raise ValueError("truth log contains records beyond the decoded capture")
        if missing_request:
            raise ValueError("at least one protocol slot has no gradeable request")
        if incomplete:
            raise ValueError("incomplete observation: the sender stopped during a protocol slot")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"pass": False, "reason": str(exc)}

    return {
        "pass": True,
        "seed": hdr["seed"],
        "prng": hdr.get("prng"),
        "slots_verified": len(la.marker_rising_ns) - 1,
        "marker_pulses": la.marker_pulses,
        "exchanges_verified": count,
        "contention_errors": la.contention_errors,
        "marker_reach_b_errors": la.marker_reach_b_errors,
    }


def decode_trace_slots(
    header: Mapping[str, Any], la: LaTraceCapture,
) -> Iterator[Tuple[HopSlot, float, float, List[Dict[str, Any]]]]:
    schedule = generate_hop_schedule(HopScheduleConfig(**header["schedule_config"]))
    windows = _trace_slot_windows(la, len(schedule))
    noise_budget = SUPERVISOR_NOISE_ONSET_NS
    if header["reload_mode"] == "host-bridge":
        noise_budget = HOST_NOISE_ONSET_NS
        if header["platform"] == "fpga":
            noise_budget += LIVE_MARKER_TOLERANCE_NS
    busy_until = 0
    for slot, (start, end) in zip(schedule, windows):
        onset_budget = noise_budget
        if header["reload_mode"] == "host-bridge":
            # A completed EXEC has already released the sender. Its USB ACK
            # follows 64 capture clocks; allow the noise image's 67-clock lead-in.
            elapsed = header.get("host_reload_elapsed_ns", {}).get(str(slot.slot))
            if elapsed is not None:
                if type(elapsed) is not int or elapsed < 0:
                    raise ValueError(f"slot {slot.slot}: invalid measured host reload time")
                onset_budget = elapsed + 67 * CLK_PERIOD_NS
        exchanges = decode_slot_exchanges_from_signals(
            seed=header["seed"], slot_idx=slot.slot, slot_kind=slot.slot_kind, protocol=slot.protocol,
            a2b=la.a2b, b2a=la.b2a, w_start_ns=start, w_end_ns=end,
            peer_start_ns=max(start, busy_until), capture_end_ns=la.end_ns,
            noise_onset_budget_ns=onset_budget,
        )
        # A frame belongs to the slot containing its start. Exempt only the
        # portion of that same, already-logged observation after the next marker.
        busy_until = max((t for e in exchanges for t in e.get("reply_end_ns", ())), default=busy_until)
        yield slot, start, end, exchanges


def _truth_header(cfg: HopScheduleConfig, reload_mode: str, platform: str) -> Dict[str, Any]:
    return {
        "type": "truth_header",
        "schema": TRUTH_LOG_SCHEMA,
        "prng": PRNG_NAME,
        "seed": cfg.seed,
        "acquisition_id": uuid4().hex,
        "reload_mode": reload_mode,
        "platform": platform,
        "is_silicon": False,
        "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "board_a_clock_hz": 50_000_000,
        "board_b_fixed_bench_cfg": f"0x{BOARD_B_FIXED_BENCH_CFG:02x}",
        "schedule_config": asdict(cfg),
    }


def _write_trace_truth(
    header: Dict[str, Any], la_path: Path, truth_path: Path,
) -> Dict[str, Any]:
    la = parse_la_trace(la_path)
    header = {**header, "trace_sha256": la.trace_sha256, "reply_timing": "sender-poll-v1"}
    slots, exchanges = [], []
    first_failure = None
    correct = True
    saw_bad_echo = False
    is_rehearsal = header["platform"] == "fpga_rtl_sim_rehearsal"
    fixture = header.get("board_b_image") if is_rehearsal else None
    marker_pulses, contention, marker_leaks = la.marker_pulses, la.contention_errors, la.marker_reach_b_errors
    with truth_path.open("w", encoding="utf-8") as stream:
        def write(record: Dict[str, Any]) -> None:
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")

        write(header)
        for slot, start, end, slot_exchanges in decode_trace_slots(header, la):
            sw = slot.truth_switch(header["seed"], start, end)
            write(sw)
            for exchange in slot_exchanges:
                write(exchange)
                verdict = exchange["verdict"]
                good = verdict in {"ok", "interrupted", "none_expected"}
                correct &= good
                if fixture == "classify_rules":
                    good = verdict in ({"timeout", "interrupted"} if slot.protocol else {"none_expected"})
                elif (fixture == "peer_fixture" and slot.protocol == "uart" and verdict == "wrong"
                      and exchange["sent_value"] == f"0x{BAD_ECHO_REQUEST:02x}"
                      and exchange["reply_values"] == [exchange["sent_value"]] and not exchange["violations"]):
                    good = saw_bad_echo = True
                if not good and first_failure is None:
                    detail = ", ".join(exchange["violations"]) or verdict
                    first_failure = f"slot {slot.slot} at {exchange['t_ns']} ns: {detail}"
            if is_rehearsal:
                exchanges.extend(slot_exchanges)
            slots.append({**sw, "slot_label": slot.slot_label, "exchanges": len(slot_exchanges),
                          "verdicts": dict(Counter(e["verdict"] for e in slot_exchanges))})

    del la
    audit = verify_truth_log_against_la_trace(truth_path, la_path)
    if not audit["pass"]:
        first_failure = audit["reason"]
    elif fixture == "peer_fixture" and not saw_bad_echo and first_failure is None:
        first_failure = "the UART peer fixture did not produce its designated bad echo"
    return {
        **header, "pass": first_failure is None, "failure_reason": first_failure,
        "replies_correct": correct, "slots": slots, "exchanges": exchanges,
        "exchange_count": sum(slot["exchanges"] for slot in slots),
        "marker_pulses": marker_pulses, "contention_errors": contention,
        "marker_reach_b_errors": marker_leaks, "truth_log_path": str(truth_path),
        "la_trace_path": str(la_path), "verifier_audit": audit,
    }


# ===========================================================================
# 4. Two-Board Asynchronous-Clock `iverilog` Runners (Contention + Hopping)
# ===========================================================================


def _run_twoboard_sim_with_la(
    script_lines: Sequence[str],
    *,
    flash_a_bytes: Optional[bytes] = None,
    la_out_path: Optional[Path] = None,
) -> Tuple[Any, Any, Optional[LaTraceCapture], Path]:
    """Parse temporary traces before cleanup. Leave saved traces for the caller to parse."""
    import run_icepi_zero as runner

    iverilog = runner.find_sim_tool("iverilog")
    vvp = runner.find_sim_tool("vvp")
    verilog_sources = runner._common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_twoboard.v"]

    with tempfile.TemporaryDirectory(prefix="icepi_hop_twoboard_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_hop_twoboard.vvp"
        script_file = tmp_dir / "script.txt"
        resp_a = tmp_dir / "resp_a.txt"
        resp_b = tmp_dir / "resp_b.txt"
        la_file = la_out_path if la_out_path is not None else (tmp_dir / "la_trace.txt")

        subprocess.run(
            [iverilog, "-g2012", "-Wall", "-s", "tb_icepi_zero_twoboard", "-o", str(vvp_bin)]
            + [str(s) for s in verilog_sources],
            check=True,
        )
        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")

        vvp_cmd = [
            vvp,
            str(vvp_bin),
            f"+SCRIPT={script_file}",
            f"+RESP_A={resp_a}",
            f"+RESP_B={resp_b}",
            f"+LA_TRACE={la_file}",
        ]
        if flash_a_bytes is not None:
            flash_a_hex = tmp_dir / "flash_a.hex"
            write_readmemh_bytes(flash_a_bytes, flash_a_hex)
            vvp_cmd.append(f"+FLASH_A={flash_a_hex}")

        subprocess.run(vvp_cmd, check=True)

        bytes_a = bytes(
            int(ln.strip(), 16) for ln in resp_a.read_text(encoding="utf-8").splitlines() if ln.strip()
        )
        bytes_b = bytes(
            int(ln.strip(), 16) for ln in resp_b.read_text(encoding="utf-8").splitlines() if ln.strip()
        )
        if la_out_path is None:
            la_cap = parse_la_trace(la_file)
            saved_la = tmp_dir / "unused"
        else:
            la_cap = None
            saved_la = la_out_path

    return (
        runner._ByteCursor(bytes_a, "Board A"),
        runner._ByteCursor(bytes_b, "Board B"),
        la_cap,
        saved_la,
    )


def run_twoboard_contention_and_idle_audit() -> Dict[str, Any]:
    """Check reset and unplugged idle, plus simultaneous UART/CAN lane drive."""
    import run_icepi_zero as runner

    codec = runner.HostBridgeCodec
    uart = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_sender.hex")
    can = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_sender.hex")
    lines: List[str] = []

    def tx(target: str, pkt: bytes, response_bytes: int) -> None:
        lines.extend(f"{target} {b:02x}" for b in pkt)
        lines.append(f"{target.lower()} {response_bytes}")

    # Read actual harness inputs before either board's bench mode is configured.
    lines.extend([f"W {JUMPER_ONEWAY_ALL4:02x}", "D 32"])
    for board in ("A", "B"):
        tx(board, codec.encode_read_pins(), 8)

    # A is still in reset. Drive a low into its CAN combiner with the
    # corresponding jumper disconnected, while keeping A->B lane 2 connected.
    lines.extend(["W 34", "L 1"])
    tx("A", codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_CAN_SHARED), 3)
    lines.append("D 32")
    for board in ("A", "B"):
        tx(board, codec.encode_read_pins(), 8)
    lines.extend(["L 0", "W 00", "D 32"])
    for board in ("A", "B"):
        tx(board, codec.encode_read_pins(), 8)

    lines.append(f"W {JUMPER_ONEWAY_ALL4:02x}")
    tx("B", codec.encode_set_bench(BOARD_B_FIXED_BENCH_CFG), 3)
    image_pairs = ((uart, can), (can, uart))
    for a_words, b_words in image_pairs:
        for board, words in (("A", a_words), ("B", b_words)):
            tx(board, codec.encode_stage_prog(words), 6)
            tx(board, codec.encode_exec(runner.compute_pm_crc(words), 200,
                                       hold_reset_after=False), 7)
        tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT), 4)
        lines.extend(["E 22", "D 30000", "E 22"])
    tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE), 4)
    lines.append("D 200")

    cur_a, cur_b, la_cap, _ = _run_twoboard_sim_with_la(lines)
    assert la_cap is not None

    def read_lanes(cursor: Any) -> int:
        return (codec.decode_read_pins(cursor.take(8))["ui_ext_sync"] >> 1) & 0x0F

    startup_a, startup_b = read_lanes(cur_a), read_lanes(cur_b)
    codec.decode_set_bench(cur_a.take(3))
    can_reset_a, can_reset_b = read_lanes(cur_a), read_lanes(cur_b)
    unplugged_a, unplugged_b = read_lanes(cur_a), read_lanes(cur_b)
    codec.decode_set_bench(cur_b.take(3))
    for seq, (a_words, b_words) in enumerate(image_pairs, start=1):
        for board, cursor, words in (("A", cur_a, a_words), ("B", cur_b, b_words)):
            codec.check_stage_prog(cursor.take(6), board=board, words=words)
            codec.check_exec_started(cursor.take(7), board=board, expected_crc=runner.compute_pm_crc(words))
        if decode_pulse_marker(cur_a.take(4))[1] != seq:
            raise AssertionError(f"missing mismatch marker {seq}")
    if decode_pulse_marker(cur_a.take(4))[1] != 3:
        raise AssertionError("missing mute marker")
    cur_a.assert_done()
    cur_b.assert_done()

    mismatch_edges = [
        (len(_slice_signal(la_cap.a2b[1], t0, t1).transitions),
         len(_slice_signal(la_cap.b2a[1], t0, t1).transitions))
        for t0, t1 in zip(la_cap.marker_rising_ns, la_cap.marker_rising_ns[1:])
    ]
    return {
        "pass": (
            (startup_a, startup_b, can_reset_a, can_reset_b) == (0xf, 0xf, 0xd, 0xf)
            and unplugged_a == unplugged_b == 0xf
            and len(mismatch_edges) == 2 and all(min(pair) >= 2 for pair in mismatch_edges)
            and la_cap.contention_errors == la_cap.marker_reach_b_errors == 0
            and la_cap.marker_pulses == 3
        ),
        "startup_lanes": [startup_a, startup_b],
        "can_reset_lanes": [can_reset_a, can_reset_b],
        "mismatch_edges": mismatch_edges,
        "unplugged_lanes_a": f"0x{unplugged_a:x}",
        "unplugged_lanes_b": f"0x{unplugged_b:x}",
        "contention_errors": la_cap.contention_errors,
        "marker_reach_b_errors": la_cap.marker_reach_b_errors,
        "marker_pulses": la_cap.marker_pulses,
        "expected_marker_pulses": 3,
    }


def _build_bad_echo_uart_peer_words() -> List[int]:
    """Echo one late request incorrectly without interrupting the peer."""
    src = (REPO_ROOT / "firmware" / "asm" / "uart_peer.asm").read_text(encoding="utf-8")
    target = "        LDI   R1, 0x5A\n        XOR   R0, R1"
    if src.count(target) != 1:
        raise RuntimeError("expected single XOR 0x5A site in uart_peer.asm")
    mutated = src.replace(target, f"""        LDI   R1, 0x{BAD_ECHO_REQUEST:02x}
        MOV   R2, R0
        XOR   R2, R1
        BZ    fixture_echo
{target}
fixture_echo:""")
    return asm.assemble_text(mutated, "uart_peer_bad_echo").words


def run_twoboard_seeded_hop_simulation(
    *,
    seed: int = 887,
    num_slots: int = 5,
    reload_mode: str = "supervisor",
    inject_wrong_uart_reply: bool = False,
    out_dir: Optional[Path] = None,
    attempt_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Rehearse seeded hops with B running one fixed passive classifier image.

    The UART-only negative fixture also starts B once and corrupts a
    designated reply in the running peer image.
    """
    import run_icepi_zero as runner

    if reload_mode not in ("supervisor", "host-bridge"):
        raise ValueError(f"unknown reload mode: {reload_mode!r}")

    codec = runner.HostBridgeCodec
    cfg = HopScheduleConfig(
        seed=seed, num_slots=num_slots, mean_interval_s=0.008, jitter_pct=0.20,
        protocols=("uart",) if inject_wrong_uart_reply else ("uart", "can"),
        include_silence=not inject_wrong_uart_reply, include_noise=not inject_wrong_uart_reply,
    )
    schedule = generate_hop_schedule(cfg)
    words_dir = REPO_ROOT / "firmware" / "build"
    a_images = {
        "uart": runner.parse_hex_words(words_dir / "uart_sender.hex"),
        "can": runner.parse_hex_words(words_dir / "can_sender.hex"),
        "noise": runner.parse_hex_words(SCRIPT_DIR / "firmware" / "board_a_noise.hex"),
    }
    b_image = (_build_bad_echo_uart_peer_words() if inject_wrong_uart_reply
               else runner.parse_hex_words(words_dir / "classify_rules.hex"))

    lines: List[str] = [f"W {JUMPER_ONEWAY_ALL4:02x}"]
    responses: Dict[str, List[Any]] = {"A": [], "B": []}

    def tx(target: str, pkt: bytes, count: int, decode: Any) -> None:
        lines.extend(f"{target} {b:02x}" for b in pkt)
        lines.append(f"{target.lower()} {count}")
        responses[target].append((count, decode))

    def stage(target: str, words: List[int]) -> None:
        tx(target, codec.encode_stage_prog(words), 6,
           partial(codec.check_stage_prog, board=target, words=words))

    def run(target: str, words: List[int]) -> None:
        crc = runner.compute_pm_crc(words)
        tx(target, codec.encode_exec(crc, 64, hold_reset_after=False),
           7, partial(codec.check_exec_started, board=target, expected_crc=crc))

    def marker(flags: int, previous_cycles: int, seq: int) -> None:
        lines.extend([f"M {flags:02x} {previous_cycles}", "a 4"])

        def check_marker(response: bytes) -> None:
            if decode_pulse_marker(response) != (flags, seq & 0xff):
                raise AssertionError(f"incorrect marker response at sequence {seq}")

        responses["A"].append((4, check_marker))

    tx("B", codec.encode_set_bench(BOARD_B_FIXED_BENCH_CFG), 3, codec.decode_set_bench)
    stage("B", b_image)
    run("B", b_image)
    flash_a_bytes = None
    if reload_mode == "supervisor":
        flash_a_bytes = build_board_a_flash_image()
        tx("A", codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE),
           3, codec.decode_set_bench)
        tx("A", codec.encode_set_cfg(0, 0x20, 0xff), 5, codec.decode_set_cfg)
        tx("A", codec.encode_exec(0, 125_000, serial_load=False, check_crc=False,
                                   run_capture=False, hold_reset_after=False),
           7, partial(codec.check_exec_started, board="A", expected_crc=None))
        lines.append("D 125000")

    previous_cycles = 0
    for slot in schedule:
        if reload_mode == "host-bridge" and slot.slot_kind != "silence":
            stage("A", a_images[slot.slot_label])

        marker(_slot_marker_flags(slot, reload_mode), previous_cycles, slot.slot + 1)
        if reload_mode == "host-bridge" and slot.slot_kind != "silence":
            run("A", a_images[slot.slot_label])

        previous_cycles = slot.duration_cycles

    marker(STOP_MARKER_FLAGS, previous_cycles, len(schedule) + 1)
    work_dir = Path(out_dir) if out_dir is not None else Path(tempfile.mkdtemp(prefix="board_a_hop_out_"))
    work_dir.mkdir(parents=True, exist_ok=True)
    la_path = work_dir / "la_trace.txt"
    cur_a, cur_b, _, _ = _run_twoboard_sim_with_la(lines, flash_a_bytes=flash_a_bytes, la_out_path=la_path)
    for target, cursor in (("A", cur_a), ("B", cur_b)):
        for count, decode in responses[target]:
            decode(cursor.take(count))
        cursor.assert_done()

    header = _truth_header(cfg, reload_mode, "fpga_rtl_sim_rehearsal")
    header["board_b_clock_hz"] = 50_050_000
    header["board_b_image"] = "peer_fixture" if inject_wrong_uart_reply else "classify_rules"
    if attempt_id is not None:
        header["attempt_id"] = attempt_id
    return _write_trace_truth(header, la_path, work_dir / "board_a_truth.jsonl")


# ===========================================================================
# 5. Live Hardware USB-UART Board A Hopper (`--port`)
# ===========================================================================


@contextmanager
def _open_hop_controller(port_a: str, port_b: str, baud: int, max_program_words: int) -> Iterator[Any]:
    """Verify both lane wrappers, set B's fixed mapping and guard A until close."""
    import run_icepi_zero as runner

    with (
        runner.open_serial_port(port=port_a, baud=baud, timeout=5.0) as ser,
        runner.open_serial_port(port=port_b, baud=baud, timeout=5.0) as peer,
    ):
        for board, port in (("A", ser), ("B", peer)):
            port.reset_input_buffer()
            port.write(runner.HostBridgeCodec.encode_ping())
            _, version, status = runner.HostBridgeCodec.decode_ping(port.read(8))
            if board == "A":
                runner.check_program_capacity(max_program_words, status)
            if not status & runner.PING_CAP_ONEWAY_LANES:
                raise RuntimeError(f"Board {board} ICP2 v{version} lacks the one-way lane capability")

        # Configure the fixed lane mapping once, preserving B's running image.
        peer.write(runner.HostBridgeCodec.encode_set_bench(BOARD_B_FIXED_BENCH_CFG))
        if runner.HostBridgeCodec.decode_set_bench(peer.read(3)) != BOARD_B_FIXED_BENCH_CFG:
            raise RuntimeError("Board B did not acknowledge its fixed lane mapping")

        try:
            yield ser
        except BaseException:
            # The bridge may already be transmitting even if its ACK was
            # lost. Bypass scheduling and try the atomic reset + mute while
            # A's port is open, retaining the acquisition's original error.
            with suppress(Exception):
                ser.write(encode_pulse_marker(STOP_MARKER_FLAGS))
                ser.read(4)
            raise


def run_hardware_board_a_hopper(
    *,
    port_a: str,
    port_b: str,
    baud: int,
    seed: int,
    num_slots: int,
    mean_interval_s: float,
    jitter_pct: float,
    reload_mode: str,
    schedule_path: Path,
) -> Dict[str, Any]:
    """Run the boards while an external analyzer captures both lane rows and the marker."""
    import run_icepi_zero as runner

    if port_a == port_b:
        raise ValueError("Board A and Board B need distinct serial ports")
    if reload_mode not in ("supervisor", "host-bridge"):
        raise ValueError(f"unknown reload mode: {reload_mode!r}")

    cfg = HopScheduleConfig(
        seed=seed, num_slots=num_slots, mean_interval_s=mean_interval_s, jitter_pct=jitter_pct,
    )
    schedule = generate_hop_schedule(cfg)
    header = _truth_header(cfg, reload_mode, "fpga")

    # A failed acquisition must not leave the preceding schedule eligible for grading.
    header["control_status"] = "pending"
    schedule_path.parent.mkdir(parents=True, exist_ok=True)
    schedule_path.write_text(json.dumps(header, indent=2) + "\n", encoding="utf-8")

    codec = runner.HostBridgeCodec
    words_dir = REPO_ROOT / "firmware" / "build"
    images = {
        "uart": runner.parse_hex_words(words_dir / "uart_sender.hex"),
        "can": runner.parse_hex_words(words_dir / "can_sender.hex"),
        "noise": runner.parse_hex_words(SCRIPT_DIR / "firmware" / "board_a_noise.hex"),
    } if reload_mode == "host-bridge" else {}

    max_words = max(map(len, images.values()), default=0)
    with _open_hop_controller(port_a, port_b, baud, max_words) as ser:
        def send(command: bytes, count: int) -> bytes:
            ser.write(command)
            return ser.read(count)

        def pulse(flags: int, deadline_ns: int, sequence: Optional[int]) -> Tuple[int, int]:
            remaining_ns = deadline_ns - time.monotonic_ns()
            if remaining_ns > 0:
                time.sleep(remaining_ns / 1e9)
            sent_ns = time.monotonic_ns()
            if deadline_ns and sent_ns - deadline_ns > LIVE_MARKER_TOLERANCE_NS:
                raise RuntimeError("missed the scheduled marker deadline")
            echo, seq = decode_pulse_marker(send(encode_pulse_marker(flags), 4))
            if echo != flags or (sequence is not None and seq != (sequence & 0xff)):
                raise RuntimeError("marker response disagrees with the scheduled switch")
            return sent_ns, seq

        if reload_mode == "supervisor":
            codec.decode_set_bench(send(codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE), 3))
            codec.decode_set_cfg(send(codec.encode_set_cfg(0, 0x20, 0xff), 5))
            boot = codec.encode_exec(0, 125_000, serial_load=False, check_crc=False,
                                     run_capture=False, hold_reset_after=False)
            codec.check_exec_started(send(boot, 7), board="A", expected_crc=None)
            time.sleep(0.010)

        origin_ns, first_seq = 0, None
        for slot in schedule:
            load_image = reload_mode == "host-bridge" and slot.slot_kind != "silence"
            if load_image:
                # Stage while the preceding image runs. EXEC after the marker
                # keeps USB upload time off the switch deadline.
                words = images[slot.slot_label]
                codec.check_stage_prog(send(codec.encode_stage_prog(words), 6), board="A", words=words)

            deadline = origin_ns + slot.start_t_ns if first_seq is not None else 0
            sent_ns, seq = pulse(_slot_marker_flags(slot, reload_mode), deadline,
                                 first_seq + slot.slot if first_seq is not None else None)
            if first_seq is None:
                origin_ns, first_seq = sent_ns, seq
            if load_image:
                crc = runner.compute_pm_crc(words)
                exec_cmd = codec.encode_exec(crc, 64, hold_reset_after=False)
                codec.check_exec_started(send(exec_cmd, 7), board="A", expected_crc=crc)
                header.setdefault("host_reload_elapsed_ns", {})[str(slot.slot)] = time.monotonic_ns() - sent_ns

        pulse(STOP_MARKER_FLAGS,
              origin_ns + schedule[-1].start_t_ns + schedule[-1].duration_ns,
              first_seq + len(schedule))

    header["control_status"] = "completed"
    schedule_path.write_text(json.dumps(header, indent=2) + "\n", encoding="utf-8")
    return header


def decode_hardware_hop_capture(
    schedule_path: Path, trace_path: Path, truth_path: Path, *, attempt_id: Optional[str] = None,
) -> Dict[str, Any]:
    schedule_bytes = schedule_path.read_bytes()
    header = json.loads(schedule_bytes)
    if (header.get("schema"), header.get("platform"), header.get("control_status")) != (
        TRUTH_LOG_SCHEMA, "fpga", "completed",
    ):
        raise ValueError("expected the schedule file from a completed physical hop")
    header.setdefault("acquisition_id", hashlib.sha256(schedule_bytes).hexdigest())
    if attempt_id is not None:
        header["attempt_id"] = attempt_id
    return _write_trace_truth(header, trace_path, truth_path)
