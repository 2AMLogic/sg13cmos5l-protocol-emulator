"""Shortest SWCLK half-period of swd_target.hex on the ISA model.

Run from the repository root: python3 swclk_sweep.py
Each conversation connects, writes a word and its complement to one address and
reads both back. It passes only if the independent host reports no violation."""
import sys
from concurrent.futures import ProcessPoolExecutor
from itertools import product

sys.path[:0] = ["verification"]
from firmware_artifacts import parse_hex_image
from reference_models import isa
from reference_models import swd_host as h

IMAGE = parse_hex_image("firmware/build/swd_target.hex")
ADDRESSES = (0x20000000, 0x20000004, 0x2000003C, 0x20000040, 0x200001FC, 0x200003FC)
WORDS = (0xCAFEBABE, 0x5A3CC3A5, 0)
PHASES = (0, 3, 6, 11)


def conversation(job):
    half, address, word, phase = job
    steps = ((h.REQ_DP_DPIDR_R, 0), (h.REQ_DP_SELECT_W, 0), (h.REQ_AP_TAR_W, address),
             (h.REQ_AP_DRW_W, word), (h.REQ_AP_DRW_R, 0), (h.REQ_DP_RDBUFF_R, 0),
             (h.REQ_AP_DRW_W, word ^ 0xFFFFFFFF), (h.REQ_AP_DRW_R, 0), (h.REQ_DP_RDBUFF_R, 0))
    host = h.SwdHostDriver([h.SwjConnectOp()] + [
        h.SwdTransferOp(raw_request_byte=r, write_data=d, trailing_idle=2) for r, d in steps],
        half_period_ns=float(half))
    target = isa.Machine(IMAGE)
    for _ in range(phase):
        target.step(0, 0x40)

    def level(dio):
        row = target.row
        oe = row.uio_oe >> 6 & 1
        return oe, (row.uio_out >> 6 & 1) if oe else (1 if dio is None else dio)

    clk, dio, tick = 0, 1, 0
    while not host.done:
        target.step(0, clk << 7 | level(dio)[1] << 6)
        target.events.clear()
        tick += 1
        oe, seen = level(dio)
        clk, dio = host.tick(float(tick), seen, target_oe=bool(oe))
    t = host.report.transfers
    return half, (host.report.ok and all(x.ack == "OK" for x in t)
                  and t[5].read_data == word and t[8].read_data == word ^ 0xFFFFFFFF)


if __name__ == "__main__":
    passed = {}
    with ProcessPoolExecutor(2) as pool:
        for half, ok in pool.map(conversation, product((72, 73, 74, 75), ADDRESSES, WORDS, PHASES), chunksize=8):
            passed.setdefault(half, []).append(ok)
    for half, results in passed.items():
        print(f"{half}: {sum(results)} of {len(results)}")
