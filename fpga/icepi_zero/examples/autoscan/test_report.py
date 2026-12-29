"""Run python3 -m autoscan.test_report from fpga/icepi_zero/examples."""
from base64 import b64decode
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import report
from .__main__ import analyze


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads((report.SAMPLES / "autoscan.json").read_text())
        cls.data = json.loads(json.dumps(report.build()))
        cls.rows = {row["key"]: row for row in cls.data["rows"]}

    def test_all_cases(self):
        self.assertEqual(len(self.data["rows"]), len(self.rows))
        self.assertEqual(len(self.rows), 186)
        self.assertEqual(Counter(r["mode"] for r in self.rows.values()), {"sampler": 175, "native": 11})
        self.assertEqual(self.data["sampled"], {"pages": 223, "changes": 41756})
        self.assertEqual(self.rows["sent"]["mode"], "sampler")
        self.assertEqual(self.rows["sent.native"]["mode"], "native")
        self.assertNotEqual(self.rows["sent"]["name"], self.rows["sent.native"]["name"])
        self.assertEqual(self.rows["sent"]["events"], self.rows["sent.native"]["events"])
        self.assertEqual({r["group"] for r in self.rows.values()},
                         {"Wire protocol", "Measurement", "Code / format", "Control"})
        full = {key: row["steps"][-1]["answers"] for key, row in self.rows.items()}
        self.assertEqual({k for k, v in full.items() if not v},
                         {"quiet", "glitch", "teds.absent", "microlan.absent", "ibutton.absent", "biss_c.timeout"})
        self.assertEqual(len({k for answers in full.values() for k in answers}), 134)
        self.assertEqual(list(full["i2s16"]), ["i2s"])
        self.assertEqual(list(full["teds"]), ["onewire"])
        self.assertEqual(list(full["wii_nunchuk"]), ["i2c"])

    def test_no_prefix_looks_ahead(self):
        for row in self.rows.values():
            self.assertEqual(len(row["steps"]), 8)
            for eighth, step in enumerate(row["steps"], 1):
                self.assertEqual(step["count"], (len(row["events"])-1)*eighth//8)
                self.assertLessEqual(set(step["answers"]), self.data["names"].keys())
                if row["key"] in ("quiet", "glitch", "lin", "gps", "teds", "sent.native", "cga", "hub75"):
                    prefix = dict(n=row["n"], events=row["events"][:1+step["count"]])
                    self.assertEqual({"count": step["count"], **analyze(prefix)}, step)

    def test_downloads_match_the_captures(self):
        hashes = {k: sha256(s.encode("ascii")).hexdigest() for k, s in self.data["images"].items()}
        self.assertEqual(len(hashes), 20)
        for runs in self.raw.values():
            for key in ("native", "extra", "chip"):
                for label, expected in runs[key]["images"].items():
                    if key == "extra" and label == "cards":
                        continue  # existing card reader in the protocol library
                    if key == "chip":
                        label = "audio_id" if label in ("i2s16", "i2s24", "left16", "zero") else "tty_id"
                    if key == "extra" and self.rows[label]["mode"] == "sampler":
                        label = "sampler"
                    self.assertEqual(hashes[label], expected)
            self.assertEqual(hashes["sampler"], runs["scan"]["image"])
            self.assertEqual([hashes[f"engine{i}"] for i in range(4)], runs["poly"]["images"])
        for key, content in report.payloads.payloads():
            payload = self.data["payloads"][key]
            self.assertEqual(b64decode(payload["data"], validate=True), content)
            self.assertEqual(payload["sha256"], sha256(content).hexdigest())
        self.assertEqual(self.data["columns"], report.extra.columns())
        self.assertEqual(self.data["pulses"][0], [0, 0])
        self.assertEqual(self.data["chip"]["idle"]["outputs"], [])
        self.assertEqual(self.data["chip"]["ascii110"]["char"], ord("2"))

    def test_host_score_denominators(self):
        stats = self.data["stats"]
        for kind in ("clean", "stress"):
            total = 18 * stats["repeats"]
            self.assertEqual(sum(stats[kind].values()), total)
            self.assertEqual(sum(stats["timing"][kind].values()), total)
        self.assertEqual(sum(stats["timing"]["random"].values()), stats["noise"])

    def test_reject_wrong_board_time_or_build(self):
        for key, fields in (("native", {"unit": "A"}), ("scan", {"clock": 60_000_000}),
                            ("extra", {"bitstream": "0"*64}), ("chip", {"start": "2030-01-01T00:00:00Z"}),
                            ("frame", {"finish": "2026-12-29T02:00:00"}), ("poly", {"label": "known"})):
            with self.subTest(key=key), patch.dict(self.raw["B"][key], fields):
                with self.assertRaises(ValueError):
                    report._metadata(self.raw)
        with self.assertRaises(ValueError):
            report._metadata({"A": self.raw["A"]})

    def test_reject_invalid_packets(self):
        packet = self.raw["A"]["scan"]["pages"]["uart"][0]
        with patch.dict(packet, {"first": False}), self.assertRaises(ValueError):
            report._metadata(self.raw)
        # Corrupt both units identically. Equality alone would miss this.
        other = self.raw["B"]["scan"]["pages"]["uart"][0]
        damage = {"stimulus_sha256": "0"*64}
        with patch.dict(packet, damage), patch.dict(other, damage), self.assertRaises(ValueError):
            report._verify(self.raw)

    def test_reject_labeled_or_malformed_records(self):
        for data in (self.rows["lin"], {"n": True, "events": [[0, 0]]}, {"n": 1, "events": []},
                     {"n": 1, "events": [[1, 1]]}, {"n": 2, "events": [[0, 4]]},
                     {"n": 2, "events": [[0, 1], [5, 2], [5, 0]]},
                     {"n": 2, "events": [[0, 1], [2, 1]]}, {"n": 1, "events": [[0, 1, 0]]}):
            with self.assertRaises(ValueError):
                analyze(data)

    def test_cli_anonymous_file(self):
        row = self.rows["lin"]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "unknown.json"
            path.write_text(json.dumps({"n": row["n"], "events": row["events"]}))
            command = [sys.executable, "-m", "autoscan", str(path)]
            output = subprocess.check_output(command, cwd=Path(__file__).resolve().parents[1])
            self.assertEqual(json.loads(output)["answers"], row["steps"][-1]["answers"])
            path.write_text(json.dumps(row))
            bad = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], capture_output=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn(b"expected only", bad.stderr)


if __name__ == "__main__":
    unittest.main()
