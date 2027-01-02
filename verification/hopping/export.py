"""Convert observed pins and classifier writes into trimmed site v1 logs."""
from __future__ import annotations

import experiment as exp
import run_log
from export_follow_demo_run_log import I2c, Spi, Uart
from reference_models.can_2a import CanReceiver
from reference_models.waveform import Signal


def attempts(name, events, initial):
    """Decode the pins between Board A result pulses, independently of its PRNG."""
    uart_a, uart_b, spi, i2c = Uart(2), Uart(1), Spi(), I2c()
    requests, replies, frames = [], [], []
    bus, peer = Signal(1), Signal(1)
    pins = initial
    driven = False
    for t, tag, value in events:
        if tag not in ("W", "A"):
            continue
        old = pins
        if tag == "W":
            pins = value
        ab, ba = pins & 15, (pins >> 4) & 15
        if name == "uart":
            requests.extend(uart_a.step(t, ab))
            # Uart samples at 1302 A cycles per bit. Rescale the B clock.
            replies.extend((round(s * 999 / 1000), None, v)
                           for s, _, v in uart_b.step(round(t * 1000 / 999), ba))
        elif name == "spi":
            frames.extend(spi.step(t, ab, ba))
            if not ab & 1 and ab & 8 and not old & 8:
                driven |= bool(pins & 256)
        elif name == "i2c":
            frames.extend(i2c.step(t, ab, ba))
        elif name == "can_2a":
            bus.add(t, ab & 4)
            peer.add(t, ba & 2)
        if tag != "A":
            continue

        sent = reply = None
        if name == "uart" and requests:
            start, _, sent = requests[-1]
            if replies and replies[-1][0] > start:
                reply = replies[-1][2]
            expected = sent ^ 0x5A
            requests.clear()
            replies.clear()
        elif name == "spi" and len(frames) >= 2:
            # CS n answers CS n-1. Floating MISO is not a byte from B.
            start, sent, _ = frames[-2]
            reply = frames[-1][2] if driven else None
            expected = sent ^ 0x5A
        elif name == "i2c" and frames:
            start, data = frames.pop()
            if len(data) >= 2:
                sent = data[1][0]
                expected = sent ^ 255
                if len(data) == 4 and all(ack for _, ack, _ in data[:3]):
                    reply = data[3][0]
        elif name == "can_2a":
            decoded = CanReceiver(8000).decode(bus, 0, t)
            for frame in decoded.frames:
                if len(frame.data) != 1 or frame.rtr:
                    continue
                if frame.can_id == 0x321 and peer.value_at(frame.t_start + 4000):
                    start, sent = int(frame.t_start), frame.data[0]
                    expected = (sent + 1) & 255
                elif frame.can_id == 0x322 and not peer.value_at(frame.t_start + 4000):
                    reply = frame.data[0]
            if value == 2 and (len(decoded.frames) != 2 or any(
                    not f.crc_ok or f.ack_slot_level != 0 for f in decoded.frames)):
                raise ValueError(f"invalid CAN exchange at {t}")
            bus, peer = Signal(bus.current()), Signal(peer.current())
        driven = False
        if name == "spi" and len(frames) == 1:
            continue  # priming byte, no prior request even if the sentinel matches
        if value not in (1, 2) or (value == 2 and (sent is None or reply != expected)):
            raise ValueError(f"{name} sender result {value} disagrees with wire at {t}: {sent} -> {reply}")
        if sent is not None:
            verdict = "ok" if value == 2 else "timeout" if reply is None else "wrong_reply"
            yield t, start, sent, reply, verdict


def windows(raw):
    """Require an explicit end, even if the last slot is silent."""
    lines = iter(raw.decode().splitlines())
    name, prev = None, -1
    for line in lines:
        stamp, tag, value = line.split()
        t = int(stamp)
        if t < prev:
            raise ValueError("probe time reversed")
        prev = t
        if tag in ("S", "E"):
            if name is not None:
                yield start, t, name, events
            if tag == "E":
                if next(lines, None) is not None:
                    raise ValueError("extra rows after end")
                return
            start, name, events = t, value, []
        elif name is not None and tag in ("W", "M", "B", "T", "A"):
            events.append((t, tag, int(value)))
        else:
            raise ValueError(f"unexpected probe row {line}")
    raise ValueError("missing probe end")


def export_log(raw, names, *, seed, git_commit, date_utc):
    builder = run_log.RunLogBuilder(
        source_kind="simulation", seed=seed, git_commit=git_commit, date_utc=date_utc,
        notes="Two RTL chips, direct lanes. First classifier mailbox write from first stimulus "
              "(slot start for silence) in protocol_switch.mailbox. Full probes in sibling .trace.gz.")
    for i in range(8):
        # W2 can carry both transmitters on CAN.
        direction = "shared" if i == 2 else "a_to_b" if i < 4 else "b_to_a"
        builder.add_lane(f"{'AB' if i < 4 else 'BA'}{i % 4}", direction, 1)
    records = [builder.build_header()]
    pins, held, previous, gaps = 255, None, None, []
    for slot, (probe, trial) in enumerate(zip(windows(raw), exp.trials(seed, names), strict=True)):
        start, end, name, events = probe
        expected, case, words = trial
        cycles = case.repeat * (case.cycles + (216 + 16 * len(words) if words else 0))
        if name != expected or end - start != cycles * 20:
            raise ValueError(f"unexpected stimulus or dwell in slot {slot}")
        control = name in exp.CONTROLS
        sw = builder.add_protocol_switch(start, slot=slot, slot_kind=name if control else "protocol",
                                         protocol=None if control else name, interaction=case.mode)
        builder.add_marker_pulse(start, slot=slot, observed_by="board_a_log")
        sw.update(end_t_ns=end, mailbox=None, mailbox_writes=0)
        if control:
            gaps.append(name)
        else:
            sw.update(previous=previous, intervening=gaps)
            previous, gaps = name, []

        first = None
        initial = pins
        for t, tag, value in events:
            if tag == "W":
                changed = pins ^ value
                for i in range(8):
                    if changed & (1 << i):
                        echo = name == "can_2a" and i == 2 and changed & 32
                        builder.add_wire_edge(t, lane=f"{'AB' if i < 4 else 'BA'}{i % 4}",
                                              level=(value >> i) & 1, driver="b" if i >= 4 or echo else "a")
                        if i < 4 and not echo and first is None:
                            first = t
                pins = value
            elif tag == "M" and (first is not None or name == "silence"):
                if sw["mailbox"] is None:
                    sw["mailbox"] = [t, value]
                sw["mailbox_writes"] += 1
            elif tag == "B":
                code = value & 7
                new = exp.NAMES.get(code, f"code_{code}") if code else None
                if new != held:
                    if held:
                        builder.add_status_rejected(t, rejected_protocol=held)
                    if new:
                        builder.add_status_accepted(t, protocol=new)
                    held = new
            elif tag == "T" and value and held not in exp.LOADED.values():
                raise ValueError(f"unrecognized running peer {held} at {t}")
        if (first is None) != (name == "silence"):
            raise ValueError(f"bad {name} stimulus in slot {slot}")
        if name in exp.LOADED.values():
            pulses = sum(tag == "A" for _, tag, _ in events)
            for t, sent_at, sent, reply, verdict in attempts(name, events, initial):
                builder.add_round_trip(t, protocol=name, sent_t_ns=sent_at, sent_bytes=[sent],
                                       reply_bytes=None if reply is None else [reply], verdict=verdict)
                pulses -= 1
            sw["results_without_request_byte"] = pulses
        # The pinned follower has no one-way receive image. No decode strobe
        # exists to export. Neither a name nor a host decode can substitute.
        trimmed = run_log.trim_run_log([records[0], *builder.drain_events()], max_edges_per_window=4)
        records[0] = trimmed[0]
        records.extend(trimmed[1:])
    return records
