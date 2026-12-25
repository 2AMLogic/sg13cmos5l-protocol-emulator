#!/usr/bin/env python3
"""Drift check: the firmware image tables vs the firmware tree (issues #110, #843, #981).

Fails (exit 1) when either table or `firmware/protocol_catalog.json` disagrees
with the repository.

`docs/info.md`, "Protocols as firmware": the image table between the
`<!-- firmware-images:begin -->` / `<!-- firmware-images:end -->` markers:

  1. the set of table images must equal the set of `firmware/asm/*.asm`
     stems, and each must have `firmware/build/<stem>.hex` and
     `firmware/build/<stem>.cycles.txt` (and no build artefact may exist
     without a source);
  2. each row's Words / Total cycles must equal the committed
     `<stem>.cycles.txt` header (`WORDS n`, `TOTAL-CYCLES n`);
  3. every relative link in a row (source, bench, record) must resolve to an
     existing file, and the row's source link must point at its own .asm.

`firmware/protocol_catalog.json` vs `firmware/asm/*.asm` & `firmware/roster.json`:

  4. every committed `firmware/asm/<stem>.asm` has an entry in
     `protocol_catalog.json`, and its `direction`, `uses_p1_crc`, `uses_p2_line`,
     `BIT-PERIOD-CYCLES` header (when present), `50 MHz / cycles` rate math, and
     `roster.json` cycle speeds match the assembled firmware;

`README.md`, "Protocols" catalog table:

  5. the catalog table (header `| # | Protocol | Firmware Image(s) | Words
     ... |`) must exist;
  6. every `.asm` a row's Firmware Image(s) cell names must have a readable
     `firmware/build/<stem>.cycles.txt` `WORDS n` header, and the row's Words
     cell must equal those reports (single count or `min–max` range);
  7. when `firmware/protocol_catalog.json` is present, each row's rate, cycle
     counts, framing, direction title (no TX-only / RX-only title on a
     bidirectional TX+RX image), DR 0015 P1/P2 hardware-primitive claims, and
     `Independent Oracle` file references must match the machine-readable
     protocol catalog.

Only the catalog table is read; other `.asm` mentions in the README are not.
`docs/silicon-assurance-audit.md`, `README.md` and
`scripts/run_silicon_assurance.py` docstring image / run counts:

  8. every `firmware/build/*.hex` must be accounted for in
     `docs/data/silicon_assurance_summary.json` (single-engine or multi-engine
     leg, bound by SHA-256) or explicitly listed as pending coverage in
     `scripts/run_silicon_assurance.py`, and each image / run count quoted in
     the audit report, the README and the runner docstring (and the README's `.cycles.txt`
     report count), as well as the submission guide's Track 1 run totals,
     must equal the value derived from that summary and
     `firmware/build/`.

It never rewrites anything. Stdlib only. Same style as the other scripts/
checkers (exit 0 clean, 1 on drift, messages on stderr/stdout).

    python3 scripts/check_datasheet.py [--root DIR]
"""
import argparse
import ast
import csv
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

BEGIN = "<!-- firmware-images:begin -->"
END = "<!-- firmware-images:end -->"
LINK = re.compile(r"\]\(([^)]+)\)")
IMAGE = re.compile(r"^\|\s*\[`([^`]+)`\]\(([^)]+)\)")
WORDS = re.compile(r"^WORDS (\d+)$", re.M)
BIT_PERIOD_RE = re.compile(r"^;\s*BIT-PERIOD-CYCLES\s+(\d+)\s*$", re.M)
PLAIN_ASM = re.compile(r"[A-Za-z0-9_]+\.asm")
CATALOG_HEADER = ("#", "Protocol", "Firmware Image(s)")
RANGE_DASH = "\u2013"
RATE_MENTION_RE = re.compile(
    r"\b\d[\d,.]*(?:\u2013\d[\d,.]*)?\s*(?:M|k)?(?:baud|bit/s|bps|Hz)\b"
)
ORACLE_PATH_RE = re.compile(r"reference_models/(?:\{[^}]+\}|[A-Za-z0-9_]+)\.py")
TX_ONLY_TITLE_RE = re.compile(r"\bTX\b")
RX_TERMS_RE = re.compile(
    r"\b(?:RX|Node|Server|Device|Controller|Probe|Bidirectional|Master)\b", re.I
)
P1_CLAIM_RE = re.compile(r"\bP1\b|hardware-assisted", re.I)
P2_CLAIM_RE = re.compile(r"\bP2\b")
UNIT_SCALE = {"": 1.0, "k": 1e3, "M": 1e6}


def _load_asm_module(root: Path):
    asm_path = root / "firmware" / "tools" / "asm.py"
    if not asm_path.is_file():
        asm_path = Path(__file__).resolve().parents[1] / "firmware" / "tools" / "asm.py"
    if not asm_path.is_file():
        return None
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("_datasheet_asm", asm_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_datasheet_asm"] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = old


def _parse_rate_label_hz(label: str):
    """Parse `<num>[–<num>] [k|M](baud|bit/s|bps|Hz)` into `(lo_hz, hi_hz)`."""
    m = re.fullmatch(
        r"(\d[\d,]*\.?\d*)(?:\u2013(\d[\d,]*\.?\d*))?\s*(M|k)?(?:baud|bit/s|bps|Hz)",
        label.strip(),
    )
    if not m:
        return None
    lo = float(m.group(1).replace(",", ""))
    hi = float((m.group(2) or m.group(1)).replace(",", ""))
    scale = UNIT_SCALE[m.group(3) or ""]
    return lo * scale, hi * scale


def _expand_oracle_paths(cell: str) -> list:
    paths = []
    for raw in ORACLE_PATH_RE.findall(_plain_all_ticks(cell)):
        m = re.fullmatch(r"reference_models/\{([^}]+)\}\.py", raw)
        if m:
            for part in m.group(1).split(","):
                paths.append(f"verification/reference_models/{part.strip()}.py")
        else:
            paths.append(f"verification/{raw}")
    return paths


def _plain_all_ticks(text: str) -> str:
    return text.replace("`", "")


def _reject_duplicate_keys(pairs: list) -> dict:
    """`object_pairs_hook`: `json` otherwise keeps only the last of repeated keys."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def check_protocol_catalog(root: Path) -> list:
    """Validate firmware/protocol_catalog.json against firmware/asm/*.asm and roster.json."""
    cat_path = root / "firmware" / "protocol_catalog.json"
    if not cat_path.is_file():
        return []
    errs = []
    try:
        cat = json.loads(cat_path.read_text(encoding="utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except ValueError as exc:  # includes json.JSONDecodeError
        return [f"firmware/protocol_catalog.json: invalid JSON: {exc}"]

    clk_hz = cat.get("target_clock_hz")
    if clk_hz != 50_000_000:
        errs.append(f"firmware/protocol_catalog.json: target_clock_hz {clk_hz!r} != 50000000")
        clk_hz = 50_000_000

    img_specs = cat.get("images")
    if not isinstance(img_specs, dict):
        return errs + ["firmware/protocol_catalog.json: missing `images` mapping"]

    asm_dir = root / "firmware" / "asm"
    asm_files = {p.stem: p for p in sorted(asm_dir.glob("*.asm"))} if asm_dir.is_dir() else {}
    for stem in sorted(set(asm_files) - set(img_specs)):
        errs.append(f"firmware/protocol_catalog.json: missing image entry for `{stem}.asm`")
    for stem in sorted(set(img_specs) - set(asm_files)):
        errs.append(f"firmware/protocol_catalog.json: lists `{stem}` with no `firmware/asm/{stem}.asm`")

    asm_mod = _load_asm_module(root)
    for stem, spec in sorted(img_specs.items()):
        if stem not in asm_files:
            continue
        src_text = asm_files[stem].read_text(encoding="utf-8")
        img_clk = spec.get("clock_hz")
        if img_clk is not None and (isinstance(img_clk, bool) or not isinstance(img_clk, int) or img_clk <= 0):
            errs.append(f"firmware/protocol_catalog.json `{stem}`: invalid clock_hz {img_clk!r}")
        bp = BIT_PERIOD_RE.search(src_text)
        cyc_pair = spec.get("cycles_per_unit")
        if spec.get("is_protocol"):
            if (
                not isinstance(cyc_pair, list)
                or len(cyc_pair) != 2
                or not all(isinstance(x, int) and x > 0 for x in cyc_pair)
                or cyc_pair[0] > cyc_pair[1]
            ):
                errs.append(f"firmware/protocol_catalog.json `{stem}`: invalid cycles_per_unit {cyc_pair!r}")
            elif bp and [int(bp.group(1)), int(bp.group(1))] != cyc_pair:
                errs.append(
                    f"firmware/protocol_catalog.json `{stem}`: cycles_per_unit {cyc_pair} != "
                    f"BIT-PERIOD-CYCLES {bp.group(1)}"
                )
        if asm_mod is not None:
            prog = asm_mod.assemble_text(src_text, source_name=f"{stem}.asm")
            wctl_names = set()
            has_in_pin = False
            for ins in prog.instructions:
                w = ins.word
                op = (w >> 12) & 0xF
                rs = (w >> 8) & 0x3
                imm = w & 0xFF
                if op == 0xA and rs == 0 and imm in asm_mod.CTL_BY_INDEX:
                    wctl_names.add(asm_mod.CTL_BY_INDEX[imm][0])
                elif op == 0x9 and rs in (0, 1):
                    has_in_pin = True
            actual_p1 = bool(wctl_names & {"CRC_BIT", "CRC_BYTE"})
            actual_p2 = "LINE_PUT" in wctl_names
            if spec.get("uses_p1_crc") is not actual_p1:
                errs.append(
                    f"firmware/protocol_catalog.json `{stem}`: uses_p1_crc={spec.get('uses_p1_crc')!r} "
                    f"!= assembled P1 usage {actual_p1}"
                )
            if spec.get("uses_p2_line") is not actual_p2:
                errs.append(
                    f"firmware/protocol_catalog.json `{stem}`: uses_p2_line={spec.get('uses_p2_line')!r} "
                    f"!= assembled P2 usage {actual_p2}"
                )
            direction = spec.get("direction")
            if direction == "tx" and has_in_pin:
                errs.append(
                    f"firmware/protocol_catalog.json `{stem}`: direction='tx' but program executes IN"
                )
            if direction in ("rx", "tx_rx") and not has_in_pin:
                errs.append(
                    f"firmware/protocol_catalog.json `{stem}`: direction={direction!r} "
                    "but program executes no IN pin instruction"
                )

    # Cross-check cycle speeds against firmware/roster.json when present
    roster_path = root / "firmware" / "roster.json"
    if roster_path.is_file():
        roster = json.loads(roster_path.read_text(encoding="utf-8"))
        for fam in roster.get("families", []):
            for end_key in ("board_a", "board_b"):
                end = fam.get(end_key) or {}
                alts = end.get("alternate_images") or []
                if end.get("image") and not alts:
                    stem = Path(end["image"]).stem
                    spec = img_specs.get(stem)
                    spd = end.get("speed_cycles_per_bit")
                    if spec and isinstance(spd, (int, float)):
                        lo_c, hi_c = spec["cycles_per_unit"]
                        if not (lo_c - 20 <= spd <= hi_c + 20):
                            errs.append(
                                f"firmware/protocol_catalog.json `{stem}`: cycles_per_unit "
                                f"{[lo_c, hi_c]} disagrees with roster.json speed {spd}"
                            )
                for alt in alts:
                    if alt.get("image") and isinstance(alt.get("speed_cycles_per_bit"), (int, float)):
                        stem = Path(alt["image"]).stem
                        spec = img_specs.get(stem)
                        spd = alt["speed_cycles_per_bit"]
                        if spec:
                            lo_c, hi_c = spec["cycles_per_unit"]
                            if not (lo_c - 20 <= spd <= hi_c + 20):
                                errs.append(
                                    f"firmware/protocol_catalog.json `{stem}`: cycles_per_unit "
                                    f"{[lo_c, hi_c]} disagrees with roster.json alternate speed {spd}"
                                )

    # Cross-check every readme_catalog required_rates entry against 50 MHz / cycles
    for entry in cat.get("readme_catalog", []):
        rno = entry.get("row")
        row_imgs = entry.get("images", [])
        for rspec in entry.get("required_rates", []):
            label = rspec.get("label", "")
            cycles = rspec.get("cycles")
            hz = rspec.get("hz")
            if not isinstance(cycles, int) or cycles <= 0:
                errs.append(f"firmware/protocol_catalog.json row {rno}: invalid cycles {cycles!r}")
                continue
            expected_hz = clk_hz / cycles
            if not isinstance(hz, (int, float)) or abs(hz - expected_hz) / expected_hz > 0.005:
                errs.append(
                    f"firmware/protocol_catalog.json row {rno} ({label}): hz {hz!r} != "
                    f"50 MHz / {cycles} ({expected_hz:.1f})"
                )
            parsed = _parse_rate_label_hz(label)
            if parsed is None:
                errs.append(
                    f"firmware/protocol_catalog.json row {rno}: unparseable rate label {label!r}"
                )
            else:
                lo_hz, hi_hz = parsed
                mid_hz = 0.5 * (lo_hz + hi_hz)
                if abs(mid_hz - expected_hz) / expected_hz > 0.015:
                    errs.append(
                        f"firmware/protocol_catalog.json row {rno}: rate label {label!r} "
                        f"({mid_hz:.1f} Hz) disagrees with 50 MHz / {cycles} ({expected_hz:.1f} Hz)"
                    )
            # Verify `cycles` matches one of the row's images' cycles_per_unit (or frame multiple)
            img_ranges = [
                img_specs[s]["cycles_per_unit"]
                for s in row_imgs
                if s in img_specs and img_specs[s].get("cycles_per_unit")
            ]
            if img_ranges and not any(
                lo <= cycles <= hi or (lo == 16 and cycles == 1024) for lo, hi in img_ranges
            ):
                errs.append(
                    f"firmware/protocol_catalog.json row {rno} ({label}): cycles={cycles} "
                    f"not covered by row images {row_imgs} ({img_ranges})"
                )
    return errs


def check_info(root: Path) -> list:
    """Drift errors in docs/info.md's firmware image table (empty = in step)."""
    errs = []
    info = root / "docs" / "info.md"
    if not info.is_file():
        return [f"{info}: missing"]
    text = info.read_text()
    if BEGIN not in text or END not in text or text.index(BEGIN) > text.index(END):
        return [f"{info}: firmware-images begin/end markers missing or misordered"]
    block = text[text.index(BEGIN) + len(BEGIN):text.index(END)]
    rows = {}
    for line in block.splitlines():
        m = IMAGE.match(line.strip())
        if not m:
            continue
        name = m.group(1)
        if name in rows:
            errs.append(f"table: image `{name}` listed more than once")
        rows[name] = (m.group(2), [c.strip() for c in line.strip().strip("|").split("|")], line)

    asm = {p.stem for p in (root / "firmware" / "asm").glob("*.asm")}
    build = root / "firmware" / "build"
    hexes = {p.stem for p in build.glob("*.hex")}
    reports = {p.name[: -len(".cycles.txt")] for p in build.glob("*.cycles.txt")}

    for n in sorted(asm - set(rows)):
        errs.append(f"firmware/asm/{n}.asm is committed but has no row in docs/info.md")
    for n in sorted(set(rows) - asm):
        errs.append(f"docs/info.md lists `{n}` but firmware/asm/{n}.asm does not exist")
    for n in sorted(asm):
        if n not in hexes:
            errs.append(f"firmware/build/{n}.hex missing")
        if n not in reports:
            errs.append(f"firmware/build/{n}.cycles.txt missing")
    for n in sorted((hexes | reports) - asm):
        errs.append(f"firmware/build artefact for `{n}` has no firmware/asm/{n}.asm")

    for n, (src_link, cells, line) in sorted(rows.items()):
        if Path(src_link).name != f"{n}.asm":
            errs.append(f"`{n}`: source link {src_link} does not point at {n}.asm")
        for link in LINK.findall(line):
            if link.startswith(("http://", "https://", "#")):
                continue
            if not (info.parent / link).resolve().is_file():
                errs.append(f"`{n}`: link target {link} does not exist")
        rep = build / f"{n}.cycles.txt"
        if not rep.is_file():
            continue
        words = WORDS.search(rep.read_text())
        total = re.search(r"^TOTAL-CYCLES (\d+)$", rep.read_text(), re.M)
        # cells: image, protocol, rate, words, total cycles, bench, record
        if len(cells) < 7:
            errs.append(f"`{n}`: expected 7 columns, found {len(cells)}")
            continue
        if not words or cells[3] != words.group(1):
            errs.append(f"`{n}`: Words {cells[3]} != cycle report {words and words.group(1)}")
        if not total or cells[4] != total.group(1):
            errs.append(f"`{n}`: Total cycles {cells[4]} != cycle report {total and total.group(1)}")
    return errs


def _cells(line: str) -> list:
    """A markdown table row's cells, each stripped of padding."""
    return [c.strip() for c in line.strip().removeprefix("|").removesuffix("|").split("|")]


def _plain(cell: str) -> str:
    """A cell without its code-span backticks."""
    return cell.strip("`").strip()


def _catalog_header(lines: list) -> list:
    """Line numbers of the firmware catalog's header row."""
    found = []
    for i, line in enumerate(lines):
        if not line.startswith("|"):
            continue
        cells = [_plain(c) for c in _cells(line)]
        if len(cells) >= 4 and tuple(cells[:3]) == CATALOG_HEADER and cells[3].startswith("Words"):
            found.append(i)
    return found


def _check_readme_row_spec(
    root: Path,
    at: str,
    row: str,
    listed: str,
    images: list,
    cells: list,
    cat: dict,
) -> list:
    """Compare one README protocol row's title, rate, cycles, framing, P1/P2 & oracle against catalog."""
    errs = []
    img_specs = cat.get("images", {})
    by_images = {tuple(e["images"]): e for e in cat.get("readme_catalog", []) if "images" in e}
    by_row = {str(e.get("row")): e for e in cat.get("readme_catalog", [])}
    entry = by_images.get(tuple(images)) or by_row.get(row)
    if entry is None:
        return [f"{at} catalog row {row} ({listed}): no machine-readable spec in firmware/protocol_catalog.json"]

    if list(entry.get("images", [])) != images:
        exp_imgs = ", ".join(f"`{s}.asm`" for s in entry.get("images", []))
        errs.append(
            f"{at} catalog row {row}: Firmware Image(s) {listed} != "
            f"protocol_catalog.json {exp_imgs}"
        )
        return errs

    proto_plain = _plain_all_ticks(cells[1])
    rate_plain = _plain_all_ticks(cells[4]) if len(cells) >= 5 else ""
    oracle_cell = cells[5] if len(cells) >= 6 else ""
    combined_plain = f"{proto_plain} | {rate_plain} | {_plain_all_ticks(oracle_cell)}"

    # 1. Direction check: bidirectional (tx_rx) images must not be titled as TX-only
    dirs = {img_specs[s]["direction"] for s in images if s in img_specs}
    if dirs == {"tx_rx"} and TX_ONLY_TITLE_RE.search(proto_plain) and not RX_TERMS_RE.search(proto_plain):
        errs.append(
            f"{at} catalog row {row} ({listed}): Protocol title `{proto_plain}` says TX only, "
            "but firmware image(s) transmit and receive (`tx_rx`)"
        )

    # 2. DR 0015 P1 / P2 hardware-primitive claim check against assembled firmware
    any_p1 = any(img_specs.get(s, {}).get("uses_p1_crc") for s in images)
    any_p2 = any(img_specs.get(s, {}).get("uses_p2_line") for s in images)
    if not any_p1 and P1_CLAIM_RE.search(f"{proto_plain} {rate_plain}"):
        errs.append(
            f"{at} catalog row {row} ({listed}): claims P1 / hardware-assisted CRC, "
            "but firmware computes CRC in software without stepping P1"
        )
    if not any_p2 and P2_CLAIM_RE.search(f"{proto_plain} {rate_plain}"):
        errs.append(
            f"{at} catalog row {row} ({listed}): claims P2 line coding, "
            "but firmware never writes LINE_PUT"
        )

    # 3. Required rate labels & rejection of unapproved/drifted rate figures
    req_rate_labels = [r["label"] for r in entry.get("required_rates", [])]
    allowed_rates = set(req_rate_labels) | set(entry.get("allowed_extra_rates", []))
    for req_rate in req_rate_labels:
        if req_rate not in rate_plain:
            errs.append(
                f"{at} catalog row {row} ({listed}): Nominal Rate `{rate_plain}` missing "
                f"catalog rate `{req_rate}`"
            )
    for mentioned in RATE_MENTION_RE.findall(rate_plain):
        if mentioned not in allowed_rates and not any(mentioned in ar for ar in allowed_rates):
            errs.append(
                f"{at} catalog row {row} ({listed}): Nominal Rate mentions `{mentioned}`, "
                f"not in machine-readable catalog rates {sorted(allowed_rates)}"
            )

    # 4. Required cycle-budget tokens
    for cyc_tok in entry.get("required_cycle_tokens", []):
        if not re.search(rf"(?<![0-9/]){re.escape(cyc_tok)}(?![0-9])", rate_plain):
            errs.append(
                f"{at} catalog row {row} ({listed}): Nominal Rate `{rate_plain}` missing "
                f"cycle budget `{cyc_tok}`"
            )

    # 5. Required framing tokens & forbidden drifted tokens
    for ftok in entry.get("required_framing_tokens", []):
        if ftok.lower() not in combined_plain.lower():
            errs.append(
                f"{at} catalog row {row} ({listed}): missing framing/encoding token `{ftok}` "
                "from firmware/protocol_catalog.json"
            )
    for bad_tok in entry.get("forbidden_tokens", []):
        if re.search(rf"\b{re.escape(bad_tok)}\b", combined_plain, re.I):
            errs.append(
                f"{at} catalog row {row} ({listed}): contains drifted token `{bad_tok}` "
                "contradicting firmware/protocol_catalog.json"
            )

    # 6. Independent Oracle file paths must exist
    oracle_paths = _expand_oracle_paths(oracle_cell)
    if not oracle_paths:
        errs.append(f"{at} catalog row {row} ({listed}): Independent Oracle cell names no model")
    for rel_oracle in oracle_paths:
        if not (root / rel_oracle).is_file():
            errs.append(
                f"{at} catalog row {row} ({listed}): Independent Oracle `{rel_oracle}` missing"
            )
    return errs


def check_readme(root: Path) -> list:
    """Drift errors in README.md's firmware catalog table (empty = in step)."""
    at = "README.md"
    readme = root / at
    if not readme.is_file():
        return [f"{at}: missing"]
    lines = readme.read_text().splitlines()
    headers = _catalog_header(lines)
    if not headers:
        return [f"{at}: firmware catalog table missing (no header row `| # | Protocol | "
                "Firmware Image(s) | Words ... |`)"]
    errs = []
    if len(headers) > 1:
        errs.append(f"{at}: firmware catalog table header found more than once")
    header = headers[0]
    table = iter(lines[header + 1:])
    delimiter = _cells(next(table, ""))
    if (len(delimiter) != len(_cells(lines[header]))
            or not all(re.fullmatch(r":?-+:?", cell) for cell in delimiter)):
        return errs + [f"{at}: firmware catalog table missing a valid delimiter row after its header"]

    cat_path = root / "firmware" / "protocol_catalog.json"
    cat = json.loads(cat_path.read_text(encoding="utf-8")) if cat_path.is_file() else None

    row_count = 0
    for lineno, line in enumerate(table, start=header + 3):
        if "|" not in line:
            break
        cells = _cells(line)
        row = cells[0]
        if not row.isdecimal():
            errs.append(f"{at} line {lineno}: expected a numbered firmware catalog row")
            continue
        row_count += 1
        if len(cells) < 4:
            errs.append(f"{at} catalog row {row}: expected at least 4 columns, found {len(cells)}")
            continue
        try:
            names = next(csv.reader([cells[2]], quotechar="`", skipinitialspace=True, strict=True))
        except csv.Error:
            errs.append(f"{at} catalog row {row}: invalid comma-separated Firmware Image(s) list: {cells[2]}")
            continue
        names = [name.strip() for name in names]
        shorthand = [n for n in names if not PLAIN_ASM.fullmatch(n)]
        if shorthand:
            errs.append(f"{at} catalog row {row}: Firmware Image(s) names "
                        + ", ".join(f"`{n}`" for n in shorthand)
                        + ", which is not a plain `<stem>.asm` basename (one committed image per name)")
            continue
        images = list(dict.fromkeys(n[:-len(".asm")] for n in names))
        if not images:
            errs.append(f"{at} catalog row {row}: no `.asm` image named in the Firmware Image(s) cell")
            continue
        listed = ", ".join(f"`{s}.asm`" for s in images)
        counts = {}
        unreadable = []
        for stem in images:
            rel = f"firmware/build/{stem}.cycles.txt"
            rep = root / rel
            words = WORDS.search(rep.read_text()) if rep.is_file() else None
            if words:
                counts[stem] = int(words.group(1))
            else:
                unreadable.append(f"{rel} missing" if not rep.is_file() else f"{rel} has no `WORDS n` header")
        if unreadable:
            errs.append(f"{at} catalog row {row} ({listed}): unreadable cycle report: "
                        + "; ".join(unreadable))
            continue
        lo, hi = min(counts.values()), max(counts.values())
        expected = str(lo) if lo == hi else f"{lo}{RANGE_DASH}{hi}"
        if _plain(cells[3]) != expected:
            detail = "" if len(counts) == 1 else " (" + ", ".join(f"{s} {c}" for s, c in counts.items()) + ")"
            errs.append(f"{at} catalog row {row} ({listed}): Words `{_plain(cells[3])}` != committed "
                        f"reports `{expected}`{detail}")
        if cat is not None and len(cells) >= 6:
            errs.extend(_check_readme_row_spec(root, at, row, listed, images, cells, cat))
    if not row_count:
        errs.append(f"{at}: firmware catalog table has no data rows")
    return errs


def _load_pending_coverage_images(root: Path) -> tuple[dict[str, str], list[str]]:
    """Read PENDING_COVERAGE_IMAGES from scripts/run_silicon_assurance.py via AST."""
    rsa_path = root / "scripts" / "run_silicon_assurance.py"
    if not rsa_path.is_file():
        return {}, ["scripts/run_silicon_assurance.py: missing (holds PENDING_COVERAGE_IMAGES)"]
    tree = ast.parse(rsa_path.read_text(encoding="utf-8"), filename=str(rsa_path))
    for node in tree.body:
        val_node = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "PENDING_COVERAGE_IMAGES":
                val_node = node.value
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "PENDING_COVERAGE_IMAGES":
                    val_node = node.value
        if val_node is not None:
            raw = ast.literal_eval(val_node)
            if not isinstance(raw, dict):
                return {}, ["scripts/run_silicon_assurance.py: PENDING_COVERAGE_IMAGES must be a dict"]
            errs = []
            out: dict[str, str] = {}
            for k, v in raw.items():
                if not isinstance(k, str) or not k or not isinstance(v, str) or not v.strip():
                    errs.append(
                        f"scripts/run_silicon_assurance.py: invalid PENDING_COVERAGE_IMAGES entry {k!r}: {v!r}"
                    )
                else:
                    out[k] = v.strip()
            return out, errs
    return {}, []


def _multi_engine_covered_stems(multi: dict, hex_sha_by_stem: dict[str, str]) -> set[str]:
    """Return top-level firmware/build/*.hex stems bound by SHA-256 in multi_engine_sdf demos."""
    stems_by_sha: dict[str, set[str]] = {}
    for stem, sha in hex_sha_by_stem.items():
        stems_by_sha.setdefault(sha, set()).add(stem)

    covered: set[str] = set()
    for demo in multi.get("demos") or []:
        if not isinstance(demo, dict):
            continue
        loaded_banks = demo.get("loaded_banks")
        bank_iter = loaded_banks.values() if isinstance(loaded_banks, dict) else (loaded_banks or [])
        for bank in bank_iter:
            if not isinstance(bank, dict):
                continue
            bsha = bank.get("sha256") or bank.get("hex_sha256")
            if not isinstance(bsha, str) or bsha not in stems_by_sha:
                continue
            named_stems = {
                Path(bank[key]).stem
                for key in ("image", "hex_file")
                if isinstance(bank.get(key), str)
            } & set(hex_sha_by_stem)
            if named_stems:
                for stem in named_stems:
                    if hex_sha_by_stem[stem] == bsha:
                        covered.add(stem)
            else:
                covered |= stems_by_sha[bsha]
    return covered


def check_assurance_counts(root: Path) -> list:
    """Check published Track 1 image and run counts against the recorded evidence."""
    summary = root / "docs" / "data" / "silicon_assurance_summary.json"
    if not summary.is_file():
        return [f"{summary.relative_to(root)}: missing"]
    tracks = json.loads(summary.read_text(encoding="utf-8"))["tracks"]
    t1 = tracks["track1_post_pnr_sdf_protocols"]
    multi = t1["multi_engine_sdf"]

    build_dir = root / "firmware" / "build"
    hex_files = sorted(build_dir.glob("*.hex"))
    hex_sha_by_stem = {
        p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in hex_files
    }
    disk_stems = set(hex_sha_by_stem)
    committed = len(hex_files)
    cycle_reports = len(list(build_dir.rglob("*.cycles.txt")))

    images = t1["firmware_image_count"]
    fw_entries = t1.get("firmware_images")
    errs = []
    single_stems: set[str] = set()
    if isinstance(fw_entries, list):
        for entry in fw_entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("image"), str):
                continue
            stem = entry["image"]
            single_stems.add(stem)
            rec_sha = entry.get("hex_sha256")
            if stem in hex_sha_by_stem and isinstance(rec_sha, str) and rec_sha != hex_sha_by_stem[stem]:
                errs.append(
                    f"silicon_assurance_summary.json `{stem}` hex_sha256 {rec_sha[:12]} "
                    f"!= firmware/build/{stem}.hex {hex_sha_by_stem[stem][:12]}"
                )
        if len(single_stems) != images:
            errs.append(
                f"silicon_assurance_summary.json firmware_image_count={images} "
                f"!= {len(single_stems)} firmware_images entries"
            )

    multi_stems = _multi_engine_covered_stems(multi, hex_sha_by_stem)
    pending_map, pending_errs = _load_pending_coverage_images(root)
    errs.extend(pending_errs)
    pending_stems = set(pending_map)
    covered_stems = single_stems | multi_stems

    if not single_stems:
        errs.append("silicon_assurance_summary.json has no usable firmware_images entries")
    overlap = sorted(single_stems & multi_stems)
    if overlap:
        errs.append(
            "silicon_assurance_summary.json double-counts image(s) across single-engine "
            "and multi-engine legs: " + ", ".join(overlap)
        )
    unaccounted = sorted(disk_stems - (covered_stems | pending_stems))
    if unaccounted:
        errs.append(
            f"silicon_assurance_summary.json covers {images} images "
            f"(+ {len(multi_stems)} multi-engine, {len(pending_stems)} pending), "
            f"firmware/build has {committed} `.hex` files "
            f"(unaccounted: {', '.join(unaccounted)})"
        )
    missing_single = sorted(single_stems - disk_stems)
    if missing_single:
        errs.append(
            "silicon_assurance_summary.json lists missing firmware/build/*.hex: "
            + ", ".join(missing_single)
        )
    missing_pending = sorted(pending_stems - disk_stems)
    if missing_pending:
        errs.append(
            "PENDING_COVERAGE_IMAGES lists missing firmware/build/*.hex: "
            + ", ".join(missing_pending)
        )
    stale_pending = sorted(covered_stems & pending_stems)
    if stale_pending:
        errs.append(
            "PENDING_COVERAGE_IMAGES still lists covered image(s): "
            + ", ".join(stale_pending)
        )

    sdf = t1["total_sdf_corner_runs"]
    rtl = t1["total_rtl_reference_runs"]
    all_sdf = sdf + multi["total_sdf_corner_runs"]
    all_rtl = rtl + multi["total_rtl_reference_runs"]

    # (file, pattern with one group per count, expected values)
    audit = "docs/silicon-assurance-audit.md"
    runner = "scripts/run_silicon_assurance.py"
    claims = [
        (
            runner,
            r"(\d+) single-engine\s+images x 3 SDF corners = (\d+) post-PnR SDF GLS runs"
            r" \+ (\d+) 4-state RTL\s+runs = (\d+) single-engine runs",
            [images, sdf, rtl, sdf + rtl],
        ),
        (runner, r"plus (\d+) multi-engine workloads", [multi["total_rtl_reference_runs"]]),
        (
            runner,
            r"= (\d+)\s+multi-engine SDF GLS runs \+ (\d+) RTL runs",
            [multi["total_sdf_corner_runs"], multi["total_rtl_reference_runs"]],
        ),
        (
            "docs/submission/verification.md",
            r"`(\d+)/(\d+)` Track 1 runs PASS: `(\d+)`\s+SDF corner runs and `(\d+)` 4-state RTL",
            [all_sdf + all_rtl, all_sdf + all_rtl, all_sdf, all_rtl],
        ),
        (audit, r"all `?(\d+)`? firmware images", [images]),
        (audit, r"all `(\d+)` `firmware/build/\*\.hex` images", [images]),
        (audit, r"`(\d+)/(\d+)` total `\.hex`", [sdf, sdf]),
        (audit, r"`\+ (\d+)/(\d+)` 4-state RTL runs", [all_rtl, all_rtl]),
        (audit, r"4-state RTL runs = \*\*`(\d+)/(\d+)` PASS", [all_sdf + all_rtl] * 2),
        (audit, r"Single-Engine Full-Inventory Matrix \(`(\d+)` 4-state runs\)", [sdf + rtl]),
        (audit, r"\(`(\d+)` `\.hex` images", [images]),
        (audit, r"`(\d{2,}) × 3 = (\d+)` post-PnR SDF runs \+ `(\d+)` RTL runs", [images, sdf, rtl]),
        (audit, r"across all `(\d+)` SDF runs", [all_sdf]),
        (audit, r"for all `(\d+)` single-engine images", [images]),
        (audit, r"\((\d+) single-engine \+", [images]),
        ("README.md", r"`\+ (\d+)` `\.cycles\.txt` reports", [cycle_reports]),
        ("README.md", r"committed\s+suite\s+to\s+`(\d+)`\s+images", [committed]),
    ]
    for rel, pattern, expected in claims:
        path = root / rel
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        found = [[int(g) for g in m.groups()] for m in re.finditer(pattern, text)]
        if not found:
            errs.append(f"{rel}: count claim /{pattern}/ not found")
        for got in found:
            if got != expected:
                errs.append(f"{rel}: count claim /{pattern}/ says {got}, data says {expected}")
    return errs


def check(root: Path) -> list:
    """Return a list of human-readable drift errors (empty = in step)."""
    return (
        check_info(root)
        + check_protocol_catalog(root)
        + check_readme(root)
        + check_assurance_counts(root)
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args(argv)
    errs = check(args.root)
    for e in errs:
        print(f"check_datasheet: {e}", file=sys.stderr)
    print(f"check_datasheet: {len(errs)} drift error(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
