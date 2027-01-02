"""Self-tests of the watch chain's host model (issue #886, DR 0034).

Standard library only; no simulator. `test_firmware_protocol_switch.py` holds
the firmware to this model on the RTL.

* The first post of `classify_watch.asm` is the frozen classifier's answer
  on the same edge, wherever the frozen classifier did not answer `unknown`
  out of silence (`test_posts_match_the_frozen_first_answer`).
* The judge of `supervisor_watch.asm` as DR 0034 section 2.3 states it
  (`test_judge_*`).
* `switch_measure.py`'s sets are a function of their seeds and the scorer
  reads the chain's timeline as DR 0034 section 3 reads it.
"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "firmware" / "tools"))

from classifier import answers, generate, rules, score, switch_measure, traces, watch  # noqa: E402


def uart_then_can_waveform(seed: int = 1, n_uart: int = 40, n_can: int = 40) -> traces.Waveform:
    from reference_models import can_2a, uart
    from reference_models.waveform import Signal
    import random
    rng = random.Random(seed)
    line = Signal(1)
    t = 0.0
    bit = 1e9 / 19200
    for _ in range(n_uart):
        t = uart.encode_frame(rng.randrange(256), 19200, line, t)
        t += rng.uniform(0, 2) * bit
    t += 20 * bit
    per = 8_000.0
    for _ in range(n_can):
        bits, tail = can_2a.encode_frame(rng.randrange(0x800), bytes([rng.randrange(256)]), terminal_stuff=False)
        tail = tail[:1] + [0] + tail[2:]
        for b in bits + tail + [1, 1, 1]:
            line.add(t, b)
            t += per
        t += rng.uniform(3, 20) * per
    edges = tuple((int(round(tt)), lv) for tt, lv in line.transitions)
    return traces.Waveform((traces.Wire(1, edges),), int(t + 500_000))


def drive_uart_peer(machine, levels, *, can_bus=False):
    """Drive one RXD level per clock and return the TXD edges (clock, level).
    On the CAN transceiver, RXD sees the wired AND of both transmitters.
    """
    def txd():
        return (machine.uio >> 5) & 1 if machine.uio_dir & 0x20 else 1

    changes = []
    last = txd()
    for clock, level in enumerate(levels):
        rxd = level & last if can_bus else level
        machine.step(0, rxd << 6)
        current = txd()
        if current != last:
            changes.append((clock, current))
        last = current
    return changes


def uart_request(byte):
    """One 1-Mbaud request, including idle before it and time for its reply."""
    cells = [1] * 12 + [0] + [(byte >> i) & 1 for i in range(8)] + [1] * 16
    return [level for level in cells for _ in range(50)]


class Images(unittest.TestCase):
    """The three watch images on the tree are what their sources build to, and
    the watch supervisor shares the frozen SPI data and CRC loops."""

    def test_watch_images_match_their_sources(self):
        import asm
        from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles
        root = Path(__file__).resolve().parent.parent
        build = root / "firmware" / "watch"      # outside the signed-off build/ image counts
        for name in ("classify_watch", "supervisor_watch", "uart_peer_watch"):
            src = root / "firmware" / "asm" / "watch" / f"{name}.asm"
            prog = asm.assemble_file(src)
            self.assertEqual(list(prog.words), parse_hex_image(build / f"{name}.hex"), name)
            self.assertEqual(asm.check_against(prog, build), [], name)
            cyc = (build / f"{name}.cycles.txt").read_text(encoding="utf-8")
            self.assertEqual(total_cycles(cyc), prog.total_cycles, name)
        self.assertEqual(len(parse_hex_image(build / "classify_watch.hex")), 236)
        self.assertLessEqual(len(parse_hex_image(build / "supervisor_watch.hex")), 255)
        self.assertEqual(parse_cycle_sections((build / "supervisor_watch.cycles.txt").read_text())["spi_read_bit"][2], 11)

    def test_watch_uart_peer_answers_every_byte_on_the_frozen_cycles(self):
        """DR 0034 section 7: from reset every byte is answered as
        `uart_peer.asm` answers it, on the same cycles."""
        from firmware_artifacts import parse_hex_image
        from reference_models import isa
        root = Path(__file__).resolve().parent.parent / "firmware"
        frozen = parse_hex_image(root / "build" / "uart_peer.hex")
        watched = parse_hex_image(root / "watch" / "uart_peer_watch.hex")

        for byte in range(256):
            request = uart_request(byte)
            reference = drive_uart_peer(isa.Machine(frozen), request)
            self.assertTrue(reference, f"{byte:#04x}: uart_peer did not answer")
            self.assertEqual(drive_uart_peer(isa.Machine(watched), request), reference, f"{byte:#04x}")

    def test_shipped_sender_passes_all_256_values_through_the_watch_peer(self):
        """The unchanged `uart_sender.asm` wired to the watch peer, with every
        reply intact and with the first reply to `0x80` lost."""
        for lose in (False, True):
            good, failed = sender_against_watch_peer(600_000, lose)
            self.assertGreater(good, 256, f"lose={lose}")
            self.assertEqual(failed > 0, lose, f"lose={lose}: {failed} failed exchanges")
            self.assertLessEqual(failed, 3)

    def test_watch_uart_peer_falls_silent_on_can_traffic(self):
        """On a 125 kbit/s CAN transceiver, abort the first UART start bit."""
        from firmware_artifacts import parse_hex_image
        from reference_models import can_2a, isa
        image = parse_hex_image(Path(__file__).resolve().parent.parent / "firmware/watch/uart_peer_watch.hex")
        for seed in range(20):
            rng = random.Random(seed)
            levels = [1] * 2000
            for _ in range(3):
                bits, tail = can_2a.encode_frame(rng.randrange(0x800), bytes(rng.randrange(256) for _ in range(rng.randint(0, 8))))
                for bit in bits + tail[:1] + [0] + tail[2:] + [1, 1, 1]:
                    levels += [bit] * 400
                levels += [1] * int(rng.uniform(3, 20) * 400)
            changes = drive_uart_peer(isa.Machine(image), levels, can_bus=True)
            # Two pulses a probe. Each echo in a row doubles the silence, so
            # seven probes cover the first 120 low episodes.
            self.assertEqual([value for _, value in changes], [0, 1, 0, 1] * (len(changes) // 4), f"seed {seed}")
            self.assertLessEqual(len(changes), 4 * 7, f"seed {seed}")
            for fall, rise in zip(changes[::2], changes[1::2]):
                self.assertLess(rise[0] - fall[0], 50, f"seed {seed}: completed a start bit")

    def test_watch_uart_peer_goes_quiet_only_on_its_own_echo(self):
        """RXD following every TXD edge is an echo: the first costs only its
        own reply, the next ones a doubling silence, until a long idle or a
        clean START. A collision that does not follow every edge never
        silences the peer, whichever of the four samples it reaches."""
        from firmware_artifacts import parse_hex_image
        from reference_models import isa, uart
        from reference_models.waveform import Signal
        image = parse_hex_image(Path(__file__).resolve().parent.parent / "firmware/watch/uart_peer_watch.hex")

        def replies(peer, levels):
            line = Signal(1)
            for clock, level in drive_uart_peer(peer, levels):
                line.add(clock * watch.CLK_PERIOD_NS, level)
            return [frame.data for frame in uart.UartDecoder(1_000_000).decode(line)]

        peer = isa.Machine(image)
        echoed = drive_uart_peer(peer, uart_request(0x80), can_bus=True)
        self.assertEqual([value for _, value in echoed], [0, 1, 0, 1])
        self.assertEqual(replies(peer, uart_request(0xFC)), [0xA6])   # and the strikes are cleared
        for _ in range(3):                                            # silences of 0, 1 and 3 episodes
            while not drive_uart_peer(peer, uart_request(0x80), can_bus=True):
                pass
        self.assertEqual(replies(peer, uart_request(0xFC)), [])
        self.assertEqual(drive_uart_peer(peer, [1] * 15_000), [])     # 300 us
        self.assertEqual(replies(peer, uart_request(0x80)), [0xDA])

        start = drive_uart_peer(isa.Machine(image), uart_request(0x80))[0][0]
        pulses = set()
        for begin in range(-10, 130, 7):                              # around our START
            for width in (6, 30, 60, 120):
                peer = isa.Machine(image)
                noisy = uart_request(0x80)
                noisy[start + begin:start + begin + width] = [0] * width
                for _ in range(3):
                    pulses.add(len(drive_uart_peer(peer, noisy)))
                self.assertEqual(replies(peer, uart_request(0xFC)), [0xA6], (begin, width))
        self.assertLessEqual({0, 2, 4}, pulses)   # skipped, dropped at once, dropped late

    def test_grouped_retries_after_noise_keep_uart_selected(self):
        """Sync traffic gets UART accepted first. Then disturbed requests and
        clean retries in groups of ten, at bytes whose long lows look like CAN
        bits. UART must stay selected from the first disturbance to the end.
        `ECHO` pulls W2 low twice, exactly where the peer samples its own two
        probe pulses. An image that goes quiet for 127 low episodes after the
        first echo must lose UART in the same check."""
        import asm
        src = Path(__file__).resolve().parent.parent / "firmware/asm/watch/uart_peer_watch.asm"
        text = src.read_text()
        self.assertEqual(text.count("        MOV   R0, R2\n"), 1)
        eager = asm.assemble_text(text.replace("        MOV   R0, R2\n", "        LDI   R0, 128\n"), str(src)).words
        words = asm.assemble_file(src).words
        # 9.75 us reaches the sample before START, 10.4 us the one in it
        before, during, echo = ((487, 60),), ((520, 60),), ((520, 25), (575, 25))
        for byte in (0x00, 0x80, 0xFC):
            for noise, disturbed, lost in ((before, 2, 2), (during, 2, 2), (echo, 1, 1), (echo, 2, 3), (echo, 10, 15)):
                with self.subTest(byte=byte, noise=noise, disturbed=disturbed):
                    answered, timeline = grouped_retries(words, byte, noise, disturbed)
                    self.assertGreaterEqual(answered, 80 - lost)
                    self.assertLessEqual(answered, 80 - disturbed)
                    self.assertEqual([name for _, name in timeline], ["uart"])
        answered, timeline = grouped_retries(eager, 0x00, echo, 1)
        self.assertEqual(answered, 0)
        self.assertEqual([name for _, name in timeline], ["uart", "unknown", "can"])

    def test_shipped_sender_recovers_from_a_disturbed_stop_bit(self):
        """Disturb a request and its immediate retry, not two different bytes.
        Attempt 39 is 0x80, whose 8 us low could also be a CAN bit."""
        for disturbed in ((17,), (17, 18), (39, 40)):
            with self.subTest(disturbed=disturbed):
                good, failed = sender_against_watch_peer(600_000, False, disturbed)
                self.assertEqual(failed, len(disturbed))
                self.assertGreater(good, 256)
        # Noise that matches the peer's own two probe pulses: one such reply
        # costs one exchange, two in a row cost one more.
        for disturbed, lost in (((39,), 1), ((39, 40), 3)):
            with self.subTest(echo=disturbed):
                good, failed = sender_against_watch_peer(600_000, False, disturbed, pulses=((521, 546), (576, 601)))
                self.assertEqual(failed, lost)
                self.assertGreater(good, 256)

    def test_quiet_peer_answers_again_within_128_low_episodes(self):
        """After a busy CAN bus has taken the silence to its longest, UART
        returns to the wires with no long idle and is answered again.
        Without the episode count, in a copy of the image, it never answers."""
        import asm
        from reference_models import isa
        src = Path(__file__).resolve().parent.parent / "firmware/asm/watch/uart_peer_watch.asm"
        program = asm.assemble_file(src)
        count = program.labels["busy"] + 2
        self.assertEqual(program.instructions[count].text, "BZ rearm")
        mutant = list(program.words)
        mutant[count] = mutant[count] & 0xFF00 | (count + 1)
        for words, recovers in ((program.words, True), (mutant, False)):
            peer = isa.Machine(words)
            probes = 0
            for _ in range(200):                  # silences of 0, 1, 3, ... 127 episodes
                probes += bool(drive_uart_peer(peer, uart_request(0x80), can_bus=True))
                if probes == 8 or not recovers and probes == 2:
                    break
            else:
                self.fail(f"{probes} probes")
            first = next((n for n in range(200) if drive_uart_peer(peer, uart_request(0x00))), None)
            self.assertEqual(first is not None, recovers)
            if recovers:
                self.assertTrue(100 < first <= 129, first)

    def test_steady_traffic_reaches_the_framing_check(self):
        """The steady set drives W2 and holds the other wires high, the only
        placement the supervisor's 0xB0 start-bit check can match. This second
        of 1 Mbit/s CAN does match it, and CAN stays held."""
        from classifier import switch_measure
        kind, rate, seed, index = next(j for j in switch_measure.steady_jobs() if j[:2] == ("can", 1_000_000))
        trace = switch_measure.steady_trace(kind, rate, 1, random.Random(seed), index)
        self.assertEqual([len(w.edges) > 0 for w in trace.wires], [False, False, True, False])
        self.assertEqual([w.initial for w in trace.wires], [1, 1, 1, 1])
        judge = watch.chain(trace.waveform())
        self.assertIn("contrary", [action for _, _, action in judge.log])
        self.assertEqual(switch_measure.drops(trace, watch.result(trace, judge)), (0, 0))

    def test_supervisor_stream_and_crc_check_match_the_frozen_loader(self):
        root = Path(__file__).resolve().parent.parent / "firmware" / "asm"
        def stream(path):
            src = path.read_text().split("spi_word:\n", 1)[1]
            return src.split("        ; CRC verified", 1)[0].replace("poll_new", "poll_mbox")
        self.assertEqual(stream(root / "supervisor.asm"), stream(root / "watch" / "supervisor_watch.asm"))


def grouped_retries(words, byte, noise, disturbed):
    """`(requests answered, timeline of names)`. 0x55 bytes with one idle bit
    get UART accepted, the peer starts when it would have been loaded, and 80
    requests follow, 50 us apart with 150 us more after every tenth. W2 is held
    low over each `(offset, width)` of `noise`, in clocks after the start of
    each of the first `disturbed` requests. The watch chain judges the peer's
    own pins."""
    from reference_models import isa, uart
    from reference_models.waveform import Signal

    def cells(value):
        return [b for b in [0] + [(value >> i) & 1 for i in range(8)] + [1] for _ in range(50)]

    def chain(levels, w1):
        edges = tuple((c * watch.CLK_PERIOD_NS, v) for c, v in enumerate(levels) if c and v != levels[c - 1])
        idle = traces.Wire(1, ())
        return watch.chain(traces.Waveform((idle, traces.Wire(1, w1), traces.Wire(1, edges), idle),
                                           len(levels) * watch.CLK_PERIOD_NS)).timeline

    sync = [1] * 1500 + (cells(0x55) + [1] * 50) * 60
    held = chain(sync, ())
    assert [name for _, name in held] == ["uart"], held
    loaded = (held[0][0] + watch.LOAD_NS) // watch.CLK_PERIOD_NS
    levels = sync + [1] * (max(loaded - len(sync), 0) + 1500)
    first, starts = len(levels), []
    for index in range(80):
        starts.append(len(levels))
        levels += cells(byte) + [1] * (2000 + 7500 * (index % 10 == 9))
    for start in starts[:disturbed]:
        for offset, width in noise:
            levels[start + offset:start + offset + width] = [0] * width
    changes = [(loaded + clock, level) for clock, level in drive_uart_peer(isa.Machine(words), levels[loaded:])]
    line = Signal(1)
    for clock, level in changes:
        line.add(clock * watch.CLK_PERIOD_NS, level)
    good = sum(frame.data == byte ^ 0x5A for frame in uart.UartDecoder(1_000_000).decode(line))
    assert held[0][0] < first * watch.CLK_PERIOD_NS
    # a registered output is seen by the clock edge after the one that set it
    return good, chain(levels, tuple((c * watch.CLK_PERIOD_NS + 1, v) for c, v in changes))


def sender_against_watch_peer(clocks, lose_first_0x80_reply, disturbed=(), *, peer_words=None,
                              pulses=((488, 548),)):
    """`(good, failed)` exchanges of `uart_sender.asm` against the watch peer."""
    from firmware_artifacts import parse_hex_image
    from reference_models import isa
    root = Path(__file__).resolve().parent.parent / "firmware"
    sender = isa.Machine(parse_hex_image(root / "build" / "uart_sender.hex"))
    if peer_words is None:
        peer_words = parse_hex_image(root / "watch" / "uart_peer_watch.hex")
    peer = isa.Machine(peer_words)
    txd = lambda m: (m.uio >> 5) & 1 if m.uio_dir & 0x20 else 1
    good = failed = status = starts = mute_until = 0
    last_reply, frame_end = 1, 0
    last_request, request_end, requests, noise = 1, 0, 0, ()
    for clock in range(clocks):
        to_peer, reply = txd(sender), txd(peer)
        if last_reply and not reply and clock >= frame_end:
            frame_end = clock + 500
            starts += 1                         # reply n answers value 0x5A + n - 1
            if lose_first_0x80_reply and starts == 0x80 - 0x5A + 1:
                mute_until = frame_end
        last_reply = reply
        if last_request and not to_peer and clock >= request_end:
            request_end = clock + 500
            requests += 1                       # count attempts, including retries
            if requests in disturbed:
                noise = [range(clock + a, clock + b) for a, b in pulses]
        last_request = to_peer
        sender.step(0, (1 if clock < mute_until else reply) << 6)
        peer.step(0, (0 if any(clock in span for span in noise) else to_peer) << 6)
        if sender.uo != status:
            status = sender.uo
            good += bool(status & 2)
            failed += bool(status & 1)
    return good, failed


def supervisor_on_the_model():
    from firmware_artifacts import parse_hex_image
    from reference_models import isa
    image = Path(__file__).resolve().parent.parent / "firmware" / "watch" / "supervisor_watch.hex"
    emu = isa.MultiEngineEmulator({0: parse_hex_image(image)})
    for _ in range(60_000):                     # the Slot-1 bootstrap fails (no flash): poll_mbox
        emu.step(0x20, 0x20)
    return emu


def run_supervisor(wf, sent):
    """Step the assembled Engine 0 against real slot bytes and scheduled posts."""
    from firmware_artifacts import parse_hex_image
    from reference_models import isa
    from reference_models.spi_flash import SpiFlashModel
    import mkflash

    root = Path(__file__).resolve().parent.parent / "firmware"
    image = parse_hex_image(root / "watch/supervisor_watch.hex")
    flash = SpiFlashModel(mkflash.build_layout(root / "flash_layout_watch.json")[0])
    machine = isa.Machine(image)
    writes = dict(sent)
    start = None
    reads, events = [], []
    while start is None or (machine.edge - start) * watch.CLK_PERIOD_NS < wf.duration_ns:
        assert machine.edge < wf.duration_ns // watch.CLK_PERIOD_NS + 60_000, "classifier failed to boot"
        t = (machine.edge + 1) * watch.CLK_PERIOD_NS
        bus_t = (machine.edge + 1 - start) * watch.CLK_PERIOD_NS if start is not None else 0
        pins = answers.pack_uio_in(w.level_at(bus_t) for w in wf.wires) | ((flash.miso(t) or 0) << 2)
        before, valid = machine.uo, machine.mbox_valid
        machine.step(0, pins)
        out = machine.uio & machine.uio_dir
        cs = out & 1 if machine.uio_dir & 1 else 1
        flash.step(t, cs, (out >> 3) & 1, (out >> 1) & 1)
        if start is None and machine.eng_run_mask & 2:
            start = machine.edge
        if start is None:
            continue
        edge = machine.edge - start
        if valid and not machine.mbox_valid:
            reads.append((edge * watch.CLK_PERIOD_NS, machine.mbox_data[0]))
        if machine.uo != before:
            events.append((edge * watch.CLK_PERIOD_NS, machine.uo))
        if edge in writes:
            machine.mbox_data[0] = writes[edge]
            machine.mbox_valid = 1
    return events, reads, [tr["address"] for tr in flash.transactions]


class FirmwareJudge(unittest.TestCase):
    """`supervisor_watch.asm` itself, on the ISA model, fed verdicts while the
    mailbox is otherwise idle: the judge of DR 0034 section 2.3 in silicon's
    own instructions (the first run of the RTL bench found a judge that never
    set its flag; this is the check that would have caught it)."""

    def test_supervisor_watch_judge_on_the_isa_model(self):
        emu = supervisor_on_the_model()
        e = emu.engines[0]

        last = [0]

        def feed(byte, own=False, cycles=400):
            """One verdict, then `cycles` cycles (`own`: W1 was low just before); after an acceptance the frozen
            loader runs (52,495 cycles with a dead flash) before polling resumes,
            and the next verdict must wait for it."""
            if own:                               # we transmitted, then released W1
                for _ in range(100):
                    emu.step(0x20, 0x00)
                for _ in range(20):
                    emu.step(0x20, 0x20)
            emu.mbox_data[0] = byte
            emu.mbox_valid |= 1
            for _ in range(cycles):
                emu.step(0x20, 0x20)
            status = emu.row.uo_out
            changed, last[0] = status != last[0], status
            if status & 0x40 and changed:
                for _ in range(60_000):
                    emu.step(0x20, 0x20)
            return emu.row.uo_out, e.line_cfg

        self.assertEqual(feed(answers.CAN_BYTE), (0x44, 0x04))
        self.assertEqual(feed(answers.CAN_BYTE), (0x44, 0x04))        # consistent
        self.assertEqual(feed(answers.UNKNOWN_BYTE), (0x44, 0x04))    # no evidence
        self.assertEqual(feed(answers.I2C_BYTE), (0x44, 0x24))        # contrary, once
        self.assertEqual(feed(answers.UART_BYTE), (0x80, 0x00))       # the second rejects
        self.assertEqual(feed(answers.UART_BYTE), (0x42, 0x02))       # the next name is accepted

        # the own-traffic latch at both physical levels of W1 (idle is HIGH)
        self.assertEqual(feed(answers.I2C_BYTE), (0x42, 0x22))        # W1 high: evidence
        self.assertEqual(feed(answers.UART_BYTE), (0x42, 0x02))
        self.assertEqual(feed(answers.I2C_BYTE, own=True), (0x42, 0x02))   # W1 low: vetoed
        self.assertEqual(feed(answers.I2C_BYTE, own=True), (0x42, 0x02))
        self.assertEqual(feed(answers.I2C_BYTE), (0x42, 0x22))
        self.assertEqual(feed(answers.I2C_BYTE), (0x80, 0x00))

        # a name with no image behind it never locks the judge
        for wrong, status in ((answers.I2C_BYTE, 0x45), (answers.SPI_BYTE, 0x46), (answers.WS2812_BYTE, 0x47)):
            self.assertEqual(feed(wrong)[0], status)
            self.assertEqual(feed(answers.UART_BYTE), (0x42, 0x02))
            self.assertEqual(feed(answers.CAN_BYTE), (0x42, 0x22))
            self.assertEqual(feed(answers.CAN_BYTE), (0x80, 0x00))

    def test_rejection_is_published_only_after_the_release(self):
        emu = supervisor_on_the_model()
        for byte in (answers.UART_BYTE, answers.CAN_BYTE):
            emu.mbox_data[0] = byte
            emu.mbox_valid |= 1
            for _ in range(60_000):
                emu.step(0x20, 0x20)
        # a peer that is running and driving W1
        emu.eng_run_mask |= 0x4
        emu.uio_masks[0], emu.uio_masks[2] = 0x0F, 0xF0
        emu.mbox_data[0] = answers.CAN_BYTE
        emu.mbox_valid |= 1
        for _ in range(2_000):
            emu.step(0x20, 0x20)
            if emu.row.uo_out == 0x80:
                break
        self.assertEqual(emu.row.uo_out, 0x80)
        self.assertEqual((emu.eng_run_mask & 0x4, emu.uio_masks[2]), (0, 0))


    def test_mailbox_pops_and_status_edges_across_successive_loads(self):
        """Run the assembled supervisor against the flash and inject writes
        before, during and after releases/loads. The last write wins."""
        uart, can = answers.UART_BYTE, answers.CAN_BYTE
        sent = [(0, answers.I2C_BYTE), (80, answers.WS2812_BYTE), (160, uart),
                (200, can), (300, can), (53_000, can), (53_025, can),
                (53_500, uart), (54_000, uart)]
        wf = traces.Waveform((traces.Wire(1, ()),), 106_000 * watch.CLK_PERIOD_NS)
        model = watch.supervise(wf, sent)
        events, reads, addresses = run_supervisor(wf, sent)
        self.assertEqual([s for _, s in events], [0x45, 0x47, 0x42, 0x80, 0x44])
        self.assertEqual(model.events, events)
        self.assertEqual(model.reads, reads)
        self.assertEqual(addresses, [0x400, 0x800, 0x1000])
        # Stop the observation one clock before each actual write to the pins.
        for t, _ in events:
            cut = watch.supervise(traces.Waveform(wf.wires, t - 1), sent)
            self.assertEqual(cut.events, [e for e in events if e[0] < t])
            self.assertTrue(all(pop < t for pop, _ in cut.reads))

    def test_peer_rate_framing_accepts_varied_data_and_checks_the_stop_bit(self):
        from reference_models import uart
        from reference_models.waveform import Signal
        line = Signal(1)
        t = 1000
        for b in (0x12, 0x56, 0x89, 0xAB):
            t = uart.encode_frame(b, 1_000_000, line, t) + 1000
        # C0 triggers the independent check; the waveform carries the evidence.
        wire = traces.Wire(1, tuple((int(t), v) for t, v in line.transitions))
        idle = traces.Wire(1, ())
        wf = traces.Waveform((idle, idle, wire), 50_000)
        j = watch.supervise(wf, [(0, answers.UNKNOWN_BYTE)])
        self.assertEqual([s for _, s in j.events], [0x42])
        self.assertEqual(run_supervisor(wf, [(0, answers.UNKNOWN_BYTE)])[0], j.events)
        bad = tuple(sorted({**dict(wire.edges), 43_040: 0, 43_900: 1}.items()))
        corrupted = traces.Waveform((idle, idle, traces.Wire(1, bad)), wf.duration_ns)
        sent = [(0, answers.UNKNOWN_BYTE)]
        self.assertEqual(watch.supervise(corrupted, sent).events, [])
        self.assertEqual(run_supervisor(corrupted, sent)[0], [])


class Posts(unittest.TestCase):
    def test_posts_match_the_frozen_first_answer(self):
        """On every test trace: a frozen protocol name is the watch image's
        first post, same edge; a frozen `unknown` is either that, on the same
        edge, or (out of silence) a later post or none; no answer is none."""
        checked = later = 0
        for trace in generate.set_for("test"):
            wf = trace.waveform()
            frozen, commit_ns = rules.classify(wf)
            got, _ = watch.posts(wf)
            if frozen in traces.KNOWN:
                self.assertEqual(got[0], (commit_ns // watch.CLK_PERIOD_NS, answers.encode_answer(frozen)), trace.trace_id)
                checked += 1
            elif frozen == traces.UNKNOWN:
                if got and got[0] == (commit_ns // watch.CLK_PERIOD_NS, answers.UNKNOWN_BYTE):
                    checked += 1
                else:
                    later += 1
            else:
                self.assertEqual(got, [], trace.trace_id)
        self.assertGreater(checked, 1000)
        self.assertGreater(later, 0, "no trace exercised the silence rule")

    def test_reentry_and_repeated_posts_match_the_assembled_image(self):
        from firmware_artifacts import parse_hex_image
        from reference_models import isa
        image = Path(__file__).resolve().parent.parent / "firmware/watch/classify_watch.hex"
        # This committed seed has enough silence to shift a later UART/CAN decision.
        trace = switch_measure.switch_set()[8]
        self.assertEqual(trace.trace_id, "switch-uart-to-can-00008")
        wf = trace.waveform()
        expected, windows = watch.posts(wf)
        self.assertGreaterEqual(len(expected), 11)
        self.assertEqual(expected[10], (1573613, answers.CAN_BYTE))
        machine = isa.Machine(parse_hex_image(image))
        levels = [w.initial for w in wf.wires]
        changes = iter(sorted((t, i, v) for i, w in enumerate(wf.wires) for t, v in w.edges))
        change = next(changes, None)
        starts, actual = [], []
        for edge in range(1, expected[10][0] + 1):
            while change and change[0] <= edge * watch.CLK_PERIOD_NS:
                _, i, new_level = change
                levels[i] = new_level
                change = next(changes, None)
            if machine.primed and machine.pc == 0:
                starts.append(edge)
            machine.step(0, answers.pack_uio_in(levels))
            if machine.mbox_valid:
                actual.append((edge, machine.mbox_data[0]))
                machine.mbox_valid = 0
            if edge % 4096 == 0:
                machine.events.clear()
                machine.c_src_log.clear()
        self.assertEqual(actual, expected[:11])
        self.assertEqual(starts, [a for a, _ in windows if a <= expected[10][0]])

    def test_posts_keep_coming_and_silence_is_not_posted(self):
        wf = uart_then_can_waveform()
        got, _ = watch.posts(wf)
        self.assertGreater(len(got), 40)
        # a quiet line posts nothing at all, however long
        idle = traces.Waveform((traces.Wire(1, ()),), 20_000_000)
        self.assertEqual(watch.posts(idle)[0], [])
        # a line stuck low is the frozen unknown, once per silence budget
        stuck = traces.Waveform((traces.Wire(0, ()),), 12_000_000)
        lows = watch.posts(stuck)[0]
        self.assertEqual([b for _, b in lows], [answers.UNKNOWN_BYTE] * 3)
        # 179,467 edges to the first (3.58 ms of 0x7F wraps, then the judge),
        # then one silence budget plus the re-entry's 18 edges each time
        self.assertEqual([b - a for a, b in zip([e for e, _ in lows], [e for e, _ in lows][1:])], [179468, 179468])
        self.assertGreater(lows[0][0], 179_000)
        just_before = traces.Waveform(stuck.wires, lows[0][0] * watch.CLK_PERIOD_NS - 1)
        self.assertEqual(watch.posts(just_before)[0], [])


class Judge(unittest.TestCase):
    def read(self, seq):
        j = watch.Judge()
        return [j.read(t, byte, own) for t, byte, own in seq], j

    def test_accept_consistent_contrary_reject_accept(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.UART_BYTE, False),
                             (20, answers.CAN_BYTE, False), (30, answers.UNKNOWN_BYTE, False),
                             (40, answers.CAN_BYTE, False), (50, answers.CAN_BYTE, False)])
        self.assertEqual(acts, ["accept", "consistent", "contrary", "no-evidence", "reject", "accept"])
        self.assertEqual(j.events, [(0, 0x42), (40, 0x80), (50, 0x44)])

    def test_a_consistent_verdict_between_clears_the_contrary_flag(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.CAN_BYTE, False),
                             (20, answers.UART_BYTE, False), (30, answers.CAN_BYTE, False)])
        self.assertEqual(j.events, [(0, 0x42)])
        self.assertEqual(acts[-1], "contrary")

    def test_unknown_alone_never_rejects(self):
        seq = [(0, answers.UART_BYTE, False)] + [(10 * i, answers.UNKNOWN_BYTE, False) for i in range(1, 50)]
        _acts, j = self.read(seq)
        self.assertEqual(j.events, [(0, 0x42)])

    def test_own_traffic_vetoes_only_the_two_wire_names(self):
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.I2C_BYTE, True),
                             (20, answers.SPI_BYTE, True), (30, answers.CAN_BYTE, True),
                             (40, answers.UNKNOWN_BYTE, True), (50, answers.CAN_BYTE, True)])
        self.assertEqual(acts, ["accept", "own", "own", "contrary", "no-evidence", "reject"])
        self.assertEqual(j.events, [(0, 0x42), (50, 0x80)])
        acts, j = self.read([(0, answers.UART_BYTE, False), (10, answers.UART_BYTE, True)])
        self.assertEqual(acts, ["accept", "consistent"])

    def test_names_without_images_are_replaced(self):
        for byte, status in ((answers.I2C_BYTE, 0x45), (answers.SPI_BYTE, 0x46),
                             (answers.WS2812_BYTE, 0x47)):
            acts, j = self.read([(0, byte, False), (10, answers.UART_BYTE, False)])
            self.assertEqual(acts, ["accept", "accept"])
            self.assertEqual(j.events, [(0, status), (10, 0x42)])

    def test_unknown_with_nothing_held_changes_nothing(self):
        acts, j = self.read([(0, answers.UNKNOWN_BYTE, False), (10, answers.UNKNOWN_BYTE, False)])
        self.assertEqual(acts, ["none", "none"])
        self.assertEqual(j.events, [])
        self.assertEqual(j.status, 0x00)

    def test_status_bytes_and_codes(self):
        self.assertEqual(watch.status_name(0x00), None)
        self.assertEqual(watch.status_name(0x80), "unknown")
        self.assertEqual([watch.status_name(0x40 | c) for c in (2, 4, 5, 6, 7)],
                         ["uart", "can", "i2c", "spi", "ws2812"])
        self.assertEqual(watch.code_of(answers.WS2812_BYTE), 7)
        self.assertEqual(watch.code_of(answers.UNKNOWN_BYTE), None)
        with self.assertRaises(ValueError):
            watch.code_of(0x00)


class ChainAndSets(unittest.TestCase):
    def test_chain_result_is_what_the_scorer_reads(self):
        wf = uart_then_can_waveform()
        judge = watch.chain(wf, load_ns=switch_measure.LOAD_NS)
        w = wf.wires[0]
        trace = traces.make_trace("t", "uart", [(w.initial, w.edges)], wf.duration_ns, bit_time_ns=1e9 / 19200,
                                  source="test", time_resolution_ns=1)
        res = watch.result(trace, judge)
        timeline = score._timeline(res)
        self.assertEqual(timeline[0][1], "uart")
        self.assertIn("unknown", [a for _, a in timeline])
        self.assertIn("can", [a for _, a in timeline])
        # a rejection turns the answer to unknown, an acceptance to the name
        for (t0, a0), (t1, a1) in zip(timeline, timeline[1:]):
            self.assertLess(t0, t1)
            self.assertNotEqual(a0, a1)

    def test_steady_traffic_never_rejects_at_the_rates_of_the_steady_set(self):
        for kind, rates in switch_measure.STEADY_RATES.items():
            trace = switch_measure.steady_trace(kind, rates[0], 2, random.Random(7), 0)
            judge = watch.chain(trace.waveform(), load_ns=switch_measure.LOAD_NS)
            count, hours = score.false_rejections([trace], [watch.result(trace, judge)])
            self.assertEqual(count, 0, (kind, rates[0], judge.log))

    def test_every_drop_of_a_held_name_is_counted_and_corrections_are_not(self):
        trace = traces.make_trace("t", "uart", [(1, ())], 10_000, bit_time_ns=1000, source="test",
                                  time_resolution_ns=1)
        twice = score.Result("t", "uart", 1, ((2, "unknown"), (3, "uart"), (4, "unknown")))
        self.assertEqual(switch_measure.drops(trace, twice), (2, 0))
        mistaken = score.Result("t", "can", 1, ((2, "unknown"), (3, "uart")))
        self.assertEqual(switch_measure.drops(trace, mistaken), (0, 1))

    def test_sets_are_their_seeds(self):
        a = switch_measure.switch_set(seed=5)
        self.assertEqual([t.trace_id for t in a], [t.trace_id for t in switch_measure.switch_set(seed=5)])
        self.assertNotEqual(a[0].wires, switch_measure.switch_set(seed=6)[0].wires)
        self.assertEqual(len(a), len(switch_measure.PAIRS) * switch_measure.SWITCH_PER_PAIR)
        for t in a:
            self.assertEqual(len(t.switches), 1)
            self.assertEqual(t.switches[0][1], t.trace_id.split("-")[3])
        # the steady set is the same function of its seed (one short trace is
        # enough to show it: the committed set is twelve simulated minutes)
        a = switch_measure.steady_trace("uart", 19200, 1, random.Random(5), 0)
        b = switch_measure.steady_trace("uart", 19200, 1, random.Random(5), 0)
        self.assertEqual(a.wires, b.wires)
        self.assertNotEqual(a.wires, switch_measure.steady_trace("uart", 19200, 1, random.Random(6), 0).wires)
        self.assertEqual((a.label, a.bit_time_ns), ("uart", 1e9 / 19200))
        self.assertEqual(switch_measure.spec()["steady"]["seconds_per_trace"], switch_measure.STEADY_SECONDS)


if __name__ == "__main__":
    unittest.main()
