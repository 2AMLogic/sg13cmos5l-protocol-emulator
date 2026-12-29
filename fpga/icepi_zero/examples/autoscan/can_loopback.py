"""Check the host scanner against two running CAN programs in the ISA model.

Run python3 -m autoscan.can_loopback from fpga/icepi_zero/examples.
The 50 MHz models share one clock. Only the resolved wire reaches identify().
"""
from collections import Counter, deque

from .common import Wave
from .detect import identify
from .sources import ROOT
from reference_models.can_2a import encode_frame
from reference_models.isa import Machine

BIT = 400  # 125 kbit/s
TX = 1 << 5
RX = 1 << 6


def _node(name):
    path = ROOT / "firmware" / "build" / f"{name}.hex"
    return Machine([int(word, 16) for word in path.read_text().split()])


def _dominant(row):
    return bool(row.uio_oe & TX) and not (row.uio_out & TX)


def _grade(edges, end, sender, value):
    """Compare transitions against an independent encoding, including ACK ownership."""
    identifier = 0x321 if sender == 1 else 0x322
    data = bytes([value])
    body, tail = encode_frame(identifier, data)
    start = edges[0][0]
    tag = f"0x{identifier:03X} byte 0x{value:02X} at cycle {start}"
    # Each transition records which node drives dominant (0 means idle).
    # The receiver alone pulls low in the second cell after the CRC.
    drive = [0 if bit else sender for bit in body + tail]
    drive[len(body) + 1] = 3 - sender
    expected = [(start + i*BIT, who) for i, who in enumerate(drive)
                if i == 0 or who != drive[i-1]]
    if end < start + len(drive)*BIT or len(edges) != len(expected):
        raise ValueError(f"{tag}: incomplete frame or extra edges")
    for index, ((tick, who), (want, owner)) in enumerate(zip(edges, expected)):
        # The transmit clock is exact. Only ACK can shift with bus delay
        # and polling phase. Keep its edges within a quarter of a cell.
        slack = BIT//4 if index >= len(expected)-2 else 0
        if who != owner or abs(tick-want) > slack:
            raise ValueError(f"{tag}: expected node {owner} at {want}, saw {who} at {tick}")
    if edges[-1][0] - edges[-2][0] != BIT:
        raise ValueError(f"{tag}: ACK width")

    wave = Wave(1, ((0, 1),) + tuple((t, int(who == 0)) for t, who in edges))
    found = identify(wave)
    if set(found) != {"can_2a"} or f"0x{identifier:03X}" not in found["can_2a"]:
        raise ValueError(f"{tag}: scanner returned {found}")
    short, _ = encode_frame(identifier, data, terminal_stuff=False)
    if len(short) < len(body):
        return body[-1]


def check(exchanges=256):
    """Start from firmware reset and count the terminal stuff bits of each polarity."""
    if not 1 <= exchanges <= 256:
        raise ValueError("expected 1 to 256 exchanges")
    a, b = _node("can_sender"), _node("can_peer")
    delay = deque([RX]*8)
    frames = []
    previous = status = done = 0
    counts = Counter()
    for tick in range(1, 12_000 + 56_000*exchanges):
        bus = delay.popleft()
        x, y = a.step(uio_in=bus), b.step(uio_in=bus)
        if (x.uio_oe | y.uio_oe) & ~TX:
            raise ValueError(f"unexpected pin driver at {tick}")
        who = int(_dominant(x)) | (int(_dominant(y)) << 1)
        delay.append(0 if who else RX)
        if who != previous:
            # At most five equal stuffed bits. With ACK asserted, the
            # only longer gap is the idle interval between frames.
            if who and (not frames or tick - frames[-1][-1][0] > 7*BIT):
                frames.append([])
            frames[-1].append((tick, who))
            previous = who
        if x.uo_out and not status:
            if x.uo_out != 2 or len(frames) != 2:
                raise ValueError(f"exchange {done}: status {x.uo_out}, {len(frames)} frames")
            for i, edges in enumerate(frames):
                # The sender starts at FE. Each reply is the next request.
                end = frames[1][0][0] if i == 0 else tick
                stuff = _grade(edges, end, i+1, (0xfe + done + i) & 255)
                if stuff is not None:
                    counts[stuff] += 1
            done += 1
            if done == exchanges:
                return counts
            frames.clear()
            # Drop the models' diagnostic history between exchanges.
            for node in (a, b):
                node.events.clear()
                node.c_src_log.clear()
        status = x.uo_out
    raise ValueError(f"timeout after {done} exchanges")


if __name__ == "__main__":
    counts = check()
    print("ISA simulation: 256 requests and 256 replies verified and identified.")
    print(f"Terminal stuff bits: {counts[0]} dominant, {counts[1]} recessive.")
