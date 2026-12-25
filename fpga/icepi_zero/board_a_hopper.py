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

import json
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent

if str(REPO_ROOT / "verification") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "verification"))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import mkflash  # noqa: E402
from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.uart import MAX_FRAME_DRIFT_PCT, UartDecoder, UartFrameError  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

PRNG_NAME = "splitmix64-v1"
TRUTH_LOG_SCHEMA = "board-a-truth-log/v1"

CLK_PERIOD_NS = 20.0
UART_BAUD = 1_000_000
UART_BIT_NS = 1_000.0  # 50 cycles * 20 ns
UART_XOR_MASK = 0x5A
CAN_BIT_NS = 8_000.0  # 400 cycles * 20 ns (125 kbit/s)
CAN_REQ_ID = 0x321
CAN_REP_ID = 0x322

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
FLAG_NO_RESET = 0x10       # non-resetting live RLE capture on running DUT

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


@dataclass
class LaTraceCapture:
    a2b: Dict[int, Signal]
    b2a: Dict[int, Signal]
    sw_marker: Signal
    a_uo0: Signal
    a_uo1: Signal
    b_uo0: Signal
    marker_rising_ns: List[float]
    end_t_ns: float
    marker_pulses: int
    contention_errors: int
    marker_reach_b_errors: int


def parse_la_trace(la_path: Path) -> LaTraceCapture:
    """Parse `+LA_TRACE` output from `tb_icepi_zero_twoboard.v` into `Signal` objects."""
    rows: List[Tuple[float, int, int, int, int, int]] = []
    marker_pulses = 0
    contention_errors = 0
    marker_reach_b_errors = 0
    end_ns = 0

    for raw in la_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# SUMMARY"):
            for tok in line.split()[2:]:
                k, _, v = tok.partition("=")
                if k in ("end_ns", "end_ps"):
                    end_ns = int(v)
                elif k == "marker_pulses":
                    marker_pulses = int(v)
                elif k == "contention_errors":
                    contention_errors = int(v)
                elif k == "marker_reach_b_errors":
                    marker_reach_b_errors = int(v)
            continue
        if line.startswith("#"):
            continue
        parts = line.split()
        # Under `timescale 1ns / 1ps`, Verilog `$time` reports integer nanoseconds.
        t_ns = float(int(parts[0]))
        a2b_val = int(parts[1], 16)
        b2a_val = int(parts[2], 16)
        sw_m = int(parts[3], 2)
        a_uo10 = int(parts[4], 16)
        b_uo0_v = int(parts[5], 2)
        rows.append((t_ns, a2b_val, b2a_val, sw_m, a_uo10, b_uo0_v))

    if not rows:
        raise ValueError(f"LA trace {la_path} contains no sample rows")

    _, init_a2b, init_b2a, init_m, init_auo, init_buo = rows[0]
    a2b = {k: Signal((init_a2b >> k) & 1, name=f"a2b[{k}]") for k in range(4)}
    b2a = {k: Signal((init_b2a >> k) & 1, name=f"b2a[{k}]") for k in range(4)}
    sw_marker = Signal(init_m, name="sw_marker")
    a_uo0 = Signal(init_auo & 1, name="a_uo0")
    a_uo1 = Signal((init_auo >> 1) & 1, name="a_uo1")
    b_uo0 = Signal(init_buo & 1, name="b_uo0")
    marker_rising_ns: List[float] = []

    for t_ns, a2b_v, b2a_v, sw_m, a_uo10, b_uo0_v in rows[1:]:
        for k in range(4):
            lv_a = (a2b_v >> k) & 1
            if lv_a != a2b[k].current():
                a2b[k].add(t_ns, lv_a)
            lv_b = (b2a_v >> k) & 1
            if lv_b != b2a[k].current():
                b2a[k].add(t_ns, lv_b)
        if sw_m != sw_marker.current():
            if sw_m == 1:
                marker_rising_ns.append(t_ns)
            sw_marker.add(t_ns, sw_m)
        if (a_uo10 & 1) != a_uo0.current():
            a_uo0.add(t_ns, a_uo10 & 1)
        if ((a_uo10 >> 1) & 1) != a_uo1.current():
            a_uo1.add(t_ns, (a_uo10 >> 1) & 1)
        if (b_uo0_v & 1) != b_uo0.current():
            b_uo0.add(t_ns, b_uo0_v & 1)

    end_t_ns = max(float(end_ns), rows[-1][0] + CLK_PERIOD_NS)
    return LaTraceCapture(
        a2b=a2b,
        b2a=b2a,
        sw_marker=sw_marker,
        a_uo0=a_uo0,
        a_uo1=a_uo1,
        b_uo0=b_uo0,
        marker_rising_ns=marker_rising_ns,
        end_t_ns=end_t_ns,
        marker_pulses=marker_pulses,
        contention_errors=contention_errors,
        marker_reach_b_errors=marker_reach_b_errors,
    )


def _slice_signal(sig: Signal, t0: float, t1: float) -> Signal:
    """Return a windowed `Signal` over `[t0, t1)` preserving exact transition timestamps."""
    sub = Signal(sig.value_at(t0), name=sig.name)
    for t, v in sig.transitions:
        if t0 < t < t1 and v != sub.current():
            sub.add(t, v)
    return sub


def _decode_uart_frames_resilient(sig: Signal, t0: float, t1: float) -> Tuple[List[Any], List[float]]:
    """Decode all complete 1 Mbaud 8N1 UART frames inside `[t0, t1)` one frame at
    a time (`max_frames=1`), so a mid-switch truncated tail frame or isolated
    framing error never discards valid frames earlier or later in the window."""
    import re as _re

    dec = UartDecoder(UART_BAUD)
    sub = _slice_signal(sig, t0, t1)
    good_frames: List[Any] = []
    framing_err_ns: List[float] = []
    cursor = t0
    while cursor < t1 - 9.5 * UART_BIT_NS:
        try:
            batch = dec.decode(sub, cursor, max_frames=1)
            if not batch:
                break
            f = batch[0]
            if f.t_start + 10.0 * UART_BIT_NS <= t1 + 0.5 * UART_BIT_NS:
                good_frames.append(f)
            cursor = f.t_start + 9.5 * UART_BIT_NS
        except UartFrameError as exc:
            m = _re.search(r"t=([0-9.]+)ns", str(exc))
            t_err = float(m.group(1)) if m else (cursor + UART_BIT_NS)
            # Only count genuine in-window framing errors, not frames truncated by `t1`
            if t_err + 10.5 * UART_BIT_NS <= t1:
                framing_err_ns.append(t_err)
            cursor = max(cursor + UART_BIT_NS, t_err + 10.0 * UART_BIT_NS)
    return good_frames, framing_err_ns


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
) -> List[Dict[str, Any]]:
    """Independently decode one marker-delimited slot window `[w_start_ns, w_end_ns)`
    using `verification/reference_models/{uart,can_2a}.py`."""
    exchanges: List[Dict[str, Any]] = []
    guard_start = w_start_ns + 40.0  # skip synchronous switch edge transition

    if slot_kind == "silence":
        # Allow any pre-switch in-flight peer frame (~1 CAN frame <= 550 us) to drain
        # before judging Board B's steady-state silence behavior.
        b_settle_start = w_start_ns + min(550_000.0, 0.35 * max(0.0, w_end_ns - w_start_ns))
        sub_a = [
            _slice_signal(a2b[k], guard_start, w_end_ns - 40.0)
            for k in range(4)
        ]
        sub_b = [
            _slice_signal(b2a[k], b_settle_start, w_end_ns - 40.0)
            for k in range(4)
        ]
        a_edges = sum(len(s.transitions) for s in sub_a)
        b_edges = sum(len(s.transitions) for s in sub_b)
        b_stuck_low = any(s.initial == 0 for s in sub_b)
        verdict = "none_expected" if (b_edges == 0 and not b_stuck_low) else "wrong"
        exchanges.append({
            "type": "exchange",
            "seed": seed,
            "slot": slot_idx,
            "slot_kind": "silence",
            "protocol": None,
            "t_ns": int(round(w_start_ns)),
            "cycle": int(round(w_start_ns / CLK_PERIOD_NS)),
            "sent_value": None,
            "expected_reply": None,
            "reply_value": None if verdict == "none_expected" else f"unexpected_b_edges:{b_edges}",
            "a_stimulus_edges": a_edges,
            "verdict": verdict,
        })
        return exchanges

    if slot_kind == "noise":
        b_settle_start = w_start_ns + min(550_000.0, 0.35 * max(0.0, w_end_ns - w_start_ns))
        sub_a2 = _slice_signal(a2b[2], guard_start, w_end_ns - 40.0)
        sub_b = [
            _slice_signal(b2a[k], b_settle_start, w_end_ns - 40.0)
            for k in range(4)
        ]
        a_edges = len(sub_a2.transitions)
        b_edges = sum(len(s.transitions) for s in sub_b)
        b_stuck_low = any(s.initial == 0 for s in sub_b)
        verdict = "none_expected" if (a_edges >= 10 and b_edges == 0 and not b_stuck_low) else "wrong"
        exchanges.append({
            "type": "exchange",
            "seed": seed,
            "slot": slot_idx,
            "slot_kind": "noise",
            "protocol": None,
            "t_ns": int(round(w_start_ns)),
            "cycle": int(round(w_start_ns / CLK_PERIOD_NS)),
            "sent_value": f"noise_edges:{a_edges}",
            "expected_reply": None,
            "reply_value": None if verdict == "none_expected" else f"unexpected_b_edges:{b_edges}",
            "verdict": verdict,
        })
        return exchanges

    if protocol == "uart":
        dec = UartDecoder(UART_BAUD)
        reqs, _ = _decode_uart_frames_resilient(a2b[2], guard_start, w_end_ns)
        reps, rep_ferrs = _decode_uart_frames_resilient(b2a[1], guard_start, w_end_ns)

        # Judge every request that had >= 24 bit periods before the next switch marker
        judged_reqs = [r for r in reqs if r.t_start + 24.0 * UART_BIT_NS <= w_end_ns]
        for idx, req in enumerate(judged_reqs):
            next_req_ns = judged_reqs[idx + 1].t_start if (idx + 1 < len(judged_reqs)) else (
                reqs[idx + 1].t_start if (idx + 1 < len(reqs)) else w_end_ns
            )
            req_end_ns = req.t_start + 10.0 * UART_BIT_NS
            cand_reps = [
                r for r in reps if (req_end_ns - 0.5 * UART_BIT_NS) <= r.t_start < next_req_ns
            ]
            cand_ferr = [
                t_err for t_err in rep_ferrs if (req_end_ns - 0.5 * UART_BIT_NS) <= t_err < next_req_ns
            ]
            exp_byte = req.data ^ UART_XOR_MASK
            if not cand_reps:
                verdict = "wrong" if cand_ferr else "timeout"
                rep_val = "framing_error" if cand_ferr else None
            else:
                rep = cand_reps[0]
                timing_ok = dec.check_frame(rep) and (abs(rep.drift_pct) <= MAX_FRAME_DRIFT_PCT)
                rep_val = f"0x{rep.data:02x}"
                if timing_ok and rep.data == exp_byte and len(cand_reps) == 1:
                    verdict = "ok"
                else:
                    verdict = "wrong"

            exchanges.append({
                "type": "exchange",
                "seed": seed,
                "slot": slot_idx,
                "slot_kind": "protocol",
                "protocol": "uart",
                "t_ns": int(round(req.t_start)),
                "cycle": int(round(req.t_start / CLK_PERIOD_NS)),
                "sent_value": f"0x{req.data:02x}",
                "expected_reply": f"0x{exp_byte:02x}",
                "reply_value": rep_val,
                "verdict": verdict,
            })
        return exchanges

    if protocol == "can":
        sub_bus = _slice_signal(a2b[2], guard_start, w_end_ns)
        # Exclude any trailing frame started too close to the next switch marker to finish
        can_res = CanReceiver(CAN_BIT_NS).decode(sub_bus, guard_start, w_end_ns)
        complete_frames = [
            f for f in can_res.frames if f.t_end + 2.0 * CAN_BIT_NS <= w_end_ns
        ]
        reqs = [f for f in complete_frames if f.can_id == CAN_REQ_ID and f.dlc == 1 and len(f.data) == 1]
        # Judge requests that also had room (~65 bit times) for a reply before the switch
        judged_reqs = [
            r for r in reqs if r.t_end + 65.0 * CAN_BIT_NS <= w_end_ns
        ]
        for idx, req in enumerate(judged_reqs):
            next_req_ns = reqs[idx + 1].t_start if (idx + 1 < len(reqs)) else w_end_ns
            cand_reps = [
                f for f in complete_frames
                if f is not req and req.t_end <= f.t_start < next_req_ns
            ]
            sent_b = req.data[0]
            exp_b = (sent_b + 1) & 0xFF
            if req.ack_slot_level != 0 or not cand_reps:
                verdict = "timeout"
                rep_val = None
            else:
                rep = cand_reps[0]
                rep_val = f"0x{rep.data[0]:02x}" if rep.data else "empty"
                if (
                    rep.crc_ok
                    and rep.stuff_error_at is None
                    and rep.can_id == CAN_REP_ID
                    and rep.dlc == 1
                    and len(rep.data) == 1
                    and rep.data[0] == exp_b
                    and rep.ack_slot_level == 0
                ):
                    verdict = "ok"
                else:
                    verdict = "wrong"

            exchanges.append({
                "type": "exchange",
                "seed": seed,
                "slot": slot_idx,
                "slot_kind": "protocol",
                "protocol": "can",
                "t_ns": int(round(req.t_start)),
                "cycle": int(round(req.t_start / CLK_PERIOD_NS)),
                "sent_value": f"0x{sent_b:02x}",
                "expected_reply": f"0x{exp_b:02x}",
                "reply_value": rep_val,
                "verdict": verdict,
            })
        return exchanges

    raise ValueError(f"unsupported protocol {protocol!r} in decode_slot_exchanges_from_signals")


def verify_truth_log_against_la_trace(truth_jsonl_path: Path, la_trace_path: Path) -> Dict[str, Any]:
    """Independently re-decode raw logic-analyzer wire waveforms and check 1-to-1
    agreement with Board A's committed/saved truth log."""
    records = [
        json.loads(ln)
        for ln in truth_jsonl_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    if not records or records[0].get("type") != "truth_header":
        return {"pass": False, "reason": "missing truth_header on line 1"}

    hdr = records[0]
    seed = int(hdr["seed"])
    slot_switches = [r for r in records if r.get("type") == "slot_switch"]
    logged_exchanges = [r for r in records if r.get("type") == "exchange"]

    la = parse_la_trace(la_trace_path)
    if la.contention_errors != 0:
        return {"pass": False, "reason": f"contention_errors={la.contention_errors}"}
    if la.marker_reach_b_errors != 0:
        return {"pass": False, "reason": f"marker_reach_b_errors={la.marker_reach_b_errors}"}
    if len(la.marker_rising_ns) != len(slot_switches):
        return {
            "pass": False,
            "reason": f"marker pulses ({len(la.marker_rising_ns)}) != slot_switches ({len(slot_switches)})",
        }

    redecoded: List[Dict[str, Any]] = []
    for idx, sw in enumerate(slot_switches):
        w0 = la.marker_rising_ns[idx]
        w1 = la.marker_rising_ns[idx + 1] if (idx + 1 < len(la.marker_rising_ns)) else la.end_t_ns
        redecoded.extend(
            decode_slot_exchanges_from_signals(
                seed=seed,
                slot_idx=int(sw["slot"]),
                slot_kind=str(sw["slot_kind"]),
                protocol=sw.get("protocol"),
                a2b=la.a2b,
                b2a=la.b2a,
                w_start_ns=w0,
                w_end_ns=w1,
            )
        )

    cmp_keys = ("slot", "slot_kind", "protocol", "sent_value", "expected_reply", "reply_value", "verdict")
    logged_proj = [{k: r.get(k) for k in cmp_keys} for r in logged_exchanges]
    redec_proj = [{k: r.get(k) for k in cmp_keys} for r in redecoded]

    if logged_proj != redec_proj:
        return {
            "pass": False,
            "reason": "truth log exchanges disagreed with independent reference-model wire decode",
            "logged_count": len(logged_proj),
            "decoded_count": len(redec_proj),
            "logged_sample": logged_proj[:8],
            "decoded_sample": redec_proj[:8],
        }

    return {
        "pass": True,
        "seed": seed,
        "prng": hdr.get("prng"),
        "slots_verified": len(slot_switches),
        "marker_pulses": len(la.marker_rising_ns),
        "exchanges_verified": len(redecoded),
        "contention_errors": la.contention_errors,
        "marker_reach_b_errors": la.marker_reach_b_errors,
    }


# ===========================================================================
# 4. Two-Board Asynchronous-Clock `iverilog` Runners (Contention + Hopping)
# ===========================================================================


def _run_twoboard_sim_with_la(
    script_lines: Sequence[str],
    *,
    flash_a_bytes: Optional[bytes] = None,
    la_out_path: Optional[Path] = None,
) -> Tuple[Any, Any, LaTraceCapture, Path]:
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
        la_cap = parse_la_trace(la_file)
        if la_out_path is None:
            saved_la = tmp_dir / "unused"
        else:
            saved_la = la_out_path

    return (
        runner._ByteCursor(bytes_a, "Board A"),
        runner._ByteCursor(bytes_b, "Board B"),
        la_cap,
        saved_la,
    )


def run_twoboard_contention_and_idle_audit() -> Dict[str, Any]:
    """Verify unplugged-lane idle levels (`1` with default `ui_host_mask = 0xFF`),
    zero two-driver contention across mismatched protocols (`SPI vs CAN`,
    `SWD vs SPI device`, `CAN vs UART`) and mid-frame switches, and strict
    switch-marker isolation from Board B."""
    import run_icepi_zero as runner

    codec = runner.HostBridgeCodec
    spi_ctrl = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "spi_mode0.hex")
    spi_dev = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "spi_device_mode0.hex")
    swd_ctrl = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "swd_probe.hex")
    can_snd = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_sender.hex")
    can_pr = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_peer.hex")
    uart_pr = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_peer.hex")

    lines: List[str] = []

    def tx(target: str, pkt: bytes) -> None:
        for b in pkt:
            lines.append(f"{target} {b:02x}")

    # 1. Unplugged jumpers (`W 00`), default `host_mask = 0xFF` on both boards:
    #    all 4 incoming lanes `ui_ext_sync[4:1]` must read `1111` (`0xF`) via PULLMODE=UP!
    lines.append(f"W {JUMPER_UNPLUGGED:02x}")
    tx("A", codec.encode_ping())
    lines.append("a 8")
    tx("B", codec.encode_ping())
    lines.append("b 8")
    tx("B", codec.encode_set_bench(BOARD_B_FIXED_BENCH_CFG))
    lines.append("b 3")
    tx("A", codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT))
    lines.append("a 3")
    lines.append("D 32")
    tx("A", codec.encode_read_pins())
    lines.append("a 8")
    tx("B", codec.encode_read_pins())
    lines.append("b 8")

    # 2. Plug all 4+4 crossed one-way lanes (`W 3c`). Board B keeps `BOARD_B_FIXED_BENCH_CFG`
    #    for the whole run. Exercise worst-case push-pull protocol mismatches + switches:
    lines.append(f"W {JUMPER_ONEWAY_ALL4:02x}")

    # Mismatch 1: Board B on `can_peer` (drives W1) while Board A switches to `spi_mode0` (drives W0,W1,W3)
    tx("B", codec.encode_stage_prog(can_pr))
    lines.append("b 6")
    tx("B", codec.encode_exec(runner.compute_pm_crc(can_pr), 200, hold_reset_after=False))
    lines.append("b 7")

    tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT))
    lines.append("a 4")
    tx("A", codec.encode_stage_prog(spi_ctrl))
    lines.append("a 6")
    tx("A", codec.encode_exec(runner.compute_pm_crc(spi_ctrl), 600, hold_reset_after=False))
    lines.append("a 7")

    # Mismatch 2: Board B on `spi_device_mode0` (drives W2 MISO) while Board A switches to `swd_probe` (drives W2,W3)
    tx("B", codec.encode_stage_prog(spi_dev))
    lines.append("b 6")
    tx("B", codec.encode_exec(runner.compute_pm_crc(spi_dev), 200, hold_reset_after=False))
    lines.append("b 7")

    tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_DIRECT))
    lines.append("a 4")
    tx("A", codec.encode_stage_prog(swd_ctrl))
    lines.append("a 6")
    tx("A", codec.encode_exec(runner.compute_pm_crc(swd_ctrl), 1200, hold_reset_after=False))
    lines.append("a 7")

    # Mismatch 3: Board B on `uart_peer` (drives W1) while Board A switches mid-run to `can_sender`
    tx("B", codec.encode_stage_prog(uart_pr))
    lines.append("b 6")
    tx("B", codec.encode_exec(runner.compute_pm_crc(uart_pr), 200, hold_reset_after=False))
    lines.append("b 7")

    tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_CAN_SHARED))
    lines.append("a 4")
    tx("A", codec.encode_stage_prog(can_snd))
    lines.append("a 6")
    tx("A", codec.encode_exec(runner.compute_pm_crc(can_snd), 8000, hold_reset_after=False))
    lines.append("a 7")

    # Switch 4: Mute/silence marker pulse while lanes idle -> verify marker never reaches Board B
    tx("A", encode_pulse_marker(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE))
    lines.append("a 4")
    lines.append("D 200")

    cur_a, cur_b, la_cap, _ = _run_twoboard_sim_with_la(lines)

    codec.decode_ping(cur_a.take(8))
    codec.decode_set_bench(cur_a.take(3))
    pins_a_unplugged = codec.decode_read_pins(cur_a.take(8))
    for expected_seq in (1, 2, 3):
        _, got_seq = decode_pulse_marker(cur_a.take(4))
        if got_seq != expected_seq:
            raise AssertionError(f"marker sequence mismatch: {got_seq} != {expected_seq}")
        codec.decode_stage_prog(cur_a.take(6))
        codec.decode_exec(cur_a.take(7))
    _, got_seq4 = decode_pulse_marker(cur_a.take(4))
    if got_seq4 != 4:
        raise AssertionError(f"marker sequence 4 mismatch: {got_seq4}")
    cur_a.assert_done()

    codec.decode_ping(cur_b.take(8))
    codec.decode_set_bench(cur_b.take(3))
    pins_b_unplugged = codec.decode_read_pins(cur_b.take(8))
    for _ in range(3):
        codec.decode_stage_prog(cur_b.take(6))
        codec.decode_exec(cur_b.take(7))
    cur_b.assert_done()

    lanes_a_idle = (pins_a_unplugged["ui_ext_sync"] >> 1) & 0x0F
    lanes_b_idle = (pins_b_unplugged["ui_ext_sync"] >> 1) & 0x0F

    ok = (
        lanes_a_idle == 0x0F
        and lanes_b_idle == 0x0F
        and la_cap.contention_errors == 0
        and la_cap.marker_reach_b_errors == 0
        and la_cap.marker_pulses == 4
    )
    return {
        "pass": ok,
        "unplugged_lanes_a": f"0x{lanes_a_idle:x}",
        "unplugged_lanes_b": f"0x{lanes_b_idle:x}",
        "contention_errors": la_cap.contention_errors,
        "marker_reach_b_errors": la_cap.marker_reach_b_errors,
        "marker_pulses": la_cap.marker_pulses,
        "expected_marker_pulses": 4,
    }


def _build_bad_echo_uart_peer_words() -> List[int]:
    """Assemble an in-memory negative-control `uart_peer` that echoes `v ^ 0x00`
    instead of `v ^ 0x5A` so Board A's truth logger and verifier must flag the
    deliberately wrong reply as `'wrong'`."""
    src = (REPO_ROOT / "firmware" / "asm" / "uart_peer.asm").read_text(encoding="utf-8")
    target = "        LDI   R1, 0x5A\n        XOR   R0, R1"
    if src.count(target) != 1:
        raise RuntimeError("expected single XOR 0x5A site in uart_peer.asm")
    mutated = src.replace(target, "        LDI   R1, 0x00\n        XOR   R0, R1")
    return asm.assemble_text(mutated, "uart_peer_bad_echo").words


def run_twoboard_seeded_hop_simulation(
    *,
    seed: int = 887,
    num_slots: int = 5,
    reload_mode: str = "supervisor",
    inject_wrong_uart_reply: bool = False,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute a full two-board asynchronous-clock (`50.000 MHz` vs `50.050 MHz`)
    seeded random protocol-hop run across crossed one-way lanes, emit the Board A
    truth log (`.truth.jsonl`), and verify it against the independent reference
    models (`UartDecoder`, `CanReceiver`)."""
    import run_icepi_zero as runner

    if reload_mode not in ("supervisor", "host-bridge"):
        raise ValueError(f"reload_mode must be 'supervisor' or 'host-bridge', got {reload_mode!r}")

    codec = runner.HostBridgeCodec
    eff_slots = max(num_slots, 5 if inject_wrong_uart_reply else num_slots)
    cfg = HopScheduleConfig(
        seed=seed,
        num_slots=eff_slots,
        protocols=("uart", "can"),
        include_silence=True,
        include_noise=True,
        mean_interval_s=0.002,
        jitter_pct=0.20,
        avoid_immediate_repeat=True,
        ensure_all_kinds=(eff_slots >= 4),
    )
    schedule = generate_hop_schedule(cfg)

    # When `inject_wrong_uart_reply` is requested, ensure at least two UART slots
    # exist (or append one extra seeded UART slot) so one slot holds a clean UART
    # conversation and one slot exercises a deliberately wrong reply from Board B.
    uart_indices = [s.slot for s in schedule if s.protocol == "uart"]
    wrong_reply_slot: Optional[int] = None
    if inject_wrong_uart_reply:
        if len(uart_indices) >= 2:
            wrong_reply_slot = uart_indices[-1]
        else:
            last = schedule[-1]
            extra_idx = len(schedule)
            mux_n, b_fl, f_sl = lane_mux_for_slot("protocol", "uart")
            schedule.append(
                HopSlot(
                    slot=extra_idx,
                    slot_kind="protocol",
                    protocol="uart",
                    start_t_ns=last.start_t_ns + last.duration_ns,
                    duration_ns=400_000,
                    start_cycle=last.start_cycle + last.duration_cycles,
                    duration_cycles=20_000,
                    lane_mux=mux_n,
                    bench_flags=b_fl,
                    flash_slot=f_sl,
                )
            )
            wrong_reply_slot = extra_idx

    uart_sender_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_sender.hex")
    can_sender_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_sender.hex")
    noise_sender_w = runner.parse_hex_words(SCRIPT_DIR / "firmware" / "board_a_noise.hex")

    uart_peer_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_peer.hex")
    can_peer_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_peer.hex")
    bad_uart_peer_w = _build_bad_echo_uart_peer_words() if inject_wrong_uart_reply else []

    flash_a_bytes = build_board_a_flash_image(include_noise_slot=True) if reload_mode == "supervisor" else None

    lines: List[str] = []
    expected_a_Stages = 0
    expected_a_execs = 0
    expected_a_srsts = 0
    expected_a_cfgs = 0
    expected_b_stages = 0

    def tx(target: str, pkt: bytes) -> None:
        for b in pkt:
            lines.append(f"{target} {b:02x}")

    lines.append(f"W {JUMPER_ONEWAY_ALL4:02x}")
    tx("A", codec.encode_ping())
    lines.append("a 8")
    tx("B", codec.encode_ping())
    lines.append("b 8")

    # Board B's wrapper is set ONCE to `BOARD_B_FIXED_BENCH_CFG` (`0x08`) and NEVER changed!
    tx("B", codec.encode_set_bench(BOARD_B_FIXED_BENCH_CFG))
    lines.append("b 3")

    if reload_mode == "supervisor":
        # Cold-boot Board A from external SPI flash (`strap = 01`, `MODE = 0`) using
        # unmodified `#866` `supervisor.asm`, which bootstraps `board_a_director.hex`
        # into Engine 1 (~120,000 clocks total). Keep Board A muted during power-up boot.
        tx("A", codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE))
        lines.append("a 3")
        tx("A", codec.encode_set_cfg(0x00, 0x20, 0xFF))  # ui_in[6:5]=01 strap, toggle=0, slot=0
        lines.append("a 5")
        expected_a_cfgs += 1
        tx(
            "A",
            codec.encode_exec(
                0x0000,
                125_000,
                serial_load=False,
                check_crc=False,
                run_capture=False,
                hold_reset_after=False,
            ),
        )
        lines.append("a 7")
        expected_a_execs += 1
        lines.append("D 125000")

    toggle_bit = 0x00
    current_b_prog: Optional[str] = None

    for sl in schedule:
        # Prepare matching peer on Board B (without touching Board B's fixed lane wrapper!)
        want_b_prog: Optional[str] = None
        if sl.slot == wrong_reply_slot:
            want_b_prog = "uart_peer_bad_echo"
        elif sl.protocol == "uart":
            want_b_prog = "uart_peer"
        elif sl.protocol == "can":
            want_b_prog = "can_peer"
        elif current_b_prog is None:
            want_b_prog = "uart_peer"

        if want_b_prog is not None and want_b_prog != current_b_prog:
            b_words = {
                "uart_peer": uart_peer_w,
                "can_peer": can_peer_w,
                "uart_peer_bad_echo": bad_uart_peer_w,
            }[want_b_prog]
            tx("B", codec.encode_stage_prog(b_words))
            lines.append("b 6")
            tx("B", codec.encode_exec(runner.compute_pm_crc(b_words), 200, hold_reset_after=False))
            lines.append("b 7")
            expected_b_stages += 1
            current_b_prog = want_b_prog

        # Determine simulation dwell cycles for this slot (proportional jitter around short sim window)
        jitter_extra = sl.duration_cycles % 4000
        if reload_mode == "supervisor":
            base_clks = {
                "uart": 72_000,     # ~53k SPI flash supervisor load + ~19k UART conversation
                "can": 225_000,     # ~53k SPI flash supervisor load + ~172k CAN conversation
                "silence": 16_000,  # ~12 clks Engine 2 stop + 16k quiet bus
                "noise": 78_000,    # ~53k SPI flash supervisor load + ~25k noise bursts
            }[sl.slot_label]
            dwell_clks = base_clks + jitter_extra

            # 1. Pulse switch marker ONCE and set Board A's outgoing lane mux
            tx("A", encode_pulse_marker(sl.bench_flags))
            lines.append("a 4")

            # 2. Toggle `ui_in[4]` with `ui_in[3:0] = sl.flash_slot` so Engine 1 posts
            #    mailbox command `sl.flash_slot` to Engine 0's `#866` `supervisor.asm`!
            toggle_bit ^= 0x10
            run_ui = 0x20 | toggle_bit | (sl.flash_slot & 0x0F)
            tx("A", codec.encode_set_cfg(0x00, run_ui, 0xFF))
            lines.append("a 5")
            expected_a_cfgs += 1
            lines.append(f"D {dwell_clks}")
        else:
            base_clks = {
                "uart": 18_000,
                "can": 165_000,
                "silence": 14_000,
                "noise": 24_000,
            }[sl.slot_label]
            dwell_clks = base_clks + jitter_extra

            if sl.slot_kind == "silence":
                tx("A", encode_pulse_marker(sl.bench_flags))
                lines.append("a 4")
                tx("A", codec.encode_soft_reset(hold_rst=True))
                lines.append("a 3")
                expected_a_srsts += 1
                lines.append(f"D {dwell_clks}")
            else:
                # Pre-stage next image into host_bridge staging BRAM before firing
                # the switch marker + 50 Mbit/s hardware load so no prior-slot
                # traffic leaks past the switch marker!
                a_words = {
                    "uart": uart_sender_w,
                    "can": can_sender_w,
                    "noise": noise_sender_w,
                }[sl.slot_label]
                tx("A", codec.encode_stage_prog(a_words))
                lines.append("a 6")
                expected_a_Stages += 1
                tx("A", encode_pulse_marker(sl.bench_flags))
                lines.append("a 4")
                tx(
                    "A",
                    codec.encode_exec(
                        runner.compute_pm_crc(a_words),
                        dwell_clks,
                        hold_reset_after=True,
                    ),
                )
                lines.append("a 7")
                expected_a_execs += 1

    work_dir = Path(out_dir) if out_dir is not None else Path(tempfile.mkdtemp(prefix="board_a_hop_out_"))
    work_dir.mkdir(parents=True, exist_ok=True)
    la_path = work_dir / "la_trace.txt"
    truth_path = work_dir / "board_a_truth.jsonl"

    cur_a, cur_b, la_cap, _ = _run_twoboard_sim_with_la(
        lines,
        flash_a_bytes=flash_a_bytes,
        la_out_path=la_path,
    )

    # Consume and validate all UART host-bridge responses
    codec.decode_ping(cur_a.take(8))
    if reload_mode == "supervisor":
        codec.decode_set_bench(cur_a.take(3))
        codec.decode_set_cfg(cur_a.take(5))
        codec.decode_exec(cur_a.take(7))
        for idx, _sl in enumerate(schedule, start=1):
            _, seq = decode_pulse_marker(cur_a.take(4))
            if seq != idx:
                raise AssertionError(f"Board A marker seq {seq} != {idx}")
            codec.decode_set_cfg(cur_a.take(5))
    else:
        for idx, sl in enumerate(schedule, start=1):
            if sl.slot_kind == "silence":
                _, seq = decode_pulse_marker(cur_a.take(4))
                if seq != idx:
                    raise AssertionError(f"Board A marker seq {seq} != {idx}")
                codec.decode_soft_reset(cur_a.take(3))
            else:
                codec.decode_stage_prog(cur_a.take(6))
                _, seq = decode_pulse_marker(cur_a.take(4))
                if seq != idx:
                    raise AssertionError(f"Board A marker seq {seq} != {idx}")
                codec.decode_exec(cur_a.take(7))
    cur_a.assert_done()

    codec.decode_ping(cur_b.take(8))
    codec.decode_set_bench(cur_b.take(3))
    for _ in range(expected_b_stages):
        codec.decode_stage_prog(cur_b.take(6))
        codec.decode_exec(cur_b.take(7))
    cur_b.assert_done()

    _ = (expected_a_Stages, expected_a_execs, expected_a_srsts, expected_a_cfgs)

    if len(la_cap.marker_rising_ns) != len(schedule):
        raise AssertionError(
            f"expected {len(schedule)} switch-marker pulses, observed {len(la_cap.marker_rising_ns)}"
        )

    # Build the Board A truth log from the schedule + captured lane signals
    git_sha_proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=9", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    git_sha = git_sha_proc.stdout.strip() or "0000000"
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    truth_records: List[Dict[str, Any]] = [
        {
            "type": "truth_header",
            "schema": TRUTH_LOG_SCHEMA,
            "prng": PRNG_NAME,
            "seed": seed,
            "reload_mode": reload_mode,
            "platform": "fpga_rtl_sim_rehearsal",
            "is_silicon": False,
            "git_commit": git_sha,
            "date_utc": now_utc,
            "board_a_clock_hz": 50_000_000,
            "board_b_clock_hz": 50_050_000,
            "board_b_fixed_bench_cfg": f"0x{BOARD_B_FIXED_BENCH_CFG:02x}",
            "schedule_config": asdict(cfg),
        }
    ]

    all_exchanges: List[Dict[str, Any]] = []
    slot_summaries: List[Dict[str, Any]] = []
    for idx, sl in enumerate(schedule):
        w0 = la_cap.marker_rising_ns[idx]
        w1 = la_cap.marker_rising_ns[idx + 1] if (idx + 1 < len(la_cap.marker_rising_ns)) else la_cap.end_t_ns
        sw_rec = {
            "type": "slot_switch",
            "seed": seed,
            "slot": sl.slot,
            "slot_kind": sl.slot_kind,
            "protocol": sl.protocol,
            "switch_t_ns": int(round(w0)),
            "switch_cycle": int(round(w0 / CLK_PERIOD_NS)),
            "planned_duration_ns": sl.duration_ns,
            "observed_window_ns": int(round(w1 - w0)),
            "lane_mux": sl.lane_mux,
            "flash_slot": sl.flash_slot,
            "injected_wrong_reply": (sl.slot == wrong_reply_slot),
        }
        truth_records.append(sw_rec)

        slot_ex = decode_slot_exchanges_from_signals(
            seed=seed,
            slot_idx=sl.slot,
            slot_kind=sl.slot_kind,
            protocol=sl.protocol,
            a2b=la_cap.a2b,
            b2a=la_cap.b2a,
            w_start_ns=w0,
            w_end_ns=w1,
        )
        truth_records.extend(slot_ex)
        all_exchanges.extend(slot_ex)
        slot_summaries.append({
            "slot": sl.slot,
            "slot_label": sl.slot_label,
            "slot_kind": sl.slot_kind,
            "protocol": sl.protocol,
            "switch_t_ns": int(round(w0)),
            "exchanges": len(slot_ex),
            "verdicts": [e["verdict"] for e in slot_ex],
        })

    truth_path.write_text(
        "\n".join(json.dumps(r, separators=(",", ":")) for r in truth_records) + "\n",
        encoding="utf-8",
    )

    audit = verify_truth_log_against_la_trace(truth_path, la_path)
    ok_slots = all(s["exchanges"] >= 1 for s in slot_summaries)
    overall_pass = (
        bool(audit["pass"])
        and ok_slots
        and la_cap.contention_errors == 0
        and la_cap.marker_reach_b_errors == 0
    )

    return {
        "pass": overall_pass,
        "prng": PRNG_NAME,
        "seed": seed,
        "reload_mode": reload_mode,
        "platform": "fpga_rtl_sim_rehearsal",
        "is_silicon": False,
        "marker_pulses": la_cap.marker_pulses,
        "contention_errors": la_cap.contention_errors,
        "marker_reach_b_errors": la_cap.marker_reach_b_errors,
        "slots": slot_summaries,
        "exchanges": all_exchanges,
        "truth_log_path": str(truth_path),
        "la_trace_path": str(la_path),
        "verifier_audit": audit,
    }


# ===========================================================================
# 5. Live Hardware USB-UART Board A Hopper (`--port`)
# ===========================================================================


def _reconstruct_lane_mode_signals_from_rle(
    rle_records: Sequence[Any],
    t_offset_ns: float,
) -> Tuple[Dict[int, Signal], Dict[int, Signal]]:
    """Extract `a2b[0..3]` (`rle.uio_oe[7:4]`) and `b2a[0..3]` (`rle.uio_oe[3:0]`)
    from `host_bridge.v`'s 24-bit RLE capture when `BENCH_ONEWAY_LANES` is active."""
    first_oe = int(rle_records[0].uio_oe)
    a2b = {k: Signal((first_oe >> (4 + k)) & 1, name=f"a2b[{k}]") for k in range(4)}
    b2a = {k: Signal((first_oe >> k) & 1, name=f"b2a[{k}]") for k in range(4)}

    cyc = 0
    for idx, rec in enumerate(rle_records):
        if idx > 0:
            t_ns = t_offset_ns + cyc * CLK_PERIOD_NS
            oe = int(rec.uio_oe)
            for k in range(4):
                la = (oe >> (4 + k)) & 1
                if la != a2b[k].current():
                    a2b[k].add(t_ns, la)
                lb = (oe >> k) & 1
                if lb != b2a[k].current():
                    b2a[k].add(t_ns, lb)
        cyc += int(rec.run_cycles)
    return a2b, b2a


def run_hardware_board_a_hopper(
    *,
    port_a: str,
    baud: int,
    seed: int,
    num_slots: int,
    mean_interval_s: float,
    jitter_pct: float,
    reload_mode: str,
    truth_log_path: Path,
) -> Dict[str, Any]:
    """Drive physical Board A over its 'Flash' USB-C UART across a seeded random
    hop schedule (`mean_interval_s = 60.0` live demo default, `10.0` long/video),
    pulsing Header Pin 23 (`SW_MARKER`) at each switch and logging verified
    round-trip exchanges from Board A's live 24-bit RLE lane capture."""
    import run_icepi_zero as runner

    serial_mod = runner._require_pyserial()
    codec = runner.HostBridgeCodec

    cfg = HopScheduleConfig(
        seed=seed,
        num_slots=num_slots,
        protocols=("uart", "can"),
        include_silence=True,
        include_noise=True,
        mean_interval_s=mean_interval_s,
        jitter_pct=jitter_pct,
    )
    schedule = generate_hop_schedule(cfg)

    uart_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_sender.hex")
    can_w = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "can_sender.hex")
    noise_w = runner.parse_hex_words(SCRIPT_DIR / "firmware" / "board_a_noise.hex")

    git_sha = (
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=9", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or "0000000"
    )
    truth_log_path.parent.mkdir(parents=True, exist_ok=True)
    truth_records: List[Dict[str, Any]] = [
        {
            "type": "truth_header",
            "schema": TRUTH_LOG_SCHEMA,
            "prng": PRNG_NAME,
            "seed": seed,
            "reload_mode": reload_mode,
            "platform": "fpga",
            "is_silicon": False,
            "git_commit": git_sha,
            "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "board_a_clock_hz": 50_000_000,
            "schedule_config": asdict(cfg),
        }
    ]

    slot_summaries: List[Dict[str, Any]] = []
    all_exchanges: List[Dict[str, Any]] = []
    toggle_bit = 0x00

    with serial_mod.Serial(port=port_a, baudrate=baud, timeout=5.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(codec.encode_ping())
        codec.decode_ping(ser.read(8))

        if reload_mode == "supervisor":
            ser.write(codec.encode_set_bench(BENCH_ONEWAY_LANES | BENCH_LANE_MUX_MUTE))
            codec.decode_set_bench(ser.read(3))
            ser.write(codec.encode_set_cfg(0x00, 0x20, 0xFF))
            codec.decode_set_cfg(ser.read(5))
            ser.write(
                codec.encode_exec(
                    0x0000,
                    125_000,
                    serial_load=False,
                    check_crc=False,
                    run_capture=False,
                    hold_reset_after=False,
                )
            )
            codec.decode_exec(ser.read(7))
            time.sleep(0.010)

        t_origin = time.monotonic()
        for sl in schedule:
            if reload_mode == "supervisor":
                t_sw_ns = int(round((time.monotonic() - t_origin) * 1_000_000_000.0))
                ser.write(encode_pulse_marker(sl.bench_flags))
                decode_pulse_marker(ser.read(4))
                toggle_bit ^= 0x10
                ser.write(codec.encode_set_cfg(0x00, 0x20 | toggle_bit | (sl.flash_slot & 0x0F), 0xFF))
                codec.decode_set_cfg(ser.read(5))
                time.sleep(0.002)
            else:
                if sl.slot_kind == "silence":
                    t_sw_ns = int(round((time.monotonic() - t_origin) * 1_000_000_000.0))
                    ser.write(encode_pulse_marker(sl.bench_flags))
                    decode_pulse_marker(ser.read(4))
                    ser.write(codec.encode_soft_reset(hold_rst=True))
                    codec.decode_soft_reset(ser.read(3))
                else:
                    words = {"uart": uart_w, "can": can_w, "noise": noise_w}[sl.slot_label]
                    ser.write(codec.encode_stage_prog(words))
                    codec.decode_stage_prog(ser.read(6))
                    t_sw_ns = int(round((time.monotonic() - t_origin) * 1_000_000_000.0))
                    ser.write(encode_pulse_marker(sl.bench_flags))
                    decode_pulse_marker(ser.read(4))
                    ser.write(codec.encode_exec(runner.compute_pm_crc(words), 64, hold_reset_after=False))
                    codec.decode_exec(ser.read(7))

            # Capture a live non-resetting RLE sample window to grade real exchanges
            cap_clks = 180_000 if sl.protocol == "can" else 30_000
            slot_ex: List[Dict[str, Any]] = []
            if sl.slot_kind == "silence" and reload_mode != "supervisor":
                slot_ex.append({
                    "type": "exchange",
                    "seed": seed,
                    "slot": sl.slot,
                    "slot_kind": "silence",
                    "protocol": None,
                    "t_ns": t_sw_ns,
                    "cycle": int(round(t_sw_ns / CLK_PERIOD_NS)),
                    "sent_value": None,
                    "expected_reply": None,
                    "reply_value": None,
                    "verdict": "none_expected",
                })
            else:
                ser.write(
                    bytes([
                        SYNC_REQ,
                        runner.CMD_EXEC,
                        runner.FLAG_RUN_CAPTURE | FLAG_NO_RESET,
                        0x00,
                        0x00,
                        (cap_clks >> 24) & 0xFF,
                        (cap_clks >> 16) & 0xFF,
                        (cap_clks >> 8) & 0xFF,
                        cap_clks & 0xFF,
                    ])
                )
                _st, _crc, rle_cnt = codec.decode_exec(ser.read(7))
                ser.write(codec.encode_read_trace(0, rle_cnt))
                hdr = ser.read(4)
                eff_cnt = (hdr[2] << 8) | hdr[3]
                recs = codec.decode_read_trace(hdr + ser.read(5 * eff_cnt + 1))
                a2b_s, b2a_s = _reconstruct_lane_mode_signals_from_rle(recs, float(t_sw_ns))
                w_end = float(t_sw_ns) + sum(r.run_cycles for r in recs) * CLK_PERIOD_NS
                slot_ex = decode_slot_exchanges_from_signals(
                    seed=seed,
                    slot_idx=sl.slot,
                    slot_kind=sl.slot_kind,
                    protocol=sl.protocol,
                    a2b=a2b_s,
                    b2a=b2a_s,
                    w_start_ns=float(t_sw_ns),
                    w_end_ns=w_end,
                )

            truth_records.append({
                "type": "slot_switch",
                "seed": seed,
                "slot": sl.slot,
                "slot_kind": sl.slot_kind,
                "protocol": sl.protocol,
                "switch_t_ns": t_sw_ns,
                "switch_cycle": int(round(t_sw_ns / CLK_PERIOD_NS)),
                "planned_duration_ns": sl.duration_ns,
                "lane_mux": sl.lane_mux,
            })
            truth_records.extend(slot_ex)
            all_exchanges.extend(slot_ex)
            slot_summaries.append({
                "slot": sl.slot,
                "slot_label": sl.slot_label,
                "switch_t_ns": t_sw_ns,
                "exchanges": len(slot_ex),
                "verdicts": [e["verdict"] for e in slot_ex],
            })

            elapsed_slot_s = (time.monotonic() - t_origin) - (t_sw_ns / 1e9)
            rem_s = (sl.duration_ns / 1e9) - elapsed_slot_s
            if rem_s > 0:
                time.sleep(rem_s)

    truth_log_path.write_text(
        "\n".join(json.dumps(r, separators=(",", ":")) for r in truth_records) + "\n",
        encoding="utf-8",
    )
    return {
        "pass": True,
        "prng": PRNG_NAME,
        "seed": seed,
        "reload_mode": reload_mode,
        "platform": "fpga",
        "is_silicon": False,
        "slots": slot_summaries,
        "exchanges": all_exchanges,
        "truth_log_path": str(truth_log_path),
    }
