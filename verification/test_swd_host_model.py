#!/usr/bin/env python3
"""Simulator-free self-test for `verification/reference_models/swd_host.py`.

Cross-checks `SwdHostDriver` headlessly against the frozen `SwdTarget` +
`MemAp` reference oracle (`verification/reference_models/swd.py`), proving
that our reactive SWD host driver satisfies every ADIv5 line-reset, switch,
idle, turnaround, backoff, parity, and posted-read rule with zero violations,
and catches target protocol/ownership defects when planted.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

VERIF_DIR = Path(__file__).resolve().parent
if str(VERIF_DIR) not in sys.path:
    sys.path.insert(0, str(VERIF_DIR))

from reference_models.swd import (  # noqa: E402
    ACK_FAULT,
    ACK_NONE,
    ACK_OK,
    ACK_WAIT,
    MemAp,
    SwdTarget,
)
from reference_models.swd_host import (  # noqa: E402
    REQ_AP_DRW_R,
    REQ_AP_DRW_W,
    REQ_AP_TAR_W,
    REQ_DP_DPIDR_R,
    REQ_DP_RDBUFF_R,
    REQ_DP_SELECT_W,
    SwdHostDriver,
    SwdTransferOp,
    SwjConnectOp,
)


def _cosim(host: SwdHostDriver, target: SwdTarget, *, step_ns: float = 20.0) -> None:
    t = 0.0
    swdio_line = 1
    for _ in range(400_000):
        target_oe = target.drive is not None
        swclk, host_dio = host.tick(t, swdio_line, target_oe=target_oe)
        host_oe = host_dio is not None
        if host_oe and target_oe and host_dio != target.drive:
            raise AssertionError(f"pad contention at {t} ns: host={host_dio} target={target.drive}")
        if host_oe:
            swdio_line = int(host_dio)
        elif target_oe:
            swdio_line = int(target.drive)
        else:
            swdio_line = 1  # SWDIO pull-up
        target.on_pad(t, swclk, swdio_line, host_oe)
        # Re-resolve line immediately after target zero-delay reaction
        if host_oe:
            swdio_line = int(host_dio)
        elif target.drive is not None:
            swdio_line = int(target.drive)
        else:
            swdio_line = 1
        if host.done:
            break
        t += step_ns
    assert host.done, "SwdHostDriver did not finish"
    target.finish(t)


class SwdHostModelSelfTest(unittest.TestCase):
    def test_golden_write_and_posted_readback_against_swd_target(self) -> None:
        ap = MemAp(idcode=0x4BA00477, mem={}, posted_initial=0xA5A5C3C3)
        target = SwdTarget(ap=ap)
        ops = [
            SwjConnectOp(),
            SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=0, label="dpidr"),
            SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0x00000000, trailing_idle=0, label="select"),
            SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=0, label="tar"),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0xCAFEBABE, trailing_idle=0, label="drw_w"),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=0, label="drw_r"),
            SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=8, label="rdbuff"),
        ]
        host = SwdHostDriver(ops, half_period_ns=200.0)
        _cosim(host, target)
        self.assertEqual(target.violations, [], f"SwdTarget violations: {target.violations}")
        self.assertEqual(host.report.violations, [], f"SwdHostDriver violations: {host.report.violations}")
        txs = host.report.transfers
        self.assertEqual([x.ack for x in txs], [ACK_OK] * 6)
        self.assertEqual(txs[0].read_data, 0x4BA00477)
        self.assertEqual(txs[4].read_data, 0xA5A5C3C3)  # posted!
        self.assertEqual(txs[5].read_data, 0xCAFEBABE)  # RDBUFF!
        self.assertEqual(ap.mem[0x20000004], 0xCAFEBABE)

    def test_wait_retry_and_fault_and_bad_parity_against_swd_target(self) -> None:
        # Request #3 (first DRW_W) answers WAIT once, retry (#4) answers OK!
        ap = MemAp(idcode=0x4BA00477, mem={0x20000004: 0x11223344}, posted_initial=0xA5A5C3C3)
        target = SwdTarget(ap=ap, acks={3: ACK_WAIT})
        ops = [
            SwjConnectOp(),
            SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=0),
            SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=0),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x89ABCDEF, max_wait_retries=2, trailing_idle=0),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0xDEADC0DE, corrupt_write_parity=True, trailing_idle=0),
            SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=8),
        ]
        host = SwdHostDriver(ops, half_period_ns=200.0)
        _cosim(host, target)
        self.assertEqual(host.report.violations, [])
        # Only expected violation in SwdTarget is the intentionally planted write-parity error
        self.assertEqual([v.kind for v in target.violations], ["write-parity"])
        txs = host.report.transfers
        self.assertEqual(txs[2].ack_history, [ACK_WAIT, ACK_OK])
        self.assertEqual(ap.mem[0x20000004], 0x89ABCDEF)  # bad-parity write discarded!
        self.assertEqual(txs[4].ack, ACK_FAULT)  # sticky_error caused FAULT on RDBUFF!

    def test_silent_ack_none_backoff_has_zero_violations(self) -> None:
        ap = MemAp()
        target = SwdTarget(ap=ap, acks={1: ACK_NONE})
        host = SwdHostDriver(
            [SwjConnectOp(), SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=8)],
            half_period_ns=200.0,
        )
        _cosim(host, target)
        self.assertEqual(target.violations, [])
        self.assertEqual(host.report.violations, [])
        self.assertEqual(host.report.transfers[0].ack, ACK_NONE)
        self.assertFalse(host.report.transfers[0].target_drove_ack)

    def test_host_grader_flags_bad_target_read_parity_and_stuck_turnaround(self) -> None:
        host = SwdHostDriver(
            [SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=2)],
            half_period_ns=100.0,
        )
        # Feed ACK=1,0,0 then 32 zeros + WRONG parity=1, AND keep target_oe=True across return turnaround!
        t = 0.0
        prev_clk = 0
        rise_no = 0
        target_bit = 1
        target_oe = False
        while not host.done:
            clk, hdio = host.tick(t, hdio if (hdio := (host._swdio)) is not None else target_bit, target_oe=target_oe)
            if clk == 1 and prev_clk == 0:
                rise_no += 1
                if rise_no == 9:  # host->target turnaround rise
                    target_oe = True
                    target_bit = 1  # ACK[0]
                elif rise_no in (10, 11):
                    target_bit = 0  # ACK[1], ACK[2]
                elif 12 <= rise_no <= 43:
                    target_bit = 0  # 32 zero data bits
                elif rise_no == 44:
                    target_bit = 1  # WRONG parity bit for 0x00000000!
                elif rise_no == 45:
                    # BUG: keep target_oe = True into Rise 46 return turnaround!
                    target_oe = True
                elif rise_no >= 46:
                    target_oe = False
            prev_clk = clk
            t += 20.0
        kinds = {v.kind for v in host.report.violations}
        self.assertIn("target-read-parity", kinds)
        self.assertIn("target-held-return-turnaround", kinds)


if __name__ == "__main__":
    unittest.main()
