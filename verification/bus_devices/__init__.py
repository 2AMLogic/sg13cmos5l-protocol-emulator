"""Reactive simulated bus devices for live DUT and virtual-bus conversations (issue #879).

Provides:
- `PinMap`, `DEFAULT_PINS`: single source of truth for chip pin bindings and logical wires.
- `DeviceTimebase`: independent seeded oscillator model (ppm frequency offset + ps edge jitter).
- `CanBusNode`: live reactive CAN 2.0A peer with its own serializer, CRC-15, bit stuffer,
  bitwise arbitration, dominant ACK drive, error reporting, and unacknowledged-frame retry.
- `UartTerminal`: live reactive 8N1 UART peer with independent framing/timing error checking.
- `SessionRecorder`, `RecordedTrace`, `TraceFormatAdapter`: `#864`-aligned `waveform.Signal`
  multi-wire trace recorder keeping classifier inputs free of ground-truth metadata.
- `DiscreteEventSim`, `VirtualCanBus`, `VirtualUartLink`: deterministic simulator-free bus runner.
- `CocotbBusHarness`: RTL cocotb bridge with reset/load-phase protection and mid-run swap.
- `run_swap_demo`: mid-run CAN -> UART swap demonstration.
"""

from .can_node import (
    CanBusNode,
    CanFrameTxResult,
    CanProtocolError,
    CanQueuedFrame,
    CanRxFrame,
)
from .cocotb_harness import CocotbBusHarness, CocotbCanEndpoint, CocotbUartEndpoint
from .pins import DEFAULT_PINS, PinMap
from .recorder import RecordedTrace, SessionRecorder, TraceFormatAdapter
from .sim import DiscreteEventSim, VirtualCanBus, VirtualUartLink
from .swap_demo import SwapDemoReport, SwapHalfReport, run_swap_demo
from .timebase import DeviceTimebase
from .uart_terminal import UartProtocolError, UartRxReport, UartTerminal

__all__ = [
    "CanBusNode",
    "CanFrameTxResult",
    "CanProtocolError",
    "CanQueuedFrame",
    "CanRxFrame",
    "CocotbBusHarness",
    "CocotbCanEndpoint",
    "CocotbUartEndpoint",
    "DEFAULT_PINS",
    "DeviceTimebase",
    "DiscreteEventSim",
    "PinMap",
    "RecordedTrace",
    "SessionRecorder",
    "SwapDemoReport",
    "SwapHalfReport",
    "TraceFormatAdapter",
    "UartProtocolError",
    "UartRxReport",
    "UartTerminal",
    "VirtualCanBus",
    "VirtualUartLink",
    "run_swap_demo",
]
