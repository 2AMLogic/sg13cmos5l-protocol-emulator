"""External pin stimulus and offline decoding for the compiled EP0 host."""
from __future__ import annotations

import asyncio
from bisect import bisect_left, bisect_right
from dataclasses import replace
from enum import IntEnum
import json
from pathlib import Path

import test_usb_ls_device as device


class Command(IntEnum):
    """Opcodes read by the Verilog pin host in usb_ls_device_command_host.v."""

    DONE = 0
    DELAY = 1
    LOAD = 2
    CHECK_UO = 3
    ATTACH = 4
    DRIVE = 5
    RELEASE = 6
    HOST_J = 7
    REPLY = 8
    QUIET = 9
    END_QUIET = 10
    RESET_START = 11
    RECOVERED = 12
    CONFIG = 13


class CommandHost:
    """Use the cocotb host's standard requests, with HDL driving the wire."""

    setup = device.Host.setup
    out_status = device.Host.out_status
    read_descriptor = device.Host.read_descriptor
    configure_with_ack_retry = device.Host.configure_with_ack_retry

    def __init__(self):
        self.commands = []
        self.expected = {}
        self.packet_number = 0
        self.host_bit = device.BIT
        self.jitter = 0
        self.eop_ns = 2 * self.host_bit

    def emit(self, op, a=0, b=0):
        self.commands.append(f"{int(op)} {a} {b}\n")

    def delay(self, ns):
        self.emit(Command.DELAY, round(ns * 1000))

    def load(self):
        banks = {i: device.parse_hex_image(path.with_suffix(".hex"))
                 for i, path in enumerate(device.PROGRAMS)}
        checks = {}
        cursor = device.loadseq.RESET_CLOCKS + 1
        for bank, words in banks.items():
            cursor += 16 * len(words)
            image = b"".join(w.to_bytes(2, "big") for w in words)
            checks[cursor - 1] = bank, device.loadseq.crc16_xmodem(image)
        elapsed = 0
        for i, (ui, uio, rst, ena) in enumerate(device.loadseq.generate_multibank_steps(banks)):
            other = ena << 9 | rst << 8 | uio
            self.emit(Command.LOAD, ui, other)
            edge_ps = 1 + i * 20000
            observe = edge_ps + device.LOAD_DRIVE_NS * 1000
            self.emit(Command.DELAY, observe - elapsed)
            elapsed = observe
            if i in checks:
                bank, crc = checks[i]
                self.emit(Command.LOAD, 128 | bank << 2, other)
                self.delay(device.CRC_LOW_NS - device.LOAD_DRIVE_NS)
                self.emit(Command.CHECK_UO, crc & 255)
                self.emit(Command.LOAD, 130 | bank << 2, other)
                self.delay(device.CRC_HIGH_NS - device.CRC_LOW_NS)
                self.emit(Command.CHECK_UO, crc >> 8)
                elapsed = edge_ps + device.CRC_HIGH_NS * 1000
        self.emit(Command.ATTACH)

    async def send(self, packet, *, idle_bits=2):
        self.packet_number += 1
        frame = replace(packet, eop_se0_ns=self.eop_ns)
        waveform = device.usb.render_ls_host_waveform(
            [frame], bit_period_ns=self.host_bit, edge_jitter_ns=self.jitter,
            jitter_seed=self.packet_number, idle_bits=idle_bits, t0_ns=(7 * self.packet_number) % 20)
        previous = 0
        for offset, dp, dm in waveform.levels[1:]:
            now = round(offset * 1000)
            self.emit(Command.DELAY, now - previous)
            self.emit(Command.DRIVE, dp | dm << 1)
            previous = now
        self.emit(Command.HOST_J, self.packet_number)
        self.delay(self.host_bit)
        self.emit(Command.RELEASE)

    async def exchange(self, packet, pid, payload=None):
        await self.send(packet)
        self.expected[self.packet_number] = dict(
            pid=pid, payload=payload.hex() if payload is not None else None,
            host_bit_ns=self.host_bit, host_eop_ns=self.eop_ns)
        self.emit(Command.REPLY, self.packet_number)
        self.delay(5)

    async def silence(self):
        self.emit(Command.QUIET)
        self.delay(7 * self.host_bit)
        self.emit(Command.END_QUIET)

    async def check_configuration(self, value):
        self.emit(Command.CONFIG, value)

    def reset(self, configured):
        self.emit(Command.RESET_START, int(configured))
        self.emit(Command.DRIVE, 0)
        self.delay(10e6)
        self.emit(Command.RELEASE)
        self.delay(10e6)
        self.emit(Command.RECOVERED)

    async def scenario(self):
        self.load()
        self.delay(500)
        self.reset(False)
        self.emit(Command.CONFIG, 0)
        await self.read_descriptor(0, 1, 18, retry=True, retry_status=True)
        await self.read_descriptor(0, 1, 0)
        address = 37
        await self.setup(0, 0, 5, address, 0)
        await self.exchange(device.token(9, 0), 11, b"")
        await self.send(device.token(9, address))
        await self.silence()
        await self.exchange(device.token(9, 0), 11, b"")
        await self.send(device.handshake(2))
        await self.setup(0, 128, 6, 0x100, 8, respond=False)
        self.host_bit, self.jitter, self.eop_ns = device.BIT / 1.015, 71, 670
        await self.read_descriptor(address, 2, 255)
        self.host_bit = device.BIT / 0.985
        await self.read_descriptor(address, 1, 5)
        await self.setup(address, 0, 9, 1, 0, corrupt=True, respond=False)
        self.emit(Command.CONFIG, 0)
        await self.configure_with_ack_retry(address)
        self.emit(Command.DRIVE, 0)
        self.delay(2 * self.host_bit)
        self.emit(Command.RELEASE)
        self.delay(3 * self.host_bit)
        self.emit(Command.CONFIG, 1)
        await self.read_descriptor(address, 2, 9)
        self.reset(True)
        await self.send(device.token(9, address))
        await self.silence()
        await self.read_descriptor(0, 1, 8)
        self.emit(Command.CONFIG, 0)
        self.emit(Command.DONE)


def write_commands(folder: Path):
    host = CommandHost()
    asyncio.run(host.scenario())
    (folder / "commands.txt").write_text("".join(host.commands))
    (folder / "expected.json").write_text(json.dumps(host.expected, indent=2) + "\n")


def grade_reply(number, expected, host_j, release, transitions, change_times, enables):
    """Pin times in the trace are integer ps. The independent USB model uses ns."""
    left = bisect_left(change_times, host_j)
    right = bisect_right(change_times, release)
    packet = transitions[left:right]
    assert packet[0] == (host_j, 0, 1) and transitions[left - 1][1:] == (0, 0)
    epoch = [(t, oe) for t, oe in enables if host_j < t <= release]
    assert epoch and epoch[-1] == (release, 0)
    assert all(oe for _, oe in epoch[:-1]), f"interrupted reply to packet {number}"
    pair = [t for t, oe in epoch if oe == 3]
    assert len(pair) == 1 and pair[0] - epoch[0][0] < 4000
    if epoch[-2][1] != 3:
        assert release - epoch[-2][0] < 4000
    first_k = next(t for t, dp, dm in packet if (dp, dm) == (1, 0))
    dt, floor, ceiling = device.turnaround(host_j / 1000, first_k / 1000, expected["host_bit_ns"])
    samples = [(host_j / 1000, 0, 1)]
    for sample in range(host_j // 20000 * 20000 + 16000, release + 1, 20000):
        if sample > host_j:
            _, dp, dm = transitions[bisect_right(change_times, sample) - 1]
            samples.append((sample / 1000, dp, dm))
    decoder = device.usb.UsbLsReceiver(nominal_bit_period=device.BIT)
    decoded = decoder.decode(samples, t_end=release / 1000 + device.BIT)
    assert not decoded.violations and len(decoded.packets) == 1, (number, decoded.violations)
    reply = decoded.packets[0]
    data = reply.data.hex() if reply.data is not None else None
    assert (reply.pid, data) == (device.usb.make_pid(expected["pid"]), expected["payload"])
    assert data is None or reply.crc_ok
    final_j = next(t for t, dp, dm in reversed(packet) if (dp, dm) == (0, 1))
    assert abs(release - final_j - 660000) < 4000, f"wrong EOP J drive on packet {number}"
    return len(epoch), dict(
        packet=number, pid=reply.pid_name, data=data, stuffed_bits=len(reply.stuffed_bit_indices),
        host_bit_ns=expected["host_bit_ns"], host_eop_ns=expected["host_eop_ns"],
        host_j_ns=host_j / 1000, first_k_ns=first_k / 1000, drive_ns=epoch[0][0] / 1000,
        release_ns=release / 1000, turnaround_ns=dt, floor_margin_ns=floor, ceiling_margin_ns=ceiling)


def grade_trace(text, expected):
    states = {}
    host_j = {}
    releases = {}
    resets = []
    recovered = []
    for line in text.splitlines():
        event, timestamp, *args = line.split()
        t = int(timestamp)
        if event == "P":
            dp, dm, oe, config, host = (int(v, 2) for v in args)
            assert not (oe and host) and oe & ~3 == 0, f"ownership at {t} ps"
            states[t] = dp, dm, oe, config
        elif event == "J":
            host_j[int(args[0])] = t
        elif event == "R":
            releases[int(args[0])] = t
        elif event == "S":
            resets.append(t)
        elif event == "E":
            recovered.append(t)
        else:
            raise ValueError(f"unknown pin trace event {event}")
    assert expected and set(releases) == set(map(int, expected))
    assert len(resets) == len(recovered) == 2
    assert all(end - start == 20_000_000_000 for start, end in zip(resets, recovered))

    transitions, enables, configuration = [], [], []
    for t in sorted(states):
        dp, dm, oe, uo = states[t]
        # The loader reads the bank CRC on all eight outputs. Its mux can
        # still be settling at attach. CONFIGURED is bit zero throughout
        # the USB phase, including the 500 ns before the host starts reset.
        config = uo & 1
        if t >= resets[0]:
            assert uo == config, f"unexpected dedicated output at {t} ps"
        if not transitions or transitions[-1][1:] != (dp, dm):
            transitions.append((t, dp, dm))
        if not enables or enables[-1][1] != oe:
            enables.append((t, oe))
        if not configuration or configuration[-1][1] != config:
            configuration.append((t, config))
    change_times = [t for t, _, _ in transitions]
    graded = 0
    replies = []
    for number, release in releases.items():
        edges, reply = grade_reply(number, expected[str(number)], host_j[number], release,
                                   transitions, change_times, enables)
        graded += edges
        replies.append(reply)
    assert enables[0][1] == 0 and graded == len(enables) - 1, "ungraded device drive"
    assert [value for _, value in configuration] == [0, 1, 0]
    threshold = next(t for t, value in configuration if t > resets[-1] and value == 0) - resets[-1]
    assert 2e9 <= threshold <= 8e9, "sampled reset threshold"
    return dict(replies=replies, host_reset_ms=10, host_recovery_ms=10,
                reset_threshold_ns=threshold / 1000, enable_events=graded, contention=0)
