"""Deterministic simulator-free discrete-event bus scheduler (issues #879, #884).

Executes the exact same `async def` device coroutines (`CanBusNode.run`,
`UartTerminal.run`, `I2cController.run`, `I2cTarget.run`, `SpiController.run`,
`SpiDevice.run`, and `Ws2812Strip.run`) in virtual picoseconds as
`cocotb_harness.py` executes against the live Verilog RTL top under cocotb.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
import heapq
from typing import Any

from .recorder import SessionRecorder


class _SleepPs:
    __slots__ = ("delta_ps",)

    def __init__(self, delta_ps: int) -> None:
        self.delta_ps = max(0, int(delta_ps))

    def __await__(self):
        return (yield self)


class _WaitUntil:
    __slots__ = ("predicate", "timeout_ps")

    def __init__(self, predicate: Callable[[], bool], timeout_ps: int | None) -> None:
        self.predicate = predicate
        self.timeout_ps = None if timeout_ps is None else max(0, int(timeout_ps))

    def __await__(self):
        return (yield self)


class _TaskHandle:
    def __init__(self, coro: Coroutine[Any, Any, Any], name: str) -> None:
        self.coro = coro
        self.name = name
        self.done = False
        self.cancelled = False
        self.waiting_predicate: Callable[[], bool] | None = None
        self.timeout_token: int = 0

    def cancel(self) -> None:
        if not self.done:
            self.cancelled = True
            self.done = True
            self.waiting_predicate = None
            self.coro.close()


class DiscreteEventSim:
    """Deterministic virtual-picosecond scheduler for async device coroutines."""

    def __init__(self) -> None:
        self.now_ps: int = 0
        self._seq: int = 0
        self._timer_heap: list[tuple[int, int, Callable[[], None]]] = []
        self._watchers: list[_TaskHandle] = []
        self._tasks: list[_TaskHandle] = []

    @property
    def now_ns(self) -> float:
        return self.now_ps / 1000.0

    def schedule_at_ps(self, target_ps: int, callback: Callable[[], None]) -> None:
        t = max(self.now_ps, int(target_ps))
        self._seq += 1
        heapq.heappush(self._timer_heap, (t, self._seq, callback))

    def spawn(self, coro: Coroutine[Any, Any, Any], *, name: str = "task") -> _TaskHandle:
        task = _TaskHandle(coro, name)
        self._tasks.append(task)
        self.schedule_at_ps(self.now_ps, lambda: self._step(task, None))
        return task

    def notify_signal_change(self) -> None:
        """Re-evaluate predicates of coroutines waiting on bus edges."""
        if not self._watchers:
            return
        ready: list[_TaskHandle] = []
        still_waiting: list[_TaskHandle] = []
        for task in self._watchers:
            if task.done or task.waiting_predicate is None:
                continue
            if task.waiting_predicate():
                task.waiting_predicate = None
                task.timeout_token += 1
                ready.append(task)
            else:
                still_waiting.append(task)
        self._watchers = still_waiting
        for task in ready:
            self.schedule_at_ps(self.now_ps, lambda t=task: self._step(t, True))

    def _step(self, task: _TaskHandle, value: Any) -> None:
        if task.done:
            return
        try:
            yielded = task.coro.send(value)
        except StopIteration:
            task.done = True
            return
        if isinstance(yielded, _SleepPs):
            self.schedule_at_ps(
                self.now_ps + yielded.delta_ps,
                lambda: self._step(task, None),
            )
        elif isinstance(yielded, _WaitUntil):
            if yielded.predicate():
                self.schedule_at_ps(self.now_ps, lambda: self._step(task, True))
            elif yielded.timeout_ps == 0:
                self.schedule_at_ps(self.now_ps, lambda: self._step(task, False))
            else:
                task.waiting_predicate = yielded.predicate
                task.timeout_token += 1
                tok = task.timeout_token
                self._watchers.append(task)
                if yielded.timeout_ps is not None:
                    self.schedule_at_ps(
                        self.now_ps + yielded.timeout_ps,
                        lambda: self._on_timeout(task, tok),
                    )
        else:
            raise TypeError(f"unsupported awaitable yielded to DiscreteEventSim: {yielded!r}")

    def _on_timeout(self, task: _TaskHandle, tok: int) -> None:
        if task.done or task.timeout_token != tok or task.waiting_predicate is None:
            return
        task.waiting_predicate = None
        if task in self._watchers:
            self._watchers.remove(task)
        self._step(task, False)

    def run_until(
        self,
        *,
        max_time_ps: int,
        stop_when: Callable[[], bool] | None = None,
    ) -> None:
        limit = self.now_ps + int(max_time_ps)
        while self._timer_heap:
            t_next, _seq, cb = self._timer_heap[0]
            if t_next > limit:
                self.now_ps = limit
                break
            heapq.heappop(self._timer_heap)
            self.now_ps = t_next
            cb()
            if stop_when is not None and not self._has_same_instant_events() and stop_when():
                break

    def _has_same_instant_events(self) -> bool:
        return bool(self._timer_heap and self._timer_heap[0][0] == self.now_ps)


class VirtualCanEndpoint:
    """Per-node wired-AND endpoint on a `VirtualCanBus`."""

    def __init__(self, bus: "VirtualCanBus", node_id: int) -> None:
        self._bus = bus
        self._node_id = node_id

    def now_ps(self) -> int:
        return self._bus.sim.now_ps

    def is_ready(self) -> bool:
        return self._bus.bus_ready

    def is_stopped(self) -> bool:
        return False

    def read_bus(self) -> int:
        return self._bus.level

    def last_fall_ps(self) -> int | None:
        return self._bus.last_fall_ps

    def set_tx(self, level: int) -> None:
        self._bus.set_driver(self._node_id, 1 if level else 0)

    def wake(self) -> None:
        self._bus.sim.notify_signal_change()

    async def sleep_ps(self, delta_ps: int) -> None:
        await _SleepPs(delta_ps)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await _WaitUntil(predicate, timeout_ps)


class VirtualCanBus:
    """Wired-AND CAN bus connecting one or more `CanBusNode` instances."""

    def __init__(
        self,
        *,
        sim: DiscreteEventSim | None = None,
        recorder: SessionRecorder | None = None,
        wire_index: int = 0,
    ) -> None:
        self.sim = sim or DiscreteEventSim()
        self.recorder = recorder
        self.wire_index = wire_index
        self.bus_ready: bool = True
        self._drivers: dict[int, int] = {}
        self.level: int = 1
        self.last_fall_ps: int | None = None
        self._nodes: list[tuple[Any, _TaskHandle, int]] = []
        self._next_id = 0

    @property
    def now_ns(self) -> float:
        return self.sim.now_ns

    def attach(self, node: Any) -> _TaskHandle:
        self._next_id += 1
        nid = self._next_id
        self._drivers[nid] = 1
        endpoint = VirtualCanEndpoint(self, nid)
        handle = self.sim.spawn(node.run(endpoint), name=getattr(node, "name", f"can_{nid}"))
        self._nodes.append((node, handle, nid))
        return handle

    def detach_all(self) -> None:
        for _node, handle, nid in self._nodes:
            handle.cancel()
            self._drivers.pop(nid, None)
        self._nodes.clear()
        self._recompute_bus()

    def set_driver(self, node_id: int, level: int) -> None:
        if node_id not in self._drivers:
            return
        self._drivers[node_id] = 1 if level else 0
        self._recompute_bus()

    def _recompute_bus(self) -> None:
        resolved = 1
        for drv in self._drivers.values():
            resolved &= drv
        if resolved != self.level:
            prev = self.level
            self.level = resolved
            if prev == 1 and resolved == 0:
                self.last_fall_ps = self.sim.now_ps
            if self.recorder is not None:
                self.recorder.record_ps(self.wire_index, self.sim.now_ps, resolved)
            self.sim.notify_signal_change()

    def run_until_idle(self, *, max_time_ns: float = 2_000_000.0) -> None:
        self.sim.notify_signal_change()

        def all_idle() -> bool:
            return self.level == 1 and all(n.is_idle for n, _h, _id in self._nodes)

        self.sim.run_until(
            max_time_ps=round(max_time_ns * 1000.0),
            stop_when=all_idle,
        )


class VirtualUartEndpoint:
    """Directional TX/RX endpoint on a `VirtualUartLink`."""

    def __init__(self, link: "VirtualUartLink", *, tx_wire: int, rx_wire: int) -> None:
        self._link = link
        self._tx_wire = tx_wire
        self._rx_wire = rx_wire

    def now_ps(self) -> int:
        return self._link.sim.now_ps

    def is_ready(self) -> bool:
        return self._link.bus_ready

    def is_stopped(self) -> bool:
        return False

    def read_rx(self) -> int:
        return self._link.levels[self._rx_wire]

    def rx_transitions_since(self, t_start_ps: int) -> list[tuple[int, int]]:
        return [
            (t, v)
            for (t, v) in self._link.history[self._rx_wire]
            if t > t_start_ps
        ]

    def set_tx(self, level: int) -> None:
        self._link.set_wire(self._tx_wire, 1 if level else 0)

    def wake(self) -> None:
        self._link.sim.notify_signal_change()

    async def sleep_ps(self, delta_ps: int) -> None:
        await _SleepPs(delta_ps)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await _WaitUntil(predicate, timeout_ps)


class VirtualUartLink:
    """Full-duplex two-wire UART link (wire 0: chip TX -> device RX, wire 1: device TX -> chip RX)."""

    def __init__(
        self,
        *,
        sim: DiscreteEventSim | None = None,
        recorder: SessionRecorder | None = None,
        chip_tx_wire: int = 0,
        device_tx_wire: int = 1,
    ) -> None:
        self.sim = sim or DiscreteEventSim()
        self.recorder = recorder
        self.chip_tx_wire = chip_tx_wire
        self.device_tx_wire = device_tx_wire
        self.bus_ready: bool = True
        self.levels: dict[int, int] = {chip_tx_wire: 1, device_tx_wire: 1}
        self.history: dict[int, list[tuple[int, int]]] = {
            chip_tx_wire: [],
            device_tx_wire: [],
        }
        self._peers: list[tuple[Any, _TaskHandle]] = []

    @property
    def now_ns(self) -> float:
        return self.sim.now_ns

    def connect(self, *, chip_side: Any | None = None, device_side: Any) -> None:
        dev_ep = VirtualUartEndpoint(
            self,
            tx_wire=self.device_tx_wire,
            rx_wire=self.chip_tx_wire,
        )
        h_dev = self.sim.spawn(device_side.run(dev_ep), name=getattr(device_side, "name", "uart_dev"))
        self._peers.append((device_side, h_dev))
        if chip_side is not None:
            chip_ep = VirtualUartEndpoint(
                self,
                tx_wire=self.chip_tx_wire,
                rx_wire=self.device_tx_wire,
            )
            h_chip = self.sim.spawn(chip_side.run(chip_ep), name=getattr(chip_side, "name", "uart_chip"))
            self._peers.append((chip_side, h_chip))

    def detach_all(self) -> None:
        for _peer, handle in self._peers:
            handle.cancel()
        self._peers.clear()
        self.set_wire(self.chip_tx_wire, 1)
        self.set_wire(self.device_tx_wire, 1)

    def set_wire(self, wire: int, level: int) -> None:
        val = 1 if level else 0
        if self.levels.get(wire) != val:
            self.levels[wire] = val
            self.history.setdefault(wire, []).append((self.sim.now_ps, val))
            if self.recorder is not None and wire < self.recorder.num_wires:
                self.recorder.record_ps(wire, self.sim.now_ps, val)
            self.sim.notify_signal_change()

    def run_until_idle(self, *, max_time_ns: float = 1_000_000.0) -> None:
        self.sim.notify_signal_change()

        def all_idle() -> bool:
            lines_high = all(v == 1 for v in self.levels.values())
            return lines_high and all(p.is_idle for p, _h in self._peers)

        self.sim.run_until(
            max_time_ps=round(max_time_ns * 1000.0),
            stop_when=all_idle,
        )


class VirtualI2cEndpoint:
    """Open-drain SCL/SDA endpoint on a `VirtualI2cBus`."""

    def __init__(self, bus: "VirtualI2cBus", node_id: int) -> None:
        self._bus = bus
        self._node_id = node_id

    def now_ps(self) -> int:
        return self._bus.sim.now_ps

    def is_ready(self) -> bool:
        return self._bus.bus_ready

    def is_stopped(self) -> bool:
        return False

    def read_scl(self) -> int:
        return self._bus.scl_level

    def read_sda(self) -> int:
        return self._bus.sda_level

    def set_scl(self, level: int) -> None:
        self._bus.set_scl_driver(self._node_id, 1 if level else 0)

    def set_sda(self, level: int) -> None:
        self._bus.set_sda_driver(self._node_id, 1 if level else 0)

    def event_cursor(self) -> int:
        return len(self._bus.events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int, int]]]:
        evs = self._bus.events[cursor:]
        return len(self._bus.events), list(evs)

    def wake(self) -> None:
        self._bus.sim.notify_signal_change()

    async def sleep_ps(self, delta_ps: int) -> None:
        await _SleepPs(delta_ps)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await _WaitUntil(predicate, timeout_ps)


class VirtualI2cBus:
    """Open-drain wired-AND I2C bus (wire 0 = SCL, wire 1 = SDA)."""

    def __init__(
        self,
        *,
        sim: DiscreteEventSim | None = None,
        recorder: SessionRecorder | None = None,
        scl_wire: int = 0,
        sda_wire: int = 1,
    ) -> None:
        self.sim = sim or DiscreteEventSim()
        self.recorder = recorder
        self.scl_wire = scl_wire
        self.sda_wire = sda_wire
        self.bus_ready: bool = True
        self._scl_drivers: dict[int, int] = {}
        self._sda_drivers: dict[int, int] = {}
        self.scl_level: int = 1
        self.sda_level: int = 1
        self.events: list[tuple[int, int, int]] = []
        self._nodes: list[tuple[Any, _TaskHandle, int]] = []
        self._next_id = 0

    @property
    def now_ns(self) -> float:
        return self.sim.now_ns

    def attach(self, device: Any) -> _TaskHandle:
        self._next_id += 1
        nid = self._next_id
        self._scl_drivers[nid] = 1
        self._sda_drivers[nid] = 1
        ep = VirtualI2cEndpoint(self, nid)
        handle = self.sim.spawn(device.run(ep), name=getattr(device, "name", f"i2c_{nid}"))
        self._nodes.append((device, handle, nid))
        return handle

    def set_scl_driver(self, node_id: int, level: int) -> None:
        if node_id not in self._scl_drivers:
            return
        self._scl_drivers[node_id] = 1 if level else 0
        self._recompute()

    def set_sda_driver(self, node_id: int, level: int) -> None:
        if node_id not in self._sda_drivers:
            return
        self._sda_drivers[node_id] = 1 if level else 0
        self._recompute()

    def _recompute(self) -> None:
        scl = 1
        for v in self._scl_drivers.values():
            scl &= v
        sda = 1
        for v in self._sda_drivers.values():
            sda &= v
        changed = (scl != self.scl_level) or (sda != self.sda_level)
        if not changed:
            return
        t_ps = self.sim.now_ps
        if scl != self.scl_level:
            self.scl_level = scl
            if self.recorder is not None and self.scl_wire < self.recorder.num_wires:
                self.recorder.record_ps(self.scl_wire, t_ps, scl)
        if sda != self.sda_level:
            self.sda_level = sda
            if self.recorder is not None and self.sda_wire < self.recorder.num_wires:
                self.recorder.record_ps(self.sda_wire, t_ps, sda)
        self.events.append((t_ps, self.scl_level, self.sda_level))
        self.sim.notify_signal_change()

    def run_until_idle(self, *, max_time_ns: float = 2_000_000.0) -> None:
        self.sim.notify_signal_change()

        def all_idle() -> bool:
            return (
                self.scl_level == 1
                and self.sda_level == 1
                and all(d.is_idle for d, _h, _id in self._nodes)
            )

        self.sim.run_until(
            max_time_ps=round(max_time_ns * 1000.0),
            stop_when=all_idle,
        )


class VirtualSpiEndpoint:
    """4-wire SPI endpoint (controller or peripheral) on a `VirtualSpiBus`."""

    def __init__(self, bus: "VirtualSpiBus") -> None:
        self._bus = bus

    def now_ps(self) -> int:
        return self._bus.sim.now_ps

    def is_ready(self) -> bool:
        return self._bus.bus_ready

    def is_stopped(self) -> bool:
        return False

    def read_sclk(self) -> int:
        return self._bus.sclk

    def read_mosi(self) -> int:
        return self._bus.mosi

    def read_miso(self) -> int:
        return self._bus.miso

    def read_cs(self) -> int:
        return self._bus.cs

    def set_sclk(self, level: int) -> None:
        self._bus.set_line("sclk", level)

    def set_mosi(self, level: int) -> None:
        self._bus.set_line("mosi", level)

    def set_miso(self, level: int) -> None:
        self._bus.set_line("miso", level)

    def set_cs(self, level: int) -> None:
        self._bus.set_line("cs", level)

    def is_miso_driven(self) -> bool | None:
        return self._bus.miso_driven

    def event_cursor(self) -> int:
        return len(self._bus.events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int, int, int, int]]]:
        evs = self._bus.events[cursor:]
        return len(self._bus.events), list(evs)

    def wake(self) -> None:
        self._bus.sim.notify_signal_change()

    async def sleep_ps(self, delta_ps: int) -> None:
        await _SleepPs(delta_ps)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await _WaitUntil(predicate, timeout_ps)


class VirtualSpiBus:
    """4-wire SPI link (logical wires: 0=SCLK, 1=MOSI, 2=MISO, 3=CS)."""

    def __init__(
        self,
        *,
        sim: DiscreteEventSim | None = None,
        recorder: SessionRecorder | None = None,
        sclk_idle: int = 0,
        miso_driven: bool | None = None,
    ) -> None:
        self.sim = sim or DiscreteEventSim()
        self.recorder = recorder
        self.bus_ready: bool = True
        self.sclk: int = 1 if sclk_idle else 0
        self.mosi: int = 0
        self.miso: int = 0
        self.cs: int = 1
        self.miso_driven: bool | None = miso_driven
        self.events: list[tuple[int, int, int, int, int]] = []
        self._peers: list[tuple[Any, _TaskHandle]] = []

    @property
    def now_ns(self) -> float:
        return self.sim.now_ns

    def connect(self, *, controller: Any | None = None, device: Any | None = None) -> None:
        if device is not None:
            h_d = self.sim.spawn(
                device.run(VirtualSpiEndpoint(self)),
                name=getattr(device, "name", "spi_dev"),
            )
            self._peers.append((device, h_d))
        if controller is not None:
            h_c = self.sim.spawn(
                controller.run(VirtualSpiEndpoint(self)),
                name=getattr(controller, "name", "spi_ctrl"),
            )
            self._peers.append((controller, h_c))

    def set_line(self, name: str, level: int) -> None:
        val = 1 if level else 0
        wire_map = {"sclk": 0, "mosi": 1, "miso": 2, "cs": 3}
        cur = getattr(self, name)
        if cur != val:
            setattr(self, name, val)
            t_ps = self.sim.now_ps
            w_idx = wire_map[name]
            if self.recorder is not None and w_idx < self.recorder.num_wires:
                self.recorder.record_ps(w_idx, t_ps, val)
            self.events.append((t_ps, self.sclk, self.mosi, self.miso, self.cs))
            self.sim.notify_signal_change()

    def run_until_idle(self, *, max_time_ns: float = 500_000.0) -> None:
        self.sim.notify_signal_change()

        def all_idle() -> bool:
            return self.cs == 1 and all(p.is_idle for p, _h in self._peers)

        self.sim.run_until(
            max_time_ps=round(max_time_ns * 1000.0),
            stop_when=all_idle,
        )


class VirtualWs2812Endpoint:
    """Single-wire DIN endpoint on a `VirtualWs2812Wire`."""

    def __init__(self, wire: "VirtualWs2812Wire") -> None:
        self._wire = wire

    def now_ps(self) -> int:
        return self._wire.sim.now_ps

    def is_ready(self) -> bool:
        return self._wire.bus_ready

    def is_stopped(self) -> bool:
        return False

    def read_din(self) -> int:
        return self._wire.din

    def event_cursor(self) -> int:
        return len(self._wire.events)

    def bus_events_since(self, cursor: int) -> tuple[int, list[tuple[int, int]]]:
        evs = self._wire.events[cursor:]
        return len(self._wire.events), list(evs)

    async def sleep_ps(self, delta_ps: int) -> None:
        await _SleepPs(delta_ps)

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ps: int | None = None,
    ) -> bool:
        return await _WaitUntil(predicate, timeout_ps)


class VirtualWs2812Wire:
    """Single-wire WS2812 DIN link (logical wire 0 = DIN)."""

    def __init__(
        self,
        *,
        sim: DiscreteEventSim | None = None,
        recorder: SessionRecorder | None = None,
        wire_index: int = 0,
    ) -> None:
        self.sim = sim or DiscreteEventSim()
        self.recorder = recorder
        self.wire_index = wire_index
        self.bus_ready: bool = True
        self.din: int = 0
        self.events: list[tuple[int, int]] = []
        self._strips: list[tuple[Any, _TaskHandle]] = []

    @property
    def now_ns(self) -> float:
        return self.sim.now_ns

    def attach(self, strip: Any) -> _TaskHandle:
        ep = VirtualWs2812Endpoint(self)
        handle = self.sim.spawn(strip.run(ep), name=getattr(strip, "name", "ws2812_strip"))
        self._strips.append((strip, handle))
        return handle

    def set_din(self, level: int) -> None:
        val = 1 if level else 0
        if val != self.din:
            self.din = val
            t_ps = self.sim.now_ps
            if self.recorder is not None and self.wire_index < self.recorder.num_wires:
                self.recorder.record_ps(self.wire_index, t_ps, val)
            self.events.append((t_ps, val))
            self.sim.notify_signal_change()

    def schedule_level_ps(self, target_ps: int, level: int) -> None:
        val = 1 if level else 0
        self.sim.schedule_at_ps(target_ps, lambda v=val: self.set_din(v))

    def run_until_ps(self, target_ps: int) -> None:
        tgt = max(self.sim.now_ps, int(target_ps))
        self.sim.schedule_at_ps(tgt, lambda: None)
        self.sim.run_until(max_time_ps=tgt - self.sim.now_ps)
