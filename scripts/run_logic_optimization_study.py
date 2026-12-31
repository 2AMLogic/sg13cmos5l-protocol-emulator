#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Logic Optimization & Independent Z3 Sequential Equivalence Study Runner (#883).

Measures how small `tt_um_2amlogic_protocol_emulator` and its three constituent
RTL blocks (`protocol_core`, `protocol_boot_rom`, `protocol_program_memory`) can
get on `sg13cmos5l_stdcell` at `typ_1p20V_25C` (`20.0 ns` / `50 MHz` clock
target) without changing a single line of `src/` or `rtl/`, and formally proves
unbounded sequential equivalence between each optimized gate-level netlist and
the unmodified RTL using an independent parser + solver stack:

  - **Optimizer**: Yosys + bundled Berkeley ABC (`synth -flatten`, `opt -full`,
    `opt_dff -sat`, `dffunmap`, two-stage FRAIG/`&deepsyn`/`dc2`/`dch -f`/`amap`
    with `sg13cmos5l_mux2_*`/`mux4_*` complex-gate decomposition).
  - **Independent Equivalence Checker**: Pure-Python structural gate-level
    Verilog parser + Pure-Python Liberty Boolean function compiler (zero Yosys
    or ABC touches the gate-level netlist) paired against unoptimized RTL AST
    elaboration (`proc; flatten; memory_map; techmap; dffunmap; simplemap` with
    zero `opt*` passes and zero ABC) and proved by unbounded temporal induction
    (arbitrary power-up reset base case + all-input/all-reset inductive step +
    all-output & hard-macro-boundary implication) in Microsoft Research **Z3**
    (`QF_UF` SMT solver).
  - **Negative Controls**: Three planted single-gate mutations in the optimized
    gate-level netlists (`tt_um_2amlogic_protocol_emulator`, `protocol_core`,
    and `protocol_boot_rom`), each verified to be rejected with a concrete
    counterexample.
  - **Pre-Layout Timing**: Same-tool `klt sta` (OpenROAD OpenSTA, `verilog`
    mode, `geometry_source: "netlist_estimate"`, `typ_1p20V_25C`, `20.0 ns`
    ideal clock, `+4.0 ns` input/output delays, `1k`/`top` wire-load model)
    measured before and after across all four targets.

IMPORTANT BOUNDARY: The submitted Tiny Tapeout `ttihp27a` GDSII layout is
frozen and is NOT modified by this study. Neither `src/`, `rtl/`, nor
`README.md` is edited.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "flow"))
import sdc_constraints  # noqa: E402

STUDY_SCHEMA_VERSION = 1
FROZEN_SILICON_DISCLAIMER = (
    "FROZEN SUBMISSION BOUNDARY: The submitted Tiny Tapeout ttihp27a chip layout "
    "(gds run 48902157729) is frozen and does NOT contain this study's optimized "
    "gate-level netlists. No file under src/, rtl/, or README.md is modified."
)

SRAM_MACRO = "RM_IHPSG13_1P_1024x16_c2_bm_bist"
OWL_MACRO = "tt_2am_owl_emblem"

HOME_OR_TMP_PATH_RE = re.compile(
    r"(?:/Users/|/home/|/var/folders/|/private/var/)[A-Za-z0-9._/-]+"
)
FORBIDDEN_PRIVATE_RE = re.compile(r"2AMLogic/2am\b", re.IGNORECASE)

COMMITTED_KLT_0_10_0_BASELINE: dict[str, dict[str, Any]] = {
    "tt_um_2amlogic_protocol_emulator": {
        "record_id": "20261212-021610-420f513",
        "klt_version": "0.10.0",
        "yosys_version": "0.71+post",
        "total_instances": 9974,
        "stdcell_count": 9969,
        "macro_count": 5,
        "dff_count": 1179,
        "area_um2": 144590.7078,
        "sequential_area_um2": 57757.7952,
        "combinational_area_um2": round(144590.7078 - 57757.7952, 4),
        "leakage_power_nw": 1688.5969,
    },
    "protocol_program_memory": {
        "record_id": "20261212-021610-420f513",
        "klt_version": "0.10.0",
        "yosys_version": "0.71+post",
        "total_instances": 246,
        "stdcell_count": 245,
        "macro_count": 1,
        "dff_count": 49,
        "area_um2": 4711.9590,
        "sequential_area_um2": 2400.4512,
        "combinational_area_um2": round(4711.9590 - 2400.4512, 4),
    },
    "protocol_boot_rom": {
        "record_id": "20261212-021610-420f513",
        "klt_version": "0.10.0",
        "yosys_version": "0.71+post",
        "total_instances": 567,
        "stdcell_count": 567,
        "macro_count": 0,
        "dff_count": 16,
        "area_um2": 5642.2548,
        "sequential_area_um2": 783.8208,
        "combinational_area_um2": round(5642.2548 - 783.8208, 4),
    },
}

OPTIMIZATION_PASS_PIPELINE: list[dict[str, str]] = [
    {
        "step": "1",
        "tool": "Yosys",
        "pass": "hierarchy -check -top <top>",
        "purpose": "Elaborate parameterized hierarchy (including LOAD_ENABLE on protocol_program_memory) and check port bindings.",
    },
    {
        "step": "2",
        "tool": "Yosys",
        "pass": 'setattr -set fsm_encoding "none" w:load_crc_bank (top-level only)',
        "purpose": "Keep 2-bit binary encoding on the 4-bank load-phase CRC selector instead of 3-flop one-hot FSM expansion (-1 DFF = -48.99 um^2).",
    },
    {
        "step": "3",
        "tool": "Yosys",
        "pass": "synth -flatten -top <top>",
        "purpose": "Flatten sub-module boundaries so constant tie-offs (e.g. secondary engine raw_rom_word=16'hF000) and cross-module control cones simplify jointly.",
    },
    {
        "step": "4",
        "tool": "Yosys",
        "pass": "opt -full",
        "purpose": "Exhaustive algebraic constant folding, mux tree simplification (`opt_muxtree`), expression sharing (`opt_merge`), and dead-wire cleanup.",
    },
    {
        "step": "5",
        "tool": "Yosys",
        "pass": "opt_dff -sat",
        "purpose": "SAT-proven duplicate and constant register elimination across flattened hierarchy (merges 4 identical shim/core fetch_valid flops, 3 identical program-memory started flops, and 1 constant-0 flop on top: 1,179 -> 1,171 DFFs).",
    },
    {
        "step": "6",
        "tool": "Yosys",
        "pass": "dffunmap",
        "purpose": "Unmap inferred $dffe clock-enable registers into explicit feedback multiplexers + base flip-flops so enable cones fold into compact AOI/OAI/NAND gates (sg13cmos5l_stdcell has no native clock-enable DFF).",
    },
    {
        "step": "7",
        "tool": "Yosys + ABC",
        "pass": 'abc -g all -script "+strash;&get,-n;&fraig,-x;&deepsyn,-I,4,-J,50,-T,3;&put;strash;dc2;dc2;dch,-f;map"; opt -full; dffunmap',
        "purpose": "Stage-1 technology-independent AIG restructuring: SAT sweeping (&fraig -x), deep AIG synthesis (&deepsyn), dual dc2 rewriting, structural choices (dch -f), and multi-gate extraction followed by Yosys cross-cone opt -full.",
    },
    {
        "step": "8",
        "tool": "Yosys",
        "pass": "dfflibmap -liberty sg13cmos5l_stdcell_typ_1p20V_25C.lib",
        "purpose": "Map all sequential elements to sg13cmos5l_dfrbpq_1 (48.9888 um^2), inverting async-preset registers onto active-low clear flip-flops with boundary inverters.",
    },
    {
        "step": "9",
        "tool": "ABC",
        "pass": 'abc -D 20000 -liberty sg13cmos5l_stdcell_typ_1p20V_25C.lib -dont_use sg13cmos5l_mux2_* -dont_use sg13cmos5l_mux4_* -dont_use sg13cmos5l_ebufn_* -dont_use sg13cmos5l_einvn_* -script "+strash;&get,-n;&fraig,-x;&deepsyn,-I,6,-J,50,-T,5;&put;strash;dc2;dc2;dch,-f;amap,-m,-Q,0.01,-F,50,-A,50,-C,5000"',
        "purpose": "Stage-2 Liberty technology mapping under 20,000 ps target: forbid 18.144 um^2 mux2_1 and 38.1024 um^2 mux4_1 cells (and tri-states) so structural choice mapping (dch -f + amap -m) packs muxes and logic into 7.26-10.89 um^2 NAND/NOR/AOI/OAI gates.",
    },
    {
        "step": "10",
        "tool": "Yosys",
        "pass": "opt_clean -purge",
        "purpose": "Purge unused intermediate nets and emit structural gate-level Verilog.",
    },
]

SRAM_ADDR_WIDTH = 10
SRAM_INPUT_PORTS: tuple[tuple[str, int], ...] = (
    ("A_ADDR", SRAM_ADDR_WIDTH),
    ("A_DIN", 16),
    ("A_BM", 16),
    ("A_MEN", 1),
    ("A_WEN", 1),
    ("A_REN", 1),
    ("A_DLY", 1),
    ("A_BIST_CLK", 1),
    ("A_BIST_EN", 1),
    ("A_BIST_MEN", 1),
    ("A_BIST_WEN", 1),
    ("A_BIST_REN", 1),
    ("A_BIST_ADDR", SRAM_ADDR_WIDTH),
    ("A_BIST_DIN", 16),
    ("A_BIST_BM", 16),
)
SRAM_INPUT_BITS = sum(width for _, width in SRAM_INPUT_PORTS)


def synthesis_sources(request_name: str) -> list[Path]:
    """Use the same blackboxes and RTL files as the checked-in synthesis request."""
    request = REPO_ROOT / "flow" / request_name
    return [(request.parent / src).resolve() for src in json.loads(request.read_text())["sources"]]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_public_hygiene(text: str) -> None:
    m_path = HOME_OR_TMP_PATH_RE.search(text)
    if m_path:
        raise ValueError(f"Leaked host/temp path in public artifact: {m_path.group(0)!r}")
    m_priv = FORBIDDEN_PRIVATE_RE.search(text)
    if m_priv:
        raise ValueError(f"Forbidden private repository reference: {m_priv.group(0)!r}")


def sanitize_text(text: str, repo_root: Path, pdk_root: Path | None = None) -> str:
    out = text
    for candidate, token in (
        (str(repo_root.resolve()), "<repo_root>"),
        (str(repo_root), "<repo_root>"),
    ):
        if candidate:
            out = out.replace(candidate, token)
    if pdk_root is not None:
        for candidate in (str(pdk_root.resolve()), str(pdk_root)):
            if candidate:
                out = out.replace(candidate, "$PDK_ROOT")
    out = HOME_OR_TMP_PATH_RE.sub("<host_path>", out)
    return out


def sanitize_json_obj(obj: Any, repo_root: Path, pdk_root: Path | None = None) -> Any:
    if isinstance(obj, str):
        return sanitize_text(obj, repo_root, pdk_root)
    if isinstance(obj, list):
        return [sanitize_json_obj(v, repo_root, pdk_root) for v in obj]
    if isinstance(obj, dict):
        return {str(k): sanitize_json_obj(v, repo_root, pdk_root) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------------------
# 1. Pure-Python Liberty Boolean Function Parser (zero Yosys / zero ABC)
# ---------------------------------------------------------------------------


@dataclass
class CellDef:
    name: str
    inputs: list[str]
    outputs: dict[str, str]
    area_um2: float = 0.0
    is_ff: bool = False
    ff_clk: str | None = None
    ff_d: str | None = None
    ff_clear_active_low: str | None = None
    is_unsupported_seq: bool = False


def parse_liberty_cells_text(txt: str) -> dict[str, CellDef]:
    cells: dict[str, CellDef] = {}
    i = 0
    n = len(txt)
    cell_re = re.compile(r'\bcell\s*\(\s*"?([A-Za-z0-9_]+)"?\s*\)\s*\{')
    sub_re = re.compile(r"\b(pin|ff|latch)\s*\(([^)]*)\)\s*\{")
    while True:
        m = cell_re.search(txt, i)
        if not m:
            break
        cname = m.group(1)
        depth = 1
        j = m.end()
        while j < n and depth > 0:
            if txt[j] == "{":
                depth += 1
            elif txt[j] == "}":
                depth -= 1
            j += 1
        body = txt[m.end() : j - 1]
        i = j

        am = re.search(r"\barea\s*:\s*([0-9.]+)\s*;", body)
        area_val = float(am.group(1)) if am else 0.0

        inputs: list[str] = []
        outputs: dict[str, str] = {}
        is_ff = False
        is_unsup = False
        ff_clk = None
        ff_d = None
        ff_clr = None

        k = 0
        while True:
            sm = sub_re.search(body, k)
            if not sm:
                break
            kind, arg = sm.group(1), sm.group(2).strip()
            d2 = 1
            p = sm.end()
            while p < len(body) and d2 > 0:
                if body[p] == "{":
                    d2 += 1
                elif body[p] == "}":
                    d2 -= 1
                p += 1
            sbody = body[sm.end() : p - 1]
            k = p
            if kind == "pin":
                pname = arg.strip('" ')
                dm = re.search(r'\bdirection\s*:\s*"?([a-z_]+)"?\s*;', sbody)
                fm = re.search(r'\bfunction\s*:\s*"([^"]+)"\s*;', sbody)
                if re.search(r"\bthree_state\s*:", sbody):
                    is_unsup = True
                pdir = dm.group(1) if dm else None
                if pdir == "input":
                    inputs.append(pname)
                elif pdir == "output":
                    if fm:
                        outputs[pname] = fm.group(1).strip()
                    else:
                        is_unsup = True
            elif kind == "latch":
                is_unsup = True
            elif kind == "ff":
                is_ff = True
                attrs = dict(re.findall(r'\b([a-z_]+)\s*:\s*"([^"]+)"\s*;', sbody))
                if "preset" in attrs:
                    is_unsup = True
                ff_clk = attrs.get("clocked_on", "").strip()
                ff_d = attrs.get("next_state", "").strip()
                clr = attrs.get("clear", "").strip()
                if clr.startswith("!"):
                    ff_clr = clr[1:].strip()
                else:
                    is_unsup = True
        cells[cname] = CellDef(
            name=cname,
            inputs=inputs,
            outputs=outputs,
            area_um2=area_val,
            is_ff=is_ff,
            ff_clk=ff_clk,
            ff_d=ff_d,
            ff_clear_active_low=ff_clr,
            is_unsupported_seq=is_unsup,
        )
    return cells


def parse_liberty_cells(lib_path: Path) -> dict[str, CellDef]:
    return parse_liberty_cells_text(lib_path.read_text(encoding="utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# 2. Common 1-Bit Boolean + Async-Reset Flip-Flop Network Representation
# ---------------------------------------------------------------------------


@dataclass
class FlopDef:
    name: str
    d_node: int
    rst_n_node: int
    arst_val: int
    q_raw_name: str


class BitNetlist:
    def __init__(self, name: str) -> None:
        self.name = name
        self.nodes: list[tuple[Any, ...]] = [("CONST", 0), ("CONST", 1)]
        self.memo: dict[tuple[Any, ...], int] = {}
        self.pi_map: dict[str, int] = {}
        self.po_map: dict[str, int] = {}
        self.flops: list[FlopDef] = []
        self.excluded_macros: list[str] = []

    def add_pi(self, name: str) -> int:
        if name in self.pi_map:
            return self.pi_map[name]
        nid = len(self.nodes)
        self.nodes.append(("PI", name))
        self.pi_map[name] = nid
        return nid

    def add_ff_placeholder(self, name: str) -> tuple[int, int]:
        ff_idx = len(self.flops)
        self.flops.append(
            FlopDef(name=name, d_node=0, rst_n_node=1, arst_val=0, q_raw_name=f"ff_{ff_idx}")
        )
        nid = len(self.nodes)
        self.nodes.append(("FF_STATE", ff_idx))
        return ff_idx, nid

    def mk_not(self, a: int) -> int:
        if a == 0:
            return 1
        if a == 1:
            return 0
        if self.nodes[a][0] == "NOT":
            return int(self.nodes[a][1])
        key = ("NOT", a)
        if key in self.memo:
            return self.memo[key]
        nid = len(self.nodes)
        self.nodes.append(key)
        self.memo[key] = nid
        return nid

    def mk_and(self, a: int, b: int) -> int:
        if a == 0 or b == 0:
            return 0
        if a == 1:
            return b
        if b == 1:
            return a
        if a == b:
            return a
        if a > b:
            a, b = b, a
        key = ("AND", a, b)
        if key in self.memo:
            return self.memo[key]
        nid = len(self.nodes)
        self.nodes.append(key)
        self.memo[key] = nid
        return nid

    def mk_or(self, a: int, b: int) -> int:
        if a == 1 or b == 1:
            return 1
        if a == 0:
            return b
        if b == 0:
            return a
        if a == b:
            return a
        if a > b:
            a, b = b, a
        key = ("OR", a, b)
        if key in self.memo:
            return self.memo[key]
        nid = len(self.nodes)
        self.nodes.append(key)
        self.memo[key] = nid
        return nid

    def mk_xor(self, a: int, b: int) -> int:
        if a == 0:
            return b
        if b == 0:
            return a
        if a == 1:
            return self.mk_not(b)
        if b == 1:
            return self.mk_not(a)
        if a == b:
            return 0
        if a > b:
            a, b = b, a
        key = ("XOR", a, b)
        if key in self.memo:
            return self.memo[key]
        nid = len(self.nodes)
        self.nodes.append(key)
        self.memo[key] = nid
        return nid

    def mk_mux(self, s: int, a0: int, a1: int) -> int:
        if s == 0:
            return a0
        if s == 1:
            return a1
        if a0 == a1:
            return a0
        if a0 == 0 and a1 == 1:
            return s
        if a0 == 1 and a1 == 0:
            return self.mk_not(s)
        key = ("MUX", s, a0, a1)
        if key in self.memo:
            return self.memo[key]
        nid = len(self.nodes)
        self.nodes.append(key)
        self.memo[key] = nid
        return nid


def eval_liberty_expr(expr: str, pin_nodes: dict[str, int], net: BitNetlist) -> int:
    tok_re = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*|[01]|[!*+^&|()'])\s*")
    pos = 0
    tokens: list[str] = []
    while pos < len(expr):
        m = tok_re.match(expr, pos)
        if not m:
            if expr[pos].isspace():
                pos += 1
                continue
            raise ValueError(f"Cannot tokenize Liberty function {expr!r} at {pos}")
        tokens.append(m.group(1))
        pos = m.end()

    idx = 0

    def peek() -> str | None:
        return tokens[idx] if idx < len(tokens) else None

    def parse_or() -> int:
        nonlocal idx
        lhs = parse_xor()
        while peek() in ("+", "|"):
            idx += 1
            lhs = net.mk_or(lhs, parse_xor())
        return lhs

    def parse_xor() -> int:
        nonlocal idx
        lhs = parse_and()
        while peek() == "^":
            idx += 1
            lhs = net.mk_xor(lhs, parse_and())
        return lhs

    def parse_and() -> int:
        nonlocal idx
        lhs = parse_unary()
        while True:
            t = peek()
            if t in ("*", "&"):
                idx += 1
                lhs = net.mk_and(lhs, parse_unary())
            elif t is not None and (t == "!" or t == "(" or t[0].isalnum() or t[0] == "_"):
                lhs = net.mk_and(lhs, parse_unary())
            else:
                break
        return lhs

    def parse_unary() -> int:
        nonlocal idx
        t = peek()
        if t == "!":
            idx += 1
            val = net.mk_not(parse_unary())
        elif t == "(":
            idx += 1
            val = parse_or()
            if peek() != ")":
                raise ValueError(f"Unclosed '(' in {expr!r}")
            idx += 1
        elif t == "0":
            idx += 1
            val = 0
        elif t == "1":
            idx += 1
            val = 1
        elif t is not None and t in pin_nodes:
            idx += 1
            val = pin_nodes[t]
        else:
            raise ValueError(f"Unexpected token {t!r} in Liberty expr {expr!r}")
        while peek() == "'":
            idx += 1
            val = net.mk_not(val)
        return val

    res = parse_or()
    if idx != len(tokens):
        raise ValueError(f"Trailing tokens in Liberty expr {expr!r}: {tokens[idx:]}")
    return res


# ---------------------------------------------------------------------------
# 3. Pure-Python Structural Gate-Level Verilog Parser (zero Yosys / zero ABC)
# ---------------------------------------------------------------------------


def _sram_bank_from_inst(inst_name: str, total_srams: int) -> int:
    if "u_eng1_pm" in inst_name:
        return 1
    if "u_eng2_pm" in inst_name:
        return 2
    if "u_eng3_pm" in inst_name:
        return 3
    if "u_ext.u_sram_b" in inst_name:
        return 5
    if "u_ext." in inst_name:
        return 4
    if "u_prog_mem" in inst_name or total_srams == 1:
        return 0
    raise ValueError(f"Unrecognized SRAM instance name: {inst_name!r}")


def parse_gate_level_verilog_text(
    raw: str,
    lib_cells: dict[str, CellDef],
    expected_top: str,
    *,
    source_name: str = "<verilog>",
) -> BitNetlist:
    """Parse structural gate-level Verilog directly into a BitNetlist without Yosys or ABC."""
    no_block = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
    clean_lines = [re.sub(r"//.*$", "", ln) for ln in no_block.splitlines()]
    text = "\n".join(clean_lines)

    stmts: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(text)
    in_esc = False
    while i < n:
        ch = text[i]
        if in_esc:
            if ch.isspace():
                in_esc = False
            cur.append(ch)
            i += 1
            continue
        if ch == "\\":
            in_esc = True
            cur.append(ch)
            i += 1
            continue
        if ch == ";":
            s = "".join(cur).strip()
            if s:
                stmts.append(s)
            cur = []
            i += 1
            continue
        if text[i : i + 9] == "endmodule":
            if (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) and (
                i + 9 >= n or not (text[i + 9].isalnum() or text[i + 9] == "_")
            ):
                break
        cur.append(ch)
        i += 1

    if not stmts or not stmts[0].startswith("module "):
        raise ValueError(f"Expected `module {expected_top}` in {source_name}")
    m_hdr = re.match(r"^module\s+(\S+)\s*\(", stmts[0], flags=re.S)
    if not m_hdr or m_hdr.group(1) != expected_top:
        raise ValueError(f"Expected top `{expected_top}`, got `{stmts[0][:80]}`")

    wire_ranges: dict[str, tuple[int, int]] = {}
    port_dirs: dict[str, str] = {}

    def _split_top_commas(s: str) -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        esc = False
        depth = 0
        for ch_c in s:
            if esc:
                if ch_c.isspace():
                    esc = False
                buf.append(ch_c)
                continue
            if ch_c == "\\":
                esc = True
                buf.append(ch_c)
                continue
            if ch_c in "({[":
                depth += 1
            elif ch_c in ")}]":
                depth -= 1
            elif ch_c == "," and depth == 0:
                p = "".join(buf).strip()
                if p:
                    parts.append(p)
                buf = []
                continue
            buf.append(ch_c)
        p = "".join(buf).strip()
        if p:
            parts.append(p)
        return parts

    def _norm_ident(tok: str) -> str:
        t = tok.strip()
        return t[1:].strip() if t.startswith("\\") else t

    assigns: list[tuple[str, str]] = []
    instances: list[tuple[str, str, dict[str, str]]] = []
    decl_re = re.compile(
        r"^(input|output|wire)\s+(?:wire\s+)?(?:\[\s*(\d+)\s*:\s*(\d+)\s*\]\s+)?(.+)$",
        flags=re.S,
    )

    for st in stmts[1:]:
        st_s = st.strip()
        if not st_s:
            continue
        md = decl_re.match(st_s)
        if md:
            kind, msb_s, lsb_s, names_s = md.groups()
            rng = (int(msb_s), int(lsb_s)) if msb_s is not None else (-1, -1)
            for raw_nm in _split_top_commas(names_s):
                nm = _norm_ident(raw_nm)
                wire_ranges[nm] = rng
                if kind in ("input", "output"):
                    port_dirs[nm] = kind
            continue
        if st_s.startswith("assign "):
            rest = st_s[len("assign ") :].strip()
            eq_idx = -1
            esc = False
            for idx_c, ch_c in enumerate(rest):
                if esc:
                    if ch_c.isspace():
                        esc = False
                    continue
                if ch_c == "\\":
                    esc = True
                    continue
                if ch_c == "=":
                    eq_idx = idx_c
                    break
            if eq_idx < 0:
                raise ValueError(f"Malformed assign in {source_name}: {st_s}")
            assigns.append((rest[:eq_idx].strip(), rest[eq_idx + 1 :].strip()))
            continue

        p_idx = -1
        esc = False
        for idx_c, ch_c in enumerate(st_s):
            if esc:
                if ch_c.isspace():
                    esc = False
                continue
            if ch_c == "\\":
                esc = True
                continue
            if ch_c == "(":
                p_idx = idx_c
                break
        if p_idx < 0 or not st_s.endswith(")"):
            raise ValueError(f"Unrecognized Verilog statement in {source_name}: {st_s[:120]}")
        head = st_s[:p_idx].strip()
        hm = re.match(r"^(\S+)\s+(.+)$", head, flags=re.S)
        if not hm:
            raise ValueError(f"Malformed instance header in {source_name}: {head}")
        ctype = _norm_ident(hm.group(1))
        iname = _norm_ident(hm.group(2))
        port_body = st_s[p_idx + 1 : -1].strip()
        conns: dict[str, str] = {}
        if port_body:
            for item in _split_top_commas(port_body):
                pm = re.match(r"^\.\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*$", item, flags=re.S)
                if not pm:
                    raise ValueError(f"Malformed port connection `{item}` in `{iname}`")
                conns[pm.group(1)] = pm.group(2).strip()
        instances.append((ctype, iname, conns))

    def parse_expr_bits_msb_first(expr: str) -> list[str]:
        e = expr.strip()
        if not e:
            return []
        if e.startswith("{") and e.endswith("}"):
            out_b: list[str] = []
            for part in _split_top_commas(e[1:-1]):
                out_b.extend(parse_expr_bits_msb_first(part))
            return out_b
        lm = re.match(r"^(\d+)'([bBhHdD])([0-9a-fA-F_xXzZ]+)$", e)
        if lm:
            width = int(lm.group(1))
            base = lm.group(2).lower()
            digits = lm.group(3).replace("_", "").lower().replace("x", "0").replace("z", "0")
            val = int(digits, 2 if base == "b" else (16 if base == "h" else 10))
            return ["1" if ((val >> b) & 1) else "0" for b in range(width - 1, -1, -1)]
        if e.startswith("\\"):
            ws_m = re.match(r"^\\(\S+)(?:\s*(\[\s*\d+(?:\s*:\s*\d+)?\s*\]))?\s*$", e)
            if not ws_m:
                raise ValueError(f"Cannot parse escaped expr: {e!r}")
            nm, sel = ws_m.group(1), ws_m.group(2)
        else:
            nm_m = re.match(r"^([A-Za-z_][A-Za-z0-9_$]*)(?:\s*(\[\s*\d+(?:\s*:\s*\d+)?\s*\]))?\s*$", e)
            if not nm_m:
                raise ValueError(f"Cannot parse net expr: {e!r}")
            nm, sel = nm_m.group(1), nm_m.group(2)

        rng = wire_ranges.get(nm, (-1, -1))
        if sel:
            sm = re.match(r"^\[\s*(\d+)(?:\s*:\s*(\d+))?\s*\]$", sel)
            if not sm:
                raise ValueError(f"Bad bit select {sel!r} in {e!r}")
            hi = int(sm.group(1))
            lo = int(sm.group(2)) if sm.group(2) is not None else hi
            step = -1 if hi >= lo else 1
            if rng == (-1, -1) and hi == 0 and lo == 0:
                return [nm]
            return [f"{nm}[{k}]" for k in range(hi, lo + step, step)]
        if rng == (-1, -1):
            return [nm]
        msb, lsb = rng
        step = -1 if msb >= lsb else 1
        return [f"{nm}[{k}]" for k in range(msb, lsb + step, step)]

    net = BitNetlist(name=f"gate:{expected_top}")
    bit_driver: dict[str, int] = {"0": 0, "1": 1}

    for pnm, pdir in sorted(port_dirs.items()):
        if pdir == "input":
            if pnm == "clk":
                continue
            rng = wire_ranges[pnm]
            if rng == (-1, -1):
                bit_driver[pnm] = net.add_pi(pnm)
            else:
                lo, hi = min(rng[0], rng[1]), max(rng[0], rng[1])
                for b in range(lo, hi + 1):
                    bn = f"{pnm}[{b}]"
                    bit_driver[bn] = net.add_pi(bn)

    total_srams = sum(1 for ct, _, _ in instances if ct == SRAM_MACRO)
    comb_insts: list[tuple[CellDef, str, dict[str, str]]] = []
    ff_insts: list[tuple[CellDef, str, dict[str, str], int, int]] = []
    macro_srams: list[tuple[int, str, dict[str, str]]] = []

    for ctype, iname, conns in instances:
        if ctype == OWL_MACRO:
            if conns:
                raise ValueError(f"Expected portless `{OWL_MACRO}`, got {list(conns)}")
            net.excluded_macros.append(f"{OWL_MACRO}:{iname} (passive portless artwork)")
            continue
        if ctype == SRAM_MACRO:
            bank = _sram_bank_from_inst(iname, total_srams)
            net.excluded_macros.append(f"{SRAM_MACRO}:{iname} (bank {bank}, {SRAM_INPUT_BITS} input bits checked, 16 A_DOUT bits shared PI)")
            clk_bits = parse_expr_bits_msb_first(conns["A_CLK"])
            if clk_bits != ["clk"]:
                raise ValueError(f"SRAM {iname} A_CLK not connected directly to `clk`: {clk_bits}")
            dout_bits = parse_expr_bits_msb_first(conns["A_DOUT"])
            if len(dout_bits) != 16:
                raise ValueError(f"SRAM {iname} A_DOUT width {len(dout_bits)} != 16")
            for idx_b, wbit in enumerate(reversed(dout_bits)):
                bit_driver[wbit] = net.add_pi(f"sram{bank}_A_DOUT[{idx_b}]")
            macro_srams.append((bank, iname, conns))
            continue

        if ctype not in lib_cells:
            raise ValueError(f"Unknown cell type `{ctype}` (not in Liberty) at `{iname}`")
        cdef = lib_cells[ctype]
        if cdef.is_unsupported_seq:
            raise ValueError(f"Unsupported sequential/tri-state cell `{ctype}` at `{iname}`")
        if cdef.is_ff:
            clk_bits = parse_expr_bits_msb_first(conns.get(cdef.ff_clk or "CLK", ""))
            if clk_bits != ["clk"]:
                raise ValueError(f"FF `{iname}` ({ctype}) CLK not wired to `clk`: {clk_bits}")
            ff_idx, state_nid = net.add_ff_placeholder(iname)
            ff_insts.append((cdef, iname, conns, ff_idx, state_nid))
        else:
            comb_insts.append((cdef, iname, conns))

    # Linear-time O(N) Kahn topological evaluation over pre-parsed pin bit tokens:
    ops: list[tuple[Any, ...]] = []
    rem_deps: list[int] = []
    waiters: dict[str, list[int]] = {}
    ready_q: list[int] = []

    def _register_op(op_tuple: tuple[Any, ...], dep_bits: Sequence[str]) -> None:
        op_id = len(ops)
        ops.append(op_tuple)
        unresolved = {b for b in dep_bits if b not in bit_driver}
        rem_deps.append(len(unresolved))
        if not unresolved:
            ready_q.append(op_id)
        else:
            for b in unresolved:
                waiters.setdefault(b, []).append(op_id)

    def _drive_bit(bname: str, nid: int) -> None:
        if bname in bit_driver:
            return
        bit_driver[bname] = nid
        for w_op in waiters.pop(bname, ()):
            rem_deps[w_op] -= 1
            if rem_deps[w_op] == 0:
                ready_q.append(w_op)

    for lhs, rhs in assigns:
        lbits = parse_expr_bits_msb_first(lhs)
        rbits = parse_expr_bits_msb_first(rhs)
        if len(lbits) != len(rbits):
            raise ValueError(f"Assign width mismatch: {lbits} vs {rbits}")
        for lb, rb in zip(lbits, rbits):
            _register_op(("ASSIGN", lb, rb), (rb,))

    for cdef, iname, conns, ff_idx, state_nid in ff_insts:
        clr_pin = cdef.ff_clear_active_low
        assert clr_pin is not None
        rbits = parse_expr_bits_msb_first(conns[clr_pin])
        if len(rbits) != 1:
            raise ValueError(f"FF {iname} {clr_pin} width != 1")
        outs: list[tuple[str, str]] = []
        for out_pin, func in cdef.outputs.items():
            if out_pin in conns and conns[out_pin]:
                obits = parse_expr_bits_msb_first(conns[out_pin])
                if len(obits) != 1:
                    raise ValueError(f"FF {iname} {out_pin} width != 1")
                outs.append((obits[0], func))
        _register_op(("FF_Q", ff_idx, state_nid, rbits[0], outs), (rbits[0],))

    for cdef, iname, conns in comb_insts:
        in_map: dict[str, str] = {}
        for ip in cdef.inputs:
            ibits = parse_expr_bits_msb_first(conns.get(ip, ""))
            if len(ibits) != 1:
                raise ValueError(f"Cell {iname} ({cdef.name}) pin {ip} width != 1")
            in_map[ip] = ibits[0]
        outs_c: list[tuple[str, str]] = []
        for out_pin, func in cdef.outputs.items():
            if out_pin in conns and conns[out_pin]:
                obits = parse_expr_bits_msb_first(conns[out_pin])
                if len(obits) != 1:
                    raise ValueError(f"Cell {iname} pin {out_pin} width != 1")
                outs_c.append((obits[0], func))
        _register_op(("COMB", in_map, outs_c), list(in_map.values()))

    q_head = 0
    while q_head < len(ready_q):
        op = ops[ready_q[q_head]]
        q_head += 1
        kind = op[0]
        if kind == "ASSIGN":
            _, lb, rb = op
            _drive_bit(lb, bit_driver[rb])
        elif kind == "FF_Q":
            _, ff_idx, state_nid, rbit, outs = op
            rst_n_nid = bit_driver[rbit]
            net.flops[ff_idx].rst_n_node = rst_n_nid
            q_eff = net.mk_mux(rst_n_nid, 0, state_nid)
            for obit, func in outs:
                if func == "IQ":
                    _drive_bit(obit, q_eff)
                elif func == "IQN":
                    _drive_bit(obit, net.mk_not(q_eff))
                else:
                    raise ValueError(f"Unsupported FF output function {func!r}")
        elif kind == "COMB":
            _, in_map, outs_c = op
            pin_nids = {ip: bit_driver[bname] for ip, bname in in_map.items()}
            for obit, func in outs_c:
                _drive_bit(obit, eval_liberty_expr(func, pin_nids, net))

    if q_head != len(ops):
        unresolved_cnt = sum(1 for r in rem_deps if r > 0)
        raise ValueError(
            f"Combinational cycle or undriven net in {source_name}: {unresolved_cnt}/{len(ops)} ops unresolved"
        )

    for cdef, iname, conns, ff_idx, _ in ff_insts:
        dbits = parse_expr_bits_msb_first(conns[cdef.ff_d or "D"])
        if len(dbits) != 1 or dbits[0] not in bit_driver:
            raise ValueError(f"FF {iname} D input unresolved: {dbits}")
        net.flops[ff_idx].d_node = bit_driver[dbits[0]]

    for pnm, pdir in sorted(port_dirs.items()):
        if pdir == "output":
            rng = wire_ranges[pnm]
            if rng == (-1, -1):
                net.po_map[pnm] = bit_driver[pnm]
            else:
                lo, hi = min(rng[0], rng[1]), max(rng[0], rng[1])
                for b in range(lo, hi + 1):
                    bn = f"{pnm}[{b}]"
                    net.po_map[bn] = bit_driver[bn]

    for bank, iname, conns in sorted(macro_srams):
        for pnm, width in SRAM_INPUT_PORTS:
            pbits = parse_expr_bits_msb_first(conns[pnm])
            if len(pbits) != width:
                raise ValueError(f"SRAM {iname} {pnm} width {len(pbits)} != {width}")
            if width == 1:
                net.po_map[f"sram{bank}_{pnm}"] = bit_driver[pbits[0]]
            else:
                for idx_b, wbit in enumerate(reversed(pbits)):
                    net.po_map[f"sram{bank}_{pnm}[{idx_b}]"] = bit_driver[wbit]

    return net


def parse_gate_level_verilog_pure_python(
    verilog_path: Path,
    lib_cells: dict[str, CellDef],
    expected_top: str,
) -> BitNetlist:
    return parse_gate_level_verilog_text(
        verilog_path.read_text(encoding="utf-8"),
        lib_cells,
        expected_top,
        source_name=verilog_path.name,
    )


def prune_unreachable_flops_pure_python(net: BitNetlist) -> BitNetlist:
    """Backward cone-of-influence traversal from primary & macro outputs."""
    live_nodes: set[int] = set()
    live_ffs: set[int] = set()
    stack: list[int] = list(net.po_map.values())

    while stack:
        nid = stack.pop()
        if nid < 2 or nid in live_nodes:
            continue
        live_nodes.add(nid)
        op = net.nodes[nid]
        kind = op[0]
        if kind == "PI":
            continue
        if kind == "FF_STATE":
            ff_idx = int(op[1])
            if ff_idx not in live_ffs:
                live_ffs.add(ff_idx)
                f = net.flops[ff_idx]
                stack.append(f.d_node)
                stack.append(f.rst_n_node)
        else:
            for arg in op[1:]:
                if isinstance(arg, int):
                    stack.append(arg)

    if len(live_ffs) == len(net.flops) and len(live_nodes) == len(net.nodes) - 2:
        return net

    out = BitNetlist(name=net.name)
    out.excluded_macros = list(net.excluded_macros)
    old_ff_to_new: dict[int, int] = {}
    new_ff_state_nid: dict[int, int] = {}
    old_node_to_new: dict[int, int] = {0: 0, 1: 1}

    for old_idx in sorted(live_ffs):
        of = net.flops[old_idx]
        new_idx, state_nid = out.add_ff_placeholder(of.name)
        out.flops[new_idx].arst_val = of.arst_val
        old_ff_to_new[old_idx] = new_idx
        new_ff_state_nid[new_idx] = state_nid

    for nid in range(2, len(net.nodes)):
        if nid not in live_nodes:
            continue
        op = net.nodes[nid]
        kind = op[0]
        if kind == "PI":
            old_node_to_new[nid] = out.add_pi(str(op[1]))
        elif kind == "FF_STATE":
            old_node_to_new[nid] = new_ff_state_nid[old_ff_to_new[int(op[1])]]
        elif kind == "NOT":
            old_node_to_new[nid] = out.mk_not(old_node_to_new[int(op[1])])
        elif kind == "AND":
            old_node_to_new[nid] = out.mk_and(old_node_to_new[int(op[1])], old_node_to_new[int(op[2])])
        elif kind == "OR":
            old_node_to_new[nid] = out.mk_or(old_node_to_new[int(op[1])], old_node_to_new[int(op[2])])
        elif kind == "XOR":
            old_node_to_new[nid] = out.mk_xor(old_node_to_new[int(op[1])], old_node_to_new[int(op[2])])
        elif kind == "MUX":
            old_node_to_new[nid] = out.mk_mux(
                old_node_to_new[int(op[1])],
                old_node_to_new[int(op[2])],
                old_node_to_new[int(op[3])],
            )

    for old_idx, new_idx in old_ff_to_new.items():
        of = net.flops[old_idx]
        out.flops[new_idx].d_node = old_node_to_new[of.d_node]
        out.flops[new_idx].rst_n_node = old_node_to_new[of.rst_n_node]

    for po, old_nid in net.po_map.items():
        out.po_map[po] = old_node_to_new[old_nid]

    return out


# ---------------------------------------------------------------------------
# 4. Unoptimized RTL Gold Elaborator (zero opt* passes, zero ABC)
# ---------------------------------------------------------------------------


def load_unoptimized_rtl_gold(
    top: str,
    sources: Sequence[Path],
    yosys_bin: str = "yosys",
) -> BitNetlist:
    with tempfile.TemporaryDirectory(prefix="gold_unopt_") as td:
        out_j = Path(td) / "gold.json"
        read_cmds = "; ".join(f"read_verilog {s}" for s in sources)
        ys = (
            f"{read_cmds}; "
            f"hierarchy -check -top {top}; "
            f"proc; flatten; memory_map; techmap; dffunmap; simplemap; "
            f"write_json {out_j}"
        )
        res = subprocess.run([yosys_bin, "-q", "-p", ys], capture_output=True, text=True)
        if res.returncode != 0 or not out_j.is_file():
            raise RuntimeError(f"Unoptimized RTL elaboration failed:\n{res.stderr}")
        data = json.loads(out_j.read_text(encoding="utf-8"))

    mod = data["modules"][top]
    net = BitNetlist(name=f"rtl:{top}")
    bit_driver: dict[Any, int] = {"0": 0, "1": 1, "x": 0, "z": 0}

    bit_names: dict[int, str] = {}
    for wname, winfo in sorted(mod["netnames"].items()):
        if wname.startswith("$"):
            continue
        bits = winfo["bits"]
        for idx_b, b in enumerate(bits):
            if isinstance(b, int) and b not in bit_names:
                bit_names[b] = f"{wname}[{idx_b}]" if len(bits) > 1 else wname

    clk_bits = mod["ports"]["clk"]["bits"]
    assert len(clk_bits) == 1
    clk_bit = clk_bits[0]

    for pnm, pinfo in sorted(mod["ports"].items()):
        if pinfo["direction"] == "input":
            if pnm == "clk":
                continue
            bits = pinfo["bits"]
            if len(bits) == 1:
                bit_driver[bits[0]] = net.add_pi(pnm)
            else:
                for idx_b, b in enumerate(bits):
                    bit_driver[b] = net.add_pi(f"{pnm}[{idx_b}]")

    cells = mod["cells"]
    total_srams = sum(1 for c in cells.values() if c["type"] == SRAM_MACRO)
    comb_cells = []
    ff_cells = []
    macro_srams = []

    for cname, c in sorted(cells.items()):
        ct = c["type"]
        if ct == "$scopeinfo":
            continue
        if ct == OWL_MACRO:
            net.excluded_macros.append(f"{OWL_MACRO}:{cname} (passive portless artwork)")
            continue
        if ct == SRAM_MACRO:
            bank = _sram_bank_from_inst(cname, total_srams)
            net.excluded_macros.append(f"{SRAM_MACRO}:{cname} (bank {bank}, {SRAM_INPUT_BITS} input bits checked, 16 A_DOUT bits shared PI)")
            conns = c["connections"]
            if conns["A_CLK"] != [clk_bit]:
                raise ValueError(f"RTL SRAM {cname} A_CLK != clk")
            for idx_b, b in enumerate(conns["A_DOUT"]):
                bit_driver[b] = net.add_pi(f"sram{bank}_A_DOUT[{idx_b}]")
            macro_srams.append((bank, cname, conns))
            continue
        if ct in ("$_DFF_PN0_", "$_DFF_PN1_", "$_DFF_P_"):
            conns = c["connections"]
            if conns["C"] != [clk_bit]:
                raise ValueError(f"RTL FF {cname} ({ct}) clock != clk")
            q_b = conns["Q"][0]
            ff_idx, state_nid = net.add_ff_placeholder(bit_names.get(q_b, cname))
            net.flops[ff_idx].arst_val = 1 if ct == "$_DFF_PN1_" else 0
            ff_cells.append((ct, cname, conns, ff_idx, state_nid))
        else:
            comb_cells.append((ct, cname, c["connections"]))

    rtl_ops: list[tuple[Any, ...]] = []
    rtl_rem: list[int] = []
    rtl_waiters: dict[Any, list[int]] = {}
    rtl_q: list[int] = []

    def _reg_rtl_op(op_t: tuple[Any, ...], deps: Sequence[Any]) -> None:
        oid = len(rtl_ops)
        rtl_ops.append(op_t)
        unres = {b for b in deps if b not in bit_driver}
        rtl_rem.append(len(unres))
        if not unres:
            rtl_q.append(oid)
        else:
            for b in unres:
                rtl_waiters.setdefault(b, []).append(oid)

    def _drive_rtl_bit(b: Any, nid: int) -> None:
        if b in bit_driver:
            return
        bit_driver[b] = nid
        for w_oid in rtl_waiters.pop(b, ()):
            rtl_rem[w_oid] -= 1
            if rtl_rem[w_oid] == 0:
                rtl_q.append(w_oid)

    for ct, cname, conns, ff_idx, state_nid in ff_cells:
        if ct == "$_DFF_P_":
            net.flops[ff_idx].rst_n_node = 1
            _drive_rtl_bit(conns["Q"][0], state_nid)
        else:
            _reg_rtl_op(("FF", ff_idx, state_nid, conns["R"][0], conns["Q"][0]), (conns["R"][0],))

    for ct, cname, conns in comb_cells:
        in_bits = [conns[p][0] for p in conns if p != "Y"]
        _reg_rtl_op(("COMB", ct, conns), in_bits)

    qh = 0
    while qh < len(rtl_q):
        op_t = rtl_ops[rtl_q[qh]]
        qh += 1
        if op_t[0] == "FF":
            _, ff_idx, state_nid, rb, qb = op_t
            rn = bit_driver[rb]
            net.flops[ff_idx].rst_n_node = rn
            _drive_rtl_bit(qb, net.mk_mux(rn, net.flops[ff_idx].arst_val, state_nid))
        else:
            _, ct, conns = op_t
            a = bit_driver[conns["A"][0]]
            b = bit_driver[conns["B"][0]] if "B" in conns else 0
            s = bit_driver[conns["S"][0]] if "S" in conns else 0
            if ct == "$_NOT_":
                y = net.mk_not(a)
            elif ct == "$_BUF_":
                y = a
            elif ct == "$_AND_":
                y = net.mk_and(a, b)
            elif ct == "$_NAND_":
                y = net.mk_not(net.mk_and(a, b))
            elif ct == "$_OR_":
                y = net.mk_or(a, b)
            elif ct == "$_NOR_":
                y = net.mk_not(net.mk_or(a, b))
            elif ct == "$_XOR_":
                y = net.mk_xor(a, b)
            elif ct == "$_XNOR_":
                y = net.mk_not(net.mk_xor(a, b))
            elif ct == "$_ANDNOT_":
                y = net.mk_and(a, net.mk_not(b))
            elif ct == "$_ORNOT_":
                y = net.mk_or(a, net.mk_not(b))
            elif ct == "$_MUX_":
                y = net.mk_mux(s, a, b)
            else:
                raise ValueError(f"Unexpected cell type in unoptimized RTL: {ct}")
            _drive_rtl_bit(conns["Y"][0], y)

    if qh != len(rtl_ops):
        raise RuntimeError(
            f"Unresolved cone in RTL {top}: {len(rtl_ops) - qh}/{len(rtl_ops)} ops unresolved"
        )

    for _ct, _cname, conns, ff_idx, _ in ff_cells:
        net.flops[ff_idx].d_node = bit_driver[conns["D"][0]]

    for pnm, pinfo in sorted(mod["ports"].items()):
        if pinfo["direction"] == "output":
            bits = pinfo["bits"]
            if len(bits) == 1:
                net.po_map[pnm] = bit_driver[bits[0]]
            else:
                for idx_b, b in enumerate(bits):
                    net.po_map[f"{pnm}[{idx_b}]"] = bit_driver[b]

    for bank, cname, conns in sorted(macro_srams):
        for pnm, width in SRAM_INPUT_PORTS:
            bits = conns[pnm]
            if len(bits) != width:
                raise ValueError(f"RTL SRAM {cname} {pnm} width {len(bits)} != {width}")
            if width == 1:
                net.po_map[f"sram{bank}_{pnm}"] = bit_driver[bits[0]]
            else:
                for idx_b, b in enumerate(bits):
                    net.po_map[f"sram{bank}_{pnm}[{idx_b}]"] = bit_driver[b]

    return net


# ---------------------------------------------------------------------------
# 5. 64-Lane Bit-Parallel Simulator + Z3 Unbounded Sequential Prover
# ---------------------------------------------------------------------------

MASK64 = (1 << 64) - 1


def eval_netlist_64(
    net: BitNetlist, pi_vals: dict[str, int], ff_state: list[int]
) -> tuple[list[int], list[int]]:
    vals = [0] * len(net.nodes)
    vals[1] = MASK64
    for nid in range(2, len(net.nodes)):
        op = net.nodes[nid]
        kind = op[0]
        if kind == "PI":
            vals[nid] = pi_vals[str(op[1])]
        elif kind == "FF_STATE":
            vals[nid] = ff_state[int(op[1])]
        elif kind == "NOT":
            vals[nid] = vals[int(op[1])] ^ MASK64
        elif kind == "AND":
            vals[nid] = vals[int(op[1])] & vals[int(op[2])]
        elif kind == "OR":
            vals[nid] = vals[int(op[1])] | vals[int(op[2])]
        elif kind == "XOR":
            vals[nid] = vals[int(op[1])] ^ vals[int(op[2])]
        elif kind == "MUX":
            s = vals[int(op[1])]
            vals[nid] = ((s ^ MASK64) & vals[int(op[2])]) | (s & vals[int(op[3])])
    next_raw = []
    for f in net.flops:
        rn = vals[f.rst_n_node]
        arst_v = MASK64 if f.arst_val else 0
        d = vals[f.d_node]
        next_raw.append(((rn ^ MASK64) & arst_v) | (rn & d))
    return vals, next_raw


def step_async_reset_once_64(
    net: BitNetlist, pi_vals_next: dict[str, int], raw_state: list[int]
) -> list[int]:
    vals, _ = eval_netlist_64(net, pi_vals_next, raw_state)
    out: list[int] = []
    for idx, f in enumerate(net.flops):
        rn = vals[f.rst_n_node]
        arst_v = MASK64 if f.arst_val else 0
        out.append(((rn ^ MASK64) & arst_v) | (rn & raw_state[idx]))
    return out


def prove_sequential_equivalence_z3(
    gold_raw: BitNetlist,
    gate_raw: BitNetlist,
    z3_bin: str = "z3",
    *,
    skip_sim_witness: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    gold = prune_unreachable_flops_pure_python(gold_raw)
    gate = prune_unreachable_flops_pure_python(gate_raw)

    if set(gold.po_map.keys()) != set(gate.po_map.keys()):
        missing = sorted(set(gold.po_map.keys()) ^ set(gate.po_map.keys()))
        raise RuntimeError(f"Output/macro-port mismatch between RTL and Gate: {missing}")

    all_pis = sorted(set(gold.pi_map.keys()) | set(gate.pi_map.keys()))
    all_pos = sorted(gold.po_map.keys())

    # Induction proves nothing without a base case, and the base case is taken
    # under `rst_n == 0`. Refuse a reset-free target rather than skip it.
    if "rst_n" not in all_pis:
        raise ValueError(
            "no `rst_n` primary input: the base-case obligation cannot be discharged, "
            "so sequential equivalence cannot be proved for this target"
        )

    Ng = len(gold.flops)
    Nt = len(gate.flops)
    total_vars = 1 + Ng + Nt
    rng = random.Random(0x2A4C0883)

    interesting_words = [
        0x0000,
        0x10FF, 0x14AA, 0x1855, 0x1C3E,
        0x100E, 0x101E, 0x102E, 0x103E,
        0xA01A, 0xAC1A,
        0xA01B, 0xA41C, 0xA81D, 0xAC1E, 0xA01F,
        0x921D, 0x961E,
        0xA000, 0xA401, 0xA802, 0xAC03, 0xA004, 0xA405,
        0x9203, 0x9604,
        0xA010, 0xA411, 0xA812, 0xAC13, 0xA014,
        0xA416, 0xA817,
        0xAA00, 0xAF00,
        0x3100, 0x4600, 0x8000, 0x8100,
        0xB002, 0xB055, 0xC055, 0xD0AA, 0xE033, 0xF000,
    ]

    def set_bus_word(d: dict[str, int], prefix: str, width: int, lane_words: Sequence[int]) -> None:
        for b in range(width):
            key = f"{prefix}[{b}]"
            if key in d:
                mask = 0
                for ln_i, w in enumerate(lane_words):
                    if (w >> b) & 1:
                        mask |= 1 << ln_i
                d[key] = mask

    has_top_banks = "ui_in[7]" in all_pis and "sram3_A_DOUT[0]" in all_pis
    has_pm_mode = "mode_pin" in all_pis and "load_en" in all_pis

    # Shift all 1,024 words to exercise both page bits and the full flag.
    # Keep the four extra load clocks and the post-load stimulus offsets.
    load_end = 16 * (1 << SRAM_ADDR_WIDTH) + 4
    # Fixed bank masks for lanes 0..55 (14 lanes per bank 0..3).
    bank_b0_mask = 0
    bank_b1_mask = 0
    for ln_i in range(56):
        b_id = ln_i // 14
        if b_id & 1:
            bank_b0_mask |= 1 << ln_i
        if b_id & 2:
            bank_b1_mask |= 1 << ln_i

    def make_pis(step: int) -> dict[str, int]:
        d = {p: rng.getrandbits(64) for p in all_pis}
        if step == -1:
            if "rst_n" in d:
                d["rst_n"] = 0
            return d
        if "rst_n" in d:
            d["rst_n"] = MASK64
        if has_pm_mode:
            if step < load_end:
                d["mode_pin"] = (d["mode_pin"] & ~0xFFFF) | 0x0FFF
                d["load_en"] = d["load_en"] | 0x0FFF
            elif step == load_end:
                d["mode_pin"] = 0
        if has_top_banks:
            if step < 68:
                # Lanes 56..63 shift 1 word into each of banks 0..3 (17 clocks/bank), while lanes 0..55 shift continuously!
                d["ui_in[7]"] = MASK64
                fast_bank = (step // 17) % 4
                fb0 = 0xFF000000_00000000 if (fast_bank & 1) else 0
                fb1 = 0xFF000000_00000000 if (fast_bank & 2) else 0
                d["ui_in[2]"] = bank_b0_mask | fb0
                d["ui_in[3]"] = bank_b1_mask | fb1
            elif step < load_end:
                # Lanes 0..55 continue the full load on program banks 0..3.
                # Lanes 56..63 drop MODE=0 into run_phase!
                d["ui_in[7]"] = 0x00FFFFFF_FFFFFFFF
                d["ui_in[2]"] = (d["ui_in[2]"] & 0xFF000000_00000000) | bank_b0_mask
                d["ui_in[3]"] = (d["ui_in[3]"] & 0xFF000000_00000000) | bank_b1_mask
            elif step == load_end:
                d["ui_in[7]"] = 0
            elif step == load_end + 140:
                d["rst_n"] = 0xFFFFFFFF_FFFF00FF

        for bus in ("instr_word", "rom_word", "sram0_A_DOUT", "sram1_A_DOUT", "sram2_A_DOUT", "sram3_A_DOUT"):
            if f"{bus}[0]" in d:
                words = []
                for ln_i in range(64):
                    if rng.getrandbits(1):
                        w = 0x1000 | (rng.randrange(4) << 10) | rng.getrandbits(8)
                    else:
                        bw = interesting_words[rng.randrange(len(interesting_words))]
                        w = (bw & 0xF3FF) | (rng.randrange(4) << 10)
                        if (bw >> 12) in (0xB, 0xC, 0xD, 0xE):
                            w = (w & 0xFF00) | rng.getrandbits(8)
                    words.append(w)
                # Boot supervisor wake-up sequence on lanes entering run_phase:
                if has_top_banks and ((69 <= step <= 84) or (load_end < step <= load_end + 16)):
                    seq = [
                        0x103E, 0xA01A, 0x14AA, 0xA41F,
                        0x101E, 0xA01A, 0xA41F,
                        0x102E, 0xA01A, 0xA41F,
                        0x103E, 0xA01A,
                        0xA005, 0x0000,  # WCTL RUN + NOP -> sets rom_exit = 1!
                        0xC0A5, 0xB03C,  # JMP 0xA5 + WAIT 0x3C!
                    ]
                    wf = seq[(step - (69 if step < 100 else load_end + 1)) % len(seq)]
                    if bus in ("sram0_A_DOUT", "rom_word"):
                        for ln_i in (range(56, 64) if step < 100 else range(0, 56)):
                            words[ln_i] = wf
                set_bus_word(d, bus, 16, words)
        return d

    traces: list[list[int]] = [[] for _ in range(total_vars)]

    def record_sample(gs: list[int], ts: list[int]) -> None:
        traces[0].append(0)
        for idx_f, v in enumerate(gs):
            traces[1 + idx_f].append(v)
        for idx_f, v in enumerate(ts):
            traces[1 + Ng + idx_f].append(v)

    g_st = [MASK64 if f.arst_val else 0 for f in gold.flops]
    t_st = [MASK64 if f.arst_val else 0 for f in gate.flops]
    pi0 = make_pis(-1)
    g_st = step_async_reset_once_64(gold, pi0, g_st)
    g_st = step_async_reset_once_64(gold, pi0, g_st)
    t_st = step_async_reset_once_64(gate, pi0, t_st)
    t_st = step_async_reset_once_64(gate, pi0, t_st)
    record_sample(g_st, t_st)

    n_sim_steps = load_end + 180 if (has_top_banks or has_pm_mode) else (360 if Ng > 20 else 80)
    for step in range(n_sim_steps):
        pi_cur = make_pis(step)
        g_vals, g_raw = eval_netlist_64(gold, pi_cur, g_st)
        t_vals, t_raw = eval_netlist_64(gate, pi_cur, t_st)

        if not skip_sim_witness:
            for po in all_pos:
                gv = g_vals[gold.po_map[po]]
                tv = t_vals[gate.po_map[po]]
                if gv != tv:
                    diff = gv ^ tv
                    bad_lane = (diff & -diff).bit_length() - 1
                    return {
                        "status": "counterexample",
                        "optimizer_engine": "yosys+abc",
                        "equivalence_solver": "z3",
                        "method": "simulation_witness",
                        "cycle": step,
                        "mismatch_ports": [po],
                        "gold_bit": (gv >> bad_lane) & 1,
                        "gate_bit": (tv >> bad_lane) & 1,
                        "elapsed_sec": round(time.perf_counter() - t0, 3),
                    }

        g_st = step_async_reset_once_64(gold, pi_cur, g_raw)
        t_st = step_async_reset_once_64(gate, pi_cur, t_raw)
        if step < 160 or step >= n_sim_steps - 220 or (step & 15) == 15:
            record_sample(g_st, t_st)

    t_sim = time.perf_counter() - t0

    classes: dict[tuple[int, ...], list[tuple[int, int]]] = {}
    for vid in range(total_vars):
        tr = tuple(traces[vid])
        inv_tr = tuple(w ^ MASK64 for w in tr)
        if tr <= inv_tr:
            classes.setdefault(tr, []).append((vid, 0))
        else:
            classes.setdefault(inv_tr, []).append((vid, 1))
    part_list: list[list[tuple[int, int]]] = [grp for grp in classes.values() if len(grp) >= 2]

    # Additional 30-round 1-step partition-preserving refinement in 64-lane Python
    # to eliminate any unexercised carry combinations before invoking Z3:
    for rnd in range(30):
        gs64 = [0] * Ng
        ts64 = [0] * Nt
        in_grp: set[int] = set()
        for grp in part_list:
            ref_v, _ = grp[0]
            rw = 0 if ref_v == 0 else rng.getrandbits(64)
            for vid, pol in grp:
                in_grp.add(vid)
                if vid == 0:
                    continue
                val = (rw ^ MASK64) if pol else rw
                if vid <= Ng:
                    gs64[vid - 1] = val
                else:
                    ts64[vid - 1 - Ng] = val
        for vid in range(1, total_vars):
            if vid not in in_grp:
                val = rng.getrandbits(64)
                if vid <= Ng:
                    gs64[vid - 1] = val
                else:
                    ts64[vid - 1 - Ng] = val
        pic = make_pis(load_end + 20 + rnd)
        pin = make_pis(load_end + 21 + rnd)
        if rnd % 5 == 0 and "rst_n" in pic:
            pic["rst_n"] = rng.getrandbits(64)
            pin["rst_n"] = rng.getrandbits(64)
        _, g_raw = eval_netlist_64(gold, pic, gs64)
        _, t_raw = eval_netlist_64(gate, pic, ts64)
        gs_n = step_async_reset_once_64(gold, pin, g_raw)
        ts_n = step_async_reset_once_64(gate, pin, t_raw)
        nw = [0] + gs_n + ts_n
        new_p = []
        for grp in part_list:
            b: dict[int, list[tuple[int, int]]] = {}
            for vid, pol in grp:
                sig = (nw[vid] ^ MASK64) if pol else nw[vid]
                b.setdefault(sig, []).append((vid, pol))
            for sub in b.values():
                if len(sub) >= 2:
                    new_p.append(sub)
        part_list = new_p

    if Ng >= 100:
        print(
            f"  [prover] {gold.name} vs {gate.name}: sim+pre-refine in {time.perf_counter()-t0:.2f}s, candidate_classes={len(part_list)}",
            file=sys.stderr,
            flush=True,
        )

    def var_smt_curr(vid: int) -> str:
        if vid == 0:
            return "false"
        return f"g_s_{vid - 1}" if vid <= Ng else f"t_s_{vid - 1 - Ng}"

    def var_smt_next(vid: int) -> str:
        if vid == 0:
            return "false"
        return f"g_ns_{vid - 1}" if vid <= Ng else f"t_ns_{vid - 1 - Ng}"

    def emit_net_smt(
        net: BitNetlist,
        prefix: str,
        pi_prefix: str,
        state_names: Sequence[str],
        roots: set[int] | None = None,
    ) -> tuple[list[str], dict[int, str]]:
        needed: set[int] | None = None
        if roots is not None:
            needed = set()
            st = [r for r in roots if r >= 2]
            while st:
                x = st.pop()
                if x < 2 or x in needed:
                    continue
                needed.add(x)
                op = net.nodes[x]
                if op[0] not in ("PI", "FF_STATE"):
                    for arg in op[1:]:
                        if isinstance(arg, int):
                            st.append(arg)
        lines: list[str] = []
        nmap: dict[int, str] = {0: "false", 1: "true"}
        for nid in range(2, len(net.nodes)):
            if needed is not None and nid not in needed:
                continue
            op = net.nodes[nid]
            kind = op[0]
            if kind == "PI":
                nmap[nid] = f"|{pi_prefix}_{op[1]}|"
                continue
            if kind == "FF_STATE":
                nmap[nid] = state_names[int(op[1])]
                continue
            vname = f"{prefix}_n_{nid}"
            if kind == "NOT":
                expr = f"(not {nmap[int(op[1])]})"
            elif kind == "AND":
                expr = f"(and {nmap[int(op[1])]} {nmap[int(op[2])]})"
            elif kind == "OR":
                expr = f"(or {nmap[int(op[1])]} {nmap[int(op[2])]})"
            elif kind == "XOR":
                expr = f"(xor {nmap[int(op[1])]} {nmap[int(op[2])]})"
            elif kind == "MUX":
                expr = f"(ite {nmap[int(op[1])]} {nmap[int(op[3])]} {nmap[int(op[2])]})"
            else:
                raise ValueError(f"Unknown node op {kind!r}")
            lines.append(f"(define-fun {vname} () Bool {expr})")
            nmap[nid] = vname
        return lines, nmap

    smt_header: list[str] = ["(set-logic QF_UF)", "(set-option :produce-models true)"]
    for p in all_pis:
        smt_header.append(f"(declare-const |pi_{p}| Bool)")
        smt_header.append(f"(declare-const |pi_nxt_{p}| Bool)")
    for idx_f in range(Ng):
        smt_header.append(f"(declare-const g_s_{idx_f} Bool)")
    for idx_f in range(Nt):
        smt_header.append(f"(declare-const t_s_{idx_f} Bool)")

    g_lines, g_nmap = emit_net_smt(gold, "gc", "pi", [f"g_s_{i}" for i in range(Ng)])
    t_lines, t_nmap = emit_net_smt(gate, "tc", "pi", [f"t_s_{i}" for i in range(Nt)])
    smt_header.extend(g_lines)
    smt_header.extend(t_lines)

    g_raw_names: list[str] = []
    for idx_f, f in enumerate(gold.flops):
        nm = f"g_raw_{idx_f}"
        av = "true" if f.arst_val else "false"
        smt_header.append(f"(define-fun {nm} () Bool (ite {g_nmap[f.rst_n_node]} {g_nmap[f.d_node]} {av}))")
        g_raw_names.append(nm)

    t_raw_names: list[str] = []
    for idx_f, f in enumerate(gate.flops):
        nm = f"t_raw_{idx_f}"
        av = "true" if f.arst_val else "false"
        smt_header.append(f"(define-fun {nm} () Bool (ite {t_nmap[f.rst_n_node]} {t_nmap[f.d_node]} {av}))")
        t_raw_names.append(nm)

    gp_lines, gp_nmap = emit_net_smt(
        gold, "gp", "pi_nxt", g_raw_names, {f.rst_n_node for f in gold.flops}
    )
    tp_lines, tp_nmap = emit_net_smt(
        gate, "tp", "pi_nxt", t_raw_names, {f.rst_n_node for f in gate.flops}
    )
    smt_header.extend(gp_lines)
    smt_header.extend(tp_lines)

    for idx_f, f in enumerate(gold.flops):
        av = "true" if f.arst_val else "false"
        smt_header.append(
            f"(define-fun g_ns_{idx_f} () Bool (ite {gp_nmap[f.rst_n_node]} {g_raw_names[idx_f]} {av}))"
        )
    for idx_f, f in enumerate(gate.flops):
        av = "true" if f.arst_val else "false"
        smt_header.append(
            f"(define-fun t_ns_{idx_f} () Bool (ite {tp_nmap[f.rst_n_node]} {t_raw_names[idx_f]} {av}))"
        )
    for idx_po, po in enumerate(all_pos):
        smt_header.append(
            f"(define-fun po_eq_{idx_po} () Bool (= {g_nmap[gold.po_map[po]]} {t_nmap[gate.po_map[po]]}))"
        )

    proc = subprocess.Popen(
        [z3_bin, "-in", "-smt2"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdin and proc.stdout
    proc.stdin.write("\n".join(smt_header) + "\n")
    proc.stdin.flush()

    def z3_cmd(s: str) -> None:
        assert proc.stdin
        proc.stdin.write(s + "\n")

    def z3_sync() -> str:
        assert proc.stdin and proc.stdout
        proc.stdin.write('(echo "__Z3_DONE__")\n')
        proc.stdin.flush()
        out_l: list[str] = []
        while True:
            ln = proc.stdout.readline()
            if not ln:
                break
            s = ln.strip()
            if s in ('"__Z3_DONE__"', "__Z3_DONE__"):
                break
            if s:
                out_l.append(s)
        return "\n".join(out_l)

    def lit_curr(vid: int, pol: int) -> str:
        v = var_smt_curr(vid)
        return f"(not {v})" if pol else v

    def lit_next(vid: int, pol: int) -> str:
        v = var_smt_next(vid)
        return f"(not {v})" if pol else v

    refinements = 0
    next_vars_str = " ".join(var_smt_next(vid) for vid in range(1, total_vars))

    # Obligation 1: Base Case from completely unconstrained power-up state under rst_n == 0
    while True:
        eqs_next = [
            f"(= {lit_next(grp[0][0], grp[0][1])} {lit_next(v, p)})"
            for grp in part_list
            for v, p in grp[1:]
        ]
        if not eqs_next:
            break
        z3_cmd("(push 1)")
        z3_cmd("(assert (not |pi_nxt_rst_n|))")
        z3_cmd(f"(assert (not (and {' '.join(eqs_next)})))")
        z3_cmd("(check-sat)")
        verdict = z3_sync()
        if verdict == "unsat":
            z3_cmd("(pop 1)")
            break
        if not verdict.startswith("sat"):
            proc.kill()
            raise RuntimeError(f"Unexpected Z3 base-case verdict: {verdict}")
        z3_cmd(f"(get-value ({next_vars_str}))")
        raw_vals = z3_sync()
        z3_cmd("(pop 1)")
        val_map = {
            m.group(1): (1 if m.group(2) == "true" else 0)
            for m in re.finditer(r"\(\s*([A-Za-z0-9_]+)\s+(true|false)\s*\)", raw_vals)
        }
        new_parts: list[list[tuple[int, int]]] = []
        for grp in part_list:
            b0, b1 = [], []
            for vid, pol in grp:
                bval = (0 if vid == 0 else val_map[var_smt_next(vid)]) ^ pol
                (b1 if bval else b0).append((vid, pol))
            if len(b0) >= 2:
                new_parts.append(b0)
            if len(b1) >= 2:
                new_parts.append(b1)
        part_list = new_parts
        refinements += 1

    # Obligation 2: Unbounded Inductive Step (\Phi(S) => \Phi(S') for ALL inputs and ALL resets)
    while True:
        eqs_curr = [
            f"(= {lit_curr(grp[0][0], grp[0][1])} {lit_curr(v, p)})"
            for grp in part_list
            for v, p in grp[1:]
        ]
        eqs_next = [
            f"(= {lit_next(grp[0][0], grp[0][1])} {lit_next(v, p)})"
            for grp in part_list
            for v, p in grp[1:]
        ]
        if not eqs_next:
            break
        z3_cmd("(push 1)")
        z3_cmd(f"(assert (and {' '.join(eqs_curr)}))")
        z3_cmd(f"(assert (not (and {' '.join(eqs_next)})))")
        z3_cmd("(check-sat)")
        verdict = z3_sync()
        if verdict == "unsat":
            z3_cmd("(pop 1)")
            break
        if not verdict.startswith("sat"):
            proc.kill()
            raise RuntimeError(f"Unexpected Z3 induction verdict: {verdict}")
        z3_cmd(f"(get-value ({next_vars_str}))")
        raw_vals = z3_sync()
        z3_cmd("(pop 1)")
        val_map = {
            m.group(1): (1 if m.group(2) == "true" else 0)
            for m in re.finditer(r"\(\s*([A-Za-z0-9_]+)\s+(true|false)\s*\)", raw_vals)
        }
        new_parts = []
        for grp in part_list:
            b0, b1 = [], []
            for vid, pol in grp:
                bval = (0 if vid == 0 else val_map[var_smt_next(vid)]) ^ pol
                (b1 if bval else b0).append((vid, pol))
            if len(b0) >= 2:
                new_parts.append(b0)
            if len(b1) >= 2:
                new_parts.append(b1)
        part_list = new_parts
        refinements += 1

    # Obligation 3: Output & Hard-Macro Boundary Implication (\Phi*(S) => gold_po == gate_po)
    eqs_curr = [
        f"(= {lit_curr(grp[0][0], grp[0][1])} {lit_curr(v, p)})"
        for grp in part_list
        for v, p in grp[1:]
    ]
    po_syms = " ".join(f"po_eq_{i}" for i in range(len(all_pos)))

    z3_cmd("(push 1)")
    if eqs_curr:
        z3_cmd(f"(assert (and {' '.join(eqs_curr)}))")
    z3_cmd(f"(assert (not (and {po_syms})))")
    z3_cmd("(check-sat)")
    out_verdict = z3_sync()

    if out_verdict == "unsat":
        z3_cmd("(pop 1)")
        z3_cmd("(exit)")
        proc.communicate(timeout=5)
        paired_gate_ffs = sum(
            1
            for grp in part_list
            for vid, _ in grp
            if vid > Ng and any(v2 <= Ng for v2, _ in grp)
        )
        return {
            "status": "equivalent",
            "optimizer_engine": "yosys+abc",
            "equivalence_solver": "z3",
            "gate_netlist_parser": "pure-python-structural-verilog+liberty (zero-yosys, zero-abc)",
            "gold_rtl_elaborator": "yosys-unoptimized-ast (proc+flatten+memory_map+techmap+dffunmap+simplemap; zero opt*/abc)",
            "gold_flops_raw": len(gold_raw.flops),
            "gold_flops_cone": Ng,
            "gate_flops": Nt,
            "paired_gate_flops_in_invariant": paired_gate_ffs,
            "invariant_classes": len(part_list),
            "invariant_equalities": len(eqs_curr),
            "z3_refinement_iterations": refinements,
            "obligations_unsat": {
                "base_case_from_unconstrained_powerup": True,
                "inductive_step_all_inputs_and_resets": True,
                "output_and_macro_boundary_implication": True,
            },
            "checked_output_and_macro_bits": len(all_pos),
            "excluded_hard_macros": sorted(set(gate.excluded_macros)),
            "excluded_unproved_logic_blocks": [],
            "sim_sec": round(t_sim, 3),
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    z3_cmd(f"(get-value ({po_syms}))")
    raw_po = z3_sync()
    z3_cmd("(pop 1)")
    z3_cmd("(exit)")
    proc.communicate(timeout=5)
    bad_ports = [
        all_pos[int(m.group(1))] for m in re.finditer(r"\bpo_eq_(\d+)\s+false\b", raw_po)
    ]
    return {
        "status": "counterexample",
        "optimizer_engine": "yosys+abc",
        "equivalence_solver": "z3",
        "method": "z3_smt_model",
        "z3_refinement_iterations": refinements,
        "mismatch_ports": bad_ports[:16],
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 6. Negative-Control Gate Mutators
# ---------------------------------------------------------------------------


def mutate_gate_inv_to_buf(verilog_text: str) -> tuple[str, dict[str, str]]:
    """Replace one `sg13cmos5l_inv_1` instance with `sg13cmos5l_buf_1` (`.Y(` -> `.X(`)."""
    m = re.search(r"\bsg13cmos5l_inv_1\s+(\S+)\s*\([^;]+;", verilog_text)
    if not m:
        raise ValueError("No sg13cmos5l_inv_1 instance found to mutate")
    orig = m.group(0)
    inst_name = m.group(1)
    mut = orig.replace("sg13cmos5l_inv_1", "sg13cmos5l_buf_1", 1).replace(".Y(", ".X(", 1)
    return verilog_text[: m.start()] + mut + verilog_text[m.end() :], {
        "mutation_kind": "single_gate_polarity_flip",
        "instance": inst_name,
        "from_cell": "sg13cmos5l_inv_1",
        "to_cell": "sg13cmos5l_buf_1",
    }


def mutate_gate_nand_to_nor(verilog_text: str) -> tuple[str, dict[str, str]]:
    """Replace one `sg13cmos5l_nand2_1` instance with `sg13cmos5l_nor2_1`."""
    m = re.search(r"\bsg13cmos5l_nand2_1\s+(\S+)\s*\([^;]+;", verilog_text)
    if not m:
        raise ValueError("No sg13cmos5l_nand2_1 instance found to mutate")
    orig = m.group(0)
    inst_name = m.group(1)
    mut = orig.replace("sg13cmos5l_nand2_1", "sg13cmos5l_nor2_1", 1)
    return verilog_text[: m.start()] + mut + verilog_text[m.end() :], {
        "mutation_kind": "single_gate_boolean_dual",
        "instance": inst_name,
        "from_cell": "sg13cmos5l_nand2_1",
        "to_cell": "sg13cmos5l_nor2_1",
    }


# ---------------------------------------------------------------------------
# 7. Synthesis & Pre-Layout STA Helpers
# ---------------------------------------------------------------------------


def categorize_cells(
    cells_by_type: dict[str, int], lib_cells: dict[str, CellDef]
) -> dict[str, dict[str, Any]]:
    cats: dict[str, dict[str, Any]] = {
        "sequential_dff": {"count": 0, "area_um2": 0.0},
        "multiplexer": {"count": 0, "area_um2": 0.0},
        "aoi_oai_complex": {"count": 0, "area_um2": 0.0},
        "nand_nor_and_or": {"count": 0, "area_um2": 0.0},
        "xor_xnor": {"count": 0, "area_um2": 0.0},
        "inv_buf_tie": {"count": 0, "area_um2": 0.0},
        "hard_macros_excluded": {"count": 0, "area_um2": 0.0},
    }
    for cname, cnt in sorted(cells_by_type.items()):
        if cname in (SRAM_MACRO, OWL_MACRO):
            cats["hard_macros_excluded"]["count"] += cnt
            continue
        cdef = lib_cells.get(cname)
        area = (cdef.area_um2 if cdef else 0.0) * cnt
        short = cname.removeprefix("sg13cmos5l_")
        if cdef and cdef.is_ff:
            key = "sequential_dff"
        elif short.startswith("mux"):
            key = "multiplexer"
        elif short.startswith(("a2", "o2")):
            key = "aoi_oai_complex"
        elif short.startswith(("xor", "xnor")):
            key = "xor_xnor"
        elif short.startswith(("inv", "buf", "clkbuf", "clkinv", "dly", "tie")):
            key = "inv_buf_tie"
        else:
            key = "nand_nor_and_or"
        cats[key]["count"] += cnt
        cats[key]["area_um2"] = round(cats[key]["area_um2"] + area, 4)
    return cats


def run_baseline_klt_synthesize(
    *,
    klt_bin: Path,
    pdk_root: Path,
    top: str,
    sources: Sequence[Path],
    scratch_dir: Path,
    lib_cells: dict[str, CellDef],
) -> tuple[Path, dict[str, Any]]:
    req_path = scratch_dir / f"baseline_synth_{top}.request.json"
    netlist_out = scratch_dir / f"{top}_baseline.v"
    req_doc = {
        "schema": "klt.synthesize.request/1",
        "engine": "yosys",
        "sources": [os.path.relpath(s, scratch_dir) for s in sources],
        "hdl_toplevel": top,
        "pdk": {"cell_library": "sg13cmos5l_stdcell", "corner": "typ_1p20V_25C"},
        "constraints": {"clock_period_ns": 20},
    }
    req_path.write_text(json.dumps(req_doc, indent=2) + "\n", encoding="utf-8")
    env = {**os.environ, "PDK_ROOT": str(pdk_root), "COLUMNS": "4096"}
    res = subprocess.run(
        [
            str(klt_bin),
            "synthesize",
            str(req_path),
            "--pdk",
            "ihp-sg13cmos5l",
            "--format",
            "json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    resp = json.loads(res.stdout)
    synth_v = scratch_dir / ".klt" / "synthesize" / str(resp["run_id"]) / f"{top}_synth.v"
    if not synth_v.is_file():
        candidates = list((scratch_dir / ".klt" / "synthesize" / str(resp["run_id"])).glob("*.v"))
        if not candidates:
            raise FileNotFoundError(f"klt synthesize did not emit a .v netlist under {synth_v.parent}")
        synth_v = candidates[0]
    shutil.copyfile(synth_v, netlist_out)
    by_type: dict[str, int] = resp["instance_counts_by_type"]
    macro_count = sum(v for k, v in by_type.items() if k in (SRAM_MACRO, OWL_MACRO))
    dff_count = sum(v for k, v in by_type.items() if lib_cells.get(k) and lib_cells[k].is_ff)
    total_area = round(float(resp["area_um2"]), 4)
    seq_area = round(float(resp["sequential_area_um2"]), 4)
    comb_area = round(total_area - seq_area, 4)
    stdcell_count = int(resp["instance_count"]) - macro_count
    metrics = {
        "flow": "klt synthesize (unmodified baseline recipe: synth; dfflibmap; abc -liberty; clean)",
        "total_instances": int(resp["instance_count"]),
        "stdcell_count": stdcell_count,
        "macro_count": macro_count,
        "dff_count": dff_count,
        "combinational_stdcell_count": stdcell_count - dff_count,
        "area_um2": total_area,
        "sequential_area_um2": seq_area,
        "combinational_area_um2": comb_area,
        "leakage_power_nw": round(float(resp.get("leakage_power_nw", 0.0)), 4),
        "netlist_sha256": sha256_file(netlist_out),
        "cell_categories": categorize_cells(by_type, lib_cells),
        "cells_by_type": dict(sorted(by_type.items())),
    }
    return netlist_out, metrics


def run_optimized_yosys_abc(
    *,
    yosys_bin: str,
    lib_path: Path,
    top: str,
    sources: Sequence[Path],
    scratch_dir: Path,
    lib_cells: dict[str, CellDef],
) -> tuple[Path, dict[str, Any]]:
    netlist_out = scratch_dir / f"{top}_optimized.v"
    stat_json = scratch_dir / f"{top}_optimized_stat.json"
    read_cmds = "\n".join(f"read_verilog {s}" for s in sources)
    fsm_attr = (
        'setattr -set fsm_encoding "none" w:load_crc_bank'
        if top == "tt_um_2amlogic_protocol_emulator"
        else ""
    )
    abc_g = "+strash;&get,-n;&fraig,-x;&deepsyn,-I,4,-J,50,-T,3;&put;strash;dc2;dc2;dch,-f;map"
    abc_lib = (
        "+strash;&get,-n;&fraig,-x;&deepsyn,-I,6,-J,50,-T,5;&put;"
        "strash;dc2;dc2;dch,-f;amap,-m,-Q,0.01,-F,50,-A,50,-C,5000"
    )
    ys_script = f"""
{read_cmds}
hierarchy -check -top {top}
{fsm_attr}
synth -flatten -top {top}
opt -full
opt_dff -sat
dffunmap
abc -g all -script {abc_g}
opt -full
dffunmap
dfflibmap -liberty {lib_path}
abc -D 20000 -liberty {lib_path} -dont_use sg13cmos5l_mux2_* -dont_use sg13cmos5l_mux4_* -dont_use sg13cmos5l_ebufn_* -dont_use sg13cmos5l_einvn_* -script {abc_lib}
opt_clean -purge
tee -q -o {stat_json} stat -liberty {lib_path} -json -top {top}
write_verilog -noattr {netlist_out}
"""
    env = {**os.environ, "COLUMNS": "4096"}
    subprocess.run([yosys_bin, "-q", "-p", ys_script], env=env, check=True)
    des = json.loads(stat_json.read_text(encoding="utf-8"))["design"]
    by_type: dict[str, int] = des["num_cells_by_type"]
    macro_count = sum(v for k, v in by_type.items() if k in (SRAM_MACRO, OWL_MACRO))
    dff_count = sum(v for k, v in by_type.items() if lib_cells.get(k) and lib_cells[k].is_ff)
    total_area = round(float(des["area"]), 4)
    seq_area = round(
        float(
            des.get(
                "sequential_area",
                sum((lib_cells[k].area_um2 if k in lib_cells else 0.0) * v for k, v in by_type.items() if k in lib_cells and lib_cells[k].is_ff),
            )
        ),
        4,
    )
    comb_area = round(total_area - seq_area, 4)
    stdcell_count = int(des["num_cells"]) - macro_count
    metrics = {
        "flow": "Yosys + ABC area-recovery pipeline (synth -flatten; opt -full; opt_dff -sat; dffunmap; two-stage &fraig/&deepsyn/dc2/dch -f/amap -D 20000 with mux2/mux4 folded into AOI/OAI/NAND/NOR)",
        "total_instances": int(des["num_cells"]),
        "stdcell_count": stdcell_count,
        "macro_count": macro_count,
        "dff_count": dff_count,
        "combinational_stdcell_count": stdcell_count - dff_count,
        "area_um2": total_area,
        "sequential_area_um2": seq_area,
        "combinational_area_um2": comb_area,
        "netlist_sha256": sha256_file(netlist_out),
        "cell_categories": categorize_cells(by_type, lib_cells),
        "cells_by_type": dict(sorted(by_type.items())),
    }
    return netlist_out, metrics


def run_prelayout_klt_sta(
    *,
    klt_bin: Path,
    pdk_root: Path,
    top: str,
    netlist_path: Path,
    has_sram: bool,
    has_owl: bool,
    derived_top_sdc: dict[str, Any],
    scratch_dir: Path,
    tag: str,
) -> dict[str, Any]:
    req_path = scratch_dir / f"sta_{top}_{tag}.request.json"
    if top == "tt_um_2amlogic_protocol_emulator":
        req_doc = sdc_constraints.build_netlist_request_dict(
            derived_top_sdc,
            request_path=req_path,
            corner="typ_1p20V_25C",
            netlist_abs=netlist_path,
            pdk_root=str(pdk_root),
        )
    else:
        macros: list[dict[str, Any]] = []
        if has_sram or has_owl:
            all_m = sdc_constraints._macro_entry(str(pdk_root), str(scratch_dir))
            for entry in all_m:
                if entry["cell"] == SRAM_MACRO and has_sram:
                    macros.append(entry)
                elif entry["cell"] == OWL_MACRO and has_owl:
                    macros.append(entry)
        req_doc = {
            "schema": "klt.sta.request/1",
            "verilog": os.path.relpath(netlist_path, scratch_dir),
            "hdl_toplevel": top,
            "pdk": {"cell_library": "sg13cmos5l_stdcell", "corner": "typ_1p20V_25C"},
            "constraints": {
                "clock_port": "clk",
                "clock_period_ns": 20.0,
                "input_delay_ns": 4.0,
                "output_delay_ns": 4.0,
                "wire_load_model": "1k",
                "wire_load_mode": "top",
            },
        }
        if macros:
            req_doc["macros"] = macros

    req_path.write_text(json.dumps(req_doc, indent=2) + "\n", encoding="utf-8")
    env = {**os.environ, "PDK_ROOT": str(pdk_root)}
    res = subprocess.run(
        [str(klt_bin), "sta", str(req_path), "--pdk", "ihp-sg13cmos5l", "--format", "json"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    d = json.loads(res.stdout)
    wsp = d.get("worst_setup_path") or {}
    whp = d.get("worst_hold_path") or {}
    ws = round(float(d["worst_slack_ns"]), 5)
    wh = round(float(d["worst_hold_slack_ns"]), 5)
    return {
        "timing_stage": "pre-layout (netlist_estimate, ideal clock, wire_load_model=1k/top, no placement/CTS/routing parasitics)",
        "geometry_source": d["geometry_source"],
        "clock_mode": d["clock_mode"],
        "wire_load_model": d["wire_load_model"],
        "wire_load_mode": d["wire_load_mode"],
        "timing_status": d["timing_status"],
        "constraint_completeness": d["constraint_completeness"]["status"],
        "clock_period_ns": 20.0,
        "input_delay_ns": 4.0,
        "output_delay_ns": 4.0,
        "worst_slack_ns": ws,
        "implied_critical_path_ns": round(20.0 - ws, 5),
        "fmax_mhz": round(float(d["fmax_mhz"]), 4),
        "setup_violation_count": int(d["setup_violation_count"]),
        "worst_setup_path": {
            "check_type": wsp.get("check_type"),
            "startpoint": wsp.get("startpoint"),
            "endpoint": wsp.get("endpoint"),
            "slack_ns": round(float(wsp["slack_ns"]), 5) if wsp.get("slack_ns") is not None else ws,
        },
        "worst_hold_slack_ns": wh,
        "hold_violation_count": int(d["hold_violation_count"]),
        "worst_hold_path": {
            "check_type": whp.get("check_type"),
            "startpoint": whp.get("startpoint"),
            "endpoint": whp.get("endpoint"),
            "slack_ns": round(float(whp["slack_ns"]), 5) if whp.get("slack_ns") is not None else wh,
        },
        "estimated_power_mw": round(float(d["estimated_power_mw"]), 4),
        "max_transition_violations": int(d["electrical_checks"]["max_transition"]["violation_count"]),
        "max_capacitance_violations": int(d["electrical_checks"]["max_capacitance"]["violation_count"]),
        "opensta_engine_version": d["engine_version"],
    }


def detect_tool_versions(klt_bin: Path, yosys_bin: str, z3_bin: str) -> dict[str, Any]:
    klt_v = json.loads(
        subprocess.run([str(klt_bin), "version", "--format", "json"], capture_output=True, text=True, check=True).stdout
    )
    yosys_v = subprocess.run([yosys_bin, "-V"], capture_output=True, text=True, check=True).stdout.strip()
    z3_v = subprocess.run([z3_bin, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    return {
        "klt_version": klt_v["version"],
        "klt_git_commit": klt_v["git_commit"],
        "klt_git_tag": klt_v["git_tag"],
        "klt_is_release": klt_v["is_release"],
        "yosys_version": yosys_v,
        "z3_version": z3_v,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Directory to write sanitized JSON artifacts for the study record.",
    )
    ap.add_argument(
        "--klt-bin",
        type=Path,
        default=Path(os.environ.get("KLT_BIN", "klt")),
        help="Path to klt binary (defaults to $KLT_BIN or `klt`).",
    )
    ap.add_argument(
        "--pdk-root",
        type=Path,
        default=Path(os.environ["PDK_ROOT"]) if "PDK_ROOT" in os.environ else None,
        help="Path to PDK_ROOT containing ihp-sg13cmos5l.",
    )
    ap.add_argument("--yosys-bin", default=os.environ.get("YOSYS_BIN", "yosys"))
    ap.add_argument("--z3-bin", default=os.environ.get("Z3_BIN", "z3"))
    ap.add_argument(
        "--sdc",
        type=Path,
        default=REPO_ROOT
        / "verification/records/sta-corner-sweep/artifacts/20261212-021630-420f513/tt_um_2amlogic_protocol_emulator.sdc",
    )
    args = ap.parse_args(argv)

    klt_resolved = shutil.which(str(args.klt_bin))
    if not klt_resolved:
        raise SystemExit(f"FATAL: klt binary not found: {args.klt_bin}")
    klt_bin = Path(klt_resolved)

    pdk_root = args.pdk_root
    if pdk_root is None:
        pdk_info = json.loads(
            subprocess.run(
                [str(klt_bin), "pdk", "find", "--pdk", "ihp-sg13cmos5l", "--format", "json"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
        pdk_root = Path(pdk_info["root"])

    lib_path = (
        pdk_root
        / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"
    )
    if not lib_path.is_file():
        raise SystemExit(f"FATAL: Liberty not found at {lib_path}")

    lib_sha = f"sha256:{sha256_file(lib_path)}"
    lib_cells = parse_liberty_cells(lib_path)
    tool_versions = detect_tool_versions(klt_bin, args.yosys_bin, args.z3_bin)
    derived_top_sdc = sdc_constraints.parse_sdc_file(args.sdc, require_propagated_clock=False)

    git_rev = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()

    target_specs: list[tuple[str, list[Path], bool, bool]] = [
        (
            "tt_um_2amlogic_protocol_emulator",
            synthesis_sources("synthesize-protocol-emulator.json"),
            True,
            True,
        ),
        ("protocol_core", [REPO_ROOT / "rtl/protocol_core.v"], False, False),
        ("protocol_boot_rom", [REPO_ROOT / "rtl/protocol_boot_rom.v"], False, False),
        (
            "protocol_program_memory",
            synthesis_sources("synthesize-program-memory.json"),
            True,
            False,
        ),
    ]

    # Use gitignored `flow/.synth-scratch/` so Docker-wrapped OpenROAD (`klt sta`)
    # sees request/verilog files inside its $PWD bind mount, and auto-delete on exit.
    scratch_parent = REPO_ROOT / "flow/.synth-scratch"
    scratch_parent.mkdir(parents=True, exist_ok=True)

    targets_report: dict[str, Any] = {}
    negative_controls: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="study883_", dir=scratch_parent) as td:
        td_p = Path(td)

        for top, srcs, has_sram, has_owl in target_specs:
            print(f"=== [{top}] baseline klt synthesize ===", file=sys.stderr, flush=True)
            base_v, base_metrics = run_baseline_klt_synthesize(
                klt_bin=klt_bin,
                pdk_root=pdk_root,
                top=top,
                sources=srcs,
                scratch_dir=td_p,
                lib_cells=lib_cells,
            )

            print(f"=== [{top}] pre-layout klt sta (before) ===", file=sys.stderr, flush=True)
            base_sta = run_prelayout_klt_sta(
                klt_bin=klt_bin,
                pdk_root=pdk_root,
                top=top,
                netlist_path=base_v,
                has_sram=has_sram,
                has_owl=has_owl,
                derived_top_sdc=derived_top_sdc,
                scratch_dir=td_p,
                tag="before",
            )
            base_metrics["sta_prelayout"] = base_sta

            print(f"=== [{top}] optimized Yosys+ABC synthesis ===", file=sys.stderr, flush=True)
            opt_v, opt_metrics = run_optimized_yosys_abc(
                yosys_bin=args.yosys_bin,
                lib_path=lib_path,
                top=top,
                sources=srcs,
                scratch_dir=td_p,
                lib_cells=lib_cells,
            )

            print(f"=== [{top}] pre-layout klt sta (after) ===", file=sys.stderr, flush=True)
            opt_sta = run_prelayout_klt_sta(
                klt_bin=klt_bin,
                pdk_root=pdk_root,
                top=top,
                netlist_path=opt_v,
                has_sram=has_sram,
                has_owl=has_owl,
                derived_top_sdc=derived_top_sdc,
                scratch_dir=td_p,
                tag="after",
            )
            opt_metrics["sta_prelayout"] = opt_sta

            print(f"=== [{top}] independent Pure-Python + Z3 equivalence proof ===", file=sys.stderr, flush=True)
            gold_net = load_unoptimized_rtl_gold(top, srcs, yosys_bin=args.yosys_bin)
            gate_net = parse_gate_level_verilog_pure_python(opt_v, lib_cells, top)
            eq_proof = prove_sequential_equivalence_z3(gold_net, gate_net, z3_bin=args.z3_bin)
            if eq_proof["status"] != "equivalent":
                raise RuntimeError(f"Equivalence proof failed for {top}: {eq_proof}")

            delta_area = round(opt_metrics["area_um2"] - base_metrics["area_um2"], 4)
            delta_area_pct = round(100.0 * delta_area / base_metrics["area_um2"], 2)
            delta_comb = round(
                opt_metrics["combinational_area_um2"] - base_metrics["combinational_area_um2"], 4
            )
            delta_comb_pct = round(
                100.0 * delta_comb / base_metrics["combinational_area_um2"], 2
            )
            delta_cells = opt_metrics["stdcell_count"] - base_metrics["stdcell_count"]
            delta_cells_pct = round(100.0 * delta_cells / base_metrics["stdcell_count"], 2)
            delta_dffs = opt_metrics["dff_count"] - base_metrics["dff_count"]
            delta_slack = round(opt_sta["worst_slack_ns"] - base_sta["worst_slack_ns"], 5)
            delta_crit = round(
                opt_sta["implied_critical_path_ns"] - base_sta["implied_critical_path_ns"], 5
            )

            entry: dict[str, Any] = {
                "hdl_toplevel": top,
                "sources": [s.relative_to(REPO_ROOT).as_posix() for s in srcs],
                "committed_klt_0_10_0_reference": COMMITTED_KLT_0_10_0_BASELINE.get(top),
                "before_same_tool": base_metrics,
                "after_optimized": opt_metrics,
                "delta_after_vs_before_same_tool": {
                    "area_um2": delta_area,
                    "area_pct": delta_area_pct,
                    "combinational_area_um2": delta_comb,
                    "combinational_area_pct": delta_comb_pct,
                    "stdcell_count": delta_cells,
                    "stdcell_pct": delta_cells_pct,
                    "dff_count": delta_dffs,
                    "worst_setup_slack_ns": delta_slack,
                    "implied_critical_path_ns": delta_crit,
                },
                "equivalence_proof": eq_proof,
            }
            targets_report[top] = entry

            # Planted wrong-netlist negative controls:
            if top == "tt_um_2amlogic_protocol_emulator":
                mut_text, mut_info = mutate_gate_inv_to_buf(opt_v.read_text(encoding="utf-8"))
                mut_gate = parse_gate_level_verilog_text(mut_text, lib_cells, top, source_name="top_mutant_inv_to_buf.v")
                nc_res = prove_sequential_equivalence_z3(gold_net, mut_gate, z3_bin=args.z3_bin)
                if nc_res["status"] != "counterexample":
                    raise RuntimeError(f"Negative control survived on {top}: {nc_res}")
                negative_controls.append(
                    {
                        "name": "top_single_inv_to_buf_mutation",
                        "target": top,
                        "mutation": mut_info,
                        "expected_status": "counterexample",
                        "observed_status": nc_res["status"],
                        "detection_method": nc_res["method"],
                        "counterexample": {
                            k: v
                            for k, v in nc_res.items()
                            if k in ("cycle", "mismatch_ports", "gold_bit", "gate_bit", "elapsed_sec")
                        },
                    }
                )
            elif top == "protocol_core":
                mut_text, mut_info = mutate_gate_nand_to_nor(opt_v.read_text(encoding="utf-8"))
                mut_gate = parse_gate_level_verilog_text(mut_text, lib_cells, top, source_name="core_mutant_nand_to_nor.v")
                nc_res = prove_sequential_equivalence_z3(gold_net, mut_gate, z3_bin=args.z3_bin)
                if nc_res["status"] != "counterexample":
                    raise RuntimeError(f"Negative control survived on {top}: {nc_res}")
                negative_controls.append(
                    {
                        "name": "core_single_nand2_to_nor2_mutation",
                        "target": top,
                        "mutation": mut_info,
                        "expected_status": "counterexample",
                        "observed_status": nc_res["status"],
                        "detection_method": nc_res["method"],
                        "counterexample": {
                            k: v
                            for k, v in nc_res.items()
                            if k in ("cycle", "mismatch_ports", "gold_bit", "gate_bit", "elapsed_sec")
                        },
                    }
                )
            elif top == "protocol_boot_rom":
                mut_text, mut_info = mutate_gate_inv_to_buf(opt_v.read_text(encoding="utf-8"))
                mut_gate = parse_gate_level_verilog_text(mut_text, lib_cells, top, source_name="boot_rom_mutant_inv_to_buf.v")
                nc_res = prove_sequential_equivalence_z3(gold_net, mut_gate, z3_bin=args.z3_bin)
                if nc_res["status"] != "counterexample":
                    raise RuntimeError(f"Negative control survived on {top}: {nc_res}")
                negative_controls.append(
                    {
                        "name": "boot_rom_single_inv_to_buf_mutation",
                        "target": top,
                        "mutation": mut_info,
                        "expected_status": "counterexample",
                        "observed_status": nc_res["status"],
                        "detection_method": nc_res["method"],
                        "counterexample": {
                            k: v
                            for k, v in nc_res.items()
                            if k in ("cycle", "mismatch_ports", "gold_bit", "gate_bit", "elapsed_sec")
                        },
                    }
                )

    design_input_hashes = {
        rel: f"sha256:{sha256_file(REPO_ROOT / rel)}"
        for rel in (
            "src/tt_um_2amlogic_protocol_emulator.v",
            "rtl/protocol_core.v",
            "rtl/protocol_boot_rom.v",
            "rtl/protocol_program_memory.v",
            "rtl/protocol_engine_shim.v",
            "rtl/protocol_extension.v",
            "art/tt_2am_owl_emblem.v",
            "art/tt_2am_owl_emblem.lef",
            "art/tt_2am_owl_emblem.lib",
            "flow/blackbox-RM_IHPSG13_1P_1024x16_c2_bm_bist.v",
            "flow/synthesize-protocol-emulator.json",
            "flow/synthesize-program-memory.json",
            "flow/sdc_constraints.py",
        )
    }

    top_proof = targets_report["tt_um_2amlogic_protocol_emulator"]["equivalence_proof"]
    sram_count = sum(m.startswith(SRAM_MACRO + ":") for m in top_proof["excluded_hard_macros"])
    summary_doc = sanitize_json_obj(
        {
            "schema_version": STUDY_SCHEMA_VERSION,
            "experiment": "logic-optimization-study",
            "disclaimer": FROZEN_SILICON_DISCLAIMER,
            "submitted_chip_frozen": True,
            "submitted_gds_modified": False,
            "git_revision_measured": git_rev,
            "sample_size_designs": 1,
            "pdk": "ihp-sg13cmos5l",
            "pdk_reference_commit": "e73adb4045731ddec21634146d536380057f6a26",
            "library": "sg13cmos5l_stdcell",
            "corner": "typ_1p20V_25C",
            "liberty_deck_sha256": lib_sha,
            "clock_target_ns": 20.0,
            "clock_target_mhz": 50.0,
            "tool_versions": tool_versions,
            "exclusions": {
                "hard_sram_macros": (
                    f"{sram_count} x {SRAM_MACRO} (0 um^2 in stdcell area totals). "
                    f"The proof checks {SRAM_INPUT_BITS} input bits per SRAM "
                    f"({sram_count * SRAM_INPUT_BITS} total) and models the {sram_count * 16} "
                    "A_DOUT bits as shared unconstrained inputs. Internal bitcells are blackboxed."
                ),
                "passive_artwork_macro": (
                    "1 x tt_2am_owl_emblem (portless passive CMOS5L artwork macro; 0 um^2 in stdcell area "
                    "totals; zero logical pins)."
                ),
                "unproved_logic_blocks": [],
            },
            "optimization_pass_pipeline": OPTIMIZATION_PASS_PIPELINE,
            "design_input_hashes": design_input_hashes,
            "targets": targets_report,
            "negative_controls": negative_controls,
        },
        REPO_ROOT,
        pdk_root,
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary_json = json.dumps(summary_doc, indent=2) + "\n"
    assert_public_hygiene(summary_json)
    (args.out_dir / "logic-optimization-study-summary.json").write_text(
        summary_json, encoding="utf-8"
    )

    proofs_json = (
        json.dumps(
            sanitize_json_obj(
                {
                    "schema_version": STUDY_SCHEMA_VERSION,
                    "disclaimer": FROZEN_SILICON_DISCLAIMER,
                    "optimizer_engine": "yosys+abc",
                    "equivalence_solver": "z3",
                    "tool_versions": tool_versions,
                    "liberty_deck_sha256": lib_sha,
                    "proofs": {k: v["equivalence_proof"] for k, v in targets_report.items()},
                    "negative_controls": negative_controls,
                },
                REPO_ROOT,
                pdk_root,
            ),
            indent=2,
        )
        + "\n"
    )
    assert_public_hygiene(proofs_json)
    (args.out_dir / "z3-equivalence-proofs.json").write_text(proofs_json, encoding="utf-8")

    sta_json = (
        json.dumps(
            sanitize_json_obj(
                {
                    "schema_version": STUDY_SCHEMA_VERSION,
                    "disclaimer": FROZEN_SILICON_DISCLAIMER,
                    "timing_stage": "pre-layout (netlist_estimate)",
                    "corner": "typ_1p20V_25C",
                    "clock_target_ns": 20.0,
                    "targets": {
                        k: {
                            "before_same_tool": v["before_same_tool"]["sta_prelayout"],
                            "after_optimized": v["after_optimized"]["sta_prelayout"],
                            "delta_worst_setup_slack_ns": v["delta_after_vs_before_same_tool"][
                                "worst_setup_slack_ns"
                            ],
                            "delta_implied_critical_path_ns": v["delta_after_vs_before_same_tool"][
                                "implied_critical_path_ns"
                            ],
                        }
                        for k, v in targets_report.items()
                    },
                },
                REPO_ROOT,
                pdk_root,
            ),
            indent=2,
        )
        + "\n"
    )
    assert_public_hygiene(sta_json)
    (args.out_dir / "prelayout-sta-before-after.json").write_text(sta_json, encoding="utf-8")

    print(f"Wrote sanitized study artifacts to {args.out_dir}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
