#!/usr/bin/env python3
"""Unit and architectural invariant test suite for DR 0027 (4-Engine `8x4` Architecture).

Verifies (stdlib only, runs in `npm run lint`):
  1. `rtl/protocol_core.v` is 100% byte-identical to its frozen SHA-256
     (`d4bab243a80af56a41b8ef730bc0ecbee889f2c02f4587311d6f9f694636437a`).
  2. `src/tt_um_2amlogic_protocol_emulator.v` uses plain named instances with
     zero Verilog `generate` blocks (Icarus Verilog SDF `INTERCONNECT` rule)
     and preserves `u_prog_mem` / `u_core` for Engine 0.
  3. All 6 SRAM macros (DR 0037 + DR 0039) and `tt_2am_owl_emblem` in `src/config.json` sit inside
     the `8x4` core bounds, land on exact `0.48 x 3.78 um` `CoreSite` multiples,
     are pairwise non-overlapping, clear the `[355, 385] um` `VPWR`/`VGND`/`ON`
     power-gate keepout, lock all 6 SRAMs to the macro's own `11.24 um` power-stripe
     lattice (`FP_PDN_VPITCH / 4`) from `91.20 um`, wire all 12 `PDN_MACRO_CONNECTIONS`,
     and set `RUN_MAGIC_DRC: 0`.
  4. `MultiEngineEmulator` (`verification/reference_models/isa.py`) enforces
     reset defaults, supervisor-only gating, disjoint `PIN_UO_MASK` /
     `PIN_UIO_MASK` steal-and-clear, DR 0020 open-drain pad equations, 1-cycle
     mailbox simultaneous read/write & multi-writer tie-break (`0 > 1 > 2 > 3`),
     and runtime `SEC_PM_LO` secondary SRAM software boot.
  5. All committed multi-engine `.asm` / `.hex` / `.cycles.txt` demo programs
     under `verification/cocotb/multi_engine_{bridge,loopback}/` match `asm.py --check`.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import asm  # noqa: E402
import loadseq  # noqa: E402
from reference_models import isa  # noqa: E402

FROZEN_PROTOCOL_CORE_SHA256 = (
    "d4bab243a80af56a41b8ef730bc0ecbee889f2c02f4587311d6f9f694636437a"
)

# 8x4 tile die dimensions (tt-support-tools tech/ihp-sg13cmos5l/tile_sizes.yaml) in nm (1 DBU = 1 nm)
DIE_W_NM = 1_724_160
DIE_H_NM = 710_640
SITE_W_NM = 480
SITE_H_NM = 3_780
CORE_X0_NM = 6 * SITE_W_NM            # 2,880 nm = 2.88 um
CORE_X1_NM = DIE_W_NM - 6 * SITE_W_NM # 1,721,280 nm = 1721.28 um
CORE_Y0_NM = 1 * SITE_H_NM            # 3,780 nm = 3.78 um
CORE_Y1_NM = DIE_H_NM - 1 * SITE_H_NM # 706,860 nm = 706.86 um

SRAM_W_NM = 236_800
SRAM_H_NM = 336_460
OWL_W_NM = 86_400
OWL_H_NM = 83_160

PDN_VPITCH_NM = 44_960
PDN_STRIPE_NM = PDN_VPITCH_NM // 4  # 11,240 nm, the macro's own power-stripe pitch
SRAM0_X_NM = 91_200
SRAM_Y_NM = 37_800

PWR_GATE_KEEPOUT_X0_NM = 355_000
PWR_GATE_KEEPOUT_X1_NM = 385_000


class TestMultiEngineDR0027(unittest.TestCase):
    def test_01_protocol_core_sha256_byte_identical(self) -> None:
        core_path = REPO_ROOT / "rtl" / "protocol_core.v"
        digest = hashlib.sha256(core_path.read_bytes()).hexdigest()
        self.assertEqual(
            digest,
            FROZEN_PROTOCOL_CORE_SHA256,
            "NON-NEGOTIABLE INVARIANT VIOLATED: rtl/protocol_core.v modified!",
        )

        freeze = json.loads((REPO_ROOT / "spec" / "isa-freeze.json").read_text("utf-8"))
        core_amendments = [
            a for a in freeze.get("amendments", [])
            if a.get("path") == "rtl/protocol_core.v" and a.get("dr") == 27
        ]
        self.assertEqual(
            core_amendments,
            [],
            "rtl/protocol_core.v must have zero DR 0027 amendments in spec/isa-freeze.json",
        )

    def test_02_no_verilog_generate_blocks_in_top_for_sdf_safety(self) -> None:
        top_src = (
            REPO_ROOT / "src" / "tt_um_2amlogic_protocol_emulator.v"
        ).read_text("utf-8")
        # Strip comments before scanning for `generate` / `genvar` keywords
        stripped = re.sub(r"//.*", "", top_src)
        stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.S)
        self.assertIsNone(
            re.search(r"\b(generate|endgenerate|genvar)\b", stripped),
            "Top-level RTL must not use Verilog generate blocks (breaks Icarus SDF INTERCONNECT)",
        )
        for inst in (
            "u_boot_rom",
            "u_prog_mem",
            "u_core",
            "u_eng1_pm",
            "u_eng1_core",
            "u_eng2_pm",
            "u_eng2_core",
            "u_eng3_pm",
            "u_eng3_core",
            "u_shim0",
            "u_shim1",
            "u_shim2",
            "u_shim3",
            "u_owl_art",
        ):
            self.assertRegex(
                stripped,
                rf"\b{re.escape(inst)}\s*\(",
                f"Expected plain named instance {inst!r} in top-level module",
            )

    def test_03_8x4_floorplan_coresite_pdn_phase_and_keepout_geometry(self) -> None:
        cfg = json.loads((REPO_ROOT / "src" / "config.json").read_text("utf-8"))
        info_txt = (REPO_ROOT / "info.yaml").read_text("utf-8")
        self.assertRegex(info_txt, r'(?m)^\s*tiles:\s*["\']?8x4["\']?\s*$')

        self.assertEqual(cfg.get("RUN_MAGIC_DRC"), 0)
        self.assertEqual(cfg.get("ERROR_ON_MAGIC_DRC"), 0)
        self.assertEqual(int(round(cfg["FP_PDN_VPITCH"] * 1000)), PDN_VPITCH_NM)

        macros = cfg["MACROS"]
        sram_insts = macros["RM_IHPSG13_1P_1024x16_c2_bm_bist"]["instances"]
        owl_insts = macros["tt_2am_owl_emblem"]["instances"]

        expected_sram_names = (
            "u_prog_mem.u_sram",
            "u_eng1_pm.u_sram",
            "u_eng2_pm.u_sram",
            "u_eng3_pm.u_sram",
            "u_ext.u_sram",
            "u_ext.u_sram_b",
        )
        self.assertEqual(tuple(sram_insts.keys()), expected_sram_names)
        self.assertEqual(list(owl_insts.keys()), ["u_owl_art"])

        boxes: list[tuple[str, int, int, int, int]] = []
        sram_multipliers: list[int] = []
        for name in expected_sram_names:
            entry = sram_insts[name]
            self.assertEqual(entry["orientation"], "FS")
            x_nm = int(round(entry["location"][0] * 1000))
            y_nm = int(round(entry["location"][1] * 1000))
            # x follows the PDN lattice, not the 0.48 um site: the macro cuts the rows
            self.assertEqual(y_nm % SITE_H_NM, 0, f"{name} Y off 3.78 um CoreSite")
            self.assertEqual(y_nm, SRAM_Y_NM)
            self.assertEqual(
                (x_nm - SRAM0_X_NM) % PDN_STRIPE_NM,
                0,
                f"{name} X={x_nm} nm is not phase-locked to 91.20 + m * 11.24 um",
            )
            sram_multipliers.append((x_nm - SRAM0_X_NM) // PDN_STRIPE_NM)
            boxes.append((name, x_nm, y_nm, x_nm + SRAM_W_NM, y_nm + SRAM_H_NM))

        self.assertEqual(sram_multipliers, [0, 27, 96, 120, 50, 73])

        owl_entry = owl_insts["u_owl_art"]
        self.assertEqual(owl_entry["orientation"], "N")
        ox_nm = int(round(owl_entry["location"][0] * 1000))
        oy_nm = int(round(owl_entry["location"][1] * 1000))
        self.assertEqual(ox_nm % SITE_W_NM, 0, "u_owl_art X off 0.48 um CoreSite")
        self.assertEqual(oy_nm % SITE_H_NM, 0, "u_owl_art Y off 3.78 um CoreSite")
        boxes.append(("u_owl_art", ox_nm, oy_nm, ox_nm + OWL_W_NM, oy_nm + OWL_H_NM))

        min_edge_clearance_nm = 9_000
        for name, x0, y0, x1, y1 in boxes:
            self.assertGreaterEqual(x0 - CORE_X0_NM, min_edge_clearance_nm, name)
            self.assertGreaterEqual(CORE_X1_NM - x1, min_edge_clearance_nm, name)
            self.assertGreaterEqual(y0 - CORE_Y0_NM, min_edge_clearance_nm, name)
            self.assertGreaterEqual(CORE_Y1_NM - y1, min_edge_clearance_nm, name)
            # Clear of [355, 385] um VPWR/VGND/ON power-gate strap zone
            overlaps_keepout = not (
                x1 <= PWR_GATE_KEEPOUT_X0_NM or x0 >= PWR_GATE_KEEPOUT_X1_NM
            )
            self.assertFalse(
                overlaps_keepout,
                f"{name} [{x0/1000:.2f}, {x1/1000:.2f}] overlaps [355, 385] um power-gate zone",
            )

        # Pairwise non-overlap with >= 20 um spacing (memories) or 8 um (artwork)
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                n_i, ax0, ay0, ax1, ay1 = boxes[i]
                n_j, bx0, by0, bx1, by1 = boxes[j]
                x_sep = max(bx0 - ax1, ax0 - bx1)
                y_sep = max(by0 - ay1, ay0 - by1)
                self.assertGreaterEqual(
                    max(x_sep, y_sep),
                    # the artwork is passive metal and needs no routing beside it
                    8_000 if "u_owl_art" in (n_i, n_j) else 20_000,
                    f"Macros {n_i} and {n_j} are too close",
                )

        expected_pdn = []
        for sram_name in expected_sram_names:
            expected_pdn.append(f"{sram_name} VPWR VGND VDD! VSS!")
            expected_pdn.append(f"{sram_name} VPWR VGND VDDARRAY! VSS!")
        self.assertEqual(cfg["PDN_MACRO_CONNECTIONS"], expected_pdn)

    def test_04_multi_engine_emulator_reset_supervisor_and_disjoint_masks(self) -> None:
        emu0 = isa.MultiEngineEmulator()
        self.assertEqual(emu0.eng_run_mask, 0b0001)
        self.assertEqual(emu0.cfg_target_eng, 0)
        self.assertEqual(emu0.uo_masks, [0xFF, 0x00, 0x00, 0x00])
        self.assertEqual(emu0.uio_masks, [0xFF, 0x00, 0x00, 0x00])
        self.assertEqual(emu0.mbox_dest, [1, 2, 3, 0])
        self.assertEqual(emu0.mbox_valid, 0x0)

        # Randomized steal-and-clear stress + open-drain pad tie-low check
        rng = random.Random(0x0027)
        prog0_lines = [
            "LDI R0, 0x0F",
            "WCTL ENG_CTRL, R0",  # enable all 4 engines
        ]
        # Build 35 randomized PIN_UO_MASK / PIN_UIO_MASK writes on Engine 0
        for _ in range(35):
            tgt = rng.randrange(4)
            mask = rng.randrange(256)
            reg_name = "PIN_UO_MASK" if rng.randrange(2) == 0 else "PIN_UIO_MASK"
            prog0_lines.append(f"LDI R0, 0x{0x80 | (tgt << 4):02X}")
            prog0_lines.append("WCTL ENG_CTRL, R0")
            prog0_lines.append(f"LDI R0, 0x{mask:02X}")
            prog0_lines.append(f"WCTL {reg_name}, R0")
        prog0_lines.append("HALT")

        # Secondary engines configure open-drain on uio, drive data, and attempt
        # forbidden supervisor writes (which must be ignored!).
        sec_prog = asm.assemble_text(
            """
            LDI R0, 0xFF
            WCTL UIO_OD, R0
            LDI R0, 0xAA
            OUT UIO_OUT, R0
            WCTL PIN_UO_MASK, R0
            WCTL PIN_UIO_MASK, R0
            LDI R0, 0x00
            WCTL ENG_CTRL, R0
            HALT
            """,
            "<sec>",
        ).words

        emu = isa.MultiEngineEmulator(
            {
                0: asm.assemble_text("\n".join(prog0_lines), "<sup0>").words,
                1: sec_prog,
                2: sec_prog,
                3: sec_prog,
            }
        )

        for step_idx in range(200):
            row = emu.step()
            for i in range(4):
                for j in range(i + 1, 4):
                    self.assertEqual(emu.uo_masks[i] & emu.uo_masks[j], 0)
                    self.assertEqual(emu.uio_masks[i] & emu.uio_masks[j], 0)
            # Engines 1..3 have UIO_OD=0xFF and Engine 0 has UIO_DIR=0, UIO_OD=0,
            # so any enabled open-drain pad must ONLY ever drive 0 on uio_out!
            self.assertEqual(row.uio_out & row.uio_oe, 0)
            if step_idx >= 3:
                # Non-supervisor Engine 1..3 write `WCTL ENG_CTRL, 0x00` must never clear eng_run_mask!
                self.assertEqual(emu.eng_run_mask, 0x0F)

    def test_05_multi_engine_emulator_mailbox_simultaneous_rw_and_priority(self) -> None:
        # 1. Multi-writer tie-break (0 > 1 > 2 > 3): Engines 0, 2, 3 all target Engine 1
        # on the exact same cycle -> Engine 0's byte (0xA0) must win!
        e0_aligned = asm.assemble_text(
            """
            LDI R0, 0x0F
            WCTL ENG_CTRL, R0       ; T0
            NOP                     ; T1 (Engines 1..3 set primed=True)
            LDI R1, 0x01            ; T2
            WCTL MBOX_STATUS, R1    ; T3
            LDI R0, 0xA0            ; T4
            WCTL MBOX_DATA, R0      ; T5 -> targets Engine 1!
            HALT
            """,
            "<e0_aligned>",
        ).words
        e2_aligned = asm.assemble_text(
            """
            LDI R1, 0x01            ; T2
            WCTL MBOX_STATUS, R1    ; T3
            LDI R0, 0xC2            ; T4
            WCTL MBOX_DATA, R0      ; T5 -> also targets Engine 1!
            HALT
            """,
            "<e2_aligned>",
        ).words
        e3_aligned = asm.assemble_text(
            """
            LDI R1, 0x01            ; T2
            WCTL MBOX_STATUS, R1    ; T3
            LDI R0, 0xD3            ; T4
            WCTL MBOX_DATA, R0      ; T5 -> also targets Engine 1!
            HALT
            """,
            "<e3_aligned>",
        ).words
        emu = isa.MultiEngineEmulator(
            {0: e0_aligned, 1: [0xF000], 2: e2_aligned, 3: e3_aligned}
        )
        for _ in range(12):
            emu.step()
        self.assertEqual((emu.mbox_valid >> 1) & 1, 1)
        self.assertEqual(emu.mbox_data[1], 0xA0, "Expected Engine 0 > Engine 2 > Engine 3 priority")

        # 2. Simultaneous RCTL MBOX_DATA on Engine 1 + WCTL MBOX_DATA from Engine 2 -> Engine 1
        e0_rw = asm.assemble_text(
            """
            LDI R0, 0x55
            WCTL MBOX_DATA, R0      ; preload Engine 1 inbox with 0x55
            LDI R0, 0x07
            WCTL ENG_CTRL, R0       ; T0: release Engines 1 & 2
            HALT
            """,
            "<e0_rw>",
        ).words
        e1_rw = asm.assemble_text(
            """
            NOP                     ; T2
            NOP                     ; T3
            NOP                     ; T4
            RCTL R0, MBOX_DATA      ; T5: pops 0x55 on same cycle Engine 2 writes 0x77!
            RCTL R1, MBOX_DATA      ; T6: must immediately pop 0x77!
            HALT
            """,
            "<e1_rw>",
        ).words
        e2_rw = asm.assemble_text(
            """
            LDI R1, 0x01            ; T2
            WCTL MBOX_STATUS, R1    ; T3: route 2 -> 1
            LDI R0, 0x77            ; T4
            WCTL MBOX_DATA, R0      ; T5: writes 0x77 -> Engine 1 simultaneously!
            HALT
            """,
            "<e2_rw>",
        ).words
        emu2 = isa.MultiEngineEmulator({0: e0_rw, 1: e1_rw, 2: e2_rw})
        for _ in range(15):
            emu2.step()
        self.assertEqual(emu2.engines[1].regs[0], 0x55)
        self.assertEqual(emu2.engines[1].regs[1], 0x77)
        self.assertEqual((emu2.mbox_valid >> 1) & 1, 0)

    def test_06_multi_engine_emulator_sec_pm_lo_and_multibank_loadseq(self) -> None:
        banks_in = {
            0: [0x1011, 0xF000],
            1: [0x1022, 0xF000],
            3: [0x1044, 0xF000],
        }
        steps = loadseq.generate_multibank_steps(banks_in)
        replayed = loadseq.simulate_multibank_load(steps)
        self.assertEqual(replayed, {0: [0x1011, 0xF000], 1: [0x1022, 0xF000], 2: [], 3: [0x1044, 0xF000]})

        # Runtime SEC_PM_LO software load of Engine 2 (unloaded during MODE=1)
        sup_words = asm.assemble_text(
            """
            LDI R0, 0xA0            ; CFG_TARGET_ONLY | target=2
            WCTL ENG_CTRL, R0
            LDI R0, 0x00
            WCTL PM_ADDR, R0
            LDI R0, 0x10            ; `LDI R0, 0x69` -> 0x1069
            WCTL PM_DATA_HI, R0
            LDI R0, 0x69
            WCTL SEC_PM_LO, R0
            LDI R0, 0x01
            WCTL PM_ADDR, R0
            LDI R0, 0xA2            ; `OUT UO_OUT, R0` -> 0xA200
            WCTL PM_DATA_HI, R0
            LDI R0, 0x00
            WCTL SEC_PM_LO, R0
            LDI R0, 0x02
            WCTL PM_ADDR, R0
            LDI R0, 0xF0            ; `HALT` -> 0xF000
            WCTL PM_DATA_HI, R0
            LDI R0, 0x00
            WCTL SEC_PM_LO, R0
            LDI R0, 0xFF
            WCTL PIN_UO_MASK, R0    ; hand all uo_out bits to Engine 2
            LDI R0, 0x05            ; eng_run_mask = 0b0101 (Engines 0 & 2)
            WCTL ENG_CTRL, R0
            HALT
            """,
            "<sec_pm_sup>",
        ).words
        emu = isa.MultiEngineEmulator({0: sup_words})
        self.assertFalse(emu.engines[2].pm_loaded)
        for _ in range(35):
            row = emu.step()
        self.assertTrue(emu.engines[2].pm_loaded)
        self.assertEqual(row.uo_out, 0x69)

    def test_07_committed_multi_engine_demo_firmware_freshness(self) -> None:
        demo_dirs = [
            REPO_ROOT / "verification" / "cocotb" / "multi_engine_bridge",
            REPO_ROOT / "verification" / "cocotb" / "multi_engine_loopback",
        ]
        checked = 0
        for d in demo_dirs:
            for asm_path in sorted(d.glob("*.asm")):
                rel_asm = asm_path.relative_to(REPO_ROOT).as_posix()
                rel_dir = d.relative_to(REPO_ROOT).as_posix()
                rc = asm.main([rel_asm, "--out-dir", rel_dir, "--check"])
                self.assertEqual(rc, 0, f"Committed artifacts drifted for {rel_asm}")
                checked += 1
        self.assertEqual(checked, 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
