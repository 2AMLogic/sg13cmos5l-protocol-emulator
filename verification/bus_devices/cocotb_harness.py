"""cocotb RTL bus harness attaching `CanBusNode` / `UartTerminal` to the DUT top (issue #879).

Provides:
- Pin-only reset & serial-load gating: never drives `ui_in` while `rst_n == 0`
  or `MODE` (`ui_in[7]`) is `1`, activating only after observing a run-phase
  rising `clk` edge (`rst_n == 1` and `ui_in[7] == 0`).
- Post-reset output settle guard: ignores the 3-cycle power-on flop-reset `0` on
  `uo_out[0]` prior to firmware setup (`OUT UO_OUT, 1`) so neither the live
  device nor `SessionRecorder` mistakes reset state for a start bit or SOF.
- Wired-AND CAN transceiver bridge (`CAN_TXD = uo_out[0]`, `CAN_RXD = ui_in[0]`)
  with configurable transceiver loop delay (default `160_000 ps` = 160 ns) and
  `chip_present` toggle (for testing node retry when the chip is absent).
- Full-duplex UART bridge (`UART_TX = uo_out[0]`, `UART_RX = ui_in[1]`), with
  `monitor_chip_tx=False` option for RX-only chip images (`uart_rx*.hex`) that
  use `uo_out[7:0]` as a parallel byte readout rather than a serial TX line.
- Live `SessionRecorder` capture of logical wires in real simulation time (`ps`).
- Mid-run hot-swap (`attach_can` / `attach_uart` / `detach_device`) so a single
  simulation run can change the external bus device mid-run and report both halves.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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
        self.mode: str | None = None  # "can" | "uart" | None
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

    def detach_device(self) -> None:
        self._device_gen += 1
        self._device_task = None
        self.active_device = None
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
        if self.mode == "uart":
            return self._raw_bit(self.pins.uart_tx_port, self.pins.uart_tx_bit, default=0)
        return self._raw_bit(self.pins.can_tx_port, self.pins.can_tx_bit, default=0)

    def _sync_chip_tx_arm_state(self) -> None:
        """Arm chip TX observation once the chip's TX pin has reached idle-high (1)."""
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
                    self._sync_chip_tx_arm_state()
                    if self.mode == "can":
                        self._recompute_can_bus(drive_pin=True)
                    elif self.mode == "uart":
                        self._drive_ui_bit(self.pins.uart_rx_bit, self._device_uart_tx)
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
