#!/usr/bin/env python3
"""Transistor-level ngspice SG13CMOS5L I/O pad + external Pmod transient audit.

Constructs reproducible transistor-level SPICE decks against the foundry
IHP SG13CMOS5L I/O pad netlist (`sg13cmos5l_io.spice`) and PSP 103.6 OSDI
compact models (`cornerMOSlv.lib`, `cornerMOShv.lib`, `cornerRES.lib`,
`cornerCAP.lib`, `cornerDIO.lib`, `diodes.lib`, `sg13g2_esd.lib`) across all
three sign-off PVT corners (`slow`, `typ`, `fast`), runs batch `ngspice`
transient simulations inside `$TMPDIR`, extracts waveform measurements directly
from the simulated time-domain vectors, and writes structured results to
`docs/data/spice_pad_audit.json` (issue #304, S.1 Track 3).

Four transient protocol electrical suites are simulated with zero mocks:
  1. Open-drain I2C Fast-Mode (400 kHz: 70/55 vs legacy 62/63 at 50 MHz),
     Standard-Mode (100 kHz: 258/242), and 1-Wire standard speed (15.4 kbps)
     across R_pu in {1.5, 2.2, 4.7} kOhm and C_bus in {15, 50, 100, 200, 400} pF.
  2. Open-drain release glitch-freedom confirmation (DR 0020: `c2p = 0` hardware
     tie-low vs unpatched `c2p` rising 100 ps / 600 ps / 1200 ps before `c2p_en`
     falls into an external peripheral pulling low via R_sink = 100 Ohm).
  3. High-speed push-pull digital protocols (SPI 12.5 MHz f_clk/4 ceiling,
     UART 1 Mbaud, CAN 2.0A 1 Mbps, WS2812B 800 kbps) across
     C_load in {10, 25, 50} pF, plus pad-to-core receiver propagation delays.
  4. Low-Speed USB 1.1 differential D+/D- TX (1.515 Mbit/s, 33 cycles/bit =
     660 ns UI) across C_load in {50, 200, 350} pF with 1.5 kOhm pull-up on D-
     to 3.3 V (direct R_s = 0 Ohm, Pmod damping R_s = 33 Ohm, and passive LS
     slew-limiting Pmod R_s = 270 Ohm + 100 pF).

Standard library only; never embeds absolute user home paths or hostnames in
the committed JSON output (`scripts/check_home_paths.py`).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "data" / "spice_pad_audit.json"
EXPECTED_PDK_COMMIT = "e73adb4045731ddec21634146d536380057f6a26"

OSDI_MODULES = (
    "psp103.osdi",
    "psp103_nqs.osdi",
    "r3_cmc.osdi",
    "mosvar.osdi",
    "cap_cmomi.osdi",
    "cap_cmomf.osdi",
)

MODEL_FILES = (
    "cornerMOSlv.lib",
    "cornerMOShv.lib",
    "cornerRES.lib",
    "cornerCAP.lib",
    "cornerDIO.lib",
    "diodes.lib",
    "sg13g2_esd.lib",
    "resistors_mod.lib",
)


@dataclass(frozen=True)
class Corner:
    name: str
    mos_corner: str
    res_corner: str
    res_alias: str
    cap_corner: str
    dio_corner: str
    vdd_v: float
    iovdd_v: float
    temp_c: float


CORNERS: tuple[Corner, ...] = (
    Corner(
        name="slow",
        mos_corner="mos_ss",
        res_corner="res_wcs",
        res_alias="res_high",
        cap_corner="cap_wcs",
        dio_corner="dio_tt",
        vdd_v=1.08,
        iovdd_v=3.00,
        temp_c=125.0,
    ),
    Corner(
        name="typ",
        mos_corner="mos_tt",
        res_corner="res_typ",
        res_alias="res_typ",
        cap_corner="cap_typ",
        dio_corner="dio_tt",
        vdd_v=1.20,
        iovdd_v=3.30,
        temp_c=25.0,
    ),
    Corner(
        name="fast",
        mos_corner="mos_ff",
        res_corner="res_bcs",
        res_alias="res_low",
        cap_corner="cap_bcs",
        dio_corner="dio_tt",
        vdd_v=1.32,
        iovdd_v=3.60,
        temp_c=-40.0,
    ),
)

R_PU_OHMS: tuple[int, ...] = (1500, 2200, 4700)
C_BUS_PF: tuple[int, ...] = (15, 50, 100, 200, 400)
C_LOAD_PUSHPULL_PF: tuple[int, ...] = (10, 25, 50)
C_LOAD_USB_PF: tuple[int, ...] = (50, 200, 350)


@dataclass(frozen=True)
class ToolchainPaths:
    ngspice_bin: Path
    ngspice_version: str
    pdk_dir: Path
    pdk_commit: str
    io_spice: Path
    models_dir: Path
    osdi_files: tuple[Path, ...]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover_toolchain(pdk_prefix: Path | None = None) -> ToolchainPaths:
    prefix = pdk_prefix
    if prefix is None:
        env_root = os.environ.get("PDK_ROOT")
        prefix = Path(env_root) if env_root else (Path.home() / "pdks")

    tools_ng = os.environ.get("TOOLS_NGSPICE")
    candidates_bin = []
    if tools_ng:
        candidates_bin.append(Path(tools_ng) / "bin" / "ngspice")
    candidates_bin.append(prefix / "tools" / "ngspice" / "bin" / "ngspice")
    which_ng = shutil.which("ngspice")
    if which_ng:
        candidates_bin.append(Path(which_ng))

    ngspice_bin = next((p for p in candidates_bin if p.is_file()), None)
    if ngspice_bin is None:
        raise RuntimeError("ngspice binary not found; source ~/pdks/env.sh or pass --pdk-prefix")

    ver_proc = subprocess.run(
        [str(ngspice_bin), "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    combined_ver = f"{ver_proc.stdout}\n{ver_proc.stderr}"
    m = re.search(r"ngspice-\d+(?:\.\d+)*", combined_ver, re.I)
    ngspice_version = m.group(0).lower() if m else "ngspice"

    pdk_candidates = [
        prefix / "pdk-root" / "ihp-sg13cmos5l",
        prefix / "ihp-sg13cmos5l" / "IHP-Open-PDK" / "ihp-sg13cmos5l",
        prefix / "ihp-sg13cmos5l",
    ]
    pdk_dir = next(
        (
            p
            for p in pdk_candidates
            if (p / "libs.ref" / "sg13cmos5l_io" / "spice" / "sg13cmos5l_io.spice").is_file()
        ),
        None,
    )
    if pdk_dir is None:
        raise RuntimeError("ihp-sg13cmos5l PDK tree with sg13cmos5l_io.spice not found")

    io_spice = pdk_dir / "libs.ref" / "sg13cmos5l_io" / "spice" / "sg13cmos5l_io.spice"
    models_dir = pdk_dir / "libs.tech" / "ngspice" / "models"
    for mf in MODEL_FILES:
        if not (models_dir / mf).is_file():
            raise RuntimeError(f"missing required PDK ngspice model file: {mf}")

    sources_file = pdk_dir / "SOURCES"
    pdk_commit = "unknown"
    if sources_file.is_file():
        parts = sources_file.read_text(encoding="utf-8").strip().split()
        if len(parts) >= 2:
            pdk_commit = parts[-1]
    if pdk_commit != EXPECTED_PDK_COMMIT:
        raise RuntimeError(
            f"expected IHP-Open-PDK commit {EXPECTED_PDK_COMMIT}, got {pdk_commit!r}"
        )

    ihp_ng = os.environ.get("IHP_SG13CMOS5L_NGSPICE")
    osdi_dirs = []
    if ihp_ng:
        osdi_dirs.append(Path(ihp_ng) / "osdi")
    osdi_dirs.extend(
        [
            prefix / "ihp-sg13cmos5l" / "ngspice" / "osdi",
            prefix / "lib" / "ngspice",
            pdk_dir / "libs.tech" / "ngspice" / "osdi",
        ]
    )
    osdi_dir = next(
        (d for d in osdi_dirs if all((d / mod).is_file() for mod in OSDI_MODULES)),
        None,
    )
    if osdi_dir is None:
        raise RuntimeError("compiled PSP103/r3_cmc OSDI directory not found")

    osdi_files = tuple(osdi_dir / mod for mod in OSDI_MODULES)
    return ToolchainPaths(
        ngspice_bin=ngspice_bin,
        ngspice_version=ngspice_version,
        pdk_dir=pdk_dir,
        pdk_commit=pdk_commit,
        io_spice=io_spice,
        models_dir=models_dir,
        osdi_files=osdi_files,
    )


def spice_header(tc: ToolchainPaths, corner: Corner, title: str) -> str:
    m = tc.models_dir
    return "\n".join(
        [
            f"* {title} ({corner.name})",
            ".global sub!",
            ".options rshunt=1e11 gmin=1e-11 abstol=1e-12 vntol=1e-6 reltol=1e-3",
            f'.lib "{m / "cornerMOSlv.lib"}" {corner.mos_corner}',
            f'.lib "{m / "cornerMOShv.lib"}" {corner.mos_corner}',
            f'.lib "{m / "cornerRES.lib"}" {corner.res_corner}',
            f'.lib "{m / "cornerCAP.lib"}" {corner.cap_corner}',
            f'.lib "{m / "cornerDIO.lib"}" {corner.dio_corner}',
            f'.include "{tc.io_spice}"',
            f".temp {corner.temp_c}",
            f"Vvdd vdd 0 {corner.vdd_v}",
            "Vvss vss 0 0",
            f"Viovdd iovdd 0 {corner.iovdd_v}",
            "Viovss iovss 0 0",
            "Vsub sub! 0 0",
            "",
        ]
    )


def run_ngspice_deck(tc: ToolchainPaths, deck_text: str, out_names: tuple[str, ...]) -> dict[str, list[list[float]]]:
    with tempfile.TemporaryDirectory(prefix="s1_spice_") as tmp:
        tmpdir = Path(tmp)
        spiceinit = "\n".join(f"osdi '{p}'" for p in tc.osdi_files) + "\n"
        (tmpdir / ".spiceinit").write_text(spiceinit, encoding="utf-8")
        deck_path = tmpdir / "deck.sp"
        deck_path.write_text(deck_text, encoding="utf-8")
        proc = subprocess.run(
            [str(tc.ngspice_bin), "-b", "deck.sp"],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"ngspice failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}"
            )
        tables: dict[str, list[list[float]]] = {}
        for name in out_names:
            fpath = tmpdir / name
            if not fpath.is_file():
                raise RuntimeError(
                    f"ngspice did not write {name};\nSTDOUT:\n{proc.stdout[-1500:]}"
                )
            rows: list[list[float]] = []
            for raw in fpath.read_text(encoding="utf-8").splitlines():
                s = raw.strip()
                if not s:
                    continue
                rows.append([float(tok) for tok in s.split()])
            tables[name] = rows
        return tables


def parse_wrdata(rows: list[list[float]], n_signals: int) -> tuple[list[float], list[list[float]]]:
    """Parse ngspice `wrdata` table where each signal emits `(time, value)` pairs."""
    times: list[float] = []
    sigs: list[list[float]] = [[] for _ in range(n_signals)]
    expected_cols = 2 * n_signals
    for row in rows:
        if len(row) == expected_cols:
            times.append(row[0])
            for idx in range(n_signals):
                sigs[idx].append(row[2 * idx + 1])
        elif len(row) == n_signals + 1:
            times.append(row[0])
            for idx in range(n_signals):
                sigs[idx].append(row[idx + 1])
        else:
            raise ValueError(f"unexpected wrdata column count {len(row)} for {n_signals} signals")
    return times, sigs


def find_crossing(
    times_s: list[float],
    vals: list[float],
    threshold: float,
    direction: str,
    t_start_s: float = 0.0,
    t_end_s: float = float("inf"),
    occurrence: int = 1,
) -> float | None:
    """Linearly interpolated threshold crossing time in seconds, or None."""
    if direction not in ("rise", "fall"):
        raise ValueError(f"bad direction {direction!r}")
    seen = 0
    for i in range(1, len(times_s)):
        t0, t1 = times_s[i - 1], times_s[i]
        if t1 < t_start_s:
            continue
        if t0 > t_end_s:
            break
        v0, v1 = vals[i - 1], vals[i]
        crossed = (
            (v0 < threshold <= v1) if direction == "rise" else (v0 > threshold >= v1)
        )
        if crossed:
            dv = v1 - v0
            frac = 0.0 if dv == 0.0 else (threshold - v0) / dv
            tc = t0 + frac * (t1 - t0)
            if t_start_s <= tc <= t_end_s:
                seen += 1
                if seen == occurrence:
                    return tc
    return None


def interp_at(times_s: list[float], vals: list[float], t_query_s: float) -> float:
    if t_query_s <= times_s[0]:
        return vals[0]
    if t_query_s >= times_s[-1]:
        return vals[-1]
    lo, hi = 0, len(times_s) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if times_s[mid] <= t_query_s:
            lo = mid
        else:
            hi = mid
    t0, t1 = times_s[lo], times_s[hi]
    if t1 == t0:
        return vals[lo]
    frac = (t_query_s - t0) / (t1 - t0)
    return vals[lo] + frac * (vals[hi] - vals[lo])


def find_diff_crossover(
    times_s: list[float],
    v_a: list[float],
    v_b: list[float],
    t_start_s: float,
    t_end_s: float,
) -> tuple[float, float] | None:
    """Return `(t_cross_s, v_cross)` where `v_a(t) == v_b(t)` in `[t_start_s, t_end_s]`."""
    for i in range(1, len(times_s)):
        t0, t1 = times_s[i - 1], times_s[i]
        if t1 < t_start_s:
            continue
        if t0 > t_end_s:
            break
        d0 = v_a[i - 1] - v_b[i - 1]
        d1 = v_a[i] - v_b[i]
        if (d0 < 0.0 <= d1) or (d0 > 0.0 >= d1):
            dd = d1 - d0
            frac = 0.0 if dd == 0.0 else (-d0) / dd
            tc = t0 + frac * (t1 - t0)
            if t_start_s <= tc <= t_end_s:
                vc = v_a[i - 1] + frac * (v_a[i] - v_a[i - 1])
                return tc, vc
    return None


def round_f(val: float | None, digits: int = 4) -> float | None:
    return None if val is None else round(float(val), digits)


# ---------------------------------------------------------------------------
# Suite 1: Open-Drain I2C (Fast 70/55 vs 62/63, Standard 258/242) & 1-Wire
# ---------------------------------------------------------------------------


def _run_suite1_corner(
    tc: ToolchainPaths,
    corner: Corner,
    pool: ThreadPoolExecutor,
) -> dict[str, Any]:
    vdd = corner.vdd_v
    iovdd = corner.iovdd_v
    vil = 0.3 * iovdd
    vih = 0.7 * iovdd
    v50_io = 0.5 * iovdd
    v50_core = 0.5 * vdd

    futs_a = []
    for r_pu in R_PU_OHMS:
        lines_a = [
            spice_header(tc, corner, f"Suite 1A: Open-drain step & 1-Wire (Rpu={r_pu})"),
            "Vc2p c2p 0 0",
            f"Vc2pen c2p_en 0 PWL(0 {vdd} 1980n {vdd} 1980.1n 0 12480n 0 12480.1n {vdd})",
        ]
        wr_a: list[str] = []
        ctrl_a = [".control", "set wr_singlescale", "tran 0.5n 13480n"]
        for c_bus in C_BUS_PF:
            tag = f"r{r_pu}_c{c_bus}"
            lines_a.extend(
                [
                    f"Xpad_{tag} pad_{tag} c2p p2c_{tag} c2p_en vdd vss iovdd iovss sg13cmos5l_IOPadInOut30mA",
                    f"Rpu_{tag} iovdd pad_{tag} {r_pu}",
                    f"Cbus_{tag} pad_{tag} 0 {c_bus}p",
                ]
            )
            fname = f"step_{tag}.dat"
            wr_a.append(fname)
            ctrl_a.append(f"wrdata {fname} v(c2p_en) v(pad_{tag}) v(p2c_{tag})")
        ctrl_a.extend(["quit", ".endc", ".end", ""])
        futs_a.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines_a + ctrl_a), tuple(wr_a)))

    lines_cmp = [
        spice_header(tc, corner, "Suite 1A-cmp: 4mA & 16mA reference comparison"),
        "Vc2p c2p 0 0",
        f"Vc2pen c2p_en 0 PWL(0 {vdd} 1980n {vdd} 1980.1n 0 12480n 0 12480.1n {vdd})",
    ]
    wr_cmp: list[str] = []
    ctrl_cmp = [".control", "set wr_singlescale", "tran 0.5n 13480n"]
    for cell_short, cell_name in (
        ("4mA", "sg13cmos5l_IOPadInOut4mA"),
        ("16mA", "sg13cmos5l_IOPadInOut16mA"),
    ):
        for r_pu in R_PU_OHMS:
            tag = f"{cell_short}_r{r_pu}_c100"
            lines_cmp.extend(
                [
                    f"Xpad_{tag} pad_{tag} c2p p2c_{tag} c2p_en vdd vss iovdd iovss {cell_name}",
                    f"Rpu_{tag} iovdd pad_{tag} {r_pu}",
                    f"Cbus_{tag} pad_{tag} 0 100p",
                ]
            )
            fname = f"step_{tag}.dat"
            wr_cmp.append(fname)
            ctrl_cmp.append(f"wrdata {fname} v(c2p_en) v(pad_{tag}) v(p2c_{tag})")
    ctrl_cmp.extend(["quit", ".endc", ".end", ""])
    futs_a.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines_cmp + ctrl_cmp), tuple(wr_cmp)))

    futs_70 = []
    futs_62 = []
    for r_pu in R_PU_OHMS:
        lines_70 = [
            spice_header(tc, corner, f"Suite 1B-70/55 (Rpu={r_pu})"),
            "Vc2p c2p 0 0",
            (
                f"Ven70 en70 0 PWL(0 0 200n 0 200.1n {vdd} 1600n {vdd} 1600.1n 0 "
                f"2700n 0 2700.1n {vdd} 4100n {vdd} 4100.1n 0 5200n 0 5200.1n {vdd} 5500n {vdd})"
            ),
        ]
        wr_70: list[str] = []
        ctrl_70 = [".control", "set wr_singlescale", "tran 0.5n 5500n"]

        lines_62 = [
            spice_header(tc, corner, f"Suite 1B-62/63 (Rpu={r_pu})"),
            "Vc2p c2p 0 0",
            (
                f"Ven62 en62 0 PWL(0 0 200n 0 200.1n {vdd} 1440n {vdd} 1440.1n 0 "
                f"2700n 0 2700.1n {vdd} 3940n {vdd} 3940.1n 0 5200n 0 5200.1n {vdd} 5500n {vdd})"
            ),
        ]
        wr_62: list[str] = []
        ctrl_62 = [".control", "set wr_singlescale", "tran 0.5n 5500n"]

        for c_bus in C_BUS_PF:
            tag = f"r{r_pu}_c{c_bus}"
            lines_70.extend(
                [
                    f"Xp70_{tag} p70_{tag} c2p y70_{tag} en70 vdd vss iovdd iovss sg13cmos5l_IOPadInOut30mA",
                    f"R70_{tag} iovdd p70_{tag} {r_pu}",
                    f"C70_{tag} p70_{tag} 0 {c_bus}p",
                ]
            )
            f70 = f"fm70_{tag}.dat"
            wr_70.append(f70)
            ctrl_70.append(f"wrdata {f70} v(p70_{tag}) v(y70_{tag})")

            lines_62.extend(
                [
                    f"Xp62_{tag} p62_{tag} c2p y62_{tag} en62 vdd vss iovdd iovss sg13cmos5l_IOPadInOut30mA",
                    f"R62_{tag} iovdd p62_{tag} {r_pu}",
                    f"C62_{tag} p62_{tag} 0 {c_bus}p",
                ]
            )
            f62 = f"fm62_{tag}.dat"
            wr_62.append(f62)
            ctrl_62.append(f"wrdata {f62} v(p62_{tag}) v(y62_{tag})")

        ctrl_70.extend(["quit", ".endc", ".end", ""])
        ctrl_62.extend(["quit", ".endc", ".end", ""])
        futs_70.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines_70 + ctrl_70), tuple(wr_70)))
        futs_62.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines_62 + ctrl_62), tuple(wr_62)))

    futs_c = []
    for r_pu in R_PU_OHMS:
        lines_c = [
            spice_header(tc, corner, f"Suite 1C: Standard-Mode 258/242 (Rpu={r_pu})"),
            "Vc2p c2p 0 0",
            (
                f"Venstd enstd 0 PWL(0 0 200n 0 200.1n {vdd} 5360n {vdd} 5360.1n 0 "
                f"10200n 0 10200.1n {vdd} 15360n {vdd} 15360.1n 0 20200n 0 20200.1n {vdd} 20600n {vdd})"
            ),
        ]
        wr_c: list[str] = []
        ctrl_c = [".control", "set wr_singlescale", "tran 2.0n 20600n"]
        for c_bus in C_BUS_PF:
            tag = f"r{r_pu}_c{c_bus}"
            lines_c.extend(
                [
                    f"Xpstd_{tag} pstd_{tag} c2p ystd_{tag} enstd vdd vss iovdd iovss sg13cmos5l_IOPadInOut30mA",
                    f"Rstd_{tag} iovdd pstd_{tag} {r_pu}",
                    f"Cstd_{tag} pstd_{tag} 0 {c_bus}p",
                ]
            )
            fname = f"sm_{tag}.dat"
            wr_c.append(fname)
            ctrl_c.append(f"wrdata {fname} v(pstd_{tag}) v(ystd_{tag})")
        ctrl_c.extend(["quit", ".endc", ".end", ""])
        futs_c.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines_c + ctrl_c), tuple(wr_c)))

    tables_a: dict[str, list[list[float]]] = {}
    for f in futs_a:
        tables_a.update(f.result())
    tables_b70: dict[str, list[list[float]]] = {}
    for f in futs_70:
        tables_b70.update(f.result())
    tables_b62: dict[str, list[list[float]]] = {}
    for f in futs_62:
        tables_b62.update(f.result())
    tables_c: dict[str, list[list[float]]] = {}
    for f in futs_c:
        tables_c.update(f.result())

    def measure_step_file(fname: str) -> dict[str, Any]:
        ts, (v_en, v_pad, v_p2c) = parse_wrdata(tables_a[fname], 3)
        v_ol = interp_at(ts, v_pad, 1950e-9)

        t_en_rel = find_crossing(ts, v_en, v50_core, "fall", 1975e-9, 1990e-9)
        t_pad_r30 = find_crossing(ts, v_pad, vil, "rise", 1980e-9, 12475e-9)
        t_pad_r50 = find_crossing(ts, v_pad, v50_io, "rise", 1980e-9, 12475e-9)
        t_pad_r70 = find_crossing(ts, v_pad, vih, "rise", 1980e-9, 12475e-9)
        t_p2c_r50 = find_crossing(ts, v_p2c, v50_core, "rise", 1980e-9, 12475e-9)

        t_en_pull = find_crossing(ts, v_en, v50_core, "rise", 12475e-9, 12490e-9)
        t_pad_f70 = find_crossing(ts, v_pad, vih, "fall", 12480e-9, 13475e-9)
        t_pad_f50 = find_crossing(ts, v_pad, v50_io, "fall", 12480e-9, 13475e-9)
        t_pad_f30 = find_crossing(ts, v_pad, vil, "fall", 12480e-9, 13475e-9)
        t_p2c_f50 = find_crossing(ts, v_p2c, v50_core, "fall", 12480e-9, 13475e-9)

        if None in (
            t_en_rel,
            t_pad_r30,
            t_pad_r50,
            t_pad_r70,
            t_p2c_r50,
            t_en_pull,
            t_pad_f70,
            t_pad_f50,
            t_pad_f30,
            t_p2c_f50,
        ):
            raise RuntimeError(f"missing step crossing in {fname} ({corner.name})")

        v_pad_at_p2c_rise = interp_at(ts, v_pad, t_p2c_r50)
        v_pad_at_p2c_fall = interp_at(ts, v_pad, t_p2c_f50)

        # 1-Wire master read slot: fall at t=0, release at t=1980 ns (99 cycles),
        # firmware samples IN at t=8980 ns (449 cycles after fall = 7000 ns after release),
        # DS18B20 master read sample ceiling is 15000 ns after fall (= 13020 ns after release).
        v_pad_ow_sample = interp_at(ts, v_pad, 8980e-9)
        v_p2c_ow_sample = interp_at(ts, v_p2c, 8980e-9)
        t_rel_to_p2c_ns = (t_p2c_r50 - t_en_rel) * 1e9
        t_rel_to_vih_ns = (t_pad_r70 - t_en_rel) * 1e9

        return {
            "v_ol_v": round_f(v_ol, 5),
            "t_r_ns": round_f((t_pad_r70 - t_pad_r30) * 1e9, 4),
            "t_f_ns": round_f((t_pad_f30 - t_pad_f70) * 1e9, 4),
            "t_pd_fall_ns": round_f((t_pad_f30 - t_en_pull) * 1e9, 4),
            "t_pd_fall_vih_ns": round_f((t_pad_f70 - t_en_pull) * 1e9, 4),
            "t_release_to_vil_ns": round_f((t_pad_r30 - t_en_rel) * 1e9, 4),
            "t_release_to_vih_ns": round_f(t_rel_to_vih_ns, 4),
            "t_release_to_p2c_ns": round_f(t_rel_to_p2c_ns, 4),
            "t_pulllow_to_p2c_ns": round_f((t_p2c_f50 - t_en_pull) * 1e9, 4),
            "t_pd_in_rise_50_50_ns": round_f((t_p2c_r50 - t_pad_r50) * 1e9, 4),
            "t_pd_in_fall_50_50_ns": round_f((t_p2c_f50 - t_pad_f50) * 1e9, 4),
            "v_pad_at_p2c_rise_v": round_f(v_pad_at_p2c_rise, 4),
            "v_pad_at_p2c_fall_v": round_f(v_pad_at_p2c_fall, 4),
            "onewire_15p4kbps": {
                "read_low_ns": 1980.0,
                "master_sample_from_fall_ns": 8980.0,
                "v_pad_at_sample_v": round_f(v_pad_ow_sample, 4),
                "v_p2c_at_sample_v": round_f(v_p2c_ow_sample, 4),
                "margin_to_firmware_sample_ns": round_f(7000.0 - t_rel_to_p2c_ns, 3),
                "margin_to_ds18b20_15us_window_ns": round_f(13020.0 - t_rel_to_vih_ns, 3),
                "pass": bool(
                    v_p2c_ow_sample > 0.9 * vdd
                    and v_pad_ow_sample >= vih
                    and v_ol <= 0.4
                ),
            },
        }

    def measure_periodic_cycle(
        ts: list[float],
        v_pad: list[float],
        v_p2c: list[float],
        t_fall1_cmd_s: float,
        t_rel_cmd_s: float,
        t_fall2_cmd_s: float,
    ) -> dict[str, Any]:
        t_f30_1 = find_crossing(ts, v_pad, vil, "fall", t_fall1_cmd_s - 5e-9, t_rel_cmd_s)
        t_r30 = find_crossing(ts, v_pad, vil, "rise", t_rel_cmd_s - 2e-9, t_fall2_cmd_s)
        t_r70 = find_crossing(ts, v_pad, vih, "rise", t_rel_cmd_s - 2e-9, t_fall2_cmd_s)
        t_f70_2 = find_crossing(ts, v_pad, vih, "fall", t_fall2_cmd_s - 5e-9, ts[-1])

        t_p2c_f1 = find_crossing(ts, v_p2c, v50_core, "fall", t_fall1_cmd_s - 5e-9, t_rel_cmd_s)
        t_p2c_r = find_crossing(ts, v_p2c, v50_core, "rise", t_rel_cmd_s - 2e-9, t_fall2_cmd_s)
        t_p2c_f2 = find_crossing(ts, v_p2c, v50_core, "fall", t_fall2_cmd_s - 5e-9, ts[-1])

        v_high_peak = max(
            v for t, v in zip(ts, v_pad) if t_rel_cmd_s <= t <= t_fall2_cmd_s + 2e-9
        )

        t_low_bus = ((t_r30 - t_f30_1) * 1e9) if (t_f30_1 is not None and t_r30 is not None) else None
        t_high_bus = (
            ((t_f70_2 - t_r70) * 1e9)
            if (t_r70 is not None and t_f70_2 is not None)
            else 0.0
        )
        t_low_p2c = (
            ((t_p2c_r - t_p2c_f1) * 1e9)
            if (t_p2c_f1 is not None and t_p2c_r is not None)
            else None
        )
        t_high_p2c = (
            ((t_p2c_f2 - t_p2c_r) * 1e9)
            if (t_p2c_r is not None and t_p2c_f2 is not None)
            else 0.0
        )
        return {
            "v_high_peak_v": round_f(v_high_peak, 4),
            "reaches_vih": bool(t_r70 is not None and t_f70_2 is not None),
            "t_low_bus_ns": round_f(t_low_bus, 3),
            "t_high_bus_ns": round_f(t_high_bus, 3),
            "t_low_p2c_ns": round_f(t_low_p2c, 3),
            "t_high_p2c_ns": round_f(t_high_p2c, 3),
        }

    grid_points: list[dict[str, Any]] = []
    for r_pu in R_PU_OHMS:
        for c_bus in C_BUS_PF:
            tag = f"r{r_pu}_c{c_bus}"
            step_m = measure_step_file(f"step_{tag}.dat")
            ts_b70, (p70, y70) = parse_wrdata(tables_b70[f"fm70_{tag}.dat"], 2)
            ts_b62, (p62, y62) = parse_wrdata(tables_b62[f"fm62_{tag}.dat"], 2)
            fm_70_55 = measure_periodic_cycle(ts_b70, p70, y70, 2700e-9, 4100e-9, 5200e-9)
            fm_62_63 = measure_periodic_cycle(ts_b62, p62, y62, 2700e-9, 3940e-9, 5200e-9)

            ts_c, (pstd, ystd) = parse_wrdata(tables_c[f"sm_{tag}.dat"], 2)
            sm_258_242 = measure_periodic_cycle(ts_c, pstd, ystd, 10200e-9, 15360e-9, 20200e-9)

            tr_ns = step_m["t_r_ns"]
            tf_ns = step_m["t_f_ns"]
            vol_v = step_m["v_ol_v"]

            fm70_pass = bool(
                vol_v <= 0.4
                and tr_ns <= 300.0
                and tf_ns <= 300.0
                and fm_70_55["reaches_vih"]
                and (fm_70_55["t_low_bus_ns"] or 0.0) >= 1300.0
                and (fm_70_55["t_high_bus_ns"] or 0.0) >= 600.0
            )
            fm62_pass = bool(
                vol_v <= 0.4
                and tr_ns <= 300.0
                and tf_ns <= 300.0
                and fm_62_63["reaches_vih"]
                and (fm_62_63["t_low_bus_ns"] or 0.0) >= 1300.0
                and (fm_62_63["t_high_bus_ns"] or 0.0) >= 600.0
            )
            sm_pass = bool(
                vol_v <= 0.4
                and tr_ns <= 1000.0
                and tf_ns <= 300.0
                and sm_258_242["reaches_vih"]
                and (sm_258_242["t_low_bus_ns"] or 0.0) >= 4700.0
                and (sm_258_242["t_high_bus_ns"] or 0.0) >= 4000.0
            )

            fm_70_55["t_low_margin_ns"] = round_f((fm_70_55["t_low_bus_ns"] or 0.0) - 1300.0, 3)
            fm_70_55["t_high_margin_ns"] = round_f((fm_70_55["t_high_bus_ns"] or 0.0) - 600.0, 3)
            fm_70_55["um10204_fast_mode_pass"] = fm70_pass

            fm_62_63["t_low_margin_ns"] = round_f((fm_62_63["t_low_bus_ns"] or 0.0) - 1300.0, 3)
            fm_62_63["t_high_margin_ns"] = round_f((fm_62_63["t_high_bus_ns"] or 0.0) - 600.0, 3)
            fm_62_63["um10204_fast_mode_pass"] = fm62_pass

            sm_258_242["t_low_margin_ns"] = round_f((sm_258_242["t_low_bus_ns"] or 0.0) - 4700.0, 3)
            sm_258_242["t_high_margin_ns"] = round_f((sm_258_242["t_high_bus_ns"] or 0.0) - 4000.0, 3)
            sm_258_242["um10204_std_mode_pass"] = sm_pass

            grid_points.append(
                {
                    "corner": corner.name,
                    "pad_cell": "sg13cmos5l_IOPadInOut30mA",
                    "r_pu_ohm": r_pu,
                    "c_bus_pf": c_bus,
                    **step_m,
                    "i2c_fast_70_55": fm_70_55,
                    "i2c_fast_legacy_62_63": fm_62_63,
                    "i2c_std_258_242": sm_258_242,
                }
            )

    drive_strength_comparison: list[dict[str, Any]] = []
    for cell_short, cell_name in (
        ("4mA", "sg13cmos5l_IOPadInOut4mA"),
        ("16mA", "sg13cmos5l_IOPadInOut16mA"),
    ):
        for r_pu in R_PU_OHMS:
            tag = f"{cell_short}_r{r_pu}_c100"
            m = measure_step_file(f"step_{tag}.dat")
            drive_strength_comparison.append(
                {
                    "corner": corner.name,
                    "pad_cell": cell_name,
                    "r_pu_ohm": r_pu,
                    "c_bus_pf": 100,
                    "v_ol_v": m["v_ol_v"],
                    "v_ol_le_0p4v": bool(m["v_ol_v"] <= 0.4),
                    "t_r_ns": m["t_r_ns"],
                    "t_f_ns": m["t_f_ns"],
                    "t_pd_fall_ns": m["t_pd_fall_ns"],
                    "t_release_to_p2c_ns": m["t_release_to_p2c_ns"],
                }
            )

    return {
        "corner": corner.name,
        "grid": grid_points,
        "drive_strength_comparison_c100pf": drive_strength_comparison,
    }


# ---------------------------------------------------------------------------
# Suite 2: DR 0020 Open-Drain Release Glitch-Freedom Electrical Confirmation
# ---------------------------------------------------------------------------


def _run_suite2_corner(tc: ToolchainPaths, corner: Corner) -> list[dict[str, Any]]:
    vdd = corner.vdd_v
    iovdd = corner.iovdd_v
    cases = (
        ("dr0020_tied_low", 0),
        ("unpatched_skew_100ps", 100),
        ("unpatched_skew_600ps", 600),
        ("unpatched_skew_1200ps", 1200),
    )
    cells = (
        ("30mA", "sg13cmos5l_IOPadInOut30mA"),
        ("4mA", "sg13cmos5l_IOPadInOut4mA"),
    )
    lines = [
        spice_header(tc, corner, "Suite 2: DR 0020 Open-drain contention transient"),
        f"Vc2pen c2pen 0 PWL(0 {vdd} 5.00n {vdd} 5.05n 0)",
        "Vc2p_zero c2p_zero 0 0",
    ]
    for case_id, skew_ps in cases:
        if skew_ps > 0:
            t_start_ns = 5.00 - (skew_ps / 1000.0)
            t_end_ns = t_start_ns + 0.05
            lines.append(
                f"Vc2p_{skew_ps} c2p_{skew_ps} 0 PWL(0 0 {t_start_ns:.4f}n 0 {t_end_ns:.4f}n {vdd})"
            )

    wr_files: list[str] = []
    ctrl = [".control", "set wr_singlescale", "tran 2p 9.0n"]

    for cell_tag, cell_name in cells:
        for case_id, skew_ps in cases:
            inst = f"{cell_tag}_{case_id}"
            c2p_net = "c2p_zero" if skew_ps == 0 else f"c2p_{skew_ps}"
            lines.extend(
                [
                    f"Viovdd_{inst} iovdd_{inst} 0 {iovdd}",
                    f"X{inst} pad_{inst} {c2p_net} p2c_{inst} c2pen vdd vss iovdd_{inst} iovss {cell_name}",
                    f"Rsink_{inst} pad_{inst} 0 100",
                ]
            )
            fname = f"dr20_{inst}.dat"
            wr_files.append(fname)
            ctrl.append(f"let i_{inst} = -i(Viovdd_{inst})")
            ctrl.append(
                f"wrdata {fname} i_{inst} v(pad_{inst}) v(x{inst}.net1)"
            )

    ctrl.extend(["quit", ".endc", ".end", ""])
    tables = run_ngspice_deck(tc, "\n".join(lines + ctrl), tuple(wr_files))

    results: list[dict[str, Any]] = []
    for cell_tag, cell_name in cells:
        for case_id, skew_ps in cases:
            inst = f"{cell_tag}_{case_id}"
            ts, (i_iovdd, v_pad, v_pgate) = parse_wrdata(tables[f"dr20_{inst}.dat"], 3)
            # Measure window [3.5 ns .. 8.5 ns] covering the release transient
            win_idx = [idx for idx, t in enumerate(ts) if 3.5e-9 <= t <= 8.5e-9]
            peak_i_ma = max(i_iovdd[idx] for idx in win_idx) * 1e3
            peak_v_mv = max(v_pad[idx] for idx in win_idx) * 1e3
            min_pgate_v = min(v_pgate[idx] for idx in win_idx)
            pgate_dip_mv = max(0.0, (iovdd - min_pgate_v) * 1e3)
            # Trapezoidal integration of I_IOVDD over the transient window (fC)
            q_coul = 0.0
            for k in range(1, len(win_idx)):
                i0, i1 = win_idx[k - 1], win_idx[k]
                dt = ts[i1] - ts[i0]
                q_coul += 0.5 * (max(0.0, i_iovdd[i0]) + max(0.0, i_iovdd[i1])) * dt

            results.append(
                {
                    "corner": corner.name,
                    "pad_cell": cell_name,
                    "case": case_id,
                    "c2p_lead_skew_ps": skew_ps,
                    "r_sink_ohm": 100,
                    "i_iovdd_peak_ma": round_f(peak_i_ma, 4),
                    "v_pad_spike_mv": round_f(peak_v_mv, 4),
                    "v_pgate_min_v": round_f(min_pgate_v, 4),
                    "v_pgate_dip_mv": round_f(pgate_dip_mv, 4),
                    "q_iovdd_fc": round_f(q_coul * 1e15, 3),
                    "pmos_turned_on": bool(pgate_dip_mv > 300.0),
                }
            )
    return results


# ---------------------------------------------------------------------------
# Suite 3: High-Speed Push-Pull Digital Protocols + Receiver Input Delays
# ---------------------------------------------------------------------------


def _run_suite3_corner(
    tc: ToolchainPaths,
    corner: Corner,
    pool: ThreadPoolExecutor,
) -> dict[str, Any]:
    vdd = corner.vdd_v
    iovdd = corner.iovdd_v
    v50_core = 0.5 * vdd
    v20_io = 0.2 * iovdd
    v50_io = 0.5 * iovdd
    v80_io = 0.8 * iovdd

    pad_specs = (
        ("io30", "sg13cmos5l_IOPadInOut30mA", True),
        ("out30", "sg13cmos5l_IOPadOut30mA", False),
        ("io4", "sg13cmos5l_IOPadInOut4mA", True),
        ("out4", "sg13cmos5l_IOPadOut4mA", False),
    )

    rx_deck = "\n".join(
        [
            spice_header(tc, corner, "Suite 3-RX: Pad-to-core receiver delays"),
            "Ven0 en0 0 0",
            "Vc2p0 c2p0 0 0",
            f"Vext pad_ext 0 PWL(0 0 40n 0 41.5n {iovdd} 140n {iovdd} 141.5n 0)",
            "Xrx_in pad_ext p2c_in vdd vss iovdd iovss sg13cmos5l_IOPadIn",
            "C_p2c_in p2c_in 0 20f",
            "Xrx_io pad_ext c2p0 p2c_io en0 vdd vss iovdd iovss sg13cmos5l_IOPadInOut30mA",
            "C_p2c_io p2c_io 0 20f",
            ".control",
            "set wr_singlescale",
            "tran 0.05n 200n",
            "wrdata rx_in.dat v(pad_ext) v(p2c_in) v(p2c_io)",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )
    fut_rx = pool.submit(run_ngspice_deck, tc, rx_deck, ("rx_in.dat",))

    futs_spi = []
    futs_pul = []
    for ptag, pcell, is_bidir in pad_specs:
        l_spi = [
            spice_header(tc, corner, f"Suite 3-SPI 12.5 MHz ({pcell})"),
            f"Ven en 0 {vdd}",
            f"Vspi c2p_spi 0 PULSE(0 {vdd} 10n 0.1n 0.1n 39.9n 80n)",
        ]
        wr_spi: list[str] = []
        c_spi = [".control", "set wr_singlescale", "tran 0.05n 230n"]

        l_pul = [
            spice_header(tc, corner, f"Suite 3-WS2812/UART/CAN ({pcell})"),
            f"Ven en 0 {vdd}",
            f"Vws c2p_ws 0 PWL(0 0 40n 0 40.1n {vdd} 400n {vdd} 400.1n 0)",
            f"Vuart c2p_uart 0 PWL(0 0 40n 0 40.1n {vdd} 1040n {vdd} 1040.1n 0)",
        ]
        wr_pul: list[str] = []
        c_pul = [".control", "set wr_singlescale", "tran 0.25n 1200n"]

        for cload in C_LOAD_PUSHPULL_PF:
            inst = f"{ptag}_c{cload}"
            if is_bidir:
                l_spi.append(
                    f"Xspi_{inst} pspi_{inst} c2p_spi yspi_{inst} en vdd vss iovdd iovss {pcell}"
                )
                l_pul.extend(
                    [
                        f"Xws_{inst} pws_{inst} c2p_ws yws_{inst} en vdd vss iovdd iovss {pcell}",
                        f"Xua_{inst} pua_{inst} c2p_uart yua_{inst} en vdd vss iovdd iovss {pcell}",
                    ]
                )
            else:
                l_spi.append(
                    f"Xspi_{inst} pspi_{inst} c2p_spi vdd vss iovdd iovss {pcell}"
                )
                l_pul.extend(
                    [
                        f"Xws_{inst} pws_{inst} c2p_ws vdd vss iovdd iovss {pcell}",
                        f"Xua_{inst} pua_{inst} c2p_uart vdd vss iovdd iovss {pcell}",
                    ]
                )
            l_spi.append(f"Cspi_{inst} pspi_{inst} 0 {cload}p")
            l_pul.extend(
                [
                    f"Cws_{inst} pws_{inst} 0 {cload}p",
                    f"Cua_{inst} pua_{inst} 0 {cload}p",
                ]
            )
            f_spi = f"spi_{inst}.dat"
            wr_spi.append(f_spi)
            c_spi.append(f"wrdata {f_spi} v(c2p_spi) v(pspi_{inst})")

            f_pul = f"pul_{inst}.dat"
            wr_pul.append(f_pul)
            c_pul.append(f"wrdata {f_pul} v(c2p_ws) v(pws_{inst}) v(c2p_uart) v(pua_{inst})")

        c_spi.extend(["quit", ".endc", ".end", ""])
        c_pul.extend(["quit", ".endc", ".end", ""])
        futs_spi.append(pool.submit(run_ngspice_deck, tc, "\n".join(l_spi + c_spi), tuple(wr_spi)))
        futs_pul.append(pool.submit(run_ngspice_deck, tc, "\n".join(l_pul + c_pul), tuple(wr_pul)))

    rx_tables = fut_rx.result()
    spi_tables: dict[str, list[list[float]]] = {}
    for f in futs_spi:
        spi_tables.update(f.result())
    pulse_tables: dict[str, list[list[float]]] = {}
    for f in futs_pul:
        pulse_tables.update(f.result())

    # Receiver measurements
    ts_rx, (v_ext, v_p2c_in, v_p2c_io) = parse_wrdata(rx_tables["rx_in.dat"], 3)
    t_ext_r = find_crossing(ts_rx, v_ext, v50_io, "rise", 39e-9, 60e-9)
    t_ext_f = find_crossing(ts_rx, v_ext, v50_io, "fall", 139e-9, 160e-9)
    rx_rows: list[dict[str, Any]] = []
    for rcell, rvec in (
        ("sg13cmos5l_IOPadIn", v_p2c_in),
        ("sg13cmos5l_IOPadInOut30mA", v_p2c_io),
    ):
        t_r = find_crossing(ts_rx, rvec, v50_core, "rise", 39e-9, 80e-9)
        t_f = find_crossing(ts_rx, rvec, v50_core, "fall", 139e-9, 180e-9)
        if None in (t_ext_r, t_ext_f, t_r, t_f):
            raise RuntimeError(f"missing RX crossing for {rcell} ({corner.name})")
        tplh = (t_r - t_ext_r) * 1e9
        tphl = (t_f - t_ext_f) * 1e9
        rx_rows.append(
            {
                "corner": corner.name,
                "pad_cell": rcell,
                "c_core_load_ff": 20.0,
                "t_pd_in_lh_ns": round_f(tplh, 4),
                "t_pd_in_hl_ns": round_f(tphl, 4),
                "skew_abs_ns": round_f(abs(tplh - tphl), 4),
            }
        )

    tx_rows: list[dict[str, Any]] = []
    for ptag, pcell, _ in pad_specs:
        for cload in C_LOAD_PUSHPULL_PF:
            inst = f"{ptag}_c{cload}"
            ts_spi, (v_cspi, v_pspi) = parse_wrdata(spi_tables[f"spi_{inst}.dat"], 2)
            ts, (v_cws, v_pws, v_cua, v_pua) = parse_wrdata(
                pulse_tables[f"pul_{inst}.dat"], 4
            )
            # Measure long pulse (WS2812 360 ns pulse: rise at 40 ns, fall at 400 ns)
            # for settled full-swing t_pLH, t_pHL, and 20-80% t_r / t_f even on 4mA@50pF
            tc_ws_r = find_crossing(ts, v_cws, v50_core, "rise", 39e-9, 42e-9)
            tc_ws_f = find_crossing(ts, v_cws, v50_core, "fall", 399e-9, 402e-9)
            tp_ws_r50 = find_crossing(ts, v_pws, v50_io, "rise", 40e-9, 390e-9)
            tp_ws_f50 = find_crossing(ts, v_pws, v50_io, "fall", 400e-9, 750e-9)
            tp_ws_r20 = find_crossing(ts, v_pws, v20_io, "rise", 40e-9, 390e-9)
            tp_ws_r80 = find_crossing(ts, v_pws, v80_io, "rise", 40e-9, 390e-9)
            tp_ws_f80 = find_crossing(ts, v_pws, v80_io, "fall", 400e-9, 750e-9)
            tp_ws_f20 = find_crossing(ts, v_pws, v20_io, "fall", 400e-9, 750e-9)

            if None in (
                tc_ws_r,
                tc_ws_f,
                tp_ws_r50,
                tp_ws_f50,
                tp_ws_r20,
                tp_ws_r80,
                tp_ws_f80,
                tp_ws_f20,
            ):
                raise RuntimeError(f"missing WS2812 full-swing crossing in {inst} ({corner.name})")

            t_plh_ns = (tp_ws_r50 - tc_ws_r) * 1e9
            t_phl_ns = (tp_ws_f50 - tc_ws_f) * 1e9
            skew_ns = abs(t_plh_ns - t_phl_ns)
            tr_20_80_ns = (tp_ws_r80 - tp_ws_r20) * 1e9
            tf_80_20_ns = (tp_ws_f20 - tp_ws_f80) * 1e9

            ws_t0h_ns = (tp_ws_f50 - tp_ws_r50) * 1e9
            ws_nom_ns = (tc_ws_f - tc_ws_r) * 1e9
            ws_dist_ns = ws_t0h_ns - ws_nom_ns

            # UART 1 Mbaud / CAN 1 Mbps (1000 ns UI)
            tc_ua_r = find_crossing(ts, v_cua, v50_core, "rise", 39e-9, 42e-9)
            tc_ua_f = find_crossing(ts, v_cua, v50_core, "fall", 1039e-9, 1042e-9)
            tp_ua_r50 = find_crossing(ts, v_pua, v50_io, "rise", 40e-9, 400e-9)
            tp_ua_f50 = find_crossing(ts, v_pua, v50_io, "fall", 1040e-9, 1195e-9)
            if None in (tc_ua_r, tc_ua_f, tp_ua_r50, tp_ua_f50):
                raise RuntimeError(f"missing UART/CAN crossing in {inst} ({corner.name})")
            ua_nom_ns = (tc_ua_f - tc_ua_r) * 1e9
            ua_out_ns = (tp_ua_f50 - tp_ua_r50) * 1e9
            ua_dist_ns = ua_out_ns - ua_nom_ns

            # SPI 12.5 MHz (2nd cycle: command rise at 90 ns, fall at 130 ns, next rise at 170 ns)
            tp_spi_r1 = find_crossing(ts_spi, v_pspi, v50_io, "rise", 90e-9, 145e-9)
            tp_spi_f1 = find_crossing(ts_spi, v_pspi, v50_io, "fall", 130e-9, 185e-9)
            tp_spi_r2 = find_crossing(ts_spi, v_pspi, v50_io, "rise", 170e-9, 225e-9)
            spi_win = [v for t, v in zip(ts_spi, v_pspi) if 90e-9 <= t <= 210e-9]
            spi_vmax = max(spi_win)
            spi_vmin = min(spi_win)
            spi_swing_pct = ((spi_vmax - spi_vmin) / iovdd) * 100.0
            spi_reaches_80_20 = bool(spi_vmax >= v80_io and spi_vmin <= v20_io)

            spi_thigh_ns = (
                ((tp_spi_f1 - tp_spi_r1) * 1e9)
                if (tp_spi_r1 is not None and tp_spi_f1 is not None)
                else 0.0
            )
            spi_tlow_ns = (
                ((tp_spi_r2 - tp_spi_f1) * 1e9)
                if (tp_spi_f1 is not None and tp_spi_r2 is not None)
                else 0.0
            )
            spi_period_ns = spi_thigh_ns + spi_tlow_ns
            spi_duty_pct = (100.0 * spi_thigh_ns / spi_period_ns) if spi_period_ns > 0 else 0.0
            spi_dist_ns = spi_thigh_ns - 40.0

            # Full-duplex SPI 12.5 MHz round-trip budget (SCLK pad out + MISO pad in < 40 ns half-period)
            miso_rx = next(r for r in rx_rows if r["pad_cell"] == "sg13cmos5l_IOPadInOut30mA")
            spi_roundtrip_io_ns = max(t_plh_ns, t_phl_ns) + max(
                miso_rx["t_pd_in_lh_ns"], miso_rx["t_pd_in_hl_ns"]
            )

            tx_rows.append(
                {
                    "corner": corner.name,
                    "pad_cell": pcell,
                    "c_load_pf": cload,
                    "t_plh_ns": round_f(t_plh_ns, 4),
                    "t_phl_ns": round_f(t_phl_ns, 4),
                    "skew_abs_ns": round_f(skew_ns, 4),
                    "t_r_20_80_ns": round_f(tr_20_80_ns, 4),
                    "t_f_80_20_ns": round_f(tf_80_20_ns, 4),
                    "spi_12p5mhz": {
                        "half_period_ideal_ns": 40.0,
                        "t_high_ns": round_f(spi_thigh_ns, 4),
                        "t_low_ns": round_f(spi_tlow_ns, 4),
                        "duty_cycle_pct": round_f(spi_duty_pct, 3),
                        "half_period_distortion_ns": round_f(spi_dist_ns, 4),
                        "v_swing_pct_iovdd": round_f(spi_swing_pct, 2),
                        "full_rail_80_20_swing": spi_reaches_80_20,
                        "sclk_plus_miso_pad_roundtrip_ns": round_f(spi_roundtrip_io_ns, 4),
                        "half_period_eye_margin_ns": round_f(min(spi_thigh_ns, spi_tlow_ns), 4),
                        "pass": bool(
                            spi_reaches_80_20
                            and abs(spi_dist_ns) <= 4.0
                            and min(spi_thigh_ns, spi_tlow_ns) >= 35.0
                        ),
                    },
                    "ws2812b_800kbps": {
                        "t0h_nominal_ns": round_f(ws_nom_ns, 3),
                        "t0h_pad_ns": round_f(ws_t0h_ns, 4),
                        "t0h_distortion_ns": round_f(ws_dist_ns, 4),
                        "tolerance_ns": 150.0,
                        "margin_to_150ns_window_ns": round_f(150.0 - abs(ws_dist_ns), 4),
                        "pass": bool(abs(ws_dist_ns) < 150.0),
                    },
                    "uart_1mbaud_can_1mbps": {
                        "ui_nominal_ns": round_f(ua_nom_ns, 3),
                        "ui_pad_ns": round_f(ua_out_ns, 4),
                        "bit_width_distortion_ns": round_f(ua_dist_ns, 4),
                        "bit_width_distortion_pct": round_f(100.0 * ua_dist_ns / ua_nom_ns, 4),
                        "pass": bool(abs(ua_dist_ns) <= 25.0),
                    },
                }
            )

    return {"corner": corner.name, "tx": tx_rows, "rx": rx_rows}


# ---------------------------------------------------------------------------
# Suite 4: Low-Speed USB 1.1 Differential D+/D- TX (1.515 Mbit/s, 660 ns UI)
# ---------------------------------------------------------------------------


def _run_suite4_corner(
    tc: ToolchainPaths,
    corner: Corner,
    pool: ThreadPoolExecutor,
) -> list[dict[str, Any]]:
    vdd = corner.vdd_v
    iovdd = corner.iovdd_v

    configs = (
        ("30mA_rs0", "sg13cmos5l_IOPadInOut30mA", 0.0, 0.0),
        ("30mA_rs33", "sg13cmos5l_IOPadInOut30mA", 33.0, 0.0),
        ("30mA_rs270_cp100p", "sg13cmos5l_IOPadInOut30mA", 270.0, 100.0),
        ("4mA_rs0", "sg13cmos5l_IOPadInOut4mA", 0.0, 0.0),
        ("4mA_rs33", "sg13cmos5l_IOPadInOut4mA", 33.0, 0.0),
    )

    futs = []
    for cfg_id, cell_name, r_s, c_pmod in configs:
        lines = [
            spice_header(tc, corner, f"Suite 4: USB-LS ({cfg_id})"),
            "Vvterm vterm 0 3.30",
            f"Ven en 0 {vdd}",
            f"Vdp_in dp_in 0 PWL(0 0 200n 0 200.1n {vdd} 860n {vdd} 860.1n 0 1520n 0)",
            f"Vdm_in dm_in 0 PWL(0 {vdd} 200n {vdd} 200.1n 0 860n 0 860.1n {vdd} 1520n {vdd})",
        ]
        wr_files: list[str] = []
        ctrl = [".control", "set wr_singlescale", "tran 0.25n 1520n"]
        for cload in C_LOAD_USB_PF:
            inst = f"{cfg_id}_c{cload}"
            r_val = 1e-3 if r_s == 0.0 else r_s
            c_tot = cload + c_pmod
            lines.extend(
                [
                    f"Xdp_{inst} pdp_{inst} dp_in ydp_{inst} en vdd vss iovdd iovss {cell_name}",
                    f"Xdm_{inst} pdm_{inst} dm_in ydm_{inst} en vdd vss iovdd iovss {cell_name}",
                    f"Rs_dp_{inst} pdp_{inst} bdp_{inst} {r_val}",
                    f"Rs_dm_{inst} pdm_{inst} bdm_{inst} {r_val}",
                    f"Rpu_dm_{inst} vterm bdm_{inst} 1.5k",
                    f"Rpd_dp_{inst} bdp_{inst} 0 15k",
                    f"Rpd_dm_{inst} bdm_{inst} 0 15k",
                    f"C_dp_{inst} bdp_{inst} 0 {c_tot}p",
                    f"C_dm_{inst} bdm_{inst} 0 {c_tot}p",
                ]
            )
            fname = f"usb_{inst}.dat"
            wr_files.append(fname)
            ctrl.append(f"wrdata {fname} v(bdp_{inst}) v(bdm_{inst})")
        ctrl.extend(["quit", ".endc", ".end", ""])
        futs.append(pool.submit(run_ngspice_deck, tc, "\n".join(lines + ctrl), tuple(wr_files)))

    tables: dict[str, list[list[float]]] = {}
    for f in futs:
        tables.update(f.result())

    rows: list[dict[str, Any]] = []
    for cfg_id, cell_name, r_s, c_pmod in configs:
        for cload in C_LOAD_USB_PF:
            inst = f"{cfg_id}_c{cload}"
            ts, (v_dp, v_dm) = parse_wrdata(tables[f"usb_{inst}.dat"], 2)

            # Steady-state levels for 10%-90% measurement per USB 1.1 §7.1.2.1
            dp_low = interp_at(ts, v_dp, 190e-9)
            dp_high = interp_at(ts, v_dp, 850e-9)
            dm_high = interp_at(ts, v_dm, 190e-9)
            dm_low = interp_at(ts, v_dm, 850e-9)

            dp_10 = dp_low + 0.1 * (dp_high - dp_low)
            dp_90 = dp_low + 0.9 * (dp_high - dp_low)
            dm_10 = dm_low + 0.1 * (dm_high - dm_low)
            dm_90 = dm_low + 0.9 * (dm_high - dm_low)

            t_dp_r10 = find_crossing(ts, v_dp, dp_10, "rise", 200e-9, 850e-9)
            t_dp_r90 = find_crossing(ts, v_dp, dp_90, "rise", 200e-9, 850e-9)
            t_dp_f90 = find_crossing(ts, v_dp, dp_90, "fall", 860e-9, 1510e-9)
            t_dp_f10 = find_crossing(ts, v_dp, dp_10, "fall", 860e-9, 1510e-9)

            t_dm_f90 = find_crossing(ts, v_dm, dm_90, "fall", 200e-9, 850e-9)
            t_dm_f10 = find_crossing(ts, v_dm, dm_10, "fall", 200e-9, 850e-9)
            t_dm_r10 = find_crossing(ts, v_dm, dm_10, "rise", 860e-9, 1510e-9)
            t_dm_r90 = find_crossing(ts, v_dm, dm_90, "rise", 860e-9, 1510e-9)

            crs_jk = find_diff_crossover(ts, v_dp, v_dm, 200e-9, 850e-9)
            crs_kj = find_diff_crossover(ts, v_dp, v_dm, 860e-9, 1510e-9)

            if None in (
                t_dp_r10,
                t_dp_r90,
                t_dp_f90,
                t_dp_f10,
                t_dm_f90,
                t_dm_f10,
                t_dm_r10,
                t_dm_r90,
                crs_jk,
                crs_kj,
            ):
                raise RuntimeError(f"missing USB-LS crossing in {inst} ({corner.name})")

            tlr_dp = (t_dp_r90 - t_dp_r10) * 1e9
            tlf_dp = (t_dp_f10 - t_dp_f90) * 1e9
            tlr_dm = (t_dm_r90 - t_dm_r10) * 1e9
            tlf_dm = (t_dm_f10 - t_dm_f90) * 1e9

            vcrs_jk = crs_jk[1]
            vcrs_kj = crs_kj[1]
            ui_measured_ns = (crs_kj[0] - crs_jk[0]) * 1e9

            vcrs_pass = bool(1.3 <= vcrs_jk <= 2.0 and 1.3 <= vcrs_kj <= 2.0)
            vol_voh_pass = bool(
                max(dp_low, dm_low) <= 0.3 and min(dp_high, dm_high) >= 2.8
            )
            max_edge_le_300ns = bool(max(tlr_dp, tlf_dp, tlr_dm, tlf_dm) <= 300.0)
            min_edge_ge_75ns = bool(min(tlr_dp, tlf_dp, tlr_dm, tlf_dm) >= 75.0)
            ratio_dp = tlr_dp / tlf_dp
            ratio_dm = tlr_dm / tlf_dm
            slew_match_pass = bool(0.80 <= ratio_dp <= 1.25 and 0.80 <= ratio_dm <= 1.25)

            rows.append(
                {
                    "corner": corner.name,
                    "config": cfg_id,
                    "pad_cell": cell_name,
                    "r_series_ohm": r_s,
                    "c_pmod_shunt_pf": c_pmod,
                    "c_cable_load_pf": cload,
                    "t_lr_dp_ns": round_f(tlr_dp, 3),
                    "t_lf_dp_ns": round_f(tlf_dp, 3),
                    "t_lr_dm_ns": round_f(tlr_dm, 3),
                    "t_lf_dm_ns": round_f(tlf_dm, 3),
                    "t_lr_tf_ratio_dp": round_f(ratio_dp, 4),
                    "t_lr_tf_ratio_dm": round_f(ratio_dm, 4),
                    "v_crs_jk_v": round_f(vcrs_jk, 4),
                    "v_crs_kj_v": round_f(vcrs_kj, 4),
                    "v_oh_min_v": round_f(min(dp_high, dm_high), 4),
                    "v_ol_max_v": round_f(max(dp_low, dm_low), 4),
                    "ui_crossover_span_ns": round_f(ui_measured_ns, 3),
                    "vcrs_in_1p3_to_2p0v": vcrs_pass,
                    "static_vol_voh_pass": vol_voh_pass,
                    "edge_le_300ns_eye_pass": max_edge_le_300ns,
                    "edge_ge_75ns_ls_emi_pass": min_edge_ge_75ns,
                    "slew_ratio_80_125_pass": slew_match_pass,
                    "usb11_ls_full_compliance": bool(
                        vcrs_pass
                        and vol_voh_pass
                        and max_edge_le_300ns
                        and min_edge_ge_75ns
                        and slew_match_pass
                    ),
                }
            )
    return rows


# ---------------------------------------------------------------------------
# Summary & Operating Envelope Synthesis
# ---------------------------------------------------------------------------


def build_audit_document(tc: ToolchainPaths, jobs: int) -> dict[str, Any]:
    # Note: do NOT submit _run_suite*_corner to the same pool they submit child
    # decks to (which could deadlock if max_workers <= outer tasks); instead use
    # the pool purely for leaf `run_ngspice_deck` calls while launching all 12
    # corner builders!
    with ThreadPoolExecutor(max_workers=max(4, jobs)) as deck_pool:
        with ThreadPoolExecutor(max_workers=12) as coord_pool:
            fut_s1 = {
                c.name: coord_pool.submit(_run_suite1_corner, tc, c, deck_pool)
                for c in CORNERS
            }
            fut_s2 = {
                c.name: deck_pool.submit(_run_suite2_corner, tc, c)
                for c in CORNERS
            }
            fut_s3 = {
                c.name: coord_pool.submit(_run_suite3_corner, tc, c, deck_pool)
                for c in CORNERS
            }
            fut_s4 = {
                c.name: coord_pool.submit(_run_suite4_corner, tc, c, deck_pool)
                for c in CORNERS
            }

            s1_by_corner = {c.name: fut_s1[c.name].result() for c in CORNERS}
            s2_by_corner = {c.name: fut_s2[c.name].result() for c in CORNERS}
            s3_by_corner = {c.name: fut_s3[c.name].result() for c in CORNERS}
            s4_by_corner = {c.name: fut_s4[c.name].result() for c in CORNERS}

    s1_grid = [pt for c in CORNERS for pt in s1_by_corner[c.name]["grid"]]
    s1_strength = [
        pt
        for c in CORNERS
        for pt in s1_by_corner[c.name]["drive_strength_comparison_c100pf"]
    ]

    # Compute exact 3-corner operating envelopes across (R_pu, C_bus)
    i2c_envelope: list[dict[str, Any]] = []
    for r_pu in R_PU_OHMS:
        for c_bus in C_BUS_PF:
            pts = [
                p
                for p in s1_grid
                if p["r_pu_ohm"] == r_pu and p["c_bus_pf"] == c_bus
            ]
            max_tr = max(p["t_r_ns"] for p in pts)
            max_tf = max(p["t_f_ns"] for p in pts)
            max_vol = max(p["v_ol_v"] for p in pts)

            min_tlow_70 = min(p["i2c_fast_70_55"]["t_low_bus_ns"] for p in pts)
            min_thigh_70 = min(p["i2c_fast_70_55"]["t_high_bus_ns"] for p in pts)
            all_fm70 = all(p["i2c_fast_70_55"]["um10204_fast_mode_pass"] for p in pts)

            min_tlow_62 = min(p["i2c_fast_legacy_62_63"]["t_low_bus_ns"] for p in pts)
            min_thigh_62 = min(p["i2c_fast_legacy_62_63"]["t_high_bus_ns"] for p in pts)
            all_fm62 = all(p["i2c_fast_legacy_62_63"]["um10204_fast_mode_pass"] for p in pts)

            all_sm = all(p["i2c_std_258_242"]["um10204_std_mode_pass"] for p in pts)
            all_ow = all(p["onewire_15p4kbps"]["pass"] for p in pts)

            i2c_envelope.append(
                {
                    "r_pu_ohm": r_pu,
                    "c_bus_pf": c_bus,
                    "worst_v_ol_v": round_f(max_vol, 5),
                    "worst_t_r_ns": round_f(max_tr, 4),
                    "worst_t_f_ns": round_f(max_tf, 4),
                    "fast_mode_70_55_all_corners_pass": all_fm70,
                    "fast_mode_70_55_min_t_low_ns": round_f(min_tlow_70, 3),
                    "fast_mode_70_55_min_t_high_ns": round_f(min_thigh_70, 3),
                    "fast_mode_legacy_62_63_all_corners_pass": all_fm62,
                    "fast_mode_legacy_62_63_min_t_low_ns": round_f(min_tlow_62, 3),
                    "fast_mode_legacy_62_63_min_t_high_ns": round_f(min_thigh_62, 3),
                    "std_mode_258_242_all_corners_pass": all_sm,
                    "onewire_15p4kbps_all_corners_pass": all_ow,
                }
            )

    s2_rows = [row for c in CORNERS for row in s2_by_corner[c.name]]
    s3_tx = [row for c in CORNERS for row in s3_by_corner[c.name]["tx"]]
    s3_rx = [row for c in CORNERS for row in s3_by_corner[c.name]["rx"]]
    s4_rows = [row for c in CORNERS for row in s4_by_corner[c.name]]

    fm70_passing_pairs = [
        {"r_pu_ohm": e["r_pu_ohm"], "c_bus_pf": e["c_bus_pf"]}
        for e in i2c_envelope
        if e["fast_mode_70_55_all_corners_pass"]
    ]
    fm62_passing_pairs = [
        {"r_pu_ohm": e["r_pu_ohm"], "c_bus_pf": e["c_bus_pf"]}
        for e in i2c_envelope
        if e["fast_mode_legacy_62_63_all_corners_pass"]
    ]
    sm_passing_pairs = [
        {"r_pu_ohm": e["r_pu_ohm"], "c_bus_pf": e["c_bus_pf"]}
        for e in i2c_envelope
        if e["std_mode_258_242_all_corners_pass"]
    ]
    ow_passing_pairs = [
        {"r_pu_ohm": e["r_pu_ohm"], "c_bus_pf": e["c_bus_pf"]}
        for e in i2c_envelope
        if e["onewire_15p4kbps_all_corners_pass"]
    ]

    dr20_fixed_30 = [
        r
        for r in s2_rows
        if r["pad_cell"] == "sg13cmos5l_IOPadInOut30mA" and r["case"] == "dr0020_tied_low"
    ]
    dr20_100ps_30 = [
        r
        for r in s2_rows
        if r["pad_cell"] == "sg13cmos5l_IOPadInOut30mA"
        and r["case"] == "unpatched_skew_100ps"
    ]
    dr20_1200ps_30 = [
        r
        for r in s2_rows
        if r["pad_cell"] == "sg13cmos5l_IOPadInOut30mA"
        and r["case"] == "unpatched_skew_1200ps"
    ]

    pp_tt_pads = [
        r
        for r in s3_tx
        if r["pad_cell"] in ("sg13cmos5l_IOPadInOut30mA", "sg13cmos5l_IOPadOut30mA")
    ]
    usb_30_rs33 = [r for r in s4_rows if r["config"] == "30mA_rs33"]
    usb_30_ls_filter = [r for r in s4_rows if r["config"] == "30mA_rs270_cp100p"]

    return {
        "schema_version": 1,
        "issue": "#304",
        "track": "S.1 Track 3 — Transistor-Level ngspice SG13CMOS5L I/O Pad & External Pmod Transient Audit",
        "pdk_provenance": {
            "pdk_name": "ihp-sg13cmos5l",
            "pdk_commit": tc.pdk_commit,
            "simulator": tc.ngspice_version,
            "compact_models": ["PSP 103.6 (psp103.osdi, psp103_nqs.osdi)", "CMC R3 (r3_cmc.osdi)"],
            "io_spice_relpath": "ihp-sg13cmos5l/libs.ref/sg13cmos5l_io/spice/sg13cmos5l_io.spice",
            "io_spice_sha256": sha256_file(tc.io_spice),
            "model_files_sha256": {
                mf: sha256_file(tc.models_dir / mf) for mf in MODEL_FILES
            },
        },
        "padframe_provenance": {
            "shuttle_repo": "TinyTapeout/tinytapeout-ihp-27a",
            "shuttle_commit": "967df28983d619e9089f62b2a80fe5dc199bbba6",
            "shuttle_id": "ttihp27a",
            "top_level_macro": "tt_ihp_wrapper",
            "multiplexer_repo": "TinyTapeout/tt-multiplexer",
            "multiplexer_branch": "dev-ihp-sg13cmos5l",
            "multiplexer_commit": "7c96bba11fcc9f0926e276c397cb2293961ed35d",
            "support_tools_repo": "TinyTapeout/tt-support-tools",
            "support_tools_commit": "a329b99ef7e38e8c7953c06e2a02fb94bf67dbdd",
            "wrapper_verilog": "ol2/tt_top/tt_ihp_wrapper.v",
            "gpio_verilog": "rtl/tt_ihp_gpio.v",
            "instantiated_pad_cells": {
                "uio[7:0]": {
                    "config_param": "TT_PAD_INOUT = 16'b0000000000_10_1011",
                    "mode_bits": "4'b1011 (Digital IO)",
                    "drive_strength_bits": "2'b10 (30 mA)",
                    "cell": "sg13cmos5l_IOPadInOut30mA",
                    "chip_pads": "33..40",
                },
                "uo_out[7:0]": {
                    "config_param": "TT_PAD_OUT = 16'b0000000000_10_1001",
                    "mode_bits": "4'b1001 (Digital Output)",
                    "drive_strength_bits": "2'b10 (30 mA)",
                    "cell": "sg13cmos5l_IOPadOut30mA",
                    "chip_pads": "9..16",
                },
                "ui_in[7:0], clk, rst_n": {
                    "config_param": "TT_PAD_IN = 16'b0000000000_00_1010",
                    "mode_bits": "4'b1010 (Digital Input)",
                    "drive_strength_bits": "2'b00 (n/a)",
                    "cell": "sg13cmos5l_IOPadIn",
                    "chip_pads": "41..50",
                },
            },
            "reference_cells_also_simulated": [
                "sg13cmos5l_IOPadInOut4mA",
                "sg13cmos5l_IOPadInOut16mA",
                "sg13cmos5l_IOPadOut4mA",
            ],
        },
        "corners": [
            {
                "name": c.name,
                "mos_lv_corner": c.mos_corner,
                "mos_hv_corner": c.mos_corner,
                "res_lib_section": c.res_corner,
                "res_semantic_corner": c.res_alias,
                "cap_lib_section": c.cap_corner,
                "dio_lib_section": c.dio_corner,
                "vdd_v": c.vdd_v,
                "iovdd_v": c.iovdd_v,
                "temp_c": c.temp_c,
            }
            for c in CORNERS
        ],
        "suites": {
            "open_drain_i2c_1wire": {
                "primary_pad_cell": "sg13cmos5l_IOPadInOut30mA",
                "core_clock_mhz": 50.0,
                "um10204_table10_limits": {
                    "fast_mode": {
                        "f_scl_max_khz": 400.0,
                        "v_ol_max_v": 0.4,
                        "t_r_max_ns": 300.0,
                        "t_f_max_ns": 300.0,
                        "t_low_min_ns": 1300.0,
                        "t_high_min_ns": 600.0,
                    },
                    "standard_mode": {
                        "f_scl_max_khz": 100.0,
                        "v_ol_max_v": 0.4,
                        "t_r_max_ns": 1000.0,
                        "t_f_max_ns": 300.0,
                        "t_low_min_ns": 4700.0,
                        "t_high_min_ns": 4000.0,
                    },
                },
                "operating_envelope_3corner": i2c_envelope,
                "envelope_summary": {
                    "fast_mode_70_55_passing_pairs": fm70_passing_pairs,
                    "fast_mode_70_55_pass_count": len(fm70_passing_pairs),
                    "fast_mode_legacy_62_63_passing_pairs": fm62_passing_pairs,
                    "fast_mode_legacy_62_63_pass_count": len(fm62_passing_pairs),
                    "standard_mode_258_242_passing_pairs": sm_passing_pairs,
                    "standard_mode_258_242_pass_count": len(sm_passing_pairs),
                    "onewire_15p4kbps_passing_pairs": ow_passing_pairs,
                    "onewire_15p4kbps_pass_count": len(ow_passing_pairs),
                },
                "measurements": s1_grid,
                "drive_strength_comparison_c100pf": s1_strength,
            },
            "dr0020_glitch_audit": {
                "r_sink_ohm": 100,
                "summary": {
                    "dr0020_30mA_max_i_iovdd_ma": max(
                        r["i_iovdd_peak_ma"] for r in dr20_fixed_30
                    ),
                    "dr0020_30mA_max_v_pad_spike_mv": max(
                        r["v_pad_spike_mv"] for r in dr20_fixed_30
                    ),
                    "dr0020_30mA_max_pgate_dip_mv": max(
                        r["v_pgate_dip_mv"] for r in dr20_fixed_30
                    ),
                    "dr0020_zero_pmos_turn_on_all_corners": all(
                        not r["pmos_turned_on"]
                        for r in s2_rows
                        if r["case"] == "dr0020_tied_low"
                    ),
                    "unpatched_100ps_30mA_max_i_iovdd_ma": max(
                        r["i_iovdd_peak_ma"] for r in dr20_100ps_30
                    ),
                    "unpatched_100ps_30mA_max_v_pad_spike_mv": max(
                        r["v_pad_spike_mv"] for r in dr20_100ps_30
                    ),
                    "unpatched_1200ps_mux_skew_30mA_max_i_iovdd_ma": max(
                        r["i_iovdd_peak_ma"] for r in dr20_1200ps_30
                    ),
                    "unpatched_1200ps_mux_skew_30mA_max_v_pad_spike_mv": max(
                        r["v_pad_spike_mv"] for r in dr20_1200ps_30
                    ),
                },
                "measurements": s2_rows,
            },
            "push_pull_protocols": {
                "ttihp27a_pad_cells": [
                    "sg13cmos5l_IOPadInOut30mA",
                    "sg13cmos5l_IOPadOut30mA",
                ],
                "summary": {
                    "ttihp27a_max_tplh_ns": max(r["t_plh_ns"] for r in pp_tt_pads),
                    "ttihp27a_max_tphl_ns": max(r["t_phl_ns"] for r in pp_tt_pads),
                    "ttihp27a_max_skew_ns": max(r["skew_abs_ns"] for r in pp_tt_pads),
                    "ttihp27a_spi_12p5mhz_all_pass": all(
                        r["spi_12p5mhz"]["pass"] for r in pp_tt_pads
                    ),
                    "ttihp27a_spi_12p5mhz_min_half_period_eye_ns": min(
                        r["spi_12p5mhz"]["half_period_eye_margin_ns"]
                        for r in pp_tt_pads
                    ),
                    "ttihp27a_spi_12p5mhz_max_roundtrip_io_ns": max(
                        r["spi_12p5mhz"]["sclk_plus_miso_pad_roundtrip_ns"]
                        for r in pp_tt_pads
                    ),
                    "ttihp27a_ws2812b_all_pass": all(
                        r["ws2812b_800kbps"]["pass"] for r in pp_tt_pads
                    ),
                    "ttihp27a_ws2812b_min_margin_ns": min(
                        r["ws2812b_800kbps"]["margin_to_150ns_window_ns"]
                        for r in pp_tt_pads
                    ),
                    "ttihp27a_uart_can_1mbps_all_pass": all(
                        r["uart_1mbaud_can_1mbps"]["pass"] for r in pp_tt_pads
                    ),
                },
                "tx_measurements": s3_tx,
                "rx_measurements": s3_rx,
            },
            "usb_low_speed_tx": {
                "bit_rate_mbps": round(50.0 / 33.0, 6),
                "cycles_per_bit_at_50mhz": 33,
                "ui_ns": 660.0,
                "usb11_section_7_1_4_limits": {
                    "t_lr_min_ns": 75.0,
                    "t_lr_max_ns": 300.0,
                    "t_lf_min_ns": 75.0,
                    "t_lf_max_ns": 300.0,
                    "v_crs_min_v": 1.3,
                    "v_crs_max_v": 2.0,
                    "v_ol_max_v": 0.3,
                    "v_oh_min_v": 2.8,
                },
                "summary": {
                    "ttihp27a_30mA_rs33_vcrs_all_pass": all(
                        r["vcrs_in_1p3_to_2p0v"] for r in usb_30_rs33
                    ),
                    "ttihp27a_30mA_rs33_eye_le_300ns_all_pass": all(
                        r["edge_le_300ns_eye_pass"] for r in usb_30_rs33
                    ),
                    "ttihp27a_30mA_rs33_vcrs_range_v": [
                        min(min(r["v_crs_jk_v"], r["v_crs_kj_v"]) for r in usb_30_rs33),
                        max(max(r["v_crs_jk_v"], r["v_crs_kj_v"]) for r in usb_30_rs33),
                    ],
                    "ttihp27a_30mA_rs33_edge_range_ns": [
                        min(
                            min(
                                r["t_lr_dp_ns"],
                                r["t_lf_dp_ns"],
                                r["t_lr_dm_ns"],
                                r["t_lf_dm_ns"],
                            )
                            for r in usb_30_rs33
                        ),
                        max(
                            max(
                                r["t_lr_dp_ns"],
                                r["t_lf_dp_ns"],
                                r["t_lr_dm_ns"],
                                r["t_lf_dm_ns"],
                            )
                            for r in usb_30_rs33
                        ),
                    ],
                    "ttihp27a_30mA_ls_slew_pmod_rs270_cp100p_c50_to_200pf_full_pass": all(
                        r["usb11_ls_full_compliance"]
                        for r in usb_30_ls_filter
                        if r["c_cable_load_pf"] in (50, 200)
                    ),
                },
                "measurements": s4_rows,
            },
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="output JSON path (default: docs/data/spice_pad_audit.json)",
    )
    ap.add_argument(
        "--pdk-prefix",
        type=Path,
        default=None,
        help="optional PDK installation prefix (default: $PDK_ROOT or ~/pdks)",
    )
    ap.add_argument(
        "--jobs",
        type=int,
        default=6,
        help="parallel ngspice worker count (default: 6)",
    )
    args = ap.parse_args(argv)

    tc = discover_toolchain(args.pdk_prefix)
    doc = build_audit_document(tc, args.jobs)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(doc, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )

    s1 = doc["suites"]["open_drain_i2c_1wire"]["envelope_summary"]
    s2 = doc["suites"]["dr0020_glitch_audit"]["summary"]
    s3 = doc["suites"]["push_pull_protocols"]["summary"]
    s4 = doc["suites"]["usb_low_speed_tx"]["summary"]
    print(
        f"OK: wrote {args.output.relative_to(REPO_ROOT) if args.output.is_relative_to(REPO_ROOT) else args.output} "
        f"({tc.ngspice_version}, PDK {tc.pdk_commit[:12]})"
    )
    print(
        f"  Suite 1 (I2C/1-Wire): Fast-Mode 70/55 passes {s1['fast_mode_70_55_pass_count']}/15 "
        f"(vs legacy 62/63 {s1['fast_mode_legacy_62_63_pass_count']}/15); "
        f"Std-Mode {s1['standard_mode_258_242_pass_count']}/15; "
        f"1-Wire {s1['onewire_15p4kbps_pass_count']}/15"
    )
    print(
        f"  Suite 2 (DR 0020): tied-low peak I_IOVDD={s2['dr0020_30mA_max_i_iovdd_ma']} mA, "
        f"pad spike={s2['dr0020_30mA_max_v_pad_spike_mv']} mV, pgate dip={s2['dr0020_30mA_max_pgate_dip_mv']} mV "
        f"(vs unpatched 1200ps mux skew: {s2['unpatched_1200ps_mux_skew_30mA_max_i_iovdd_ma']} mA / "
        f"{s2['unpatched_1200ps_mux_skew_30mA_max_v_pad_spike_mv']} mV)"
    )
    print(
        f"  Suite 3 (Push-Pull 30mA): max skew={s3['ttihp27a_max_skew_ns']} ns, "
        f"SPI 12.5MHz min half-period={s3['ttihp27a_spi_12p5mhz_min_half_period_eye_ns']} ns, "
        f"WS2812B min margin={s3['ttihp27a_ws2812b_min_margin_ns']} ns"
    )
    print(
        f"  Suite 4 (USB-LS 1.515Mbps): 30mA Rs=33 V_CRS={s4['ttihp27a_30mA_rs33_vcrs_range_v']} V, "
        f"t_LR/t_LF={s4['ttihp27a_30mA_rs33_edge_range_ns']} ns"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
