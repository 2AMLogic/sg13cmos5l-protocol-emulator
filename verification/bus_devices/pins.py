"""Centralized chip pin and logical-wire definitions for `verification/bus_devices/` (issues #879, #884).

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

    # I2C open-drain pins on Tiny Tapeout I2C Pmod (DR 0010 / DR 0012 / issue #155).
    i2c_scl_port: str = "uio"
    i2c_scl_bit: int = 2
    i2c_sda_port: str = "uio"
    i2c_sda_bit: int = 3

    # SPI push-pull + MISO pins on Tiny Tapeout SPI Pmod (DR 0010 / DR 0012 / issue #155).
    spi_cs_port: str = "uio"
    spi_cs_bit: int = 0
    spi_mosi_port: str = "uio"
    spi_mosi_bit: int = 1
    spi_miso_port: str = "uio"
    spi_miso_bit: int = 2
    spi_sclk_port: str = "uio"
    spi_sclk_bit: int = 3

    # WS2812B single-wire data output (DR 0010 / DR 0018 / issue #141).
    ws2812_din_port: str = "uo_out"
    ws2812_din_bit: int = 7

    # Logical wire indices used when exporting #864-compatible traces.
    max_logical_wires: int = 4
    can_bus_logical_wire: int = 0
    can_device_tx_logical_wire: int = 1
    uart_chip_tx_logical_wire: int = 0
    uart_chip_rx_logical_wire: int = 1
    i2c_scl_logical_wire: int = 0
    i2c_sda_logical_wire: int = 1
    spi_sclk_logical_wire: int = 0
    spi_mosi_logical_wire: int = 1
    spi_miso_logical_wire: int = 2
    spi_cs_logical_wire: int = 3
    ws2812_din_logical_wire: int = 0


DEFAULT_PINS = PinMap()

# DR 0030 lower-row bus pins (`W0..W3` = `uio[4..7]`), leaving `uio[0..3]`
# free for the Engine 0 SPI-flash Pmod (`i2c_target.asm`, `spi_device_mode*.asm`).
BUS_ROW_PINS = PinMap(
    i2c_scl_bit=6,
    i2c_sda_bit=7,
    spi_cs_bit=4,
    spi_mosi_bit=5,
    spi_miso_bit=6,
    spi_sclk_bit=7,
)
