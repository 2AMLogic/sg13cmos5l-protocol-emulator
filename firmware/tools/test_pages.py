#!/usr/bin/env python3
"""Tests of the page linker, run on the reference model (no simulator)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "firmware/tools"), str(ROOT / "verification")]
import asm  # noqa: E402
import pages  # noqa: E402
from reference_models import isa  # noqa: E402

GO = "LDI R0, page({0})\nWCTL PM_PAGE, R0\nLDI R0, at({0}.{1})\nWCTL RUN, R0\n"


def fails(p, text):
    try:
        pages.link(p)
    except (asm.AsmError, ValueError) as e:
        assert text in str(e), e
        return
    raise AssertionError(f"accepted, expected {text!r}")


def test_a_program_visits_four_pages_and_returns():
    src = [("a", "JMP go\nback: OUT UO_OUT, R1\nHALT\ngo: LDI R1, 1\n" + GO.format("b", "in")),
           ("b", "HALT\nin: ADD R1, R1\n" + GO.format("c", "in")),
           ("c", "NOP\nNOP\nHALT\nin: ADD R1, R1\n" + GO.format("d", "in")),
           ("d", "in: ADD R1, R1\n" + GO.format("a", "back"))]
    words, programs = pages.link(src)
    assert len(words) == 3 * 256 + len(programs["d"].words)
    rows, m = isa.run(words, lambda e: (0, 0), 200)
    assert m.halted and m.uo == 8 and m.ext.fetch_page[0] == 0


def test_a_single_page_is_what_the_assembler_makes():
    text = "LDI R0, 3\nHALT\n"
    assert pages.link([("x", text)])[0] == asm.assemble_text(text).words


def test_mistakes_are_refused():
    fails([("a", "LDI R0, page(b)\n")], "no page named")
    fails([("a", "LDI R0, at(a.nope)\n")], "has no label")
    fails([("a", "x: LDI R0, page(a.x)\n")], "write page")
    fails([("a", "NOP\n"), ("a", "NOP\n")], "different names")
    fails([(f"p{i}", "NOP\n") for i in range(5)], "one to four")
    fails([("a", "NOP\n" * 257)], "256")


def test_named_numbers_and_data_words():
    words, programs = pages.link([("a", ".equ BASE 0x10\nLDI R0, BASE+3 ; BASE stays here\nLDI R1, page(b, 2)\nHALT\n"),
                                  ("b", "LDI R2, BASE\nHALT\n.word 0xBEEF\n.word 7\n")])
    assert words[:3] == asm.assemble_text("LDI R0, 19\nLDI R1, 18\nHALT\n").words
    assert words[256:] == [*asm.assemble_text("LDI R2, 16\nHALT\n").words, 0xBEEF, 7]
    fails([("a", ".equ X 1\n"), ("b", ".equ X 2\n")], "defined twice")
    fails([("a", ".equ X y\n")], "bad number")
    fails([("a", ".word 65536\n")], "usage")
    fails([("a", "LDI R0, page(a, 4)\n")], "")
    fails([("a", "x: LDI R0, at(a.x, 1)\n")], "write page")


def test_global_constant_cannot_shadow_a_page_label():
    main = ("main", "JMP done\nLDI R0, 99\ndone: OUT UO_OUT, R0\nHALT\n")
    assert pages.link([main])[0][0] == 0xC002
    other = ("other", ".equ done 1\nHALT\n")
    for pair in ([main, other], [other, main]):
        fails(pair, "main: label 'done' is also a global constant")


def test_cli_prints_each_pages_timing_warnings():
    import contextlib
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        first, second, out = (Path(tmp) / n for n in ("a.asm", "b.asm", "out.hex"))
        first.write_text("IN R0, UI_IN\nLDI R1, 1\nAND R0, R1\nx: BZ x\n")
        second.write_text("; page two\nIN R0, UI_IN\nLDI R1, 1\nAND R0, R1\ny: BNZ y\n")
        for extra in ([], ["--check"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                assert pages.main([str(out), str(first), str(second), *extra]) == 0
            assert f"warning: {first}: line 4: BZ" in err.getvalue()
            assert f"warning: {second}: line 5: BNZ" in err.getvalue()


def test_global_constant_cannot_retarget_a_control_register():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        first, second, out = (Path(tmp) / n for n in ("a.asm", "b.asm", "out.hex"))
        first.write_text("WCTL RUN, R0\n")
        for name in ("RUN", "run"):
            second.write_text(f".equ {name} 2\nHALT\n")
            for extra in ([], ["--check"]):
                assert pages.main([str(out), str(first), str(second), *extra]) == 1
            assert not out.exists()
        fails([("a", ".equ Buf_Rhi 2\n")], "control register name")


def test_comments_are_left_alone():
    assert pages.link([("a", "HALT ; see page(zz)\n")])[0] == [0xF000]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("pass", name)
