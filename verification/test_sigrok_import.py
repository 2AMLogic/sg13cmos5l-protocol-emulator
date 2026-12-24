"""Simulator-free offline self-tests for sigrok-dumps capture import (issue #878).

Verifies:
1. Pure-Python `.sr` v1 (`logic-1`) and v2 (`logic-1-N`) zip parsing across
   multi-byte `unitsize` values and indented INI metadata lines, producing
   `classifier.traces.Trace` objects whose edge times are integer multiples of
   `time_resolution_ns` and score cleanly under `classifier.score`.
2. Channel-to-wire mapping (ignoring decoy/unrelated channels), protocol decode
   verification (rejecting mislabelled or garbage captures regardless of folder
   name), and DMX512 mapping to `"uart"` per #864's rule.
3. The minimum-samples-per-pulse (`MIN_SAMPLES_PER_PULSE = 3.0`) drop rule.
4. Per-folder public-domain licence auditing (dropping folders with GPL or
   non-public-domain restrictions).
5. Hard failure on SHA-256 mismatch and byte-identical trace output across
   repeated runs.
6. Count-only reporting (no percentages) for CAN and WS2812.
7. Structural and split invariants on the committed `sigrok_manifest.json` and
   `final_exam_folders.txt`, plus non-commit of `.sr` archives and converted
   real-capture trace sets.

Run: python3 verification/test_sigrok_import.py
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import generate, score, sigrok_import, traces
from reference_models import can_2a, dmx512, i2c, onewire, spi, uart, ws2812
from reference_models.waveform import Signal


def _sample_signals(signals, samplerate_hz: int, duration_ns: int, *,
                    probe_indices=None, unitsize: int = 1) -> bytes:
    """Sample `Signal` waveforms at `samplerate_hz` into packed little-endian
    sigrok logic bytes of width `unitsize`."""
    period_ns = 1e9 / float(samplerate_hz)
    n_samples = max(1, int(round(duration_ns / period_ns)))
    if probe_indices is None:
        probe_indices = list(range(len(signals)))
    out = bytearray(n_samples * unitsize)
    for k in range(n_samples):
        # Sample slightly inside each interval so exact grid transitions are deterministic.
        t = (k + 0.25) * period_ns
        word = 0
        for sig, p_idx in zip(signals, probe_indices):
            if sig.value_at(t):
                word |= 1 << p_idx
        out[k * unitsize:(k + 1) * unitsize] = word.to_bytes(unitsize, "little")
    return bytes(out)


def _write_sr(path: Path, raw_logic: bytes, *, samplerate: str,
              probes: dict[int, str], unitsize: int = 1,
              total_probes: int = 8, version: int = 2,
              chunk_size: int = 0, extra_meta: str = "") -> str:
    """Write a synthetic `.sr` zip archive and return its SHA-256 hex digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    meta_lines = [
        "[global]",
        "sigrok version=0.5.2",
        "",
        "[device 1]",
        "capturefile=logic-1",
        f"total probes={total_probes}",
        f"samplerate={samplerate}",
        "total analog=0",
    ]
    for idx, name in sorted(probes.items()):
        meta_lines.append(f"probe{idx}={name}")
    if extra_meta:
        meta_lines.append(extra_meta)
    meta_lines.append(f"unitsize={unitsize}")
    metadata_bytes = ("\n".join(meta_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("version", f"{version}\n".encode("ascii"))
        zf.writestr("metadata", metadata_bytes)
        if version == 1 or chunk_size <= 0:
            zf.writestr("logic-1" if version == 1 else "logic-1-1", raw_logic)
        else:
            part = 1
            for off in range(0, len(raw_logic), chunk_size):
                zf.writestr(f"logic-1-{part}", raw_logic[off:off + chunk_size])
                part += 1
    payload = buf.getvalue()
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _init_root_readme(root: Path) -> None:
    (root / "README").write_text(
        "Copyright and license\n"
        "Unless noted otherwise, all dump files are hereby released into the\n"
        "public domain by their authors.\n",
        encoding="utf-8",
    )


class SyntheticSrImportTest(unittest.TestCase):
    def test_v1_and_v2_chunked_multi_unitsize_and_indented_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)

            # Build a 115200-baud UART waveform on probe 11 (0-based bit 10, unitsize=2)
            # with a decoy toggling RTS# probe on probe 2 and indented trigger line.
            tx = Signal(1)
            t = 40_000.0
            for byte in (0x55, 0x41, 0x52, 0x54):
                t = uart.encode_frame(byte, 115200, tx, t)
                t += 20_000.0
            rts = Signal(1)
            rts.add(10_000.0, 0)
            rts.add(300_000.0, 1)
            raw = _sample_signals([rts, tx], 2_000_000, int(t + 50_000),
                                  probe_indices=[1, 10], unitsize=2)

            v1_rel = "uart/synth_board_v1/capture_v1.sr"
            v2_rel = "uart/synth_board_v2/capture_v2.sr"
            _write_sr(
                root / v1_rel, raw, samplerate="2 MHz",
                probes={2: "RTS#", 11: "TX"}, unitsize=2, total_probes=16,
                version=1, extra_meta="  trigger1 = 0",
            )
            _write_sr(
                root / v2_rel, raw, samplerate="2 MHz",
                probes={2: "RTS#", 11: "TX"}, unitsize=2, total_probes=16,
                version=2, chunk_size=1024, extra_meta="  trigger1 = 0",
            )

            entry1, tr1 = sigrok_import.evaluate_capture(root, v1_rel)
            entry2, tr2 = sigrok_import.evaluate_capture(root, v2_rel)
            self.assertIsNotNone(tr1, entry1)
            self.assertIsNotNone(tr2, entry2)
            self.assertEqual(tr1.label, "uart")
            self.assertEqual(tr2.label, "uart")
            self.assertEqual(tr1.source, "uart/synth_board_v1")
            self.assertEqual(tr2.source, "uart/synth_board_v2")
            self.assertEqual(tr1.time_resolution_ns, 500)
            self.assertEqual(len(tr1.wires), 1, "RTS# decoy channel must not be mapped as UART data")
            self.assertEqual(tr1.wires, tr2.wires)
            self.assertEqual(tr1.duration_ns, tr2.duration_ns)
            self.assertTrue(all(edge_t % tr1.time_resolution_ns == 0
                                for w in tr1.wires for edge_t, _ in w.edges))

            # Must score cleanly under #864's scorer without modifying score.py.
            first_edge = tr1.waveform().first_edge_ns()
            rep = score.score([tr1], [score.Result(tr1.trace_id, "uart", first_edge + 1000)])
            self.assertEqual(rep.wrong, 0)
            self.assertEqual(rep.matrix["uart"]["uart"], 1)

    def test_dmx512_counts_as_uart_not_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)
            dmx = Signal(1)
            t = dmx512.encode_packet(0, [0x55, 0xAA, 0x00, 0xFF, 0x80, 0x40, 0x20, 0x10],
                                     period_ns=4000.0, line=dmx, t0=20_000.0)
            dmx_inv = Signal(0)
            for edge_t, level in dmx.transitions:
                dmx_inv.add(edge_t, 1 - level)
            raw = _sample_signals([dmx, dmx_inv], 2_000_000, int(t + 40_000),
                                  probe_indices=[0, 1], unitsize=1)
            rel = "dmx512/synth_desk/packet.sr"
            _write_sr(root / rel, raw, samplerate="2 MHz",
                      probes={1: "DMX+", 2: "DMX-"}, unitsize=1, total_probes=2)
            entry, tr = sigrok_import.evaluate_capture(root, rel)
            self.assertIsNotNone(tr, entry)
            self.assertEqual(entry["label"], "uart")
            self.assertEqual(tr.label, "uart")
            self.assertEqual(len(tr.wires), 1, "Differential complement DMX- must not duplicate DMX+")

    def test_spi_i2c_can_ws2812_and_unknown_decode_and_mislabelled_folder_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)

            # 1. SPI (with decoy USB D+ wire)
            sclk, mosi, miso, cs = Signal(0), Signal(0), Signal(0), Signal(1)
            t_spi = spi.encode_burst([0x9F, 0x01, 0x02], [0x00, 0xEF, 0x40],
                                     spi.MODES[0], 1000.0, sclk, mosi, miso, cs, t0=5000.0)
            usb_decoy = Signal(1)
            usb_decoy.add(1000.0, 0)
            usb_decoy.add(2000.0, 1)
            raw_spi = _sample_signals([usb_decoy, sclk, mosi, miso, cs], 10_000_000,
                                      int(t_spi + 5000), probe_indices=[0, 1, 2, 3, 4])
            _write_sr(root / "spi/synth_flash/id.sr", raw_spi, samplerate="10 MHz",
                      probes={1: "USB D+", 2: "CLK", 3: "MOSI", 4: "MISO", 5: "CS#"})

            # 2. I2C
            scl, sda = Signal(1), Signal(1)
            t_i2c = i2c.encode_transfer(0x50, False, [0xA5, 0x5A], [True, True],
                                        False, scl, sda, t0=20_000.0)
            raw_i2c = _sample_signals([scl, sda], 1_000_000, int(t_i2c + 20_000))
            _write_sr(root / "i2c/synth_eeprom/write.sr", raw_i2c, samplerate="1 MHz",
                      probes={1: "SCL", 2: "SDA"})

            # 3. CAN 2.0A (500 kbit/s at 10 MHz = 20 samples/bit)
            can_line = Signal(1)
            bits, tail = can_2a.encode_frame(0x123, b"\xDE\xAD\xBE\xEF")
            tail = tail[:1] + [0] + tail[2:]
            tc = 10_000.0
            for b in bits + tail + [1, 1, 1]:
                can_line.add(tc, b)
                tc += 2000.0
            raw_can = _sample_signals([can_line], 10_000_000, int(tc + 20_000))
            _write_sr(root / "can/synth_node/frame.sr", raw_can, samplerate="10 MHz",
                      probes={1: "CAN_RX"})

            # 4. WS2812 (at 25 MHz -> 40 ns period, 10 samples in 400 ns T0H)
            ws_line = Signal(0)
            t_ws = ws2812.encode_frame(ws_line, [(0x12, 0x34, 0x56), (0xAA, 0x55, 0x01)],
                                       60_000.0)
            raw_ws = _sample_signals([ws_line], 25_000_000, int(t_ws + 10_000))
            _write_sr(root / "led/ws2812b_neopixel24/ring_25mhz.sr", raw_ws,
                      samplerate="25 MHz", probes={1: "DATA_IN"})

            # 5. Unknown (1-Wire reset + presence + command byte)
            ow_line = Signal(1)
            tow = 50_000.0
            ow_line.add(tow, 0)
            tow += 500_000.0
            ow_line.add(tow, 1)
            tow += 30_000.0
            ow_line.add(tow, 0)
            tow += 120_000.0
            ow_line.add(tow, 1)
            tow += 50_000.0
            for k in range(8):
                bit = (0xCC >> k) & 1
                ow_line.add(tow, 0)
                low = 8_000.0 if bit else 70_000.0
                ow_line.add(tow + low, 1)
                tow += 80_000.0
            raw_ow = _sample_signals([ow_line], 1_000_000, int(tow + 50_000))
            _write_sr(root / "onewire/synth_ow/rom_skip.sr", raw_ow,
                      samplerate="1 MHz", probes={1: "OWR"})

            # 6. Mislabelled folder: 1-Wire waveform placed inside `i2c/mislabelled/`
            # and idle flat capture placed inside `uart/flat_capture/` must BOTH be dropped!
            _write_sr(root / "i2c/mislabelled/not_i2c.sr", raw_ow,
                      samplerate="1 MHz", probes={1: "SCL", 2: "SDA"})
            _write_sr(root / "uart/flat_capture/idle.sr", b"\xff" * 2000,
                      samplerate="1 MHz", probes={1: "TX"})

            expected = [
                ("spi/synth_flash/id.sr", "spi", 4),
                ("i2c/synth_eeprom/write.sr", "i2c", 2),
                ("can/synth_node/frame.sr", "can", 1),
                ("led/ws2812b_neopixel24/ring_25mhz.sr", "ws2812", 1),
                ("onewire/synth_ow/rom_skip.sr", "unknown", 1),
            ]
            for rel, label, n_wires in expected:
                with self.subTest(rel=rel):
                    entry, tr = sigrok_import.evaluate_capture(root, rel)
                    self.assertIsNotNone(tr, entry)
                    self.assertEqual(tr.label, label)
                    self.assertEqual(len(tr.wires), n_wires)
                    self.assertIsNone(entry["drop_reason"])
                    self.assertTrue(entry["decode_evidence"])
                    if label == "unknown":
                        self.assertIsNone(tr.bit_time_ns)
                    else:
                        self.assertGreater(tr.bit_time_ns, 0.0)

            for bad_rel in ("i2c/mislabelled/not_i2c.sr", "uart/flat_capture/idle.sr"):
                with self.subTest(bad_rel=bad_rel):
                    entry, tr = sigrok_import.evaluate_capture(root, bad_rel)
                    self.assertIsNone(tr)
                    self.assertIsNotNone(entry["drop_reason"])

    def test_too_slow_sampling_rule_drops_undersampled_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)

            # WS2812 T0H=400 ns at 4 MHz (1.6 samples/pulse < 3.0) -> must drop as too_slow
            ws_line = Signal(0)
            t_ws = ws2812.encode_frame(ws_line, [(0x00, 0xFF, 0x55)], 60_000.0)
            raw_ws_4m = _sample_signals([ws_line], 4_000_000, int(t_ws + 10_000))
            _write_sr(root / "led/ws281x/slow_4mhz.sr", raw_ws_4m,
                      samplerate="4 MHz", probes={1: "DATA_IN"})
            entry_ws, tr_ws = sigrok_import.evaluate_capture(root, "led/ws281x/slow_4mhz.sr")
            self.assertIsNone(tr_ws)
            self.assertIn("too_slow", entry_ws["drop_reason"])

            # UART 115200 baud (8681 ns/bit) sampled at 250 kHz (4000 ns -> 2.17 samples/bit < 3.0)
            tx = Signal(1)
            t_u = 20_000.0
            for b in (0x55, 0x55, 0xAA, 0x55):
                t_u = uart.encode_frame(b, 115200, tx, t_u)
            raw_u_slow = _sample_signals([tx], 250_000, int(t_u + 20_000))
            _write_sr(root / "uart/slow_board/slow_250k.sr", raw_u_slow,
                      samplerate="250 kHz", probes={1: "TX"})
            entry_u, tr_u = sigrok_import.evaluate_capture(root, "uart/slow_board/slow_250k.sr")
            self.assertIsNone(tr_u)
            self.assertTrue(
                "too_slow" in entry_u["drop_reason"] or "undecodable" in entry_u["drop_reason"],
                entry_u,
            )

    def test_licence_audit_rejects_non_public_domain_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)

            tx = Signal(1)
            t = uart.encode_frame(0x41, 9600, tx, 200_000.0)
            t = uart.encode_frame(0x42, 9600, tx, t + 200_000.0)
            raw = _sample_signals([tx], 100_000, int(t + 200_000))

            gpl_rel = "uart/gpl_firmware_dump/session.sr"
            _write_sr(root / gpl_rel, raw, samplerate="100 kHz", probes={1: "TX"})
            (root / "uart/gpl_firmware_dump/README").write_text(
                "The binary flashed over this capture is licensed under the GPL, version 3.\n",
                encoding="utf-8",
            )

            pd_rel = "uart/clean_dump/session.sr"
            _write_sr(root / pd_rel, raw, samplerate="100 kHz", probes={1: "TX"})
            (root / "uart/clean_dump/README").write_text(
                " Bootup capture; no proprietary firmware is present.\n",
                encoding="utf-8",
            )

            bad_entry, bad_tr = sigrok_import.evaluate_capture(root, gpl_rel)
            self.assertIsNone(bad_tr)
            self.assertTrue(bad_entry["drop_reason"].startswith("licence:"), bad_entry)

            ok_entry, ok_tr = sigrok_import.evaluate_capture(root, pd_rel)
            self.assertIsNotNone(ok_tr, ok_entry)
            self.assertIn("public domain", ok_entry["licence_basis"].lower())

    def test_hash_mismatch_fails_hard_and_repeated_imports_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_root_readme(root)

            tx1 = Signal(1)
            t1 = uart.encode_frame(0x48, 9600, tx1, 200_000.0)
            t1 = uart.encode_frame(0x69, 9600, tx1, t1 + 200_000.0)
            raw1 = _sample_signals([tx1], 100_000, int(t1 + 200_000))
            sha1 = _write_sr(root / "uart/dev_alpha/a.sr", raw1,
                             samplerate="100 kHz", probes={1: "TX"})

            tx2 = Signal(1)
            t2 = uart.encode_frame(0x31, 19200, tx2, 100_000.0)
            t2 = uart.encode_frame(0x32, 19200, tx2, t2 + 100_000.0)
            raw2 = _sample_signals([tx2], 200_000, int(t2 + 100_000))
            sha2 = _write_sr(root / "uart/dev_beta/b.sr", raw2,
                             samplerate="200 kHz", probes={1: "TX"})

            exam = {"uart/dev_beta"}
            e1, _ = sigrok_import.evaluate_capture(root, "uart/dev_alpha/a.sr",
                                                   expected_sha256=sha1,
                                                   final_exam_folders=exam)
            e2, _ = sigrok_import.evaluate_capture(root, "uart/dev_beta/b.sr",
                                                   expected_sha256=sha2,
                                                   final_exam_folders=exam)
            manifest = {
                "pinned_commit": sigrok_import.PINNED_COMMIT,
                "min_samples_per_pulse": sigrok_import.MIN_SAMPLES_PER_PULSE,
                "captures": [e1, e2],
            }

            run_a_train, _ = sigrok_import.import_captures(
                root, split="train", manifest=manifest,
                final_exam_folders=exam, check_git=False,
            )
            run_b_train, _ = sigrok_import.import_captures(
                root, split="train", manifest=manifest,
                final_exam_folders=exam, check_git=False,
            )
            self.assertEqual(len(run_a_train), 1)
            self.assertEqual(traces.set_bytes(run_a_train), traces.set_bytes(run_b_train))

            run_exam, _ = sigrok_import.import_captures(
                root, split="final_exam", manifest=manifest,
                final_exam_folders=exam, check_git=False,
            )
            self.assertEqual(len(run_exam), 1)
            self.assertEqual(run_exam[0].source, "uart/dev_beta")

            # Tamper with one byte of dev_alpha/a.sr -> must raise HashMismatchError!
            tampered = bytearray((root / "uart/dev_alpha/a.sr").read_bytes())
            tampered[-1] ^= 0x01
            (root / "uart/dev_alpha/a.sr").write_bytes(bytes(tampered))
            with self.assertRaises(sigrok_import.HashMismatchError):
                sigrok_import.import_captures(
                    root, split="train", manifest=manifest,
                    final_exam_folders=exam, check_git=False,
                )

    def test_split_validator_rejects_folder_or_device_group_leakage(self):
        base_entry = {
            "sha256": "a" * 64,
            "licence_basis": "sigrok-dumps root README public-domain dedication",
            "channel_map": [{"wire": 0, "role": "rx", "probe": 1, "name": "TX"}],
            "label": "uart",
            "decode_evidence": {"protocol": "uart", "frames": 2},
            "drop_reason": None,
        }
        # Same device_group on both sides of the split must fail validation!
        leaky_manifest = {
            "pinned_commit": sigrok_import.PINNED_COMMIT,
            "min_samples_per_pulse": sigrok_import.MIN_SAMPLES_PER_PULSE,
            "captures": [
                dict(base_entry, path="uart/hello_world/8n1/a.sr",
                     source_folder="uart/hello_world/8n1",
                     device_group="olimex_stm32-h103", split="train"),
                dict(base_entry, path="uart/hello_world/8e1/b.sr",
                     source_folder="uart/hello_world/8e1",
                     device_group="olimex_stm32-h103", split="final_exam"),
            ],
        }
        with self.assertRaises(sigrok_import.SigrokImportError):
            sigrok_import.validate_manifest_split(
                leaky_manifest, ["uart/hello_world/8e1"], require_all_labels=False,
            )


class CommittedManifestAndHygieneTest(unittest.TestCase):
    def test_committed_manifest_and_final_exam_invariants(self):
        manifest = sigrok_import.load_manifest()
        exam_folders = sigrok_import.load_final_exam_folders()
        self.assertTrue(exam_folders)
        self.assertEqual(len(exam_folders), len(set(exam_folders)),
                         "final_exam_folders.txt has duplicate lines")
        self.assertEqual(exam_folders, sorted(exam_folders),
                         "final_exam_folders.txt should stay sorted")

        self.assertTrue(manifest["pinned_commit"].startswith("0ad13477"))
        self.assertGreaterEqual(manifest["min_samples_per_pulse"], 3.0)
        captures = manifest["captures"]
        self.assertGreaterEqual(len(captures), 700)

        # Full split & schema validation (checks zero source_folder AND zero device_group overlap).
        sigrok_import.validate_manifest_split(manifest, exam_folders, require_all_labels=True)

        required_keys = {
            "path", "sha256", "source_folder", "device_group", "licence_basis",
            "channel_map", "label", "decode_evidence", "split", "drop_reason",
        }
        train_folders = set()
        exam_seen_folders = set()
        train_groups = set()
        exam_groups = set()
        exam_by_label = {label: 0 for label in traces.ANSWERS}

        for entry in captures:
            self.assertTrue(required_keys.issubset(entry.keys()), entry)
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
            self.assertIn(entry["label"], traces.ANSWERS)
            self.assertEqual(entry["source_folder"], str(Path(entry["path"]).parent.as_posix()))
            self.assertEqual(entry["device_group"],
                             sigrok_import.device_group_for(entry["source_folder"]))

            # DMX512 is UART framing per #864's rule.
            if entry["path"].startswith("dmx512/"):
                self.assertEqual(entry["label"], "uart", entry["path"])

            # Known non-PD folders must be excluded on licence grounds.
            if entry["source_folder"] in ("jtag/olimex_stm32-h103", "i2s/2ch-32bit-8khz"):
                self.assertIsNone(entry["split"], entry)
                self.assertTrue((entry["drop_reason"] or "").startswith("licence:"), entry)

            if entry["split"] is None:
                self.assertTrue(entry["drop_reason"], f"dropped capture needs reason: {entry}")
            else:
                self.assertIn(entry["split"], ("train", "final_exam"))
                self.assertIsNone(entry["drop_reason"], entry)
                self.assertTrue(entry["channel_map"], entry)
                self.assertLessEqual(len(entry["channel_map"]), traces.MAX_WIRES)
                self.assertTrue(entry["decode_evidence"], entry)
                if entry["split"] == "final_exam":
                    self.assertIn(entry["source_folder"], exam_folders)
                    exam_seen_folders.add(entry["source_folder"])
                    exam_groups.add(entry["device_group"])
                    exam_by_label[entry["label"]] += 1
                else:
                    self.assertNotIn(entry["source_folder"], exam_folders)
                    train_folders.add(entry["source_folder"])
                    train_groups.add(entry["device_group"])

        self.assertFalse(train_folders & exam_seen_folders)
        self.assertFalse(train_groups & exam_groups)
        self.assertEqual(exam_seen_folders, set(exam_folders))
        for label in traces.ANSWERS:
            self.assertGreater(exam_by_label[label], 0,
                               f"label {label!r} has no held-back final-exam captures")

    def test_can_and_ws2812_reported_as_counts_never_percentages(self):
        manifest = sigrok_import.load_manifest()
        summary = sigrok_import.format_summary(manifest)
        self.assertIn("can", summary.lower())
        self.assertIn("ws2812", summary.lower())
        for line in summary.splitlines():
            low = line.lower()
            if re.search(r"\b(can|ws2812)\b", low) and "|" in line:
                self.assertNotIn("%", line,
                                 f"CAN/WS2812 row must report integer counts, not percentages: {line}")

    def test_contest_frozen_test_set_hash_unchanged_and_no_captures_committed(self):
        # #864's pinned contest test_set.json must remain untouched.
        pinned = generate.pinned()["sets"]
        self.assertEqual(
            pinned["test"]["sha256"],
            "ad5fec91a718bf960d8d8cbf83abd601ef1b69a82abff1e383312d162c41469e",
        )
        self.assertEqual(
            pinned["switch"]["sha256"],
            "a800930159014cdc90adea80434a85d0850787bb0232376480314f2d1c405ded",
        )
        # No raw .sr files or converted real-trace .jsonl dumps committed anywhere in repo.
        sr_in_repo = [
            p.relative_to(REPO_ROOT)
            for p in REPO_ROOT.rglob("*.sr")
            if ".git" not in p.parts and ".loom" not in p.parts
        ]
        jsonl_in_classifier = list((VERIFICATION_DIR / "classifier").rglob("*.jsonl"))
        self.assertEqual(sr_in_repo, [], f"Raw .sr captures must never be committed: {sr_in_repo}")
        self.assertEqual(jsonl_in_classifier, [],
                         f"Converted trace files must not be committed: {jsonl_in_classifier}")


if __name__ == "__main__":
    unittest.main()
