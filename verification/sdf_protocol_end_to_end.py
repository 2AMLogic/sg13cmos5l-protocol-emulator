"""Post-layout entry point for the cold power-up end-to-end chain (issue #870):
the chip hears a protocol on the bus row, names it, loads its program from
the SPI flash and joins the bus, on the routed netlist with SDF
back-annotated delays.

`flow/run-post-layout-sdf-end-to-end.sh` runs this module against the
post-route netlist at each SDF corner; `--rtl` runs it unchanged on the RTL
(there it only calibrates: the pin-visible cycle figures the routed corners
are held to). No RTL request names it.

What is run, and what is not
---------------------------
`verification/test_firmware_end_to_end.py` is the bench (record
20261227-052925-a7cf316), and it is not edited: it is a provenance input of
that live record. Its tests read internal RTL signals -- the mailbox
(`mbox_valid`, `mbox_data_0`: the classifier's name reaches the bench only
there, DR 0030 section 5), `eng_run_mask`, `uio_mask_*`, Engine 2's
`fetch_valid` / `pc`, `serial_loaded` on the program memories, and `uio_dir`
in its negative control -- none of which a flattened netlist has. This
module therefore reuses the bench's board, flash, CAN node, image builder
and decoders (`PinBoard` below: the bench's `Board` with the internal reads
taken out) and states its claims at the pins only:

- the **name** is the slot the supervisor reads: the 24-bit address the chip
  shifts out on MOSI in its third flash transaction (`0x001000` is Slot 4,
  the CAN peer; `0x000800` is Slot 2, the UART peer), seen by
  `reference_models/spi_flash.py`;
- the **end of identifying** is the falling edge of that transaction's CS
  (the verdict precedes it by the supervisor's own mailbox poll and setup);
- the **end of loading** is its rising edge (Engine 2 starts a few cycles
  later, once the CRC matches);
- **joining** ends at the first dominant level the chip drives on W1
  (`uio_oe[5]` and not `uio_out[5]`), and the node's own ACK sample decides
  whether it was in time;
- `uio_oe[7:4] == 0` on every monitored value of `uio_oe` from the assertion
  of reset until the peer drives.

Not made here, and listed in the report (`NOT_MADE`): the verdict byte
itself, Engine 1's start edge and Engine 2's first fetch, `eng_run_mask`,
the pin masks, `serial_loaded == 0`, and the bench's cross-check of the
name and its edge against `classifier.rules.classify`. The split the RTL
record publishes (identifying 43,148.5 / loading 52,495 / joining 36,182
cycles) is not reproduced at the pins: its two inner boundaries are
internal. What is held is the pin-visible split, to the RTL figures of this
same module within `SPLIT_TOLERANCE_CYCLES` (a routed pin delay is at most
a few ns; a moved boundary is a whole cycle).

The bench's slot control is kept at the pins: with the UART peer in Slot 4
the chip still reads Slot 4, and the node is never acknowledged. Its
forced-drive control of the undriven-pins monitor is RTL only (it forces
the internal `uio_dir`): forcing `uio_oe` at the pin instead, under the
monitor's value-change callback, crashes Icarus 13.0 (vvp -11, observed
with cocotb 2.1.0), so the routed runs do not select that control.

Reading the pins under SDF
--------------------------
The board is event-driven: it steps the flash model, the CAN bus and its own
record on every change of `uio_out` / `uio_oe` / `uo_out`. Under SDF the
pins a cocotb handle reads are klt's wrapper ports, which follow the DUT's
output INTERCONNECT delay: a read in the change's own time step returned all
zeros (observed for 100-200 ps at the typ corner; klayout-tools#11484), so
the unmodified board stepped the flash model on levels the pins never held
while the chip ran on. Every read here therefore waits `SETTLE_NS` after the
change and stamps the change's own instant; the pin-delay monitor does the
same (`SettledPinMonitor`). The zero-delay pad model still resolves in the
change's own time step, so `uio_in` carries that transient reading for a
fraction of a ns after each output transition; no clock edge falls inside
it (an output reaches its pin within a few ns of its edge).

Alignment (see `sdf_alignment.py`)
----------------------------------
With `PE_ALIGN_*` set (the SDC period, input delay and `period - output
delay`), the bench module's `RisingEdge` / `ClockCycles` return at the SDC
drive point, so the board's `rst_n` release and its `uio_in` drive happen
`input delay` after a clk pin edge, never in the clock tree's latency, and
edge 0 is stamped at the clk pin edge itself. Every pin read in this module
is made on the pin's own change (the board is event-driven), so no sample
point is owed to the bench; what is owed and checked is that every output
transition reaches its pin before the SDC sample point (`PinDelayMonitor`,
observe point = sample point, as the 10BASE-T wrapper does). The SRAM macro
is the zero-delay FUNCTIONAL model (`flow/run-post-layout-sdf-end-to-end.sh`)
and the uio pad model is zero-delay, as for every protocol in this suite.

Unknown traffic
---------------
The bench's finding is carried as it is: a `0xC0` verdict loads nothing and
never drives a bus pin (checked here at the pins: two flash transactions,
no third), and the ground-truth unknown trace `test-noise-ind-00065` is
named CAN -- Slot 4 is read and W1 is driven -- pinned here too, not
accepted. "Unknown traffic loads nothing" is not claimed by this module.
"""

from __future__ import annotations

import os

import cocotb
from cocotb._decorators import Test, TestGenerator
from cocotb.clock import Clock
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, ReadOnly, Timer, ValueChange

import sdf_alignment  # noqa: F401  (the aligned edge waits; PE_ALIGN_* when set)
import sdf_protocol_alignment as _align
import test_firmware_end_to_end as bench
from classifier import generate
from reference_models.can_2a import CanReceiver
from reference_models.can_node import CanNode
from reference_models.waveform import Signal

PROTOCOL = "end_to_end"

#: The flash address of the slot each leg must see the chip read: the
#: pin-visible name (`firmware/flash_layout_end_to_end.json`: Slot 2 is the
#: UART peer, Slot 4 the CAN peer).
SLOT_ADDRESS = {"can": 0x001000, "uart": 0x000800}

#: The transactions before any protocol slot: the boot ROM's Slot 0 and the
#: supervisor's Slot 1.
BOOT_FLASH_TRANSACTIONS = [(0x03, 0x000000, 512), (0x03, 0x000400, 514)]

#: A routed output reaches its pin a few ns after the clk edge that launched
#: it; the pin-visible cycle figures are held to the RTL ones within this.
SPLIT_TOLERANCE_CYCLES = 0.25

#: Every read of an output pin waits this long after the change that
#: prompted it. Under SDF the `uio_out` / `uio_oe` / `uo_out` a cocotb handle
#: reads are klt's wrapper ports, which take the DUT's output INTERCONNECT
#: delay to follow the DUT: a read in the change's own time step returned
#: all zeros (observed for 100-200 ps at the typ corner), which would step
#: the flash model on a level the pin never held. At zero delay the wait is
#: a no-op (the RTL has no such window).
SETTLE_NS = 1.0

NOT_MADE = (
    "the classifier's verdict byte: it reaches the bench only through the mailbox "
    "(mbox_valid / mbox_data_0), an internal signal a flattened netlist does not have",
    "Engine 1's start edge and Engine 2's first valid fetch (PC 0)",
    "eng_run_mask and the uio_mask registers",
    "serial_loaded == 0 on the four program memories",
    "the bench's cross-check of the name and its edge against classifier.rules.classify "
    "(it needs Engine 1's start edge)",
)

REPORT = _align.install(PROTOCOL, bench, ())
if _align.ALIGNMENT is not None:
    # The report's observe point is where this bench's partners read: the
    # SDC sample point; `install` names the other benches' drive-minus-1 ns.
    REPORT.doc["alignment_ps"]["observe_offset"] = _align.ALIGNMENT[2]
    bench.RisingEdge = sdf_alignment.aligned_rising_edge
    bench.ClockCycles = sdf_alignment.aligned_clock_cycles

#: ns the bench module's edge waits return after the clk pin edge.
DRIVE_NS = 0.0 if _align.ALIGNMENT is None else _align.ALIGNMENT[1] / 1000
REPORT.write()   # every run leaves a report, aligned or not
if _align.ALIGNMENT is not None and _align.ALIGNMENT[0] != round(bench.CLK_PERIOD_NS * 1000):
    raise RuntimeError(
        f"sdf_protocol_end_to_end: the alignment period is {_align.ALIGNMENT[0]} ps but the bench's "
        f"clock is {bench.CLK_PERIOD_NS} ns: the bench grades cycles at its own period"
    )


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, bench.CLK_PERIOD_NS, unit="ns").start())


class SettledPinMonitor(_align.PinDelayMonitor):
    """`sdf_protocol_alignment.PinDelayMonitor` reading each output only
    after `SETTLE_NS` (see there), the change's own instant kept as its
    timestamp. Two changes closer than the settle are recorded as one."""

    async def _watch(self):
        dut = self.dut
        previous = {name: str(getattr(dut, name).value) for name in _align.MONITORED_OUTPUTS}
        while True:
            await First(*(ValueChange(getattr(dut, name)) for name in _align.MONITORED_OUTPUTS))
            changed_at = round(get_sim_time("ps"))
            await Timer(SETTLE_NS, unit="ns")
            if self._stopped:
                return
            for name in _align.MONITORED_OUTPUTS:
                value = str(getattr(dut, name).value)
                if value != previous[name]:
                    previous[name] = value
                    self._record(name, changed_at, value)


def read_pins(dut) -> tuple:
    """(uio_out, uio_oe, uo_out, uio_in) as MSB-first strings, read once."""
    return tuple(str(getattr(dut, n).value) for n in ("uio_out", "uio_oe", "uo_out", "uio_in"))


def start_pin_monitor(dut):
    """Timestamp every output change against its clk pin edge until
    `file_pin_monitor`; None when unaligned (no sample point to owe)."""
    if _align.ALIGNMENT is None:
        return None
    sample = _align.ALIGNMENT[2]
    return SettledPinMonitor(dut, sample, sample).start()


def file_pin_monitor(monitor, cycles: int):
    """File a monitor's transitions into the report and return its
    violations (a monitor that saw one fails the case on them)."""
    if monitor is None:
        return []
    monitor.stop()
    REPORT.add_capture(cycles, monitor)
    return list(monitor.violations)


def _known(bits: str) -> bool:
    return all(c in "01" for c in bits)


def level_s(out_s: str, oe_s: str, pin: int, pulled_up: bool = True) -> int:
    """`bench.line_level` on the string readings of `uio_out` / `uio_oe`
    (MSB first). Raises with the readings when a driven pin is unknown."""
    if oe_s[7 - pin] == "1":
        if out_s[7 - pin] not in "01":
            raise AssertionError(f"uio_out[{pin}] is {out_s[7 - pin]!r} while driven: uio_out={out_s} uio_oe={oe_s}")
        return int(out_s[7 - pin])
    if oe_s[7 - pin] != "0":
        raise AssertionError(f"uio_oe[{pin}] is {oe_s[7 - pin]!r}: uio_out={out_s} uio_oe={oe_s}")
    return 1 if pulled_up else 0


class PinBoard(bench.Board):
    """The bench's `Board` with every internal-signal read taken out.

    `power_up` is the bench's own sequence (reset held for ten cycles, pads
    and the bus started, `rst_n` released, edge 0 the mode-sampling edge),
    with edge 0 stamped at the clk pin edge. The board loop steps the flash,
    the node and the bus on every change of `uio_out` / `uio_oe` / `uo_out`
    exactly as the bench's. The bench's forced-drive faults are not applied
    here: they force the internal `uio_dir`, and forcing `uio_oe` at the pin
    instead, under the monitor's value-change callback, crashes Icarus 13.0
    (vvp -11, observed); that control stays the RTL bench's.
    """

    def __init__(self, dut, flash_bytes: bytes, node: CanNode | None = None):
        super().__init__(dut, flash_bytes, node)
        self.t_rst_high_ns = 0.0   # absolute: when rst_n was released
        self.driven_events = 0     # events with a bus-row pin driven
        #: the first reading with an unknown (x/z) output pin after reset,
        #: with what the inputs and the previous events were
        self.unknown_sample = None

    async def power_up(self, fault: str | None = None) -> None:
        if fault is not None:
            raise RuntimeError(
                "sdf_protocol_end_to_end: the forced-drive faults need the bench's internal "
                "uio_dir; at the pins, forcing uio_oe under a value-change callback crashes "
                "Icarus 13.0 (vvp -11). Use bench.Board on the RTL for that control."
            )
        dut = self.dut
        await Timer(1, unit="ns")
        dut.ena.value = 1
        dut.ui_in.value = bench.STRAP_SPI_UI_IN
        dut.rst_n.value = 0
        await ReadOnly()
        self.enables.append((float(get_sim_time("ns")), str(dut.uio_oe.value)))
        self._monitors = [cocotb.start_soon(self._watch_enables())]
        await bench.ClockCycles(dut.clk, 5)
        await bench.ClockCycles(dut.clk, 5)
        self.pads.start()
        self.pads.drive(bench.RX_BIT, 1)
        await bench.RisingEdge(dut.clk)
        dut.rst_n.value = 1
        self.t_rst_high_ns = float(get_sim_time("ns"))
        await bench.RisingEdge(dut.clk)  # edge 0: mode-sampling edge
        await ReadOnly()
        # The bench's edge wait returns at the drive point; edge 0 is the edge.
        self.t_edge0_ns = float(get_sim_time("ns")) - DRIVE_NS
        await Timer(1, unit="ns")
        self._task = cocotb.start_soon(self._run())
        self._monitors.append(cocotb.start_soon(self._watch_fetch()))

    async def _watch_fetch(self) -> None:
        """The bench stamps Engine 2's first fetch here; a pin has no such
        edge, so nothing is watched (the task lives until `abort`)."""
        await self._stop.wait()

    def chip_txd(self) -> int:
        """W1 as the chip drives it (recessive when it does not; an unknown
        pin reads recessive here and fails the case at the end)."""
        out_s, oe_s, _, _ = read_pins(self.dut)
        try:
            return level_s(out_s, oe_s, bench.TX_BIT)
        except AssertionError:
            return 1

    def chip_wire(self, from_edge: int | None = None) -> tuple[Signal, float]:
        """`bench.Board.chip_wire` on the string readings (`uio_out_s` /
        `uio_oe_s`): the level the chip drove on W1 over time, from the
        first recorded event (or from `from_edge`)."""
        sig = None
        for ev in self.events:
            if from_edge is not None and ev["edge"] < from_edge:
                continue
            lvl = level_s(ev["uio_out_s"], ev["uio_oe_s"], bench.TX_BIT)
            if sig is None:
                sig = Signal(lvl, name="chip-W1")
            else:
                sig.add(ev["t_ns"], lvl)
        assert sig is not None, "no events recorded on the chip's W1"
        return sig, self.t_end_ns

    async def _watch_enables(self) -> None:
        while True:
            await ValueChange(self.dut.uio_oe)
            changed_at = float(get_sim_time("ns"))
            await Timer(SETTLE_NS, unit="ns")
            self.enables.append((changed_at, str(self.dut.uio_oe.value)))

    def bus_drives(self, until_ns: float | None = None) -> list[tuple[float, str]]:
        """Monitored `uio_oe` values with a bus-row pin driven (`1` in
        `uio_oe[7:4]`), from the assertion of reset up to `until_ns`."""
        return [(t, v) for t, v in self.enables
                if (until_ns is None or t < until_ns) and "1" in v[:4]]

    def row_unknown(self, until_ns: float | None = None) -> list[tuple[float, str]]:
        """Monitored `uio_oe` values with an unknown bus-row output enable.
        Before `rst_n` rises the routed flops may still be unknown (the reset
        tree takes time); after it, that is a finding."""
        return [(t, v) for t, v in self.enables
                if (until_ns is None or t < until_ns) and "x" in v[:4]]

    def assert_bus_undriven(self, until_ns: float | None = None) -> None:
        assert self.enables, "the enables were never monitored"
        bad = self.bus_drives(until_ns)
        assert not bad, f"bus pin driven (time ns, uio_oe): {bad[:5]}"
        late = self.row_unknown(until_ns)
        late = [(t, v) for t, v in late if t > self.t_rst_high_ns]
        assert not late, f"uio_oe[7:4] unknown after rst_n rose (time ns, uio_oe): {late[:5]}"

    def _on_change(self, t_ns: float) -> int | None:
        """Record and step on the outputs as read `SETTLE_NS` after they
        changed at `t_ns`."""
        dut = self.dut
        out_s, oe_s, uo_s, in_s = read_pins(dut)
        self.events.append({"t_ns": t_ns, "edge": self.edge_of(t_ns), "uio_out_s": out_s,
                            "uio_oe_s": oe_s, "uo_out_s": uo_s})
        if not (_known(out_s) and _known(oe_s) and _known(uo_s)):
            if self.unknown_sample is None:
                self.unknown_sample = {"t_ns": t_ns, "edge": self.edge_of(t_ns), "uio_out": out_s,
                                       "uio_oe": oe_s, "uo_out": uo_s, "uio_in": in_s,
                                       "previous_events": self.events[-5:-1],
                                       "flash_bits": self.flash.transactions[-1]["bits"]
                                       if self.flash.transactions else None}
                dut._log.warning("E2E first unknown on the outputs: %s", self.unknown_sample)
            self._mark("first_unknown", t_ns)
            return None     # nothing can be stepped on an unknown pin
        out_v, oe_v = int(out_s, 2), int(oe_s, 2)
        self.events[-1].update(uio_out=out_v, uio_oe=oe_v, uo_out=int(uo_s, 2))
        if oe_v & bench.PEER_DRIVE_MASK:
            self.driven_events += 1
            self._mark("first_tx_drive", t_ns)
            if not (out_v & bench.PEER_DRIVE_MASK):
                self._mark("first_dominant", t_ns)
        self.flash.step(t_ns, level_s(out_s, oe_s, bench.CS0),
                        level_s(out_s, oe_s, bench.SCK, False),
                        level_s(out_s, oe_s, bench.MOSI, False))
        return self.flash.miso(t_ns + bench.CLK_PERIOD_NS)

    async def _run(self) -> None:
        dut = self.dut
        while True:
            waiters = [ValueChange(dut.uio_out), ValueChange(dut.uio_oe), ValueChange(dut.uo_out),
                       self._stop.wait()]
            ev = self.node.pop_event() if self.node is not None else None
            if ev is not None:
                now_ps = round(float(get_sim_time("ps")))
                waiters.append(Timer(max(round(ev[1] * 1000) - now_ps, 1), unit="ps"))
            trig = await First(*waiters)
            if self._stop.is_set():
                return
            if isinstance(trig, Timer):
                if ev is None or round(float(get_sim_time("ps"))) < round(ev[1] * 1000):
                    continue
                kind, t_ns, _value = ev
                if kind == "start":
                    self.node.fire("start", None)
                else:
                    self.node.fire("sample", self._bus)
                self._drive_bus(t_ns)
                continue
            changed_at = float(get_sim_time("ns"))
            await Timer(SETTLE_NS, unit="ns")
            pending = self._on_change(changed_at)
            if pending is None:
                self.pads.release(bench.MISO)
            else:
                self.pads.drive(bench.MISO, pending)
            self._drive_bus(float(get_sim_time("ns")))


def addressed(board: PinBoard) -> list:
    """The flash transactions whose 24-bit address is on the wire."""
    return [tx for tx in board.flash.transactions if tx["address"] is not None]


def slot_transaction(board: PinBoard, address: int):
    for tx in board.flash.transactions:
        if tx["address"] == address:
            return tx
    return None


async def await_slot(board: PinBoard, address: int, what: str, max_cycles: int):
    """Wait for the chip's third flash transaction and require it to read
    `address`: the pin-visible name."""
    await board.run_until(lambda: len(addressed(board)) >= 3, max_cycles)
    tx = slot_transaction(board, address)
    read = [f"0x{t['address']:06x}" for t in addressed(board)]
    assert tx is not None, f"the chip read {read}, not slot address 0x{address:06x} ({what})"
    return tx


def cycles(board: PinBoard, a_ns: float, b_ns: float) -> float:
    return (b_ns - a_ns) / bench.CLK_PERIOD_NS


def case_doc(board: PinBoard, case: str, node: CanNode | None = None) -> dict:
    """What the pins showed in one case, filed under `measurements`."""
    doc = {
        "case": case,
        "aligned": _align.ALIGNMENT is not None,
        "clock_period_ns": bench.CLK_PERIOD_NS,
        "marks_edges": dict(board.marks),
        "marks_ns_from_edge0": dict(board.mark_ns),
        "flash_transactions": [
            {"opcode": tx["opcode"], "address": tx["address"], "bytes_read": tx["bytes_read"],
             "cs_fall_edge": board.edge_of(tx["t_cs_fall"]),
             "cs_fall_ns": tx["t_cs_fall"] - board.t_edge0_ns,
             "cs_rise_edge": None if tx["t_cs_rise"] is None else board.edge_of(tx["t_cs_rise"]),
             "cs_rise_ns": None if tx["t_cs_rise"] is None else tx["t_cs_rise"] - board.t_edge0_ns}
            for tx in board.flash.transactions],
        "uio_oe_values": sorted({v for _, v in board.enables}),
        "bus_drives": board.bus_drives(),
        "row_unknown_before_reset": board.row_unknown(board.t_rst_high_ns),
        "events": len(board.events),
        "driven_events": board.driven_events,
        "uo_out_nonzero_events": sum(1 for ev in board.events if ev["uo_out"]),
        "first_unknown": board.unknown_sample,
        "flash_violations": list(board.flash.violations),
        "pad_contention": [str(c) for c in board.pads.contention],
        "not_made": list(NOT_MADE),
        "timing_cycles": {},
    }
    if node is not None:
        acked = [d for d in node.log if d.kind == "ack_ok"]
        doc["node"] = {
            "bit_ns": node.period,
            "clock_offset": bench.NODE_CLOCK_OFFSET,
            "sample_pct": node.sample_pct,
            "attempts": node.attempts,
            "acknowledged": node.acknowledged,
            "unacknowledged": node.unacknowledged,
            "tec": node.tec,
            "received": [[can_id, list(data)] for can_id, data in node.received],
            "log_kinds": sorted({d.kind for d in node.log}),
            "acknowledged_attempt": acked[0].detail["number"] if acked else None,
            "ack_sample_ns_from_edge0": None if not acked else acked[0].t_ns - board.t_edge0_ns,
        }
    return doc


def slot_timing(doc: dict, board: PinBoard, tx: dict) -> None:
    """The pin-visible split, in cycles: first edge -> the named slot's CS
    fall (identifying, naming and the supervisor's dispatch) -> its CS rise
    (the flash read) -> the peer's first drive of W1 (the CRC check, Engine 2
    starting and its first pin write) -> its first dominant level, when there
    is one."""
    ns, m = board.mark_ns, board.marks
    fall, rise = tx["t_cs_fall"] - board.t_edge0_ns, tx["t_cs_rise"] - board.t_edge0_ns
    first = ns["first_tx_drive"]
    doc["timing_cycles"] = {
        "first_edge_to_slot_cs_fall": cycles(board, ns["first_edge"], fall),
        "slot_cs_fall_edge": board.edge_of(tx["t_cs_fall"]),
        "slot_read": cycles(board, fall, rise),
        "slot_cs_rise_edge": board.edge_of(tx["t_cs_rise"]),
        "slot_cs_rise_to_first_tx_drive": cycles(board, rise, first),
        "first_tx_drive_edge": m["first_tx_drive"],
        "first_edge_to_first_tx_drive": cycles(board, ns["first_edge"], first),
    }
    if "first_dominant" in ns:
        dom = ns["first_dominant"]
        doc["timing_cycles"].update({
            "first_tx_drive_to_first_dominant": cycles(board, first, dom),
            "slot_cs_rise_to_first_dominant": cycles(board, rise, dom),
            "first_dominant_edge": m["first_dominant"],
            "first_edge_to_first_dominant": cycles(board, ns["first_edge"], dom),
        })


def assert_outputs_known(board: PinBoard) -> None:
    """No unknown (x/z) on an output pin from the release of reset on: the
    first reading, with the inputs and the events before it, is the message."""
    assert board.unknown_sample is None, (
        f"an output pin went unknown after reset (edge {board.unknown_sample['edge']}): "
        f"{board.unknown_sample}")


def check_pin_contract(board: PinBoard, monitor, load_end_ns: float, idle_high: bool) -> list:
    """From reset to the end of the named slot's read (`load_end_ns`), no bus
    pin is driven and nothing but the flash pins is; from the peer's first
    drive of W1 on, `uio_oe` is `0x00` or `0x20` (W1 at the idle mark when
    `idle_high`). Then file the monitor and return its violations."""
    assert_outputs_known(board)
    board.assert_bus_undriven(until_ns=load_end_ns)
    for ev in board.events:
        if ev["t_ns"] < load_end_ns:
            assert (ev["uio_oe"] & bench.BUS_ROW_MASK) == 0, f"bus driven before the peer ran: {ev}"
            assert (ev["uio_oe"] & ~bench.FLASH_DRIVE_MASK) == 0, f"non-flash pin driven: {ev}"
        elif ev["edge"] < board.marks["first_tx_drive"]:
            assert (ev["uio_oe"] & bench.BUS_ROW_MASK) == 0, f"bus driven before the peer ran: {ev}"
        else:
            assert ev["uio_oe"] in (0x00, bench.PEER_DRIVE_MASK), f"peer drove {ev['uio_oe']:#04x}: {ev}"
            if idle_high and (ev["uio_oe"] & bench.PEER_DRIVE_MASK):
                assert ev["uio_out"] & bench.PEER_DRIVE_MASK, f"uart_peer drove W1 low: {ev}"
    return file_pin_monitor(monitor, max(board.edge_of(float(get_sim_time("ns"))), 1))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@cocotb.test()
async def test_can_retried_frame_is_acknowledged_at_the_pins(dut):
    """The #870 checklist for CAN, at the pins: from cold power-up with only
    the flash, the chip reads Slot 4 (the CAN peer: the pin-visible name),
    reads nothing else, keeps the bus row undriven until the peer runs, and
    the node samples a dominant acknowledge for a frame it had to retry; the
    chip's reply decodes. The pin-visible split is logged."""
    start_clock(dut)
    board = PinBoard(dut, bench.build_chain_flash())
    node = CanNode(bench.NODE_BIT_NS, tec=128)   # alone on the bus for sixteen frames already
    node.queue.append((bench.NODE_CAN_ID, bytes([bench.NODE_DATA])))
    board.node = node
    async with bench.Running(board):
        monitor = start_pin_monitor(dut)
        node.start(board.t_edge0_ns + bench.NODE_START_NS)

        # Boot + classifier load (~111.3k cycles) + identification + the load.
        slot = await await_slot(board, SLOT_ADDRESS["can"], "the CAN program",
                                111_300 + 40_000 + 60_000 + 2_000)
        await board.run_until(lambda: slot["t_cs_rise"] is not None, 70_000)
        rise_ns = slot["t_cs_rise"]

        # Joining: the node's next unacknowledged attempt gets its ACK.
        await board.run_until(lambda: node.acknowledged > 0, 71 * 400 + 50_000)
        await board.run_until(lambda: len(node.received) > 0, 120 * 400)   # the reply
        await bench.ClockCycles(dut.clk, 200)

        m, ns = board.marks, board.mark_ns
        fall_edge, rise_edge = board.edge_of(slot["t_cs_fall"]), board.edge_of(rise_ns)
        # can_peer drives W1 at the recessive level as soon as it runs; its
        # first dominant level is the ACK.
        assert m["first_edge"] <= fall_edge < rise_edge <= m["first_tx_drive"] < m["first_dominant"], m

        missed = node.unacknowledged
        acked = [d for d in node.log if d.kind == "ack_ok"]
        assert len(acked) == 1 and missed >= 1, f"ack_ok={len(acked)}, ack_error={missed}"
        bad_kinds = ("bit_error", "form_error", "stuff_error", "crc_error", "overload_flag",
                     "remote_received", "unsupported_format")
        errors = [d.kind for d in node.log if d.kind in bad_kinds]
        assert not errors, f"the node saw errors on the bus: {errors}"
        assert node.tec == 127, f"TEC after one acknowledged frame: {node.tec}"
        sof_of = {d.detail["number"]: d.t_ns for d in node.log if d.kind == "attempt"}
        ok = acked[0]
        assert ok.detail["number"] == missed + 1, vars(ok)
        assert sof_of[ok.detail["number"]] > rise_ns, "an acknowledged attempt began before the load ended"
        assert_outputs_known(board)
        for ev in board.events:   # recessive until the ACK
            if ev["edge"] < m["first_dominant"] and (ev["uio_oe"] & bench.PEER_DRIVE_MASK):
                assert ev["uio_out"] & bench.PEER_DRIVE_MASK, f"W1 driven low before the ACK: {ev}"
        first_dom_ns = ns["first_dominant"] + board.t_edge0_ns   # when the level reached the pin
        assert first_dom_ns <= ok.t_ns - 0.5 * bench.NODE_BIT_NS, (
            "the chip's dominant level came too late for the node's ACK sample")
        assert node.received == [(bench.REPLY_CAN_ID, [(bench.NODE_DATA + 1) & 0xFF])], node.received
        violations = check_pin_contract(board, monitor, rise_ns, idle_high=False)
        assert not violations, f"{len(violations)} output transition(s) not before the SDC sample point: {violations[:5]}"

    board.stop()
    board.write_event_log("can")
    assert board.flash_transactions() == BOOT_FLASH_TRANSACTIONS + [
        (0x03, SLOT_ADDRESS["can"], 514)], board.flash_transactions()
    frames, fr_violations = bench.decode_chip_frames(board, rise_edge)
    assert frames and frames[0] == "ack", f"first thing the chip drove was not an ACK pulse: {frames}"
    reply = frames[1]
    assert reply.rtr == 0 and reply.can_id == bench.REPLY_CAN_ID, vars(reply)
    assert reply.data == [(bench.NODE_DATA + 1) & 0xFF] and reply.crc_ok, vars(reply)
    assert reply.ack_slot_level == 1 and len(frames) == 2, vars(reply)
    assert fr_violations == [], f"CanReceiver violations on the chip's reply: {fr_violations}"
    bus = Signal(1, name="bus-W2")
    for t_ns, lvl in board.wire:
        bus.add(t_ns, lvl)
    bus_frames = CanReceiver(bench.CAN_BIT_NS).decode(
        bus, sof_of[ok.detail["number"]] - 0.5 * bench.NODE_BIT_NS, board.t_end_ns)
    got = [(f.can_id, f.rtr, f.data, f.crc_ok, f.ack_slot_level) for f in bus_frames.frames]
    assert got == [(bench.NODE_CAN_ID, 0, [bench.NODE_DATA], True, 0),
                   (bench.REPLY_CAN_ID, 0, [(bench.NODE_DATA + 1) & 0xFF], True, 0)], got
    assert bus_frames.violations == [], f"CanReceiver violations on the bus: {bus_frames.violations}"

    doc = case_doc(board, "can", node)
    slot_timing(doc, board, slot)
    doc["chip_frames"] = ["ack", {"can_id": reply.can_id, "data": list(reply.data), "crc_ok": True,
                                 "ack_slot_level": reply.ack_slot_level}]
    REPORT.add_measurement("can", doc)
    tc = doc["timing_cycles"]
    dut._log.info(
        "E2E CAN at the pins (%s): slot 4 read CS fall edge %d, CS rise edge %d, first W1 drive edge %d, "
        "first dominant edge %d; first edge -> CS fall %.1f cycles, slot read %.1f, CS rise -> W1 drive "
        "%.1f, W1 drive -> ACK drive %.1f, first edge -> ACK drive %.1f cycles; node clock %+.1f%%; "
        "frames the node sent unacknowledged: %d (attempt %d acknowledged); uio_oe values %s",
        "routed netlist, SDF" if _align.ALIGNMENT is not None else "RTL",
        fall_edge, rise_edge, m["first_tx_drive"], m["first_dominant"], tc["first_edge_to_slot_cs_fall"],
        tc["slot_read"], tc["slot_cs_rise_to_first_tx_drive"], tc["first_tx_drive_to_first_dominant"],
        tc["first_edge_to_first_dominant"],
        bench.NODE_CLOCK_OFFSET * 100, missed, ok.detail["number"], doc["uio_oe_values"])


@cocotb.test()
async def test_uart_traffic_loads_the_uart_slot_at_the_pins(dut):
    """The #870 checklist for UART, at the pins: the same chain with UART
    traffic on W2 reads Slot 2 -- the UART peer, not the CAN peer in Slot 4
    -- and the peer then holds W1 at its idle mark. No conversation at one
    rate is claimed (`uart_peer` runs at 50 cycles per bit, the classifier's
    UART floor is 108.5)."""
    start_clock(dut)
    board = PinBoard(dut, bench.build_chain_flash())
    async with bench.Running(board):
        monitor = start_pin_monitor(dut)
        dut._log.info(f"E2E UART source: {bench.UART_BAUD} baud 8N1, bytes {bench.UART_BYTES}, "
                      f"first edge at {bench.UART_START_NS} ns")

        async def source():
            t_ps = round((board.t_edge0_ns + bench.UART_START_NS) * 1000)
            await Timer(t_ps - round(float(get_sim_time("ps"))), unit="ps")   # the start time
            level = 1
            for byte in bench.UART_BYTES:
                for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                    if bit != level:
                        level = bit
                        board.note_wire(t_ps / 1000, level)
                        board.pads.drive(bench.RX_BIT, level)
                    now_ps = round(float(get_sim_time("ps")))
                    await Timer(t_ps - now_ps + bench.UART_BIT_PS, unit="ps")
                    t_ps += bench.UART_BIT_PS

        src = cocotb.start_soon(source())
        slot = await await_slot(board, SLOT_ADDRESS["uart"], "the UART program",
                                111_300 + 400_000 + 60_000 + 2_000)
        await board.run_until(lambda: slot["t_cs_rise"] is not None, 70_000)
        rise_ns = slot["t_cs_rise"]
        await board.run_until(lambda: "first_tx_drive" in board.marks, 5_000)
        await bench.ClockCycles(dut.clk, 2_000)
        await Timer(bench.UART_BIT_NS * 12, unit="ns")     # let the burst finish
        src.kill()
        m = board.marks
        assert m["first_edge"] < board.edge_of(slot["t_cs_fall"]) < board.edge_of(rise_ns) <= m["first_tx_drive"], m
        assert "first_dominant" not in m, "uart_peer drove W1 low"
        violations = check_pin_contract(board, monitor, rise_ns, idle_high=True)
        assert not violations, f"{len(violations)} output transition(s) not before the SDC sample point: {violations[:5]}"
        assert int(dut.uio_oe.value) == bench.PEER_DRIVE_MASK, str(dut.uio_oe.value)
        assert int(dut.uio_out.value) & bench.PEER_DRIVE_MASK, "W1 is not at the idle mark"

    board.stop()
    board.write_event_log("uart")
    assert board.flash_transactions() == BOOT_FLASH_TRANSACTIONS + [
        (0x03, SLOT_ADDRESS["uart"], 514)], board.flash_transactions()
    doc = case_doc(board, "uart")
    slot_timing(doc, board, slot)
    REPORT.add_measurement("uart", doc)
    tc = doc["timing_cycles"]
    dut._log.info(
        "E2E UART at the pins (%s): slot 2 read CS fall edge %d, CS rise edge %d, first W1 drive edge %d; "
        "first edge -> CS fall %.1f cycles, slot read %.1f, CS rise -> W1 drive %.1f; uio_oe values %s",
        "routed netlist, SDF" if _align.ALIGNMENT is not None else "RTL",
        tc["slot_cs_fall_edge"], tc["slot_cs_rise_edge"], tc["first_tx_drive_edge"],
        tc["first_edge_to_slot_cs_fall"], tc["slot_read"], tc["slot_cs_rise_to_first_tx_drive"],
        doc["uio_oe_values"])


@cocotb.test()
async def test_unknown_retry_traffic_loads_nothing_at_the_pins(dut):
    """Unknown traffic, at the pins: an error-active node retrying at the
    standard's eleven-recessive-bit spacing is not named (the bench sees
    `0xC0`), and the chip reads nothing beyond Slots 0 and 1, never drives a
    bus pin and never acknowledges the node."""
    start_clock(dut)
    board = PinBoard(dut, bench.build_chain_flash())
    node = CanNode(bench.NODE_BIT_NS, tec=0)
    node.queue.append((bench.NODE_CAN_ID, bytes([bench.NODE_DATA])))
    board.node = node
    async with bench.Running(board):
        monitor = start_pin_monitor(dut)
        node.start(board.t_edge0_ns + bench.NODE_START_NS)
        # Long past where a load would have been read: eight attempts.
        await board.run_until(lambda: node.attempts >= 8, 8 * 71 * 400 + 111_300 + 10_000)
        await bench.ClockCycles(dut.clk, 100)
        assert node.acknowledged == 0 and node.unacknowledged >= node.attempts - 1 and node.attempts >= 8, (
            f"attempts={node.attempts} acked={node.acknowledged} unacked={node.unacknowledged}")
        board.assert_bus_undriven()      # from reset to the end of the run
        for ev in board.events:
            assert ev["uo_out_s"] == "00000000", ev
        assert_outputs_known(board)
        violations = file_pin_monitor(monitor, max(board.edge_of(float(get_sim_time("ns"))), 1))
        assert not violations, f"{len(violations)} output transition(s) not before the SDC sample point: {violations[:5]}"
    board.stop()
    board.write_event_log("unknown")
    read = board.flash_transactions()
    assert read == BOOT_FLASH_TRANSACTIONS, read
    doc = case_doc(board, "unknown", node)
    REPORT.add_measurement("unknown", doc)
    dut._log.info(
        "E2E UNKNOWN at the pins (%s): flash transactions %s; %d attempts, %d unacknowledged, "
        "TEC %d; uio_oe values %s on all %d monitored values from reset on",
        "routed netlist, SDF" if _align.ALIGNMENT is not None else "RTL",
        [(hex(a), n) for _, a, n in read], node.attempts, node.unacknowledged, node.tec,
        doc["uio_oe_values"], len(board.enables))


@cocotb.test()
async def test_negative_control_uart_image_in_the_can_slot_is_never_acknowledged(dut):
    """The bench can fail, at the pins: with the UART peer in Slot 4 the chip
    still reads Slot 4, and the node must never see an acknowledge -- its own
    ACK check is what the CAN case trusts."""
    start_clock(dut)
    board = PinBoard(dut, bench.build_chain_flash(can_image="uart_peer"))
    node = CanNode(bench.NODE_BIT_NS, tec=128)
    node.queue.append((bench.NODE_CAN_ID, bytes([bench.NODE_DATA])))
    board.node = node
    async with bench.Running(board):
        start_pin_monitor(dut)
        node.start(board.t_edge0_ns + bench.NODE_START_NS)
        slot = await await_slot(board, SLOT_ADDRESS["can"], "the CAN program",
                                111_300 + 40_000 + 60_000 + 2_000)
        await board.run_until(lambda: slot["t_cs_rise"] is not None, 70_000)
        n_attempts = node.attempts
        await board.run_until(lambda: node.attempts >= n_attempts + 3, 3 * 71 * 400 + 10_000)
        await bench.ClockCycles(dut.clk, 100)
    board.stop()
    assert node.acknowledged == 0, (
        f"negative control: the node was acknowledged with the UART image in the CAN slot: {node.log}")
    doc = case_doc(board, "negative_control_uart_in_can_slot", node)
    slot_timing(doc, board, slot)
    REPORT.add_measurement("negative_control_uart_in_can_slot", doc)
    dut._log.info("E2E negative control at the pins (%s): Slot 4 read with the UART image in it; "
                  "%d attempts, none acknowledged",
                  "routed netlist, SDF" if _align.ALIGNMENT is not None else "RTL", node.attempts)


@cocotb.test()
async def test_counterexample_unknown_noise_drives_w1_at_the_pins(dut):
    """A limit of the frozen classifier, pinned at the pins as the bench pins
    it: the ground-truth unknown trace `test-noise-ind-00065`, replayed on W2
    from Engine 1's RTL start edge, is named CAN -- Slot 4 is read and W1 is
    driven -- on traffic that is not CAN. "Unknown traffic loads nothing" is
    not true in general (open on #870)."""
    start_clock(dut)
    (trace,) = [t for t in generate.set_for("test") if t.trace_id == bench.NOISE_TRACE_ID]
    assert trace.label == "unknown" and len(trace.wires) == 1, (trace.label, len(trace.wires))
    board = PinBoard(dut, bench.build_chain_flash())
    async with bench.Running(board):
        start_pin_monitor(dut)

        async def source():
            base_ps = round((board.t_of_edge(bench.CLASSIFIER_LAUNCH_EDGE) - 0.5) * 1000)
            board.pads.drive(bench.RX_BIT, trace.wires[0].initial)
            for t_ns, level in trace.wires[0].edges:
                t_ps = base_ps + t_ns * 1000
                await Timer(t_ps - round(float(get_sim_time("ps"))), unit="ps")
                board.note_wire(t_ps / 1000, level)
                board.pads.drive(bench.RX_BIT, level)

        src = cocotb.start_soon(source())
        slot = await await_slot(board, SLOT_ADDRESS["can"], "nothing: the trace is not CAN",
                                111_300 + 40_000 + 60_000 + 2_000)
        await board.run_until(lambda: slot["t_cs_rise"] is not None, 70_000)
        await bench.ClockCycles(dut.clk, 2_000)
        src.kill()
        assert int(dut.uio_oe.value) == bench.PEER_DRIVE_MASK, str(dut.uio_oe.value)
        assert board.bus_drives(), "the counterexample no longer drives the bus"
    board.stop()
    board.write_event_log("noise")
    read = board.flash_transactions()
    assert read == BOOT_FLASH_TRANSACTIONS + [(0x03, SLOT_ADDRESS["can"], 514)], read
    doc = case_doc(board, "counterexample_noise", None)
    slot_timing(doc, board, slot)
    doc["trace"] = {"trace_id": trace.trace_id, "label": trace.label}
    REPORT.add_measurement("counterexample_noise", doc)
    dut._log.info("E2E COUNTEREXAMPLE at the pins (%s) %s (ground truth unknown): Slot 4 read "
                  "(CS fall edge %d), uio_oe = %s",
                  "routed netlist, SDF" if _align.ALIGNMENT is not None else "RTL", trace.trace_id,
                  doc["flash_transactions"][2]["cs_fall_edge"], format(int(dut.uio_oe.value), "08b"))


@cocotb.test()
async def test_negative_control_an_early_bus_drive_is_caught(dut):
    """The bench's own control, unchanged: `uio_dir[5]` forced high just
    after the reset assertion, for a clock period during reset, and from the
    release to the next rising edge each make the undriven-pins check fail.
    RTL only: it needs the internal `uio_dir` (a flattened netlist has no
    such signal, and forcing the `uio_oe` pin instead crashes Icarus 13.0
    under the monitor's callback), so the routed runs do not select it."""
    start_clock(dut)
    for fault in ("at_assertion", "during_reset", "after_release"):
        board = bench.Board(dut, bench.build_chain_flash())
        try:
            await board.power_up(fault=fault)
            await bench.ClockCycles(dut.clk, 20)
        finally:
            board.abort()
        bad = board.bus_drives()
        assert bad, f"{fault}: the forced drive went unseen: {board.enables}"
        if fault == "at_assertion":
            assert bad == [(board.enables[0][0] + 0.25, "00100000")], bad
        try:
            board.assert_bus_undriven()
        except AssertionError as exc:
            dut._log.info(f"E2E negative control ({fault}): caught: {exc}")
        else:
            raise AssertionError(f"{fault}: assert_bus_undriven passed with a driven bus pin")
    REPORT.add_measurement("negative_control_early_drive", {"faults": list(
        ("at_assertion", "during_reset", "after_release")), "each_caught": True})


# The bench's image check is RTL-independent: the committed layout builds
# with `mkflash` and every slot the chain reads holds a sound image. The
# bench's own test object is registered here unchanged (it keeps
# module="test_firmware_end_to_end").
_IMAGES_TEST = "test_images_and_chain_flash"
_obj = getattr(bench, _IMAGES_TEST)
if not isinstance(_obj, (Test, TestGenerator)):
    raise RuntimeError(f"sdf_protocol_end_to_end: {_IMAGES_TEST} is not a cocotb test in the bench")
globals()[_IMAGES_TEST] = _obj
del _obj
