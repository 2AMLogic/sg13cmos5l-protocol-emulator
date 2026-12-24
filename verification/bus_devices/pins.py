"""Centralized chip pin and logical-wire definitions for `verification/bus_devices/` (issue #879).

Keeping all DUT port/bit indices in one immutable `PinMap` isolates the bus
devices and benches from future pin-map adjustments (such as issue #865), while
keeping session recordings on protocol-neutral logical wires (0..3) rather than
chip pin numbers.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PinMap:
    """Chip-facing port/bit assignments and trace logical-wire limits."""

    # Program-load control pins (DR 0001 / DR 0013).
    mode_port: str = "ui_in"
    mode_bit: int = 7
    prog_ser_port: str = "ui_in"
    prog_ser_bit: int = 0

    # Classic CAN 2.0A external-transceiver pins (DR 0010 / issue #450).
    # Note: CAN_RXD shares ui_in[0] with PROG_SER, so a live CAN node must
    # remain passive until reset release and serial program loading finish.
    can_tx_port: str = "uo_out"
    can_tx_bit: int = 0
    can_rx_port: str = "ui_in"
    can_rx_bit: int = 0

    # UART 8N1 pins (DR 0010 / issues #71, #91, #178).
    uart_tx_port: str = "uo_out"
    uart_tx_bit: int = 0
    uart_rx_port: str = "ui_in"
    uart_rx_bit: int = 1
    uart_mark_port: str = "uio_out"
    uart_mark_bit: int = 1
    uart_ferr_port: str = "uio_out"
    uart_ferr_bit: int = 2

    # Logical wire indices used when exporting #864-compatible traces.
    max_logical_wires: int = 4
    can_bus_logical_wire: int = 0
    can_device_tx_logical_wire: int = 1
    uart_chip_tx_logical_wire: int = 0
    uart_chip_rx_logical_wire: int = 1


DEFAULT_PINS = PinMap()
