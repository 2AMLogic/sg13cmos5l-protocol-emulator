"""Reactive simulated bus devices for live DUT and virtual-bus conversations (issues #879, #884).

Provides:
- `PinMap`, `DEFAULT_PINS`, `BUS_ROW_PINS`: single source of truth for chip pin bindings and logical wires.
- `DeviceTimebase`: independent seeded oscillator model (ppm frequency offset + ps edge jitter).
- `CanBusNode`: live reactive CAN 2.0A peer with its own serializer, CRC-15, bit stuffer,
  bitwise arbitration, dominant ACK drive, error reporting, and unacknowledged-frame retry.
- `UartTerminal`: live reactive 8N1 UART peer with independent framing/timing error checking.
- `I2cController`, `I2cTarget`: live reactive open-drain I2C controller and target on
  independent seeded time-bases with clock stretching and UM10204 Table-10 error checking.
- `SpiController`, `SpiDevice`: live reactive 4-wire Motorola mode 0..3 SPI controller and
  peripheral with seeded clock/propagation offsets, jitter, and framing/setup error checking.
- `Ws2812Strip`: live reactive WS2812B LED chain receiver with seeded internal oscillator,
  live 50 us reset latch timer, and pulse/framing error reporting.
- `SessionRecorder`, `RecordedTrace`, `TraceFormatAdapter`: `#864` (`classifier.traces`)
  `waveform.Signal`-backed multi-wire trace recorder keeping classifier views free of
  ground-truth labels, bit rates, and generator parameters.
- `DiscreteEventSim`, `VirtualCanBus`, `VirtualUartLink`, `VirtualI2cBus`,
  `VirtualSpiBus`, `VirtualWs2812Wire`: deterministic simulator-free bus runners.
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
from .cocotb_harness import (
    CocotbBusHarness,
    CocotbCanEndpoint,
    CocotbI2cEndpoint,
    CocotbSpiEndpoint,
    CocotbUartEndpoint,
    CocotbWs2812Endpoint,
)
from .i2c_devices import (
    I2cController,
    I2cProtocolError,
    I2cQueuedTransfer,
    I2cTarget,
    I2cTransferResult,
)
from .pins import BUS_ROW_PINS, DEFAULT_PINS, PinMap
from .recorder import RecordedTrace, SessionRecorder, TraceFormatAdapter
from .sim import (
    DiscreteEventSim,
    VirtualCanBus,
    VirtualI2cBus,
    VirtualSpiBus,
    VirtualUartLink,
    VirtualWs2812Wire,
)
from .spi_devices import SpiBurstResult, SpiController, SpiDevice, SpiProtocolError
from .swap_demo import SwapDemoReport, SwapHalfReport, run_swap_demo
from .timebase import DeviceTimebase
from .uart_terminal import UartProtocolError, UartRxReport, UartTerminal
from .ws2812_strip import Ws2812ProtocolError, Ws2812Strip

__all__ = [
    "BUS_ROW_PINS",
    "CanBusNode",
    "CanFrameTxResult",
    "CanProtocolError",
    "CanQueuedFrame",
    "CanRxFrame",
    "CocotbBusHarness",
    "CocotbCanEndpoint",
    "CocotbI2cEndpoint",
    "CocotbSpiEndpoint",
    "CocotbUartEndpoint",
    "CocotbWs2812Endpoint",
    "DEFAULT_PINS",
    "DeviceTimebase",
    "DiscreteEventSim",
    "I2cController",
    "I2cProtocolError",
    "I2cQueuedTransfer",
    "I2cTarget",
    "I2cTransferResult",
    "PinMap",
    "RecordedTrace",
    "SessionRecorder",
    "SpiBurstResult",
    "SpiController",
    "SpiDevice",
    "SpiProtocolError",
    "SwapDemoReport",
    "SwapHalfReport",
    "TraceFormatAdapter",
    "UartProtocolError",
    "UartRxReport",
    "UartTerminal",
    "VirtualCanBus",
    "VirtualI2cBus",
    "VirtualSpiBus",
    "VirtualUartLink",
    "VirtualWs2812Wire",
    "Ws2812ProtocolError",
    "Ws2812Strip",
    "run_swap_demo",
]
