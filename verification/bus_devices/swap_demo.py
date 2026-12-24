#!/usr/bin/env python3
"""Mid-run bus device swap runner for the "change the bus and the chip follows" demo (issue #879).

Runs one continuous timeline that:
1. Starts with a live CAN 2.0A conversation between two seeded `CanBusNode` peers
   (chip-side node + external bus device) and grades the recorded waveform with the
   independent `CanReceiver` reference model.
2. Hot-swaps the active external bus device mid-run onto a seeded `UartTerminal`
   conversation on the same continuous clock/timeline and grades both directions
   with the independent `UartDecoder` reference model.
3. Reports structured verdicts, frame counts, error counts, and swap timestamp for
   each half (both programmatically via `run_swap_demo` and on stdout via CLI).

An RTL counterpart (`test_mid_run_device_swap_on_rtl` in
`verification/test_firmware_bus_devices.py`) executes the same mid-run swap on
`CocotbBusHarness` against `tt_um_2amlogic_protocol_emulator`.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys

VERIFICATION_DIR = Path(__file__).resolve().parent.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.uart import UartDecoder, bit_period_ns  # noqa: E402

from bus_devices.can_node import CanBusNode  # noqa: E402
from bus_devices.recorder import RecordedTrace, SessionRecorder  # noqa: E402
from bus_devices.sim import DiscreteEventSim, VirtualCanBus, VirtualUartLink  # noqa: E402
from bus_devices.timebase import DeviceTimebase  # noqa: E402
from bus_devices.uart_terminal import UartTerminal  # noqa: E402


@dataclass
class SwapHalfReport:
    protocol: str
    passed: bool
    t_start_ns: float
    t_end_ns: float
    frames_exchanged: int
    protocol_errors: int
    reference_model_ok: bool
    detail: str


@dataclass
class SwapDemoReport:
    seed: int
    swap_time_ns: float
    first_half: SwapHalfReport
    second_half: SwapHalfReport
    can_trace: RecordedTrace
    uart_trace: RecordedTrace

    def to_summary_dict(self) -> dict:
        return {
            "seed": self.seed,
            "swap_time_ns": self.swap_time_ns,
            "first_half": asdict(self.first_half),
            "second_half": asdict(self.second_half),
        }


def run_swap_demo(*, seed: int = 879) -> SwapDemoReport:
    """Run one continuous timeline swapping from CAN 2.0A (half 1) to UART 8N1 (half 2)."""
    sim = DiscreteEventSim()

    # ---- Half 1: CAN 2.0A bidirectional conversation (nominal 8,000 ns / 125 kbit/s) ----
    can_bit_ns = 8000.0
    can_recorder = SessionRecorder(
        num_wires=1,
        initial_levels=(1,),
        trace_id=f"swap-can-seed-{seed}",
        source="bus_devices.swap_demo",
        protocol_label="can",
        metadata={"half": 1, "seed": seed, "nominal_bit_period_ns": can_bit_ns},
    )
    can_bus = VirtualCanBus(sim=sim, recorder=can_recorder)
    chip_can = CanBusNode(
        DeviceTimebase(can_bit_ns, seed=seed, clock_offset_ppm=0.0, jitter_ns=0.0),
        name="chip_can",
    )
    ext_can = CanBusNode(
        DeviceTimebase(can_bit_ns, seed=seed + 1, clock_offset_ppm=1500.0, jitter_ns=30.0),
        name="ext_can",
    )
    can_bus.attach(chip_can)
    can_bus.attach(ext_can)

    chip_can.queue_frame(0x5A5, bytes([0x11, 0x1F, 0x22]), max_attempts=3)
    can_bus.run_until_idle(max_time_ns=1_500_000.0)
    ext_can.queue_frame(0x123, bytes([0xAB, 0xCD, 0x5A]), max_attempts=3)
    can_bus.run_until_idle(max_time_ns=1_500_000.0)

    swap_time_ns = sim.now_ns
    can_bus.detach_all()

    can_decoded = CanReceiver(can_bit_ns).decode(
        can_recorder.signal(0),
        0.0,
        swap_time_ns + can_bit_ns,
    )
    can_ref_ok = (
        can_decoded.violations == []
        and len(can_decoded.frames) == 2
        and [f.can_id for f in can_decoded.frames] == [0x5A5, 0x123]
        and all(f.crc_ok and f.ack_slot_level == 0 for f in can_decoded.frames)
    )
    can_errs = len(chip_can.protocol_errors) + len(ext_can.protocol_errors)
    can_frames = len(chip_can.received_frames) + len(ext_can.received_frames)
    first_half = SwapHalfReport(
        protocol="can",
        passed=bool(can_ref_ok and can_errs == 0 and can_frames == 2),
        t_start_ns=0.0,
        t_end_ns=swap_time_ns,
        frames_exchanged=can_frames,
        protocol_errors=can_errs,
        reference_model_ok=can_ref_ok,
        detail=(
            f"exchanged IDs {[hex(f.can_id) for f in can_decoded.frames]} with live ACK; "
            f"offset=+1500 ppm, jitter=30 ns"
        ),
    )

    # ---- Mid-run swap -> Half 2: UART 8N1 conversation on the SAME continuous `sim` ----
    uart_baud = 1_000_000
    uart_bit_ns = bit_period_ns(uart_baud)
    uart_recorder = SessionRecorder(
        num_wires=2,
        initial_levels=(1, 1),
        trace_id=f"swap-uart-seed-{seed}",
        source="bus_devices.swap_demo",
        protocol_label="uart",
        metadata={"half": 2, "seed": seed, "baud": uart_baud, "swap_time_ns": swap_time_ns},
    )
    uart_link = VirtualUartLink(sim=sim, recorder=uart_recorder)
    chip_uart = UartTerminal(
        DeviceTimebase(uart_bit_ns, seed=seed + 2, clock_offset_ppm=0.0, jitter_ns=0.0),
        name="chip_uart",
        auto_reply=lambda b: bytes([b ^ 0xFF]),
    )
    ext_uart = UartTerminal(
        DeviceTimebase(uart_bit_ns, seed=seed + 3, clock_offset_ppm=-800.0, jitter_ns=3.0),
        name="ext_uart",
    )
    uart_link.connect(chip_side=chip_uart, device_side=ext_uart)
    ext_uart.queue_tx(bytes([0x5A, 0xA5]), gap_bits=2.5)
    uart_link.run_until_idle(max_time_ns=500_000.0)
    end_time_ns = sim.now_ns
    uart_link.detach_all()

    dec = UartDecoder(uart_baud)
    dev_to_chip = dec.decode(uart_recorder.signal(1), t_from=swap_time_ns)
    chip_to_dev = dec.decode(uart_recorder.signal(0), t_from=swap_time_ns)
    uart_ref_ok = (
        [r.data for r in dev_to_chip] == [0x5A, 0xA5]
        and [r.data for r in chip_to_dev] == [0xA5, 0x5A]
        and all(dec.check_frame(r) for r in (*dev_to_chip, *chip_to_dev))
    )
    uart_errs = len(chip_uart.protocol_errors) + len(ext_uart.protocol_errors)
    uart_frames = len(chip_uart.received_frames) + len(ext_uart.received_frames)
    second_half = SwapHalfReport(
        protocol="uart",
        passed=bool(uart_ref_ok and uart_errs == 0 and uart_frames == 4),
        t_start_ns=swap_time_ns,
        t_end_ns=end_time_ns,
        frames_exchanged=uart_frames,
        protocol_errors=uart_errs,
        reference_model_ok=uart_ref_ok,
        detail=(
            f"sent {[hex(r.data) for r in dev_to_chip]}, replied {[hex(r.data) for r in chip_to_dev]}; "
            f"offset=-800 ppm, jitter=3 ns"
        ),
    )

    return SwapDemoReport(
        seed=seed,
        swap_time_ns=swap_time_ns,
        first_half=first_half,
        second_half=second_half,
        can_trace=can_recorder.export_trace(),
        uart_trace=uart_recorder.export_trace(),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=879, help="PRNG seed for device clocks/jitter")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON summary")
    ap.add_argument("--trace-dir", type=Path, default=None, help="optional directory for JSON traces")
    args = ap.parse_args(argv)

    report = run_swap_demo(seed=args.seed)
    if args.trace_dir is not None:
        args.trace_dir.mkdir(parents=True, exist_ok=True)
        (args.trace_dir / "half1_can_trace.json").write_text(report.can_trace.to_json(), encoding="utf-8")
        (args.trace_dir / "half2_uart_trace.json").write_text(report.uart_trace.to_json(), encoding="utf-8")

    if args.json:
        print(json.dumps(report.to_summary_dict(), indent=2, sort_keys=True))
    else:
        for label, half in (("Half 1", report.first_half), ("Half 2", report.second_half)):
            verdict = "PASS" if half.passed else "FAIL"
            print(
                f"{label} [{half.protocol.upper()}] {verdict}: "
                f"{half.t_start_ns:.1f}..{half.t_end_ns:.1f} ns, "
                f"frames={half.frames_exchanged}, errors={half.protocol_errors} ({half.detail})"
            )
    return 0 if (report.first_half.passed and report.second_half.passed) else 1


if __name__ == "__main__":
    sys.exit(main())
