#!/usr/bin/env python3
"""Self-test for scripts/check_roster.py and firmware/roster.json (issue #890).

Covers the committed protocol roster against DR 0010 and every committed
assembly image under firmware/asm/, plus negative controls that must fail:
  - a missing firmware image path,
  - 5 lanes in one direction (> #887's 4x4 lane limit),
  - a one-way protocol family marked or counted as a conversation,
  - a pin or signal-role mismatch against DR 0010,
  - an I²S receiver descriptor that drifts from DR 0010's `i2s_rx` phase or
    from the assembled `i2s_rx.asm` word count (#907),
  - a misreported `halts` flag against `.asm` CFG reachability (including
    unreachable data-table `HALT` markers in ws2812.asm / nec_ir.asm),
  - drift in the low-speed USB receiver's four bank images (#913),
  - drift in the SWD target's linked four-page image (#895),
  - claiming `meets_value_dependent_reply` on 1-Wire / SWD while their
    committed initiators send fixed values, and
  - a missing required field on an end descriptor.

Standard library only.

Run:
    python3 scripts/test_check_roster.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import check_roster  # noqa: E402


class CheckRosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        roster_path = REPO_ROOT / check_roster.DEFAULT_ROSTER
        cls.base_roster = json.loads(roster_path.read_text(encoding="utf-8"))

    def run_checker_on_data(
        self,
        roster_data: dict,
        *,
        asm_overrides: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        """Validate `roster_data` against REPO_ROOT (with optional .asm overrides)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            roster_file = tmp / "roster.json"
            roster_file.write_text(json.dumps(roster_data, indent=2) + "\n", encoding="utf-8")

            root = REPO_ROOT
            if asm_overrides:
                root = tmp / "repo"
                (root / "firmware" / "asm").mkdir(parents=True)
                (root / "spec" / "decision-records").mkdir(parents=True)
                for src_asm in (REPO_ROOT / "firmware" / "asm").glob("*.asm"):
                    rel = f"firmware/asm/{src_asm.name}"
                    target = root / rel
                    if rel in asm_overrides:
                        target.write_text(asm_overrides[rel], encoding="utf-8")
                    else:
                        target.symlink_to(src_asm)
                (root / "firmware" / "asm" / "swd_target").symlink_to(
                    REPO_ROOT / "firmware" / "asm" / "swd_target")
                (root / "firmware" / "build").symlink_to(REPO_ROOT / "firmware" / "build")
                for directory in check_roster.BANKED_IMAGE_DIRS:
                    (root / directory).parent.mkdir(parents=True, exist_ok=True)
                    (root / directory).symlink_to(REPO_ROOT / directory)
                dr0010 = "spec/decision-records/0010-protocol-pin-roles.md"
                (root / dr0010).symlink_to(REPO_ROOT / dr0010)
                dr0030 = "spec/decision-records/0030-emulator-pin-map-and-flash-layout.md"
                (root / dr0030).symlink_to(REPO_ROOT / dr0030)

            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = check_roster.main(
                    ["--repo-root", str(root), "--roster", str(roster_file)]
                )
            return rc, out.getvalue() + err.getvalue()

    def family_by_id(self, roster: dict, fam_id: str) -> dict:
        for fam in roster["families"]:
            if fam["id"] == fam_id:
                return fam
        self.fail(f"missing family id {fam_id!r}")

    def test_committed_roster_passes(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = check_roster.main(["--repo-root", str(REPO_ROOT)])
        combined = out.getvalue() + err.getvalue()
        self.assertEqual(rc, 0, combined)

        families = self.base_roster["families"]
        shipped = [f for f in families if f["shipped_on_main"]]
        non_shipped = [f for f in families if not f["shipped_on_main"]]
        self.assertEqual(len(shipped), 16)
        self.assertEqual({f["id"] for f in non_shipped}, {"10base_t"})

        # Verify subtle code-reality cases explicitly called out in #890:
        # 1. ws2812.asm and nec_ir.asm contain unreachable data-table HALT words
        #    (0xF000 frame markers), so executable CFG halts must be False.
        ws2812 = self.family_by_id(self.base_roster, "ws2812")
        self.assertFalse(ws2812["board_a"]["current_behavior"]["halts"])
        self.assertTrue(ws2812["board_a"]["current_behavior"]["loops"])

        nec_ir = self.family_by_id(self.base_roster, "nec_ir")
        self.assertFalse(nec_ir["board_a"]["current_behavior"]["halts"])
        self.assertFalse(nec_ir["board_b"]["current_behavior"]["halts"])
        self.assertTrue(bool(nec_ir["carrier_bridge_note"]))

        # 2. midi_rx.asm exists on main and loops forever; midi_tx.asm halts.
        midi = self.family_by_id(self.base_roster, "midi")
        self.assertEqual(midi["board_a"]["image"], "firmware/asm/midi_tx.asm")
        self.assertTrue(midi["board_a"]["current_behavior"]["halts"])
        self.assertEqual(midi["board_b"]["image"], "firmware/asm/midi_rx.asm")
        self.assertFalse(midi["board_b"]["current_behavior"]["halts"])

        # 2b. dmx512_tx.asm and dmx512_rx.asm (#906) both loop forever (1/0 one-way lanes).
        dmx = self.family_by_id(self.base_roster, "dmx512")
        self.assertEqual(dmx["board_a"]["image"], "firmware/asm/dmx512_tx.asm")
        self.assertFalse(dmx["board_a"]["current_behavior"]["halts"])
        self.assertEqual(dmx["board_b"]["image"], "firmware/asm/dmx512_rx.asm")
        self.assertEqual(dmx["board_b"]["words"], 158)
        self.assertFalse(dmx["board_b"]["current_behavior"]["halts"])
        self.assertEqual(dmx["board_b"]["lanes"], [])
        constraints = " ".join(dmx["board_b"]["engine_constraints"])
        self.assertIn("PIN_UO_MASK = 0xFF", constraints)
        self.assertIn("PIN_UIO_MASK = 0xE0", constraints)
        self.assertNotIn("or 0x00", constraints)

        # 2c. i2s_tx.asm and i2s_rx.asm (#907) are the I2S pair (3/0 one-way
        #     lanes): the receiver reads WS, BCLK and SD on ui_in[2..4] in one
        #     IN and strobes its four bytes on uio[4..7], per DR 0010's
        #     `i2s_rx` phase.
        i2s = self.family_by_id(self.base_roster, "i2s")
        self.assertEqual(i2s["board_a"]["image"], "firmware/asm/i2s_tx.asm")
        self.assertEqual(i2s["board_b"]["image"], "firmware/asm/i2s_rx.asm")
        self.assertEqual(i2s["board_b"]["words"], 250)
        self.assertFalse(i2s["board_b"]["current_behavior"]["halts"])
        self.assertEqual(i2s["board_b"]["current_behavior"]["payload"], "receiver_only")
        self.assertEqual(i2s["board_b"]["lanes"], [])
        self.assertEqual(i2s["board_b"]["speed_cycles_per_bit"], 16)
        self.assertEqual(
            [(p["signal"], p["pin"]) for p in i2s["board_b"]["pins"]],
            [
                ("RX_WS", "ui_in[2]"),
                ("RX_BCLK", "ui_in[3]"),
                ("RX_SD", "ui_in[4]"),
                ("L_HI_STB", "uio[4]"),
                ("L_LO_STB", "uio[5]"),
                ("R_HI_STB", "uio[6]"),
                ("R_LO_STB", "uio[7]"),
            ],
        )
        i2s_constraints = " ".join(i2s["board_b"]["engine_constraints"])
        self.assertIn("PIN_UO_MASK = 0xFF", i2s_constraints)
        self.assertIn("PIN_UIO_MASK = 0xF0", i2s_constraints)

        # 3. 1-Wire and SWD must NOT claim value-dependent reply while their
        #    initiators send fixed sequences.
        for fam_id in ("onewire", "swd"):
            fam = self.family_by_id(self.base_roster, fam_id)
            self.assertFalse(fam["success_criterion"]["meets_value_dependent_reply"])
            self.assertEqual(fam["success_criterion"]["kind"], "changing_read_reply")
            self.assertTrue(bool(fam["success_criterion"]["initiator_limitation"]))

        # 4. The DALI control gear (#895) loops forever on Board B.
        dali = self.family_by_id(self.base_roster, "dali")
        self.assertEqual(dali["board_b"]["image"], "firmware/asm/dali_gear.asm")
        self.assertEqual(dali["board_b"]["words"], 248)
        self.assertFalse(dali["board_b"]["current_behavior"]["halts"])
        self.assertTrue(dali["board_b"]["current_behavior"]["loops"])

        # 5. One-way families are never counted as conversations.
        one_way = [f for f in families if f["demo_mode"] == "one-way"]
        self.assertEqual(len(one_way), 5)
        for fam in one_way:
            self.assertFalse(fam["counts_as_conversation"])
            self.assertFalse(fam["success_criterion"]["meets_value_dependent_reply"])
            self.assertEqual(fam["success_criterion"]["kind"], "decoded_value_match")

        # 5. Issue #893 Phase 2 deliverables: modbus_client.asm and spi_device_mode{0..3}.asm
        #    are populated on DR 0030's bus-row wires (uio[4..7]).
        modbus = self.family_by_id(self.base_roster, "modbus_rtu")
        self.assertEqual(modbus["board_a"]["image"], "firmware/asm/modbus_client.asm")
        self.assertEqual(modbus["board_a"]["words"], 215)
        self.assertFalse(modbus["board_a"]["current_behavior"]["halts"])
        self.assertIsNone(modbus["board_a"]["tracking_issue"])

        spi_fam = self.family_by_id(self.base_roster, "spi")
        self.assertEqual(spi_fam["board_b"]["image"], "firmware/asm/spi_device_mode0.asm")
        self.assertEqual(spi_fam["board_b"]["words"], 60)
        self.assertEqual(spi_fam["board_b"]["speed_cycles_per_bit"], 34)
        self.assertFalse(spi_fam["board_b"]["current_behavior"]["halts"])
        self.assertIsNone(spi_fam["board_b"]["tracking_issue"])
        self.assertEqual(
            [a["image"] for a in spi_fam["board_b"]["alternate_images"]],
            [
                "firmware/asm/spi_device_mode1.asm",
                "firmware/asm/spi_device_mode2.asm",
                "firmware/asm/spi_device_mode3.asm",
            ],
        )

    def test_missing_image_path_fails(self) -> None:
        mutated = copy.deepcopy(self.base_roster)
        uart = self.family_by_id(mutated, "uart")
        uart["board_a"]["image"] = "firmware/asm/nonexistent_uart_peer.asm"
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("nonexistent_uart_peer.asm", output)

    def test_five_lanes_in_one_direction_fails(self) -> None:
        # Case A: 5 lanes A->B with fits_4x4_lanes still True.
        mutated_a = copy.deepcopy(self.base_roster)
        spi_a = self.family_by_id(mutated_a, "spi")
        spi_a["lanes_a_to_b"] = 5
        spi_a["board_a"]["lanes"] = ["CS", "MOSI", "SCLK", "EXTRA0", "EXTRA1"]
        rc_a, out_a = self.run_checker_on_data(mutated_a)
        self.assertEqual(rc_a, 1, out_a)
        self.assertIn("lanes_a_to_b", out_a)

        # Case B: 5 lanes A->B with fits_4x4_lanes flipped to False on an active family.
        mutated_b = copy.deepcopy(mutated_a)
        self.family_by_id(mutated_b, "spi")["fits_4x4_lanes"] = False
        rc_b, out_b = self.run_checker_on_data(mutated_b)
        self.assertEqual(rc_b, 1, out_b)
        self.assertIn("4", out_b)

        # Case C: 5 lanes B->A.
        mutated_c = copy.deepcopy(self.base_roster)
        i2c = self.family_by_id(mutated_c, "i2c")
        i2c["lanes_b_to_a"] = 5
        i2c["board_b"]["lanes"] = ["SCL", "SDA", "EXTRA0", "EXTRA1", "EXTRA2"]
        rc_c, out_c = self.run_checker_on_data(mutated_c)
        self.assertEqual(rc_c, 1, out_c)
        self.assertIn("lanes_b_to_a", out_c)

    def test_one_way_marked_as_conversation_fails(self) -> None:
        # Even if both demo_mode and counts_as_conversation are flipped on a
        # one-way protocol (e.g. ws2812 or midi), check_roster must reject it.
        mutated = copy.deepcopy(self.base_roster)
        ws = self.family_by_id(mutated, "ws2812")
        ws["demo_mode"] = "conversation"
        ws["counts_as_conversation"] = True
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("ws2812", output)

        # Counting a one-way row as a conversation while leaving demo_mode="one-way"
        # must also fail.
        mutated2 = copy.deepcopy(self.base_roster)
        midi = self.family_by_id(mutated2, "midi")
        midi["counts_as_conversation"] = True
        rc2, output2 = self.run_checker_on_data(mutated2)
        self.assertEqual(rc2, 1, output2)
        self.assertIn("counts_as_conversation", output2)

    def test_pin_mismatch_vs_dr0010_fails(self) -> None:
        # Wrong pin index vs DR 0010.
        mutated = copy.deepcopy(self.base_roster)
        uart = self.family_by_id(mutated, "uart")
        uart["board_a"]["pins"][0]["pin"] = "uo_out[1]"
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("DR 0010", output)

        # Wrong signal role name vs DR 0010.
        mutated2 = copy.deepcopy(self.base_roster)
        i2c = self.family_by_id(mutated2, "i2c")
        i2c["board_a"]["pins"][0]["signal"] = "MOSI"
        rc2, output2 = self.run_checker_on_data(mutated2)
        self.assertEqual(rc2, 1, output2)
        self.assertIn("DR 0010", output2)

    def test_pin_mismatch_vs_dr0030_bus_row_fails(self) -> None:
        mutated = copy.deepcopy(self.base_roster)
        spi_fam = self.family_by_id(mutated, "spi")
        spi_fam["board_b"]["pins"][0]["pin"] = "uio[0]"  # flash CS instead of bus-row uio[4]
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("DR 0030", output)

        mutated2 = copy.deepcopy(self.base_roster)
        modbus = self.family_by_id(mutated2, "modbus_rtu")
        modbus["board_a"]["pins"][0]["pin"] = "ui_in[1]"  # DR 0010 RX instead of bus-row uio[6]
        rc2, output2 = self.run_checker_on_data(mutated2)
        self.assertEqual(rc2, 1, output2)
        self.assertIn("DR 0030", output2)

    def test_i2s_rx_receiver_mismatch_fails(self) -> None:
        # Case A: the sender's role name on the receiver's WS input.
        mutated = copy.deepcopy(self.base_roster)
        i2s = self.family_by_id(mutated, "i2s")
        i2s["board_b"]["pins"][0]["signal"] = "WS"
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("i2s_rx.asm", output)
        self.assertIn("DR 0010", output)

        # Case B: a byte strobe pin dropped from the descriptor.
        mutated2 = copy.deepcopy(self.base_roster)
        self.family_by_id(mutated2, "i2s")["board_b"]["pins"].pop()
        rc2, output2 = self.run_checker_on_data(mutated2)
        self.assertEqual(rc2, 1, output2)
        self.assertIn("i2s_rx.asm", output2)
        self.assertIn("DR 0010", output2)

        # Case C: word count drifted from the assembled image.
        mutated3 = copy.deepcopy(self.base_roster)
        self.family_by_id(mutated3, "i2s")["board_b"]["words"] = 256
        rc3, output3 = self.run_checker_on_data(mutated3)
        self.assertEqual(rc3, 1, output3)
        self.assertIn("i2s_rx.asm declares words=256", output3)

    def test_misreported_halts_flag_fails(self) -> None:
        # Case A: halting image (uart_tx.asm) misreported as halts=False.
        mutated_a = copy.deepcopy(self.base_roster)
        uart = self.family_by_id(mutated_a, "uart")
        uart["board_a"]["current_behavior"]["halts"] = False
        uart["board_a"]["current_behavior"]["loops"] = True
        rc_a, out_a = self.run_checker_on_data(mutated_a)
        self.assertEqual(rc_a, 1, out_a)
        self.assertIn("halts", out_a)

        # Case B: looping image with unreachable data-table HALT (ws2812.asm)
        # misreported as halts=True.
        mutated_b = copy.deepcopy(self.base_roster)
        ws = self.family_by_id(mutated_b, "ws2812")
        ws["board_a"]["current_behavior"]["halts"] = True
        ws["board_a"]["current_behavior"]["loops"] = False
        rc_b, out_b = self.run_checker_on_data(mutated_b)
        self.assertEqual(rc_b, 1, out_b)
        self.assertIn("halts", out_b)

        # Case C: .asm source edited to execute HALT while roster still claims halts=False.
        ws_src = (REPO_ROOT / "firmware/asm/ws2812.asm").read_text(encoding="utf-8")
        ws_halting = ws_src.replace("JMP   bit", "HALT", 1)
        rc_c, out_c = self.run_checker_on_data(
            copy.deepcopy(self.base_roster),
            asm_overrides={"firmware/asm/ws2812.asm": ws_halting},
        )
        self.assertEqual(rc_c, 1, out_c)
        self.assertIn("halts", out_c)

    def test_fixed_initiator_value_dependent_claim_fails(self) -> None:
        for fam_id in ("onewire", "swd"):
            mutated = copy.deepcopy(self.base_roster)
            fam = self.family_by_id(mutated, fam_id)
            fam["success_criterion"]["kind"] = "value_dependent_reply"
            fam["success_criterion"]["meets_value_dependent_reply"] = True
            rc, output = self.run_checker_on_data(mutated)
            self.assertEqual(rc, 1, output)
            self.assertIn(fam_id, output)

    def test_missing_required_end_field_fails(self) -> None:
        mutated = copy.deepcopy(self.base_roster)
        can = self.family_by_id(mutated, "can_2a")
        del can["board_a"]["engine_constraints"]
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("engine_constraints", output)

    def test_exclusion_word_or_halts_mismatch_fails(self) -> None:
        exclusions = self.base_roster.get("exclusions", [])
        self.assertTrue(
            any(e.get("image") == "firmware/asm/classify_rules.asm" for e in exclusions),
            "classify_rules.asm must be documented in roster.json exclusions",
        )
        mutated = copy.deepcopy(self.base_roster)
        for ex in mutated["exclusions"]:
            if ex["image"] == "firmware/asm/classify_rules.asm":
                ex["halts"] = False
        rc, output = self.run_checker_on_data(mutated)
        self.assertEqual(rc, 1, output)
        self.assertIn("classify_rules.asm", output)

    def test_usb_ls_rx_bank_set_drift_fails(self) -> None:
        """DR 0035 (#913): the four bank images are checked as one set."""
        cases = (
            ("words", lambda b: b["bank_images"][3].update(words=249), "declares words=249"),
            ("missing bank set", lambda b: b.pop("bank_images"), "bank_images"),
            ("extra bank", lambda b: b["bank_images"].append(dict(b["bank_images"][0], bank=4)),
             "four banks"),
            ("dropped bank", lambda b: b["bank_images"].pop(), "is not listed"),
            ("bank order", lambda b: b["bank_images"][1].update(bank=2), "expected 1"),
            ("pin", lambda b: b["pins"][0].update(pin="uio[2]"), "do not match"),
        )
        for name, mutate, needle in cases:
            with self.subTest(name):
                mutated = copy.deepcopy(self.base_roster)
                mutate(self.family_by_id(mutated, "usb_ls")["board_b"])
                rc, output = self.run_checker_on_data(mutated)
                self.assertEqual(rc, 1, output)
                self.assertIn(needle, output)

    def test_swd_target_linked_image_drift_fails(self) -> None:
        """#895: a linked image is checked against its pages and DR 0030's bus row."""
        swd = self.family_by_id(self.base_roster, "swd")["board_b"]
        self.assertEqual(swd["image"], "firmware/build/swd_target.hex")
        self.assertEqual(swd["words"], 1009)
        cases = (
            ("words", lambda b: b.update(words=256), "linked word count is 1009"),
            ("halts", lambda b: b["current_behavior"].update(halts=True, loops=False), "halts=False"),
            ("pin", lambda b: b["pins"][0].update(pin="uio[2]"), "DR 0030's bus row"),
            ("page order", lambda b: b["page_images"].reverse(), "not what its page_images link to"),
            ("dropped page", lambda b: b["page_images"].pop(), "failed to link"),
            ("missing page", lambda b: b["page_images"].__setitem__(0, "firmware/asm/swd_target/x.asm"),
             "missing firmware file"),
            ("other image", lambda b: b.update(image="firmware/build/swd_probe.hex"),
             "not what its page_images link to"),
            ("no pages", lambda b: b.pop("page_images"), "must be an .asm file"),
        )
        for name, mutate, needle in cases:
            with self.subTest(name):
                mutated = copy.deepcopy(self.base_roster)
                mutate(self.family_by_id(mutated, "swd")["board_b"])
                rc, output = self.run_checker_on_data(mutated)
                self.assertEqual(rc, 1, output)
                self.assertIn(needle, output)

    def test_linked_image_halt_is_found_across_pages(self) -> None:
        """A HALT reached only through a RUN into another page counts as halting."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "firmware/asm/two").mkdir(parents=True)
            (root / "firmware/build").mkdir()
            one = "        LDI R0, page(b)\n        WCTL PM_PAGE, R0\n        LDI R0, at(b.go)\n        WCTL RUN, R0\n"
            for body, want in (("go:     HALT\n", True), ("        HALT\ngo:     JMP go\n", False)):
                sources = {"a": one, "b": body}
                for name, text in sources.items():
                    (root / f"firmware/asm/two/{name}.asm").write_text(text, encoding="utf-8")
                words, _ = check_roster.pages_tool.link(list(sources.items()))
                (root / "firmware/build/two.hex").write_text(
                    "".join(f"{w:04X}\n" for w in words), encoding="utf-8")
                end = {"image": "firmware/build/two.hex", "words": len(words),
                       "page_images": [f"firmware/asm/two/{n}.asm" for n in sources]}
                for claimed in (True, False):
                    errors: list[str] = []
                    check_roster.validate_linked_image(
                        root=root, emu_table={}, family="x", end=end, halts=claimed,
                        pins=[], where="end", errors=errors)
                    self.assertEqual(bool(errors), claimed != want, errors)


if __name__ == "__main__":
    unittest.main()
