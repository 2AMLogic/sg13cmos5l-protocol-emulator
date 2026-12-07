#!/usr/bin/env python3
"""Simulator-free tests for `firmware_artifacts.py` (issue #115).

Stdlib only (no pytest): `python3 verification/test_firmware_artifacts.py`,
run by `npm run lint`; exit 0 = all pass. Covers parser edge cases and that every
committed UART/roundtrip/SPI/I2C artifact parses to the same values via the
shared readers and via each bench's own wrapper (per-mode selection).
"""

import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import firmware_artifacts as fa  # noqa: E402

BUILD = REPO / "firmware" / "build"
SPI_MODES = (0, 1, 2, 3)
I2C_STEMS = ("i2c_std", "i2c_fast")
FAILURES = []


def check(name, fn):
    try:
        fn()
    except AssertionError as err:
        FAILURES.append(name)
        print(f"FAIL {name}: {err}")
    else:
        print(f"ok   {name}")


def expect_raises(exc, pattern, fn):
    try:
        fn()
    except exc as err:
        assert re.search(pattern, str(err)), f"{err!r} does not match {pattern!r}"
        return
    raise AssertionError(f"expected {exc.__name__} matching {pattern!r}")


def _write(text):
    d = Path(tempfile.mkdtemp())
    p = d / "x.hex"
    p.write_text(text, encoding="utf-8")
    return p


def test_hex_blank_and_whitespace_lines():
    p = _write("\n  1a2B \n\n\t0000\r\n   \nffff\n")
    assert fa.parse_hex_image(p) == [0x1A2B, 0, 0xFFFF]


def test_hex_malformed_names_file_and_line():
    p = _write("1234\nzzzz\n")
    expect_raises(ValueError, r"x\.hex:2.*zzzz", lambda: fa.parse_hex_image(p))


def test_hex_empty_rejected():
    for text in ("", "\n  \n\t\n"):
        p = _write(text)
        expect_raises(AssertionError, "empty", lambda: fa.parse_hex_image(p))


REPORT = """\
; header noise
CYCLES name=a start=0 end=3 cycles=4 branches=false
CYCLES name=b start=4 end=9 cycles=12 branches=true
  CYCLES name=indented start=1 end=2 cycles=3 branches=true
CYCLES name=bad start=x end=2 cycles=3 branches=true
CYCLES name=trail start=1 end=2 cycles=3 branches=true extra
CYCLES name=a start=10 end=11 cycles=2 branches=true
TOTAL-CYCLES 18
"""


def test_sections_fields_tokens_and_ignored_lines():
    s = fa.parse_cycle_sections(REPORT)
    assert set(s) == {"a", "b"}
    assert s["b"] == (4, 9, 12, "true")
    assert isinstance(s["b"][3], str)


def test_sections_duplicate_last_wins():
    assert fa.parse_cycle_sections(REPORT)["a"] == (10, 11, 2, "true")


def test_sections_empty():
    assert fa.parse_cycle_sections("") == {}


def test_total_cycles():
    assert fa.total_cycles(REPORT) == 18


def test_total_cycles_missing_is_assertion():
    expect_raises(
        AssertionError,
        "TOTAL-CYCLES",
        lambda: fa.total_cycles("CYCLES name=a start=0 end=1 cycles=2 branches=false\n"),
    )
    expect_raises(
        AssertionError,
        "",
        lambda: fa.total_cycles("  TOTAL-CYCLES 5\nTOTAL-CYCLES x\n"),
    )


def test_bit_period_header():
    assert fa.bit_period_header("; BIT-PERIOD-CYCLES 434\n; noise\n") == 434
    assert fa.bit_period_header("; BIT-PERIOD-CYCLES 50") == 50
    assert fa.bit_period_header("") is None
    assert fa.bit_period_header("; no header here\n") is None


def test_bit_period_header_is_anchored():
    """Indented, non-numeric, padded or trailing text is not the header; a
    repeated header keeps the first (the `re.search` the benches relied on)."""
    for text in (
        "  ; BIT-PERIOD-CYCLES 5\n",
        "; BIT-PERIOD-CYCLES x\n",
        "; BIT-PERIOD-CYCLES 5 extra\n",
        "; BIT-PERIOD-CYCLES  5\n",
        "X; BIT-PERIOD-CYCLES 5\n",
    ):
        assert fa.bit_period_header(text) is None, text
    assert fa.bit_period_header("; BIT-PERIOD-CYCLES 50\n; BIT-PERIOD-CYCLES 434\n") == 50


def test_committed_asm_headers_parse():
    """Every committed `.asm`: a header line yields a positive period, no
    header line yields None (`uart_tx.asm` predates the header)."""
    seen = set()
    for src in sorted((REPO / "firmware" / "asm").glob("*.asm")):
        text = src.read_text(encoding="utf-8")
        period = fa.bit_period_header(text)
        carries = any(line.startswith("; BIT-PERIOD-CYCLES") for line in text.splitlines())
        if carries:
            assert isinstance(period, int) and period > 0, src.name
            seen.add(src.name)
        else:
            assert period is None, src.name
    assert "uart_tx.asm" not in seen, "uart_tx.asm predates the header"
    assert {"uart_rx.asm", "modbus_rtu.asm"} <= seen


def _committed_pairs():
    return sorted(BUILD.glob("*.cycles.txt"))


def _check_committed_report(report):
    text = report.read_text(encoding="utf-8")
    sections = fa.parse_cycle_sections(text)
    for start, end, cycles, branches in sections.values():
        assert branches in ("true", "false")
        assert 0 <= start <= end and cycles > 0
    assert fa.total_cycles(text) > 0
    hexfile = report.with_name(report.name.replace(".cycles.txt", ".hex"))
    assert len(fa.parse_hex_image(hexfile)) == int(
        re.search(r"^WORDS (\d+)$", text, re.M).group(1)
    )


def test_committed_reports_parse():
    reports = _committed_pairs()
    assert reports, "no committed *.cycles.txt reports found"
    for report in reports:
        _check_committed_report(report)


def test_per_mode_selection_uses_each_modes_own_files():
    sys.path.insert(0, str(HERE))
    # Import the bench modules only for their pure wrappers (needs cocotb
    # importable; skip otherwise).
    try:
        import cocotb  # noqa: F401
    except ImportError:
        print("skip test_per_mode_selection_uses_each_modes_own_files: cocotb not importable")
        return
    import test_firmware_spi as spi
    import test_firmware_i2c as i2c
    import test_firmware_uart as uart
    import test_firmware_roundtrip as rt

    for m in SPI_MODES:
        text = (BUILD / f"spi_mode{m}.cycles.txt").read_text(encoding="utf-8")
        assert spi.committed_total_cycles(m) == fa.total_cycles(text)
        assert spi.parse_cycle_sections(m) == fa.parse_cycle_sections(text)
        assert spi.load_hex(m) == fa.parse_hex_image(BUILD / f"spi_mode{m}.hex")
    for mode in i2c.MODES:
        text = (REPO / mode.cycles).read_text(encoding="utf-8")
        assert i2c.parse_cycle_sections(mode) == fa.parse_cycle_sections(text)
        assert i2c.committed_total_cycles(mode) == fa.total_cycles(text)
        assert i2c.load_committed_image(mode) == fa.parse_hex_image(REPO / mode.hex)

    text = (BUILD / "uart_tx.cycles.txt").read_text(encoding="utf-8")
    assert uart.parse_cycle_sections() == fa.parse_cycle_sections(text)
    assert uart.committed_total_cycles() == fa.total_cycles(text)
    assert uart.load_committed_image() == fa.parse_hex_image(BUILD / "uart_tx.hex")

    text = (BUILD / "demo_roundtrip.cycles.txt").read_text(encoding="utf-8")
    shared = fa.parse_cycle_sections(text)
    local = rt.parse_cycle_sections()
    assert local == {k: v[:3] for k, v in shared.items()}
    assert all(len(v) == 3 for v in local.values())
    start, end, cycles = local["banner"]
    assert rt.load_committed_image() == fa.parse_hex_image(
        BUILD / "demo_roundtrip.hex"
    )


for name, fn in sorted(globals().items()):
    if name.startswith("test_"):
        check(name, fn)
if FAILURES:
    print(f"{len(FAILURES)} FAILED")
    sys.exit(1)
print("all passed")
