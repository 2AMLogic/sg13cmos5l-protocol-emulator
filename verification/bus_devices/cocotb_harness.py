"""cocotb RTL bus harness attaching reactive bus devices to the DUT top (issues #879, #884).

Provides:
- Pin-only reset & serial-load gating: never drives `ui_in` or `uio` external lines
  while `rst_n == 0` or `MODE` (`ui_in[7]`) is `1`, activating only after observing
  a run-phase rising `clk` edge (`rst_n == 1` and `ui_in[7] == 0`).
- Post-reset output settle guard: ignores reset/load-CRC transitions on `uo_out`
  prior to `bus_ready` so neither live devices nor `SessionRecorder` mistake
  `MODE=1` CRC readout or flop reset state for bus traffic.
- Wired-AND CAN transceiver bridge (`CAN_TXD = uo_out[0]`, `CAN_RXD = ui_in[0]`).
- Full-duplex UART bridge (`UART_TX = uo_out[0]`, `UART_RX = ui_in[1]`).
- Silicon-true `uio_pads.i2c_board` open-drain I2C bridge (DR 0010 `uio[2..3]` or
  DR 0030 bus-row `uio[6..7]`) for `I2cTarget` / `I2cController`.
- Silicon-true `UioPads` 4-wire SPI bridge (DR 0010 `uio[0..3]` or DR 0030 bus-row
  `uio[4..7]`) for both `SpiDevice` (chip controller) and `SpiController` (chip device).
- Single-wire WS2812 DIN bridge (`DIN = uo_out[7]`) for `Ws2812Strip`.
- Live `SessionRecorder` capture of logical wires in real simulation time (`ps`),
  directly exportable to `#864`'s `verification.classifier.traces.Trace`.
- Mid-run hot-swap (`attach_*` / `detach_device`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from uio_pads import UioPads, i2c_board, spi_board

from .pins import DEFAULT_PINS, PinMap
from .recorder import SessionRecorder


def _now_ps(cocotb_utils: Any) -> int:
    return round(float(cocotb_utils.get_sim_time("ps")))


class _CocotbEndpointBase:
    def __init__(self, harness: "CocotbBusHarness", gen_id: int) -> None:
        self._h = harness
        self._gen_id = gen_id

    def now_ps(self) -> int:
        return self._h.now_ps()

    def is_ready(self) -> bool:
        return self._h.bus_ready and not self.is_stopped()

    def is_stopped(self) -> bool:
        return (not self._h._running) or (self._h._device_gen != self._gen_id)

    def wake(self) -> None:
        self._h._notify()

    async def sleep_ps(self, delta_ps: int) -> None:
        if self.is_stopped():
            return
        await self._h.sleep_ps(delta_ps, stop_check=self.is_stopped)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await self._h.wait_until(
            lambda: self.is_stopped() or predicate(),
            timeout_ps=timeout_ps,
        )


class CocotbCanEndpoint(_CocotbEndpointBase):
    def read_bus(self) -> int:
        return self._h.can_bus_level

    def last_fall_ps(self) -> int | None:
        return self._h.can_last_fall_ps

    def set_tx(self, level: int) -> None:
        self._h.set_can_device_tx(1 if level else 0)


class CocotbUartEndpoint(_CocotbEndpointBase):
    def read_rx(self) -> int:
        return self._h.uart_chip_tx_level

    def rx_transitions_since(self, t_start_ps: int) -> list[tuple[int, int]]:
        return [
            (t, v)
            for (t, v) in self._h.uart_chip_tx_history
            if t > t_start_ps
        ]

    def set_tx(self, level: int) -> None:
        self._h.set_uart_device_tx(1 if level else 0)


class CocotbI2cEndpoint(_CocotbEndpointBase):
    def read_scl(self) -> int:
        return self._h.i2c_scl_level

    def read_sda(self) -> int:
        return self._h.i2c_sda_level

    def set_scl(self, level: int) -> None:
        self._h.set_i2c_device_scl(1 if level else 0)

    def set_sda(self, level: int) -> None:
        self._h.set_i2c_device_sda(1 if level else 0)

    def event_cursor(self) -> int:
        return len(self._h.i2c_events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int, int]]]:
        evs = self._h.i2c_events[cursor:]
        return len(self._h.i2c_events), list(evs)


class CocotbSpiEndpoint(_CocotbEndpointBase):
    def read_sclk(self) -> int:
        return self._h.spi_sclk_level

    def read_mosi(self) -> int:
        return self._h.spi_mosi_level

    def read_miso(self) -> int:
        return self._h.spi_miso_level

    def read_cs(self) -> int:
        return self._h.spi_cs_level

    def set_miso(self, level: int) -> None:
        self._h.set_spi_device_miso(1 if level else 0)

    def set_sclk(self, level: int) -> None:
        self._h.set_spi_external_pin(self._h.pins.spi_sclk_bit, 1 if level else 0)

    def set_mosi(self, level: int) -> None:
        self._h.set_spi_external_pin(self._h.pins.spi_mosi_bit, 1 if level else 0)

    def set_cs(self, level: int) -> None:
        self._h.set_spi_external_pin(self._h.pins.spi_cs_bit, 1 if level else 0)

    def is_miso_driven(self) -> bool | None:
        return self._h.is_spi_chip_miso_driven()

    def event_cursor(self) -> int:
        return len(self._h.spi_events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int, int, int, int]]]:
        evs = self._h.spi_events[cursor:]
        return len(self._h.spi_events), list(evs)


class CocotbWs2812Endpoint(_CocotbEndpointBase):
    def read_din(self) -> int:
        return self._h.ws2812_din_level

    def event_cursor(self) -> int:
        return len(self._h.ws2812_events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int]]]:
        evs = self._h.ws2812_events[cursor:]
        return len(self._h.ws2812_events), list(evs)


class CocotbBusHarness:
    """Attach, record, and hot-swap reactive bus devices against a cocotb `dut`."""

    def __init__(
        self,
        dut: Any,
        *,
        pins: PinMap = DEFAULT_PINS,
        recorder: SessionRecorder | None = None,
        chip_present: bool = True,
        can_transceiver_delay_ps: int = 160_000,
    ) -> None:
        import cocotb
        from cocotb import triggers, utils

        self._cocotb = cocotb
        self._triggers = triggers
        self._utils = utils

        self.dut = dut
        self.pins = pins
        self.recorder = recorder
        self.chip_present = bool(chip_present)
        self.can_transceiver_delay_ps = max(1_000, int(can_transceiver_delay_ps))

        self.bus_ready: bool = False
        self.mode: str | None = None  # "can" | "uart" | "i2c" | "spi" | "ws2812" | None
        self.monitor_chip_tx: bool = True
        self._chip_tx_armed_idle: bool = False
        self._last_observed_chip_tx: int = 1

        self._chip_can_tx_delayed: int = 1
        self._device_can_tx: int = 1
        self.can_bus_level: int = 1
        self.can_last_fall_ps: int | None = None

        self.uart_chip_tx_level: int = 1
        self._device_uart_tx: int = 1
        self.uart_chip_tx_history: list[tuple[int, int]] = []

        self.uio_pads: UioPads | None = None
        self.i2c_scl_level: int = 1
        self.i2c_sda_level: int = 1
        self.i2c_events: list[tuple[int, int, int]] = []

        self.spi_sclk_level: int = 0
        self.spi_mosi_level: int = 0
        self.spi_miso_level: int = 0
        self.spi_cs_level: int = 1
        self.spi_events: list[tuple[int, int, int, int, int]] = []
        self._spi_controller_attached: bool = False

        self.ws2812_din_level: int = 0
        self.ws2812_events: list[tuple[int, int]] = []
        self.run_start_ps: int = 0

        self._change_event = triggers.Event()
        self._stop_event = triggers.Event()
        self._monitor_tasks: list[Any] = []
        self._device_task: Any | None = None
        self._device_gen: int = 0
        self.active_device: Any | None = None
        self._running: bool = False

    def now_ps(self) -> int:
        return _now_ps(self._utils)

    @property
    def now_ns(self) -> float:
        return self.now_ps() / 1000.0

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event = self._triggers.Event()
        self._monitor_tasks = [
            self._cocotb.start_soon(self._watch_ready_and_clock()),
            self._cocotb.start_soon(self._watch_chip_outputs()),
            self._cocotb.start_soon(self._watch_uio_lines()),
        ]

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        self.detach_device()
        self._monitor_tasks.clear()

    def attach_can(self, node: Any, *, recorder: SessionRecorder | None = None) -> None:
        self.detach_device()
        if recorder is not None:
            self.recorder = recorder
        self.mode = "can"
        self.monitor_chip_tx = True
        self.active_device = node
        self._device_can_tx = 1
        self._sync_chip_tx_arm_state()
        self.start()
        self._device_gen += 1
        self._device_task = self._cocotb.start_soon(
            node.run(CocotbCanEndpoint(self, self._device_gen))
        )
        self._notify()

    def attach_uart(
        self,
        terminal: Any,
        *,
        recorder: SessionRecorder | None = None,
        monitor_chip_tx: bool = True,
    ) -> None:
        self.detach_device()
        if recorder is not None:
            self.recorder = recorder
        self.mode = "uart"
        self.monitor_chip_tx = bool(monitor_chip_tx)
        self.active_device = terminal
        self._device_uart_tx = 1
        self.uart_chip_tx_level = 1
        self.uart_chip_tx_history.clear()
        self._sync_chip_tx_arm_state()
        self.start()
        self._device_gen += 1
        self._device_task = self._cocotb.start_soon(
            terminal.run(CocotbUartEndpoint(self, self._device_gen))
        )
        self._notify()

    def attach_i2c(
        self,
        device: Any,
        *,
        recorder: SessionRecorder | None = None,
        rise_time_ns: float = 0.0,
        fall_time_ns: float = 0.0,
    ) -> UioPads:
        """Attach an `I2cTarget` (or `I2cController`) on `uio_pads.i2c_board`."""
        self.detach_device()
        if recorder is not None:
            self.recorder = recorder
        self.mode = "i2c"
        self.monitor_chip_tx = False
        self.active_device = device
        self.i2c_scl_level = 1
        self.i2c_sda_level = 1
        self.i2c_events.clear()
        self.uio_pads = i2c_board(
            self.dut,
            scl=self.pins.i2c_scl_bit,
            sda=self.pins.i2c_sda_bit,
            rise_time_ns=rise_time_ns,
            fall_time_ns=fall_time_ns,
        ).start()
        self.start()
        self._device_gen += 1
        self._device_task = self._cocotb.start_soon(
            device.run(CocotbI2cEndpoint(self, self._device_gen))
        )
        self._notify()
        return self.uio_pads

    def attach_spi(
        self,
        device: Any,
        *,
        recorder: SessionRecorder | None = None,
    ) -> UioPads:
        """Attach an `SpiDevice` (chip is controller) or `SpiController` (chip is device)."""
        self.detach_device()
        if recorder is not None:
            self.recorder = recorder
        self.mode = "spi"
        self.monitor_chip_tx = False
        self.active_device = device
        is_ext_ctrl = hasattr(device, "queue_burst")
        self._spi_controller_attached = is_ext_ctrl
        cpol = int(getattr(device, "cpol", 0)) if is_ext_ctrl else 0
        self.spi_sclk_level = cpol
        self.spi_mosi_level = 0
        self.spi_miso_level = 0
        self.spi_cs_level = 1
        self.spi_events.clear()
        cs = self.pins.spi_cs_bit
        sclk = self.pins.spi_sclk_bit
        mosi = self.pins.spi_mosi_bit
        miso = self.pins.spi_miso_bit
        if is_ext_ctrl:
            # Chip is the SPI device (drives MISO while CS=0, tri-states when CS=1);
            # leave all four bus wires passively pulled until bus_ready so reset and
            # MODE=1 serial loading see zero external drivers and MISO never contends.
            self.uio_pads = UioPads(
                self.dut,
                pulls={
                    cs: "up",
                    sclk: "up" if cpol else "down",
                    mosi: "down",
                    miso: "down",
                },
                tie={p: 0 for p in range(8) if p not in (cs, sclk, mosi, miso)},
                name="spi-device-board",
            ).start()
        else:
            self.uio_pads = spi_board(
                self.dut,
                cs=cs,
                sclk=sclk,
                mosi=mosi,
                miso=miso,
            ).start()
        self.start()
        self._device_gen += 1
        self._device_task = self._cocotb.start_soon(
            device.run(CocotbSpiEndpoint(self, self._device_gen))
        )
        self._notify()
        return self.uio_pads

    def attach_ws2812(
        self,
        strip: Any,
        *,
        recorder: SessionRecorder | None = None,
    ) -> None:
        """Attach a `Ws2812Strip` monitoring `uo_out[7]` after `MODE` drops."""
        self.detach_device()
        if recorder is not None:
            self.recorder = recorder
        self.mode = "ws2812"
        self.monitor_chip_tx = True
        self.active_device = strip
        self.ws2812_din_level = 0
        self.ws2812_events.clear()
        self.start()
        self._device_gen += 1
        self._device_task = self._cocotb.start_soon(
            strip.run(CocotbWs2812Endpoint(self, self._device_gen))
        )
        self._notify()

    def detach_device(self) -> None:
        self._device_gen += 1
        self._device_task = None
        self.active_device = None
        if self.uio_pads is not None:
            self.uio_pads.stop()
            self.uio_pads = None
        self._spi_controller_attached = False
        self.mode = None
        self._device_can_tx = 1
        self._device_uart_tx = 1
        self._chip_can_tx_delayed = 1
        self.can_bus_level = 1
        self.uart_chip_tx_level = 1
        self._notify()

    def _notify(self) -> None:
        old = self._change_event
        self._change_event = self._triggers.Event()
        old.set()

    def _raw_bit(self, port_name: str, bit: int, default: int = 1) -> int:
        val = getattr(self.dut, port_name).value
        if not val.is_resolvable:
            return default
        return (int(val) >> bit) & 1

    def _current_chip_tx_pin(self) -> int:
        if not self.chip_present or not self.bus_ready or not self.monitor_chip_tx:
            return 1
        if self.mode == "ws2812":
            return self._raw_bit(self.pins.ws2812_din_port, self.pins.ws2812_din_bit, default=0)
        if self.mode == "uart":
            return self._raw_bit(self.pins.uart_tx_port, self.pins.uart_tx_bit, default=0)
        return self._raw_bit(self.pins.can_tx_port, self.pins.can_tx_bit, default=0)

    def _sync_chip_tx_arm_state(self) -> None:
        """Arm chip TX observation once the chip's TX pin has reached idle."""
        if self.mode == "ws2812":
            pin_lvl = self._raw_bit(self.pins.ws2812_din_port, self.pins.ws2812_din_bit, default=0)
            self.ws2812_din_level = pin_lvl
            self._chip_tx_armed_idle = True
            self._last_observed_chip_tx = pin_lvl
            return
        if not self.chip_present or not self.monitor_chip_tx:
            self._chip_tx_armed_idle = True
            self._last_observed_chip_tx = 1
            self._chip_can_tx_delayed = 1
            self.uart_chip_tx_level = 1
            return
        if not self.bus_ready:
            self._chip_tx_armed_idle = False
            self._last_observed_chip_tx = 1
            self._chip_can_tx_delayed = 1
            self.uart_chip_tx_level = 1
            return
        pin_lvl = self._current_chip_tx_pin()
        self._chip_tx_armed_idle = (pin_lvl == 1)
        self._last_observed_chip_tx = 1
        self._chip_can_tx_delayed = 1
        self.uart_chip_tx_level = 1

    def _drive_ui_bit(self, bit: int, level: int) -> None:
        if not self.bus_ready or not self.chip_present:
            return
        if self._raw_bit("rst_n", 0, default=0) == 0:
            return
        if self._raw_bit(self.pins.mode_port, self.pins.mode_bit, default=1) == 1:
            return
        cur = getattr(self.dut, self.pins.mode_port).value
        cur_int = int(cur) if cur.is_resolvable else 0
        if level:
            nxt = cur_int | (1 << bit)
        else:
            nxt = cur_int & ~(1 << bit)
        if nxt != cur_int:
            getattr(self.dut, self.pins.mode_port).value = nxt

    def set_can_device_tx(self, level: int) -> None:
        val = 1 if level else 0
        if val != self._device_can_tx:
            self._device_can_tx = val
            if (
                self.recorder is not None
                and self.pins.can_device_tx_logical_wire < self.recorder.num_wires
            ):
                self.recorder.record_ps(self.pins.can_device_tx_logical_wire, self.now_ps(), val)
        self._recompute_can_bus(drive_pin=True)

    def set_uart_device_tx(self, level: int) -> None:
        val = 1 if level else 0
        if val != self._device_uart_tx:
            self._device_uart_tx = val
            if self.recorder is not None and self.pins.uart_chip_rx_logical_wire < self.recorder.num_wires:
                self.recorder.record_ps(self.pins.uart_chip_rx_logical_wire, self.now_ps(), val)
        if self.mode == "uart":
            self._drive_ui_bit(self.pins.uart_rx_bit, val)
            self._notify()

    def set_i2c_device_scl(self, level: int) -> None:
        if not self.bus_ready or self.mode != "i2c" or self.uio_pads is None:
            return
        self.uio_pads.set_open_drain(self.pins.i2c_scl_bit, 1 if level else 0)
        self._sample_uio_bus_at(self.now_ps())

    def set_i2c_device_sda(self, level: int) -> None:
        if not self.bus_ready or self.mode != "i2c" or self.uio_pads is None:
            return
        self.uio_pads.set_open_drain(self.pins.i2c_sda_bit, 1 if level else 0)
        self._sample_uio_bus_at(self.now_ps())

    def set_spi_device_miso(self, level: int) -> None:
        if not self.bus_ready or self.mode != "spi" or self.uio_pads is None:
            return
        self.uio_pads.drive(self.pins.spi_miso_bit, 1 if level else 0)
        self._sample_uio_bus_at(self.now_ps())

    def set_spi_external_pin(self, bit: int, level: int) -> None:
        if not self.bus_ready or self.mode != "spi" or self.uio_pads is None:
            return
        self.uio_pads.drive(bit, 1 if level else 0)
        self._sample_uio_bus_at(self.now_ps())

    def is_spi_chip_miso_driven(self) -> bool | None:
        if not self.chip_present or not self.bus_ready or self.mode != "spi":
            return None
        return self._raw_bit("uio_oe", self.pins.spi_miso_bit, default=0) == 1

    def _sample_uio_bus_at(self, t_ps: int) -> None:
        if not self.bus_ready or self.uio_pads is None:
            return
        if self.mode == "i2c":
            s_raw = self.uio_pads.line(self.pins.i2c_scl_bit)
            d_raw = self.uio_pads.line(self.pins.i2c_sda_bit)
            if s_raw not in ("0", "1") or d_raw not in ("0", "1"):
                return
            scl, sda = int(s_raw), int(d_raw)
            if scl != self.i2c_scl_level or sda != self.i2c_sda_level:
                if scl != self.i2c_scl_level:
                    self.i2c_scl_level = scl
                    if self.recorder is not None and self.pins.i2c_scl_logical_wire < self.recorder.num_wires:
                        self.recorder.record_ps(self.pins.i2c_scl_logical_wire, t_ps, scl)
                if sda != self.i2c_sda_level:
                    self.i2c_sda_level = sda
                    if self.recorder is not None and self.pins.i2c_sda_logical_wire < self.recorder.num_wires:
                        self.recorder.record_ps(self.pins.i2c_sda_logical_wire, t_ps, sda)
                self.i2c_events.append((t_ps, scl, sda))
                self._notify()
        elif self.mode == "spi":
            lines = (
                self.uio_pads.line(self.pins.spi_sclk_bit),
                self.uio_pads.line(self.pins.spi_mosi_bit),
                self.uio_pads.line(self.pins.spi_miso_bit),
                self.uio_pads.line(self.pins.spi_cs_bit),
            )
            if any(x not in ("0", "1") for x in lines):
                return
            sclk, mosi, miso, cs = (int(x) for x in lines)
            if (sclk, mosi, miso, cs) != (
                self.spi_sclk_level,
                self.spi_mosi_level,
                self.spi_miso_level,
                self.spi_cs_level,
            ):
                pairs = (
                    (sclk, "spi_sclk_level", self.pins.spi_sclk_logical_wire),
                    (mosi, "spi_mosi_level", self.pins.spi_mosi_logical_wire),
                    (miso, "spi_miso_level", self.pins.spi_miso_logical_wire),
                    (cs, "spi_cs_level", self.pins.spi_cs_logical_wire),
                )
                for val, attr, wire_idx in pairs:
                    if val != getattr(self, attr):
                        setattr(self, attr, val)
                        if self.recorder is not None and wire_idx < self.recorder.num_wires:
                            self.recorder.record_ps(wire_idx, t_ps, val)
                self.spi_events.append((t_ps, sclk, mosi, miso, cs))
                self._notify()

    def _recompute_can_bus(self, *, drive_pin: bool) -> None:
        chip_contrib = self._chip_can_tx_delayed if self.chip_present else 1
        resolved = chip_contrib & self._device_can_tx
        if resolved != self.can_bus_level:
            prev = self.can_bus_level
            self.can_bus_level = resolved
            if prev == 1 and resolved == 0:
                self.can_last_fall_ps = self.now_ps()
            if self.recorder is not None:
                self.recorder.record_ps(self.pins.can_bus_logical_wire, self.now_ps(), resolved)
            self._notify()
        if drive_pin and self.mode == "can":
            self._drive_ui_bit(self.pins.can_rx_bit, resolved)

    async def _delayed_can_chip_echo(self, level: int) -> None:
        await self._triggers.Timer(self.can_transceiver_delay_ps, unit="ps")
        if not self.bus_ready or self.mode != "can":
            return
        self._chip_can_tx_delayed = level
        self._recompute_can_bus(drive_pin=True)

    async def _watch_ready_and_clock(self) -> None:
        """Pin-only run-phase detector: ready only after a rising `clk` edge
        with `rst_n == 1` and `MODE == 0`; drops immediately if `rst_n == 0`
        or `MODE == 1`."""
        T = self._triggers
        while self._running:
            await T.First(
                self._stop_event.wait(),
                T.RisingEdge(self.dut.clk),
                T.ValueChange(self.dut.rst_n),
                T.ValueChange(getattr(self.dut, self.pins.mode_port)),
            )
            if not self._running:
                return
            await T.Timer(1, unit="ps")
            if not self._running:
                return
            rst = self._raw_bit("rst_n", 0, default=0)
            mode_pin = self._raw_bit(self.pins.mode_port, self.pins.mode_bit, default=1)

            if rst == 0 or mode_pin == 1:
                if self.bus_ready:
                    self.bus_ready = False
                    self._chip_tx_armed_idle = False
                    self._chip_can_tx_delayed = 1
                    self.can_bus_level = 1
                    if self.uio_pads is not None:
                        if self.mode == "i2c":
                            self.uio_pads.release(self.pins.i2c_scl_bit)
                            self.uio_pads.release(self.pins.i2c_sda_bit)
                        elif self.mode == "spi" and self._spi_controller_attached:
                            self.uio_pads.release(self.pins.spi_cs_bit)
                            self.uio_pads.release(self.pins.spi_sclk_bit)
                            self.uio_pads.release(self.pins.spi_mosi_bit)
                    self._notify()
                continue

            if not self.bus_ready:
                await T.First(self._stop_event.wait(), T.RisingEdge(self.dut.clk))
                if not self._running:
                    return
                await T.Timer(1, unit="ps")
                if not self._running:
                    return
                if (
                    self._raw_bit("rst_n", 0, default=0) == 1
                    and self._raw_bit(self.pins.mode_port, self.pins.mode_bit, default=1) == 0
                ):
                    self.bus_ready = True
                    self.run_start_ps = self.now_ps()
                    self._sync_chip_tx_arm_state()
                    if self.mode == "can":
                        self._recompute_can_bus(drive_pin=True)
                    elif self.mode == "uart":
                        self._drive_ui_bit(self.pins.uart_rx_bit, self._device_uart_tx)
                    elif self.mode in ("i2c", "spi"):
                        self._sample_uio_bus_at(self.now_ps())
                    self._notify()

    async def _watch_chip_outputs(self) -> None:
        T = self._triggers
        uo_sig = getattr(self.dut, self.pins.can_tx_port)
        while self._running:
            await T.First(self._stop_event.wait(), T.ValueChange(uo_sig))
            if not self._running:
                return
            if not self.bus_ready or not self.chip_present or not self.monitor_chip_tx:
                continue
            t_ps = self.now_ps()
            await T.Timer(1, unit="ps")
            if not self._running or not self.bus_ready:
                continue

            if self.mode == "ws2812":
                din_lvl = self._raw_bit(
                    self.pins.ws2812_din_port, self.pins.ws2812_din_bit, default=0
                )
                if din_lvl != self.ws2812_din_level:
                    self.ws2812_din_level = din_lvl
                    self.ws2812_events.append((t_ps, din_lvl))
                    if (
                        self.recorder is not None
                        and self.pins.ws2812_din_logical_wire < self.recorder.num_wires
                    ):
                        self.recorder.record_ps(self.pins.ws2812_din_logical_wire, t_ps, din_lvl)
                    self._notify()
                continue

            tx_lvl = self._current_chip_tx_pin()

            if not self._chip_tx_armed_idle:
                if tx_lvl == 1:
                    self._chip_tx_armed_idle = True
                    self._last_observed_chip_tx = 1
                continue

            if tx_lvl == self._last_observed_chip_tx:
                continue
            self._last_observed_chip_tx = tx_lvl

            if self.mode == "can":
                self._cocotb.start_soon(self._delayed_can_chip_echo(tx_lvl))
            elif self.mode == "uart":
                self.uart_chip_tx_level = tx_lvl
                self.uart_chip_tx_history.append((t_ps, tx_lvl))
                if self.recorder is not None:
                    self.recorder.record_ps(self.pins.uart_chip_tx_logical_wire, t_ps, tx_lvl)
                self._notify()

    async def _watch_uio_lines(self) -> None:
        T = self._triggers
        while self._running:
            await T.First(
                self._stop_event.wait(),
                T.ValueChange(self.dut.uio_in),
                T.ValueChange(self.dut.uio_out),
                T.ValueChange(self.dut.uio_oe),
            )
            if not self._running:
                return
            if not self.bus_ready or self.mode not in ("i2c", "spi"):
                continue
            t_ps = self.now_ps()
            await T.Timer(1, unit="ps")
            if not self._running or not self.bus_ready:
                continue
            self._sample_uio_bus_at(t_ps)

    async def sleep_ps(
        self,
        delta_ps: int,
        *,
        stop_check: Callable[[], bool] | None = None,
    ) -> None:
        dt = max(1, int(delta_ps))
        if stop_check is None:
            await self._triggers.Timer(dt, unit="ps")
            return
        deadline = self.now_ps() + dt
        while self.now_ps() < deadline and not stop_check():
            ev = self._change_event
            if stop_check():
                return
            rem = max(1, deadline - self.now_ps())
            await self._triggers.First(
                ev.wait(),
                self._triggers.Timer(rem, unit="ps"),
            )

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        T = self._triggers
        if predicate():
            return True
        if timeout_ps is not None and timeout_ps <= 0:
            return predicate()
        deadline = None if timeout_ps is None else (self.now_ps() + int(timeout_ps))
        while not predicate():
            ev = self._change_event
            if predicate():
                return True
            if deadline is None:
                await ev.wait()
            else:
                rem = deadline - self.now_ps()
                if rem <= 0:
                    return predicate()
                await T.First(ev.wait(), T.Timer(rem, unit="ps"))
                if self.now_ps() >= deadline and not predicate():
                    return False
        return True
