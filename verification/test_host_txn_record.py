"""Regressions for stale, missing and misreported host-transaction evidence."""

import hashlib
import tempfile
import unittest
from pathlib import Path

import check_host_txn_record as evidence
from check_host_txn_record import ht


class HostTransactionRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "test_icarus.log"
        cases = [
            (ht.I2cRequest(0x50, (0x5a,), 1), "", "01 b4 02 00 t_LOW 71 t_HIGH 58 t_SCL 129 cycles"),
            (ht.SwdRequest("read", 0), "WAIT at request 2", "02 10"),
            (ht.SwdRequest("write", 0x20000008, 0), "flip_wdata", "02 11"),
            (ht.SwdRequest("connect"), "WAIT at request 2", "02 10"),
            (ht.SwdRequest("read", 0, csw=0x02000002), "after connect", "02 11"),
        ]
        held = [(ht.I2cRequest(0x50, (0x5a,), 1), "SDA held from start", "02 03"),
                (ht.I2cRequest(0x50), "SDA held at STOP", "02 03")]
        lines = []
        self.rows = []
        for req, suffix, result in cases + held:
            image = req.build_image()
            label = f"{ht.describe(req)} {suffix}".rstrip()
            lines.append(f"123.00ns INFO dut {label}: image {image.sha256} reply {result}\n")
            self.rows.append(f"| `{label}` | `{image.sha256}` | `{result}` |\n")
        self.log.write_text("0.00ns INFO starting tests\n" + "".join(lines))
        self.envelope = {
            "testbench": "test_firmware_host_txn", "status": "pass", "test_count": 2, "passed_count": 2,
            "environment": {"test_log": {"sha256": "sha256:" + hashlib.sha256(self.log.read_bytes()).hexdigest()}},
        }

    def test_extracts_every_observation_and_keeps_other_record_text(self):
        observed = evidence.rows_from_run(self.envelope, self.log)
        self.assertEqual(observed, "".join(self.rows))
        old_record = evidence.HEADER + self.rows[0] + "\n## Next section\n"
        before, _, after = evidence.table_parts(old_record)
        self.assertEqual(before + observed + after, evidence.HEADER + observed + "\n## Next section\n")

    def test_rejects_a_previous_images_digest(self):
        row = self.rows[0]
        digest = evidence.ROW.fullmatch(row.strip()).group(2)
        with self.assertRaisesRegex(ValueError, "assembled"):
            evidence.check_images(row.replace(digest, "0" * 64))

    def test_csw_field_cannot_be_ignored_as_case_text(self):
        request = ht.SwdRequest("read", 0x20000004)
        label = ht.describe(request)
        default_digest = request.build_image().sha256
        custom_digest = ht.SwdRequest("read", 0x20000004, csw=0x2A000002).build_image().sha256
        self.assertEqual(evidence.check_images(
            f"| `{label} csw=0x2A000002 after connect` | `{custom_digest}` | `02 11` |\n"), 1)
        for suffix in ("csw=0x2A000002", "csw=0x2a000002", "csw=0x2W000002", "after connect csw=0x2A000002"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                evidence.check_images(f"| `{label} {suffix}` | `{default_digest}` | `02 11` |\n")

    def test_rejects_omitted_cases_and_changed_replies_or_timing(self):
        observed = evidence.rows_from_run(self.envelope, self.log)
        for altered in ("".join(self.rows[:-2]), observed.replace("02 03", "02 00"),
                        observed.replace("129 cycles", "128 cycles")):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                evidence.compare_run(altered, observed)

    def test_rejects_a_log_overwritten_since_the_run(self):
        self.log.write_text(self.log.read_text() * 2)
        with self.assertRaisesRegex(ValueError, "differs from its KLT envelope"):
            evidence.rows_from_run(self.envelope, self.log)


if __name__ == "__main__":
    unittest.main()
