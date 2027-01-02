#!/usr/bin/env python3
"""Protocol roster validator for the protocol-hopping demo (issue #890, epic #888).

Validates `firmware/roster.json` against:
  1. Schema completeness: required top-level metadata, all per-family fields,
     and full `board_a` / `board_b` end descriptors.
  2. Source reality: each image, alternate and bank assembles from its
     inventoried directory (firmware/asm or the bench-local USB RX bank set)
     with `firmware/tools/asm.py`, matches its declared word count (`<= 256`),
     and its `current_behavior.halts` boolean matches exact control-flow-graph
     (CFG) reachability of `HALT` (opcode 0xF) from `PC = 0` (distinguishing
     executed `HALT` instructions from unreachable data-table `0xF000` markers
     such as the frame-end sentinels in `ws2812.asm` and `nec_ir.asm`).
  3. #887 4x4 lane budget: `lanes_a_to_b == len(board_a.lanes)`,
     `lanes_b_to_a == len(board_b.lanes)`, `fits_4x4_lanes` matches
     `(lanes_a_to_b <= 4 and lanes_b_to_a <= 4)`, and every active
     (`demo_mode != "excluded"`) family fits `<= 4` lanes in each direction.
  4. Conversation vs. one-way separation: `"one-way"` protocols never have a
     wire reply, are never marked `"conversation"` or `counts_as_conversation`,
     never claim `meets_value_dependent_reply`, and use `"decoded_value_match"`;
     fixed-initiator families whose peer only changes replies across reads
     (1-Wire, SWD) must not claim `meets_value_dependent_reply: true`.
  5. DR 0010 pin consistency: every non-null `image` is inventoried in
     `spec/decision-records/0010-protocol-pin-roles.md` and its declared bus
     `pins` match DR 0010's `json pin-roles` table for that profile.

A linked multi-page image (DR 0037) is listed by its `.hex`, with its sources in
`page_images`. The pages must link to that file, and its pins are checked against
DR 0030's bus row.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 scripts/check_roster.py [--repo-root DIR] [--roster FILE] [--format text|json]

Exit codes: 0 pass, 1 validation failed, 2 usage or unreadable input error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPT_DIR.parent
DEFAULT_ROSTER = "firmware/roster.json"
DEFAULT_DR0010 = "spec/decision-records/0010-protocol-pin-roles.md"
DEFAULT_DR0030 = "spec/decision-records/0030-emulator-pin-map-and-flash-layout.md"

sys.path.insert(0, str(DEFAULT_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(SCRIPT_DIR))
import asm as asm_tool  # noqa: E402
import check_protocol_pin_roles as cppr  # noqa: E402
import pages as pages_tool  # noqa: E402

DEMO_MODES = ("conversation", "one-way", "excluded")
CLASSIFIER_GROUPS = (
    "uart-like",
    "clocked",
    "single-wire-pulses",
    "bit-stuffed",
    "manchester",
)
SUCCESS_KINDS = (
    "value_dependent_reply",
    "changing_read_reply",
    "decoded_value_match",
    "none",
)
SHARED_WIRE_MODES = (
    "none",
    "open-drain",
    "tri-state-push-pull",
    "wired-and-tx",
    "half-duplex-de",
)
PAYLOAD_KINDS = (
    "fixed",
    "varying",
    "echo_or_responder",
    "receiver_only",
)
PIN_DIRECTIONS = ("in", "out", "inout")
PIN_ELECTRICAL = ("input", "push_pull", "open_drain", "tri_state_push_pull")

# Mapping from DR 0010 `inventory[].profile` to DR 0010's bus `phases` key.
PROFILE_TO_PHASE = {
    "uart_tx": "uart_tx",
    "uart_rx": "uart_rx",
    "spi": "spi_transfer",
    "i2c": "i2c_transfer",
    "ws2812": "ws2812",
    "ws2812_rx": "ws2812_rx",
    "ps2": "ps2",
    "dali": "dali",
    "onewire": "onewire",
    "dmx512": "dmx512",
    "dmx512_rx": "dmx512_rx",
    "i2s": "i2s",
    "i2s_rx": "i2s_rx",
    "nec_ir": "nec_ir_tx",
    "nec_ir_rx": "nec_ir_rx",
    "swd": "swd",
    "can": "can",
    "modbus": "modbus",
    "usb_ls_tx": "usb_ls_tx",
    # DR 0035: the four banks of the low-speed USB receiver share one bus phase
    "usb_ls_rx_sup": "usb_ls_rx",
    "usb_ls_rx_line": "usb_ls_rx",
    "usb_ls_rx_proto": "usb_ls_rx",
    "usb_ls_rx_report": "usb_ls_rx",
    "jtag": "jtag",
}

TOP_KEYS = (
    "schema",
    "issue",
    "epic",
    "clock_assumption",
    "pin_map_baseline",
    "lane_budget",
    "families",
)

FAMILY_KEYS = (
    "id",
    "family",
    "classifier_group",
    "shipped_on_main",
    "protocol_has_wire_reply",
    "demo_mode",
    "counts_as_conversation",
    "exclusion_reason",
    "conditional_on_issue",
    "success_criterion",
    "implementation_order_rank",
    "order_rationale",
    "lanes_a_to_b",
    "lanes_b_to_a",
    "fits_4x4_lanes",
    "shared_wire_mode",
    "lane_wrapper_note",
    "carrier_bridge_note",
    "board_a",
    "board_b",
)

END_KEYS = (
    "role",
    "image",
    "alternate_images",
    "words",
    "tracking_issue",
    "parent_tracking_issue",
    "engine",
    "engine_constraints",
    "pins",
    "result_pins",
    "lanes",
    "speed_cycles_per_bit",
    "speed_unit",
    "speed_detail",
    "nominal_rate_at_50mhz",
    "current_behavior",
    "changes_needed_for_demo",
)

ID_RE = re.compile(r"^[a-z0-9_]+$")
#: Banked (multi-engine) image sets kept beside their bench instead of under
#: `firmware/asm/`; each directory is one set, loaded one image per bank.
BANKED_IMAGE_DIRS = ("verification/cocotb/usb_ls_rx", "verification/cocotb/usb_ls_device")
#: `LDI Rn, at(page.label)` followed by `WCTL RUN, Rn`: a jump between pages.
RUN_JUMP_RE = re.compile(r"at\(\s*(\w+)\.(\w+)\s*\)[^\n]*\n\s*WCTL\s+RUN\b")
PIN_RE = re.compile(r"^(ui_in|uo_out|uio)\[([0-7])\]$")


def is_nonempty_str(val: object) -> bool:
    return isinstance(val, str) and bool(val.strip())


def is_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def is_num(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def asm_cfg_halts(program: asm_tool.Program, entries=(0,)) -> tuple[int, bool]:
    """Count words and compute CFG reachability of HALT from `entries` (PC=0)."""
    words = program.words
    n = len(words)
    reachable: set[int] = set()
    stack = list(entries) if n > 0 else []
    halts = False
    while stack:
        pc = stack.pop()
        if pc < 0 or pc >= n or pc in reachable:
            continue
        reachable.add(pc)
        w = words[pc]
        op = (w >> 12) & 0xF
        imm = w & 0xFF
        if op == 0xF:  # HALT
            halts = True
            continue
        if op == 0xC:  # JMP imm8
            stack.append(imm)
        elif op in (0xD, 0xE):  # BZ / BNZ imm8
            stack.append(imm)
            stack.append(pc + 1)
        elif op == 0xA and ((w >> 8) & 0x3) == 0x0 and imm == 0x05:  # WCTL RUN
            continue
        else:
            stack.append(pc + 1)
    return n, halts


def load_dr0010(root: Path, rel: str = DEFAULT_DR0010) -> tuple[dict | None, str | None]:
    path = root / rel
    if not path.is_file():
        return None, f"{rel}: missing DR 0010 record"
    found = cppr.TABLE_FENCE_RE.findall(path.read_text(encoding="utf-8"))
    if len(found) != 1:
        return None, f"{rel}: expected 1 ```json pin-roles table, found {len(found)}"
    try:
        return json.loads(found[0]), None
    except json.JSONDecodeError as exc:
        return None, f"{rel}: invalid JSON in pin-roles table: {exc}"


def dr0010_phase_pins(dr_table: dict, phase: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in dr_table["pins"]:
        role = entry["protocol_roles"].get(phase, cppr.UNUSED)
        if role != cppr.UNUSED:
            out[entry["pin"]] = role
    return out


def load_dr0030(root: Path, rel: str = DEFAULT_DR0030) -> tuple[dict | None, str | None]:
    path = root / rel
    if not path.is_file():
        return None, f"{rel}: missing DR 0030 record"
    found = cppr.EMULATOR_FENCE_RE.findall(path.read_text(encoding="utf-8"))
    if len(found) != 1:
        return None, f"{rel}: expected 1 ```json emulator-map table, found {len(found)}"
    try:
        return json.loads(found[0]), None
    except json.JSONDecodeError as exc:
        return None, f"{rel}: invalid JSON in emulator-map table: {exc}"


def dr0030_phase_pins(emu_table: dict, protocol: str, phase: str) -> dict[str, str]:
    wires = emu_table.get("bus", {}).get("wires", {})
    roles = emu_table.get("protocols", {}).get(protocol, {}).get(phase, {})
    return {wires[wire]: role for role, wire in roles.items() if wire in wires}


def validate_roster(
    root: Path,
    roster: dict,
    *,
    dr0010_rel: str = DEFAULT_DR0010,
) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    notes: list[str] = []

    if not isinstance(roster, dict):
        return ["roster root must be a JSON object"], notes, {}

    for key in TOP_KEYS:
        if key not in roster:
            errors.append(f"top-level: missing required key {key!r}")
    if errors:
        return errors, notes, {}

    if roster["schema"] != 1:
        errors.append(f"top-level.schema: expected 1, got {roster['schema']!r}")
    if roster["issue"] != 890:
        errors.append(f"top-level.issue: expected 890, got {roster['issue']!r}")
    if roster["epic"] != 888:
        errors.append(f"top-level.epic: expected 888, got {roster['epic']!r}")

    ca = roster["clock_assumption"]
    if not isinstance(ca, dict):
        errors.append("top-level.clock_assumption: must be an object")
    else:
        if ca.get("target_core_clock_hz") != 50_000_000:
            errors.append("clock_assumption.target_core_clock_hz: expected 50000000")
        if ca.get("confirmed_on_sta") is not False:
            errors.append("clock_assumption.confirmed_on_sta: must be false")
        if ca.get("fpga_icepi_zero_achieved_fmax_mhz") != 52.98:
            errors.append("clock_assumption.fpga_icepi_zero_achieved_fmax_mhz: expected 52.98")
        if not is_nonempty_str(ca.get("note")):
            errors.append("clock_assumption.note: must be a non-empty string")

    pmb = roster["pin_map_baseline"]
    if not isinstance(pmb, dict):
        errors.append("top-level.pin_map_baseline: must be an object")
    else:
        if pmb.get("authority") != DEFAULT_DR0010:
            errors.append(f"pin_map_baseline.authority: expected {DEFAULT_DR0010!r}")
        if pmb.get("remap_tracking_issue") != 865:
            errors.append("pin_map_baseline.remap_tracking_issue: expected 865")
        if not is_nonempty_str(pmb.get("note")):
            errors.append("pin_map_baseline.note: must be a non-empty string")

    lb = roster["lane_budget"]
    max_a_to_b = 4
    max_b_to_a = 4
    if not isinstance(lb, dict):
        errors.append("top-level.lane_budget: must be an object")
    else:
        if lb.get("tracking_issue") != 887:
            errors.append("lane_budget.tracking_issue: expected 887")
        if lb.get("max_lanes_a_to_b") != 4 or lb.get("max_lanes_b_to_a") != 4:
            errors.append("lane_budget: max_lanes_a_to_b and max_lanes_b_to_a must both be 4")
        else:
            max_a_to_b = lb["max_lanes_a_to_b"]
            max_b_to_a = lb["max_lanes_b_to_a"]
        if not is_nonempty_str(lb.get("note")):
            errors.append("lane_budget.note: must be a non-empty string")

    dr_table, dr_err = load_dr0010(root, dr0010_rel)
    if dr_err:
        errors.append(dr_err)
        return errors, notes, {}
    assert dr_table is not None
    dr_inv = {ent["file"]: ent for ent in dr_table.get("inventory", []) if "file" in ent}

    emu_table, emu_err = load_dr0030(root)
    if emu_err:
        errors.append(emu_err)
        return errors, notes, {}
    assert emu_table is not None
    emu_inv = {ent["file"]: ent for ent in emu_table.get("inventory", []) if "file" in ent}

    families = roster["families"]
    if not isinstance(families, list) or not families:
        errors.append("top-level.families: must be a non-empty list")
        return errors, notes, {}

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    ranks: list[int] = []
    referenced_asm: set[str] = set()

    for idx, fam in enumerate(families):
        where = f"families[{idx}]"
        if not isinstance(fam, dict):
            errors.append(f"{where}: must be an object")
            continue
        missing = [k for k in FAMILY_KEYS if k not in fam]
        extra = [k for k in fam if k not in FAMILY_KEYS]
        if missing:
            errors.append(f"{where}: missing keys {missing}")
            continue
        if extra:
            errors.append(f"{where}: unexpected keys {extra}")

        fid = fam["id"]
        fname = fam["family"]
        where = f"family {fid!r} ({fname})"
        if not isinstance(fid, str) or not ID_RE.fullmatch(fid):
            errors.append(f"{where}: invalid id {fid!r}")
        elif fid in seen_ids:
            errors.append(f"{where}: duplicate id {fid!r}")
        seen_ids.add(str(fid))

        if not is_nonempty_str(fname):
            errors.append(f"{where}: family must be a non-empty string")
        elif fname in seen_names:
            errors.append(f"{where}: duplicate family name {fname!r}")
        seen_names.add(str(fname))

        if fam["classifier_group"] not in CLASSIFIER_GROUPS:
            errors.append(
                f"{where}: classifier_group {fam['classifier_group']!r} not in {CLASSIFIER_GROUPS}"
            )
        if not isinstance(fam["shipped_on_main"], bool):
            errors.append(f"{where}: shipped_on_main must be boolean")
        if not isinstance(fam["protocol_has_wire_reply"], bool):
            errors.append(f"{where}: protocol_has_wire_reply must be boolean")

        mode = fam["demo_mode"]
        if mode not in DEMO_MODES:
            errors.append(f"{where}: demo_mode {mode!r} not in {DEMO_MODES}")
            continue

        counts_conv = fam["counts_as_conversation"]
        if not isinstance(counts_conv, bool):
            errors.append(f"{where}: counts_as_conversation must be boolean")
        elif counts_conv != (mode == "conversation"):
            errors.append(
                f"{where}: counts_as_conversation={counts_conv} contradicts demo_mode={mode!r} "
                "(one-way and excluded families must never be counted as conversations)"
            )

        excl = fam["exclusion_reason"]
        if mode == "excluded":
            if not is_nonempty_str(excl):
                errors.append(f"{where}: excluded family requires non-empty exclusion_reason")
        elif excl is not None:
            errors.append(f"{where}: active family ({mode}) must have exclusion_reason=null")

        cond = fam["conditional_on_issue"]
        if cond is not None and (not is_int(cond) or cond <= 0):
            errors.append(f"{where}: conditional_on_issue must be positive int or null")

        # Success criterion checks
        sc = fam["success_criterion"]
        if not isinstance(sc, dict):
            errors.append(f"{where}.success_criterion: must be an object")
        else:
            for k in ("kind", "meets_value_dependent_reply", "summary", "initiator_limitation"):
                if k not in sc:
                    errors.append(f"{where}.success_criterion: missing key {k!r}")
            kind = sc.get("kind")
            meets = sc.get("meets_value_dependent_reply")
            if kind not in SUCCESS_KINDS:
                errors.append(f"{where}.success_criterion.kind: {kind!r} not in {SUCCESS_KINDS}")
            if not isinstance(meets, bool):
                errors.append(f"{where}.success_criterion.meets_value_dependent_reply: must be bool")
            if not is_nonempty_str(sc.get("summary")):
                errors.append(f"{where}.success_criterion.summary: must be non-empty string")
            lim = sc.get("initiator_limitation")
            if lim is not None and not is_nonempty_str(lim):
                errors.append(
                    f"{where}.success_criterion.initiator_limitation: must be non-empty string or null"
                )

            if mode == "one-way":
                if fam["protocol_has_wire_reply"] is not False:
                    errors.append(f"{where}: one-way family must have protocol_has_wire_reply=false")
                if kind != "decoded_value_match":
                    errors.append(
                        f"{where}: one-way family must use success_criterion.kind='decoded_value_match'"
                    )
                if meets is not False:
                    errors.append(
                        f"{where}: one-way family cannot have meets_value_dependent_reply=true"
                    )
            elif mode == "conversation":
                if fam["protocol_has_wire_reply"] is not True:
                    errors.append(
                        f"{where}: protocol_has_wire_reply=false family cannot be marked 'conversation'"
                    )
                if kind not in ("value_dependent_reply", "changing_read_reply"):
                    errors.append(
                        f"{where}: conversation family must use 'value_dependent_reply' or "
                        f"'changing_read_reply', got {kind!r}"
                    )
                if kind == "value_dependent_reply" and meets is not True:
                    errors.append(
                        f"{where}: kind='value_dependent_reply' requires meets_value_dependent_reply=true"
                    )
                if kind == "changing_read_reply":
                    if meets is not False:
                        errors.append(
                            f"{where}: kind='changing_read_reply' requires meets_value_dependent_reply=false"
                        )
                    if not is_nonempty_str(lim):
                        errors.append(
                            f"{where}: kind='changing_read_reply' requires initiator_limitation"
                        )
            elif mode == "excluded":
                if meets is not False:
                    errors.append(
                        f"{where}: excluded family must have meets_value_dependent_reply=false"
                    )

        # Guard 1-Wire and SWD specifically: until an initiator that varies what
        # it writes and checks it in the reply is committed, they do not meet
        # #874's value-dependent reply rule (#890 Curator & Champion notes).
        if fid in ("onewire", "swd") and isinstance(sc, dict):
            ba = fam.get("board_a") if isinstance(fam.get("board_a"), dict) else {}
            cb = ba.get("current_behavior") if isinstance(ba.get("current_behavior"), dict) else {}
            if cb.get("payload") == "fixed" and sc.get("meets_value_dependent_reply") is True:
                errors.append(
                    f"{where}: initiator {ba.get('image')} sends fixed values; "
                    "cannot set meets_value_dependent_reply=true (#890)"
                )

        # Order rank
        rank = fam["implementation_order_rank"]
        if rank is None:
            if not (mode == "excluded" and cond is None):
                errors.append(
                    f"{where}: implementation_order_rank=null is only allowed on permanently excluded rows"
                )
        elif not is_int(rank) or rank <= 0:
            errors.append(f"{where}: implementation_order_rank must be positive int or null")
        else:
            ranks.append(rank)
        if not is_nonempty_str(fam["order_rationale"]):
            errors.append(f"{where}: order_rationale must be a non-empty string")

        # Lane counts & #887 4x4 lane check
        la = fam["lanes_a_to_b"]
        lb_cnt = fam["lanes_b_to_a"]
        fits = fam["fits_4x4_lanes"]
        if not is_int(la) or la < 0:
            errors.append(f"{where}: lanes_a_to_b must be a non-negative integer")
        if not is_int(lb_cnt) or lb_cnt < 0:
            errors.append(f"{where}: lanes_b_to_a must be a non-negative integer")
        if not isinstance(fits, bool):
            errors.append(f"{where}: fits_4x4_lanes must be boolean")
        elif is_int(la) and is_int(lb_cnt):
            expected_fits = la <= max_a_to_b and lb_cnt <= max_b_to_a
            if fits != expected_fits:
                errors.append(
                    f"{where}: fits_4x4_lanes={fits} does not match "
                    f"lanes_a_to_b={la} <= {max_a_to_b} and lanes_b_to_a={lb_cnt} <= {max_b_to_a}"
                )
            if mode != "excluded" and not expected_fits:
                errors.append(
                    f"{where}: active ({mode}) family uses {la}/{lb_cnt} lanes, "
                    f"exceeding #887's {max_a_to_b}x{max_b_to_a} lane limit (4 each way)"
                )
            if mode == "one-way" and (la < 1 or lb_cnt != 0):
                errors.append(
                    f"{where}: one-way family must have lanes_a_to_b >= 1 and lanes_b_to_a == 0, "
                    f"got {la}/{lb_cnt}"
                )
            if mode == "conversation" and (la < 1 or lb_cnt < 1):
                errors.append(
                    f"{where}: conversation family requires >= 1 lane in each direction, "
                    f"got {la}/{lb_cnt}"
                )

        if fam["shared_wire_mode"] not in SHARED_WIRE_MODES:
            errors.append(
                f"{where}: shared_wire_mode {fam['shared_wire_mode']!r} not in {SHARED_WIRE_MODES}"
            )
        if not is_nonempty_str(fam["lane_wrapper_note"]):
            errors.append(f"{where}: lane_wrapper_note must be a non-empty string")
        cbn = fam["carrier_bridge_note"]
        if fid == "nec_ir":
            if not is_nonempty_str(cbn):
                errors.append(f"{where}: nec_ir requires a non-empty carrier_bridge_note")
        elif cbn is not None and not is_nonempty_str(cbn):
            errors.append(f"{where}: carrier_bridge_note must be non-empty string or null")

        # Validate board_a and board_b end descriptors
        for end_name, expected_lanes in (("board_a", la), ("board_b", lb_cnt)):
            end = fam[end_name]
            ewhere = f"{where}.{end_name}"
            validate_end(
                root=root,
                dr_table=dr_table,
                dr_inv=dr_inv,
                emu_table=emu_table,
                emu_inv=emu_inv,
                fam=fam,
                end_name=end_name,
                end=end,
                expected_lanes=expected_lanes,
                ewhere=ewhere,
                referenced_asm=referenced_asm,
                errors=errors,
            )

    # Global cross-family checks
    if sorted(ranks) != list(range(1, len(ranks) + 1)):
        errors.append(
            f"implementation_order_rank values must form 1..{len(ranks)} without gaps or duplicates, "
            f"got {sorted(ranks)}"
        )

    shipped_count = sum(1 for f in families if isinstance(f, dict) and f.get("shipped_on_main") is True)
    if shipped_count < 15:
        errors.append(f"roster covers {shipped_count} shipped families on main, expected >= 15")

    exclusions = roster.get("exclusions", [])
    if not isinstance(exclusions, list):
        errors.append("top-level.exclusions: must be a list when present")
        exclusions = []
    for eidx, ex in enumerate(exclusions):
        ewhere = f"exclusions[{eidx}]"
        if not isinstance(ex, dict):
            errors.append(f"{ewhere}: must be an object")
            continue
        for req in ("image", "words", "halts", "tracking_issue", "role", "reason"):
            if req not in ex:
                errors.append(f"{ewhere}: missing required key {req!r}")
        if any(req not in ex for req in ("image", "words", "halts", "tracking_issue", "role", "reason")):
            continue
        eimg = ex["image"]
        if (not isinstance(eimg, str) or not eimg.endswith(".asm")
                or Path(eimg).parent.as_posix() not in ("firmware/asm", *BANKED_IMAGE_DIRS)):
            errors.append(f"{ewhere}.image: {eimg!r} must be an .asm file in an inventoried firmware directory")
            continue
        epath = root / eimg
        if not epath.is_file():
            errors.append(f"{ewhere}.image: missing firmware source file {eimg!r}")
            continue
        if eimg in referenced_asm:
            errors.append(f"{ewhere}.image: {eimg!r} already referenced in families/exclusions")
        referenced_asm.add(eimg)
        try:
            program = asm_tool.assemble_text(epath.read_text(encoding="utf-8"), source_name=eimg)
            ewords, ehalts = asm_cfg_halts(program)
            if Path(eimg).parent.as_posix() in BANKED_IMAGE_DIRS:
                errors.extend(asm_tool.check_against(program, epath.parent))
        except asm_tool.AsmError as exc:
            errors.append(f"{ewhere}: {eimg} failed to assemble: {exc}")
            continue
        if not is_int(ex["words"]) or ex["words"] != ewords:
            errors.append(f"{ewhere}: {eimg} declares words={ex['words']!r}, assembled word count is {ewords}")
        if not isinstance(ex["halts"], bool) or ex["halts"] != ehalts:
            errors.append(
                f"{ewhere}: {eimg} declares halts={ex['halts']!r}, "
                f"but CFG reachability from PC=0 gives halts={ehalts!r}"
            )
        if not is_int(ex["tracking_issue"]) or ex["tracking_issue"] <= 0:
            errors.append(f"{ewhere}.tracking_issue: must be a positive integer")
        if not is_nonempty_str(ex["role"]):
            errors.append(f"{ewhere}.role: must be a non-empty string")
        if not is_nonempty_str(ex["reason"]):
            errors.append(f"{ewhere}.reason: must be a non-empty string")

    asm_dir = root / "firmware" / "asm"
    if asm_dir.is_dir():
        for asm_file in sorted(asm_dir.glob("*.asm")):
            if asm_file.name == "demo_roundtrip.asm":
                continue
            rel = f"firmware/asm/{asm_file.name}"
            if rel not in referenced_asm:
                notes.append(f"{rel}: present in firmware/asm/ but not yet listed in roster.json")

    for directory in BANKED_IMAGE_DIRS:
        for path in sorted((root / directory).glob("*.asm")):
            rel = path.relative_to(root).as_posix()
            if rel not in referenced_asm:
                errors.append(f"{rel} is not listed in the banked firmware inventory")

    summary = {
        "total_entries": len(families),
        "shipped_families": shipped_count,
        "conversation_families": sum(
            1 for f in families if isinstance(f, dict) and f.get("demo_mode") == "conversation"
        ),
        "value_dependent_conversation_families": sum(
            1
            for f in families
            if isinstance(f, dict)
            and f.get("demo_mode") == "conversation"
            and isinstance(f.get("success_criterion"), dict)
            and f["success_criterion"].get("meets_value_dependent_reply") is True
        ),
        "changing_read_conversation_families": sum(
            1
            for f in families
            if isinstance(f, dict)
            and f.get("demo_mode") == "conversation"
            and isinstance(f.get("success_criterion"), dict)
            and f["success_criterion"].get("kind") == "changing_read_reply"
        ),
        "one_way_families": sum(
            1 for f in families if isinstance(f, dict) and f.get("demo_mode") == "one-way"
        ),
        "excluded_entries": sum(
            1 for f in families if isinstance(f, dict) and f.get("demo_mode") == "excluded"
        ),
        "verified_asm_images": len(referenced_asm),
    }
    return errors, notes, summary


def validate_image_against_source_and_dr0010(
    *,
    root: Path,
    dr_table: dict,
    dr_inv: dict[str, dict],
    emu_table: dict,
    emu_inv: dict[str, dict],
    image: str,
    declared_words: object,
    declared_halts: object,
    declared_pins: list[dict],
    where: str,
    referenced_asm: set[str],
    errors: list[str],
) -> None:
    if (
        not isinstance(image, str)
        or Path(image).parent.as_posix() not in ("firmware/asm", *BANKED_IMAGE_DIRS)
        or not image.endswith(".asm")
    ):
        errors.append(f"{where}: image {image!r} must be an .asm file in an inventoried firmware directory")
        return
    asm_path = root / image
    if not asm_path.is_file():
        errors.append(f"{where}: missing firmware source file {image!r}")
        return
    referenced_asm.add(image)

    try:
        program = asm_tool.assemble_text(asm_path.read_text(encoding="utf-8"), source_name=image)
        word_count, actual_halts = asm_cfg_halts(program)
        if Path(image).parent.as_posix() in BANKED_IMAGE_DIRS:
            errors.extend(asm_tool.check_against(program, asm_path.parent))
    except asm_tool.AsmError as exc:
        errors.append(f"{where}: {image} failed to assemble: {exc}")
        return

    if not is_int(declared_words) or declared_words != word_count:
        errors.append(
            f"{where}: {image} declares words={declared_words!r}, assembled word count is {word_count}"
        )
    if declared_halts != actual_halts:
        errors.append(
            f"{where}: {image} declares halts={declared_halts!r}, "
            f"but CFG reachability from PC=0 gives halts={actual_halts!r}"
        )

    # Check DR 0010 (standalone) or DR 0030 (`on` bus-row) inventory and pin-role assignment
    inv_ent = dr_inv.get(image)
    authority = "DR 0010"
    on_proto: str | None = None
    if inv_ent is None:
        inv_ent = emu_inv.get(image)
        on_proto = inv_ent.get("on") if isinstance(inv_ent, dict) else None
        authority = "DR 0030"
    if inv_ent is None:
        errors.append(f"{where}: {image} is not listed in DR 0010 or DR 0030 inventory")
        return
    profile = inv_ent.get("profile")
    phase = PROFILE_TO_PHASE.get(str(profile))
    if phase is None:
        errors.append(f"{where}: {image} has unsupported {authority} profile {profile!r}")
        return
    if authority == "DR 0030":
        if not isinstance(on_proto, str):
            errors.append(f"{where}: {image} in DR 0030 inventory lacks 'on' protocol mapping")
            return
        expected_pins = dr0030_phase_pins(emu_table, on_proto, phase)
    else:
        expected_pins = dr0010_phase_pins(dr_table, phase)
    actual_pins = {p["pin"]: p["signal"] for p in declared_pins if "pin" in p and "signal" in p}
    if actual_pins != expected_pins:
        errors.append(
            f"{where}: pins {actual_pins} do not match {authority} phase {phase!r} ({expected_pins}) "
            f"for {image}"
        )


def validate_end(
    *,
    root: Path,
    dr_table: dict,
    dr_inv: dict[str, dict],
    emu_table: dict,
    emu_inv: dict[str, dict],
    fam: dict,
    end_name: str,
    end: object,
    expected_lanes: object,
    ewhere: str,
    referenced_asm: set[str],
    errors: list[str],
) -> None:
    if not isinstance(end, dict):
        errors.append(f"{ewhere}: must be an object")
        return
    missing = [k for k in END_KEYS if k not in end]
    extra = [k for k in end if k not in END_KEYS and k not in ("bank_images", "page_images")]
    if missing:
        errors.append(f"{ewhere}: missing required fields {missing}")
        return
    if extra:
        errors.append(f"{ewhere}: unexpected fields {extra}")

    if not is_nonempty_str(end["role"]):
        errors.append(f"{ewhere}.role: must be a non-empty string")
    if not is_nonempty_str(end["engine"]):
        errors.append(f"{ewhere}.engine: must be a non-empty string")

    ec = end["engine_constraints"]
    if not isinstance(ec, list) or not ec or not all(is_nonempty_str(x) for x in ec):
        errors.append(f"{ewhere}.engine_constraints: must be a non-empty list of strings")

    # Validate pins array structure
    pins = end["pins"]
    seen_pins: set[str] = set()
    if not isinstance(pins, list):
        errors.append(f"{ewhere}.pins: must be a list")
        pins = []
    else:
        for pidx, p in enumerate(pins):
            pwhere = f"{ewhere}.pins[{pidx}]"
            if not isinstance(p, dict):
                errors.append(f"{pwhere}: must be an object")
                continue
            for req in ("signal", "pin", "direction", "electrical"):
                if req not in p:
                    errors.append(f"{pwhere}: missing {req!r}")
            pin_name = p.get("pin")
            if not isinstance(pin_name, str) or not PIN_RE.fullmatch(pin_name):
                errors.append(f"{pwhere}: invalid pin name {pin_name!r}")
            elif pin_name in seen_pins:
                errors.append(f"{pwhere}: duplicate pin {pin_name!r}")
            else:
                seen_pins.add(pin_name)
            if not is_nonempty_str(p.get("signal")):
                errors.append(f"{pwhere}: signal must be non-empty string")
            if p.get("direction") not in PIN_DIRECTIONS:
                errors.append(f"{pwhere}: direction {p.get('direction')!r} not in {PIN_DIRECTIONS}")
            if p.get("electrical") not in PIN_ELECTRICAL:
                errors.append(
                    f"{pwhere}: electrical {p.get('electrical')!r} not in {PIN_ELECTRICAL}"
                )
            if isinstance(pin_name, str) and PIN_RE.fullmatch(pin_name):
                port = pin_name.split("[", 1)[0]
                if port == "ui_in" and (
                    p.get("direction") != "in" or p.get("electrical") != "input"
                ):
                    errors.append(f"{pwhere}: {pin_name} must be direction='in', electrical='input'")
                if port == "uo_out" and (
                    p.get("direction") != "out" or p.get("electrical") != "push_pull"
                ):
                    errors.append(
                        f"{pwhere}: {pin_name} must be direction='out', electrical='push_pull'"
                    )

    rp = end["result_pins"]
    if rp is not None and not is_nonempty_str(rp):
        errors.append(f"{ewhere}.result_pins: must be non-empty string or null")

    lanes = end["lanes"]
    if not isinstance(lanes, list) or not all(is_nonempty_str(x) for x in lanes):
        errors.append(f"{ewhere}.lanes: must be a list of lane name strings")
    elif is_int(expected_lanes) and len(lanes) != expected_lanes:
        field_name = "lanes_a_to_b" if end_name == "board_a" else "lanes_b_to_a"
        errors.append(
            f"{ewhere}.lanes: has {len(lanes)} lane(s), but {field_name}={expected_lanes}"
        )

    spd = end["speed_cycles_per_bit"]
    if spd is not None and (not is_num(spd) or spd <= 0):
        errors.append(f"{ewhere}.speed_cycles_per_bit: must be positive number or null")
    if spd is None and fam["demo_mode"] != "excluded":
        errors.append(f"{ewhere}.speed_cycles_per_bit: active family end requires numeric speed")
    if not is_nonempty_str(end["speed_unit"]):
        errors.append(f"{ewhere}.speed_unit: must be a non-empty string")
    if not is_nonempty_str(end["speed_detail"]):
        errors.append(f"{ewhere}.speed_detail: must be a non-empty string")
    if not is_nonempty_str(end["nominal_rate_at_50mhz"]):
        errors.append(f"{ewhere}.nominal_rate_at_50mhz: must be a non-empty string")
    if not is_nonempty_str(end["changes_needed_for_demo"]):
        errors.append(f"{ewhere}.changes_needed_for_demo: must be a non-empty string")

    ti = end["tracking_issue"]
    if ti is not None and (not is_int(ti) or ti <= 0):
        errors.append(f"{ewhere}.tracking_issue: must be positive integer or null")
    pti = end["parent_tracking_issue"]
    if pti is not None and (not is_int(pti) or pti <= 0):
        errors.append(f"{ewhere}.parent_tracking_issue: must be positive integer or null")

    image = end["image"]
    alts = end["alternate_images"]
    if not isinstance(alts, list):
        errors.append(f"{ewhere}.alternate_images: must be a list")
        alts = []

    cb = end["current_behavior"]
    if image is None:
        if end["words"] is not None:
            errors.append(f"{ewhere}: image is null so words must be null")
        if cb is not None:
            errors.append(f"{ewhere}: image is null so current_behavior must be null")
        if alts:
            errors.append(f"{ewhere}: image is null so alternate_images must be empty")
        if fam["demo_mode"] != "excluded" and ti is None:
            errors.append(f"{ewhere}: missing image (null) on active family requires tracking_issue")
    else:
        if not isinstance(cb, dict):
            errors.append(f"{ewhere}.current_behavior: must be an object when image is non-null")
        else:
            for k in ("halts", "loops", "payload", "summary"):
                if k not in cb:
                    errors.append(f"{ewhere}.current_behavior: missing {k!r}")
            halts = cb.get("halts")
            loops = cb.get("loops")
            if not isinstance(halts, bool) or not isinstance(loops, bool):
                errors.append(f"{ewhere}.current_behavior: halts and loops must be booleans")
            elif loops != (not halts):
                errors.append(f"{ewhere}.current_behavior: loops={loops} must equal not halts={halts}")
            if cb.get("payload") not in PAYLOAD_KINDS:
                errors.append(
                    f"{ewhere}.current_behavior.payload: {cb.get('payload')!r} not in {PAYLOAD_KINDS}"
                )
            if not is_nonempty_str(cb.get("summary")):
                errors.append(f"{ewhere}.current_behavior.summary: must be a non-empty string")

            if "page_images" in end:
                validate_linked_image(
                    root=root, emu_table=emu_table, family=fam.get("id"), end=end,
                    halts=halts, pins=pins, where=ewhere, errors=errors,
                )
            else:
                validate_image_against_source_and_dr0010(
                    root=root,
                    dr_table=dr_table,
                    dr_inv=dr_inv,
                    emu_table=emu_table,
                    emu_inv=emu_inv,
                    image=image,
                    declared_words=end["words"],
                    declared_halts=halts,
                    declared_pins=pins,
                    where=ewhere,
                    referenced_asm=referenced_asm,
                    errors=errors,
                )

        for aidx, alt in enumerate(alts):
            awhere = f"{ewhere}.alternate_images[{aidx}]"
            if not isinstance(alt, dict):
                errors.append(f"{awhere}: must be an object")
                continue
            for req in ("image", "words", "speed_cycles_per_bit", "halts", "payload"):
                if req not in alt:
                    errors.append(f"{awhere}: missing {req!r}")
            if any(req not in alt for req in ("image", "words", "speed_cycles_per_bit", "halts", "payload")):
                continue
            if not is_num(alt["speed_cycles_per_bit"]) or alt["speed_cycles_per_bit"] <= 0:
                errors.append(f"{awhere}.speed_cycles_per_bit: must be positive number")
            if not isinstance(alt["halts"], bool):
                errors.append(f"{awhere}.halts: must be boolean")
            if alt["payload"] not in PAYLOAD_KINDS:
                errors.append(f"{awhere}.payload: {alt['payload']!r} not in {PAYLOAD_KINDS}")
            validate_image_against_source_and_dr0010(
                root=root,
                dr_table=dr_table,
                dr_inv=dr_inv,
                emu_table=emu_table,
                emu_inv=emu_inv,
                image=alt["image"],
                declared_words=alt["words"],
                declared_halts=alt["halts"],
                declared_pins=pins,
                where=awhere,
                referenced_asm=referenced_asm,
                errors=errors,
            )

    banked = isinstance(image, str) and Path(image).parent.as_posix() in BANKED_IMAGE_DIRS
    if banked or "bank_images" in end:
        validate_bank_images(
            root=root, dr_table=dr_table, dr_inv=dr_inv, emu_table=emu_table,
            emu_inv=emu_inv, end=end, where=ewhere,
            referenced_asm=referenced_asm, errors=errors,
        )


def validate_linked_image(*, root, emu_table, family, end, halts, pins, where, errors) -> None:
    """One engine image linked from several pages (DR 0037): the committed `.hex` is
    what its pages link to, and its pins are the family's DR 0030 bus-row pins."""
    image, sources = end["image"], end["page_images"]
    if not isinstance(image, str) or Path(image).parent.as_posix() != "firmware/build" \
            or not image.endswith(".hex"):
        errors.append(f"{where}: linked image {image!r} must be a .hex file in firmware/build")
        return
    if not isinstance(sources, list) or not 1 <= len(sources) <= 4 or not all(
            isinstance(s, str) and s.startswith("firmware/asm/") and s.endswith(".asm") for s in sources):
        errors.append(f"{where}.page_images: expected one to four firmware/asm/ sources")
        return
    missing = [rel for rel in (image, *sources) if not (root / rel).is_file()]
    if missing:
        errors.append(f"{where}: missing firmware file(s) {missing}")
        return
    texts = [(Path(s).stem, (root / s).read_text(encoding="utf-8")) for s in sources]
    try:
        words, programs = pages_tool.link(texts)
    except (asm_tool.AsmError, ValueError) as exc:
        errors.append(f"{where}: {image} failed to link: {exc}")
        return
    if (root / image).read_text(encoding="utf-8").split() != [f"{w:04X}" for w in words]:
        errors.append(f"{where}: {image} is not what its page_images link to")
    if not is_int(end["words"]) or end["words"] != len(words):
        errors.append(f"{where}: {image} declares words={end['words']!r}, linked word count is {len(words)}")
    # Execution enters a page at PC=0 of the first one, or where a RUN write sends it.
    entries = {name: set() for name in programs}
    entries[texts[0][0]].add(0)
    for name, text in texts:
        jumps = RUN_JUMP_RE.findall(text)
        if len(jumps) != sum(ins.word & 0xF3FF == 0xA005 for ins in programs[name].instructions):
            errors.append(f"{where}: page {name!r} has a RUN whose target is not `LDI Rn, at(page.label)`")
        for page, label in jumps:
            entries[page].add(programs[page].labels[label])
    reached = any(asm_cfg_halts(programs[name], pcs)[1] for name, pcs in entries.items())
    if halts != reached:
        errors.append(f"{where}: {image} declares halts={halts!r}, but its pages give halts={reached!r}")
    actual = {p["pin"]: p["signal"] for p in pins if isinstance(p, dict) and "pin" in p and "signal" in p}
    expected = dr0030_phase_pins(emu_table, str(family), str(family))
    if actual != expected:
        errors.append(f"{where}: pins {actual} do not match DR 0030's bus row ({expected}) for {image}")


def validate_bank_images(*, root, dr_table, dr_inv, emu_table, emu_inv, end, where,
                         referenced_asm, errors) -> None:
    """A multi-engine end: one image per bank, all on the end's pins, the set
    complete against its directory, and `image` one of them."""
    banks = end.get("bank_images")
    if not isinstance(banks, list):
        errors.append(f"{where}.bank_images: expected the four banks of the receiver")
        return
    if len(banks) != 4:
        errors.append(f"{where}.bank_images: expected four banks, got {len(banks)}")
    images = set()
    for idx, bank in enumerate(banks):
        bwhere = f"{where}.bank_images[{idx}]"
        if not isinstance(bank, dict) or not {"bank", "image", "words", "halts"} <= bank.keys():
            errors.append(f"{bwhere}: expected bank, image, words and halts")
            continue
        if not is_int(bank["bank"]) or bank["bank"] != idx:
            errors.append(f"{bwhere}.bank: expected {idx}, got {bank['bank']!r}")
        image = bank["image"]
        if not isinstance(image, str) or Path(image).parent.as_posix() not in BANKED_IMAGE_DIRS:
            errors.append(f"{bwhere}.image: expected a bench-local bank image, got {image!r}")
            continue
        images.add(image)
        if not Path(image).name.startswith(f"usb_ls_rx_e{idx}_"):
            errors.append(f"{bwhere}.image: {image} does not belong to bank {idx}")
        if not isinstance(bank["halts"], bool):
            errors.append(f"{bwhere}.halts: expected a boolean")
        validate_image_against_source_and_dr0010(
            root=root, dr_table=dr_table, dr_inv=dr_inv, emu_table=emu_table,
            emu_inv=emu_inv, image=image, declared_words=bank["words"],
            declared_halts=bank["halts"], declared_pins=end["pins"], where=bwhere,
            referenced_asm=referenced_asm, errors=errors,
        )
    if not isinstance(end.get("image"), str) or end["image"] not in images:
        errors.append(f"{where}.image: expected the end's image to be one of its bank_images")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument(
        "--roster",
        type=Path,
        default=None,
        help=f"path to roster JSON (default: <repo-root>/{DEFAULT_ROSTER})",
    )
    ap.add_argument("--format", choices=("text", "json"), default="text")
    args = ap.parse_args(argv)

    root = args.repo_root.resolve()
    roster_path = args.roster if args.roster is not None else (root / DEFAULT_ROSTER)
    if not roster_path.is_file():
        print(f"ERROR: missing roster file {roster_path}", file=sys.stderr)
        return 2
    try:
        roster = json.loads(roster_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {roster_path}: {exc}", file=sys.stderr)
        return 2

    errors, notes, summary = validate_roster(root, roster)
    if args.format == "json":
        print(
            json.dumps(
                {"ok": not errors, "summary": summary, "errors": errors, "notes": notes},
                indent=2,
            )
        )
        return 0 if not errors else 1

    if errors:
        for err in errors:
            print(f"FAIL {err}", file=sys.stderr)
        return 1

    for note in notes:
        print(f"NOTE {note}")
    print(
        f"roster check: {summary['shipped_families']} shipped families "
        f"({summary['conversation_families']} conversation "
        f"[{summary['value_dependent_conversation_families']} value-dependent, "
        f"{summary['changing_read_conversation_families']} changing-read], "
        f"{summary['one_way_families']} one-way, "
        f"{summary['excluded_entries']} excluded/conditional), "
        f"{summary['verified_asm_images']} .asm image(s) verified against source and DR 0010: ok"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
