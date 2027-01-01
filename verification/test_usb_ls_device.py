"""External-pin EP0 host for the RTL, routed gate and routed SDF legs of #914."""
from __future__ import annotations

import bisect
import json
import os
import struct
import sys
from dataclasses import replace
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "firmware/tools"))

import asm
import loadseq
from firmware_artifacts import parse_hex_image
from reference_models import usb_ls as usb
from uio_pads import UioPads

PROGRAMS = [
    HERE / "cocotb/usb_ls_device/ep0_control",
    HERE / "cocotb/usb_ls_rx/usb_ls_rx_e1_line",
    HERE / "cocotb/usb_ls_device/ep2_bytes",
    HERE / "cocotb/usb_ls_device/ep3_packets",
]
DP, DM = 0, 1
PAIR = (1 << DP) | (1 << DM)

# Sample the program CRC within the same 20 ns load cycle as its last
# shift. The low byte is already selected. The S.6 slow corner needs
# 7.222 ns for the CRC, 5.330 ns for the byte mux and 6.843 ns for setup
# on the next shift. Share the sample times with the HDL command host.
LOAD_DRIVE_NS = 4
CRC_LOW_NS = 7.5
CRC_HIGH_NS = 13
BIT = usb.LS_BIT_PERIOD_NS
# Independent expectations in USB byte order, including the interface descriptor.
DEVICE = bytes.fromhex("12 01 00 02 00 00 00 08 09 12 01 00 00 01 00 00 00 01")
CONFIG = bytes.fromhex("09 02 12 00 01 01 00 80 19 09 04 00 00 00 FF 00 00 00")


def ns():
    return float(get_sim_time("ns"))


async def delay(duration_ns):
    await Timer(round(duration_ns * 1000), unit="ps")


def turnaround(t_host_j, t_first_k, host_bit):
    dt = t_first_k - t_host_j
    # Meet the floor for the longer clock and the ceiling for the shorter.
    low, high = 2 * max(BIT, host_bit), 6.5 * min(BIT, host_bit)
    assert dt >= low, f"early first K: {dt:.3f} ns < {low:.3f} ns"
    assert dt <= high, f"late first K: {dt:.3f} ns > {high:.3f} ns"
    return dt, dt - low, high - dt


def token(kind, address, endpoint=0):
    return usb.LsHostPacket(usb.encode_token_bits(usb.make_pid(kind), address, endpoint))


def data(kind, payload):
    return usb.LsHostPacket(usb.encode_data_bits(usb.make_pid(kind), payload))


def handshake(kind):
    bits = [(byte >> i) & 1 for byte in (0x80, usb.make_pid(kind)) for i in range(8)]
    return usb.LsHostPacket(bits)


async def load(dut):
    banks = {i: parse_hex_image(p.with_suffix(".hex")) for i, p in enumerate(PROGRAMS)}
    crc_at = {}
    cursor = loadseq.RESET_CLOCKS + 1
    for bank, words in banks.items():
        cursor += 16 * len(words)
        crc_at[cursor - 1] = bank, loadseq.crc16_xmodem(
            b"".join(w.to_bytes(2, "big") for w in words))
    for i, (ui, uio, rst, ena) in enumerate(loadseq.generate_multibank_steps(banks)):
        dut.ui_in.value, dut.uio_in.value = ui, uio
        dut.rst_n.value, dut.ena.value = rst, ena
        await RisingEdge(dut.clk)
        await delay(LOAD_DRIVE_NS)
        if i in crc_at:
            bank, expected = crc_at[i]
            select = 0x80 | (bank << 2)
            dut.ui_in.value = select
            await delay(CRC_LOW_NS - LOAD_DRIVE_NS)
            low = int(dut.uo_out.value)
            dut.ui_in.value = select | 2
            await delay(CRC_HIGH_NS - CRC_LOW_NS)
            assert (int(dut.uo_out.value) << 8 | low) == expected, f"bank {bank} PM_CRC"


class Host:
    def __init__(self, dut):
        self.dut = dut
        self.pads = UioPads(dut, pulls={DP: "down", DM: "up"},
                            tie={i: 0 for i in range(2, 8)}).start()
        self.oe_events = []
        self.replies = []
        self.packet_number = 0
        self.host_bit = BIT
        self.jitter = 0.0
        self.eop_ns = 2 * BIT
        self.watcher = cocotb.start_soon(self.watch_oe())

    def drive(self, dp, dm):
        assert int(self.dut.uio_oe.value) == 0, "device drive overlaps host"
        self.pads.drive(DP, dp)
        self.pads.drive(DM, dm)

    def release(self):
        self.pads.release(DP)
        self.pads.release(DM)

    async def watch_oe(self):
        while True:
            await ValueChange(self.dut.uio_oe)
            await ReadOnly()
            oe = int(self.dut.uio_oe.value)
            assert oe & ~PAIR == 0, f"unexpected output enable {oe:#x}"
            if oe:
                assert self.pads.ext[DP] is None and self.pads.ext[DM] is None, (
                    f"device drive overlaps host at {ns()} ns")
            self.oe_events.append((ns(), oe))

    async def send(self, pkt, *, idle_bits=2):
        """Drive actual host transitions, keep EOP J driven for one host bit."""
        self.packet_number += 1
        pkt = replace(pkt, eop_se0_ns=self.eop_ns)
        wf = usb.render_ls_host_waveform(
            [pkt], bit_period_ns=self.host_bit, edge_jitter_ns=self.jitter,
            jitter_seed=self.packet_number, idle_bits=idle_bits, t0_ns=(7 * self.packet_number) % 20)
        origin = ns()
        for offset, dp, dm in wf.levels[1:]:
            await delay(origin + offset - ns())
            self.drive(dp, dm)
        assert wf.levels[-2][1:] == (0, 0) and wf.levels[-1][1:] == (0, 1)
        self.host_j = ns()
        # The reference is the resolved return from SE0, even on a short EOP.
        assert self.pads.transitions[DM][-1] == (self.host_j, "1")
        await delay(self.host_bit)
        self.release()

    async def silence(self):
        start = len(self.oe_events)
        await delay(7 * self.host_bit)
        assert len(self.oe_events) == start and int(self.dut.uio_oe.value) == 0, (
            "unexpected device reply")

    async def exchange(self, pkt, pid, payload=None):
        start = len(self.oe_events)
        await self.send(pkt)
        deadline = self.host_j + 8 * self.host_bit
        while not int(self.dut.uio_oe.value) and ns() < deadline - 0.001:
            await First(ValueChange(self.dut.uio_oe), Timer(round((deadline - ns()) * 1000), unit="ps"))
        assert int(self.dut.uio_oe.value), f"missing {usb.make_pid(pid):02x} reply to packet {self.packet_number}"
        deadline = ns() + 130 * BIT
        while int(self.dut.uio_oe.value) and ns() < deadline - 0.001:
            await First(ValueChange(self.dut.uio_oe), Timer(round((deadline - ns()) * 1000), unit="ps"))
        assert not int(self.dut.uio_oe.value), "reply did not release D+/D-"
        await delay(5)  # settle both pads and the enable watcher
        events = self.oe_events[start:]
        assert events and events[-1][1] == 0
        assert all(oe != 0 for _, oe in events[:-1]), "drive interrupted during reply"
        enabled = [(t, oe) for t, oe in events if oe == PAIR]
        assert len(enabled) == 1, f"pair must enable together throughout packet: {events}"
        assert enabled[0][0] - events[0][0] < 4
        if events[-2][1] != PAIR:
            assert events[-1][0] - events[-2][0] < 4
        enable, release = events[0][0], events[-1][0]
        pair_trace = self.resolved_reply(release)
        first_k = next(t for t, dp, dm in pair_trace if dp and not dm)
        dt, floor_margin, ceiling_margin = turnaround(self.host_j, first_k, self.host_bit)
        # Sample settled resolved levels 16 ns after each clock edge (SDC
        # output observation point). Preserve raw edge times for turnaround,
        # drive-release and differential crossover skew.
        samples = [(self.host_j, 0, 1)]
        t = int(self.host_j // 20) * 20 + 16
        if t <= self.host_j:
            t += 20
        pos = 0
        while t <= release:
            while pos + 1 < len(pair_trace) and pair_trace[pos + 1][0] <= t:
                pos += 1
            level = pair_trace[pos][1:]
            if level != samples[-1][1:]:
                samples.append((t, *level))
            t += 20
        decoded = usb.UsbLsReceiver(nominal_bit_period=BIT).decode(samples, t_end=release + BIT)
        assert not decoded.violations, decoded.violations
        assert len(decoded.packets) == 1, decoded.packets
        got = decoded.packets[0]
        assert got.pid == usb.make_pid(pid), f"reply PID {got.pid:02x}, expected {usb.make_pid(pid):02x}"
        assert got.data == payload and (payload is None or got.crc_ok), (got, payload)
        final_j = next(t for t, dp, dm in reversed(pair_trace) if (dp, dm) == (0, 1))
        assert abs((release - final_j) - 660) < 4, f"device EOP J drive {release-final_j:.3f} ns"
        self.pads.assert_no_contention()
        self.replies.append(dict(packet=self.packet_number, pid=got.pid_name,
                                 data=None if payload is None else got.data.hex(),
                                 stuffed_bits=len(got.stuffed_bit_indices),
                                 host_bit_ns=self.host_bit, host_eop_ns=self.eop_ns,
                                 host_j_ns=self.host_j, first_k_ns=first_k,
                                 drive_ns=enable, release_ns=release,
                                 turnaround_ns=dt, floor_margin_ns=floor_margin,
                                 ceiling_margin_ns=ceiling_margin))

    def resolved_reply(self, release):
        trace = [(self.host_j, 0, 1)]
        changes = {}
        for pin in (DP, DM):
            hist = self.pads.transitions[pin]
            pos = bisect.bisect_right(hist, (self.host_j, "z"))
            for t, value in hist[pos:]:
                if t <= release:
                    changes.setdefault(t, {})[pin] = int(value)
        dp, dm = 0, 1
        for t, change in sorted(changes.items()):
            dp, dm = change.get(DP, dp), change.get(DM, dm)
            trace.append((t, dp, dm))
        return trace

    async def setup(self, addr, bm, req, value, length, *, corrupt=False, respond=True):
        await self.send(token(0xD, addr))
        pkt = data(3, struct.pack("<BBHHH", bm, req, value, 0, length))
        if corrupt:
            bits = list(pkt.bits)
            bits[-1] ^= 1
            pkt = replace(pkt, bits=bits)
        if respond:
            await self.exchange(pkt, 2)
        else:
            await self.send(pkt)
            await self.silence()

    async def out_status(self, addr):
        await self.send(token(1, addr))
        await self.exchange(data(0xB, b""), 2)

    async def read_descriptor(self, addr, kind, length, *, retry=False, retry_status=False):
        expected = (DEVICE if kind == 1 else CONFIG)[:length]
        await self.setup(addr, 0x80, 6, kind << 8, length)
        if length == 0:  # no data stage, so status is IN
            await self.exchange(token(9, addr), 0xB, b"")
            await self.send(handshake(2))
            return
        for index in range(0, len(expected), 8):
            pid = 0xB if index % 16 == 0 else 3
            chunk = expected[index:index+8]
            await self.exchange(token(9, addr), pid, chunk)
            if retry and index == 0:  # dropped ACK must repeat data and PID
                await self.exchange(token(9, addr), pid, chunk)
            await self.send(handshake(2))
        await self.out_status(addr)
        if retry_status:  # the host missed the device's first status ACK
            await self.out_status(addr)

    async def check_configuration(self, value):
        assert int(self.dut.uo_out.value) == value, f"expected configuration {value}"

    async def configure_with_ack_retry(self, addr):
        await self.setup(addr, 0, 9, 1, 0)
        await self.exchange(token(9, addr), 0xB, b"")
        await self.check_configuration(0)
        # The device releases one J bit after its EOP. Start the isolated
        # ACK beyond the 18-bit timeout and verify that it cannot commit.
        await self.send(handshake(2), idle_bits=17.5)
        await self.silence()
        await self.check_configuration(0)
        # The transfer remains pending. A retry opens a new ACK window.
        # Start just after 16 bit times. The ACK ends after the deadline.
        await self.exchange(token(9, addr), 0xB, b"")
        await self.send(handshake(2), idle_bits=15)
        await self.silence()
        await self.check_configuration(1)

    async def reset_bus(self, configured=False):
        start = ns()
        self.dut._log.info("host asserting bus reset")
        self.drive(0, 0)
        if configured:
            await First(ValueChange(self.dut.uo_out), Timer(8, unit="ms"))
            threshold = ns() - start
            assert 2e6 <= threshold <= 8e6 and int(self.dut.uo_out.value) == 0, threshold
            self.reset_threshold_ns = threshold
        await delay(10e6 - (ns() - start))
        self.dut._log.info("host releasing bus reset")
        self.release()  # D- pullup restores J
        await delay(10e6)  # host's USB reset recovery interval


@cocotb.test()
async def test_images(dut):
    fits = (0xF0, 256, 256, 0xF4)  # first reserved RAM address per bank
    for image, limit in zip(PROGRAMS, fits):
        program = asm.assemble_file(image.with_suffix(".asm"))
        assert not asm.check_against(program, image.parent)
        assert len(program.words) <= limit


@cocotb.test()
async def test_enumeration(dut):
    Clock(dut.clk, 20, unit="ns", impl="gpi").start()
    await load(dut)
    host = Host(dut)
    await delay(500)
    await host.reset_bus()
    assert int(dut.uo_out.value) == 0
    await host.read_descriptor(0, 1, 18, retry=True, retry_status=True)
    await host.read_descriptor(0, 1, 0)

    new_addr = 37
    await host.setup(0, 0, 5, new_addr, 0)
    await host.exchange(token(9, 0), 0xB, b"")
    # No status ACK yet. An IN at the new address must do nothing, and
    # retrying IN at address zero must return the identical DATA1 ZLP.
    await host.send(token(9, new_addr))
    await host.silence()
    await host.exchange(token(9, 0), 0xB, b"")
    await host.send(handshake(2))
    await host.setup(0, 0x80, 6, 0x100, 8, respond=False)

    host.host_bit, host.jitter, host.eop_ns = BIT / 1.015, 71, 670
    await host.read_descriptor(new_addr, 2, 255)
    host.host_bit = BIT / 0.985
    await host.read_descriptor(new_addr, 1, 5)
    await host.setup(new_addr, 0, 9, 1, 0, corrupt=True, respond=False)
    assert int(dut.uo_out.value) == 0
    await host.configure_with_ack_retry(new_addr)
    host.drive(0, 0)  # bare low-speed keep-alive
    await delay(2 * host.host_bit)
    host.release()
    await delay(3 * host.host_bit)
    assert int(dut.uo_out.value) == 1
    await host.read_descriptor(new_addr, 2, 9)
    await host.reset_bus(configured=True)
    await host.send(token(9, new_addr))
    await host.silence()
    await host.read_descriptor(0, 1, 8)
    assert int(dut.uo_out.value) == 0
    assert sum(oe == 0 for _, oe in host.oe_events) == len(host.replies), (
        "every device drive epoch must belong to one graded reply")
    host.pads.assert_no_contention()

    controls = {}
    ref = host.replies[0]
    for name, offset in (("early", 1.9 * BIT), ("late", 6.6 * BIT)):
        try:
            turnaround(ref["host_j_ns"], ref["host_j_ns"] + offset, ref["host_bit_ns"])
        except AssertionError as exc:
            assert str(exc).startswith(name + " first K")
            controls[name] = str(exc)
        else:
            raise AssertionError(f"{name} timing control escaped")
    report = dict(replies=host.replies, reset_threshold_ns=host.reset_threshold_ns,
                  host_reset_ms=10, host_recovery_ms=10, timing_controls=controls,
                  enable_events=len(host.oe_events), contention=len(host.pads.contention))
    if path := os.environ.get("PE_USB_DEVICE_REPORT"):
        Path(path).write_text(json.dumps(report, indent=2) + "\n")
    host.watcher.cancel()
    host.pads.stop()
