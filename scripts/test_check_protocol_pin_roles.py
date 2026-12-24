#!/usr/bin/env python3
"""Self-test for `scripts/check_protocol_pin_roles.py`.

The checker is the only mechanical link between the pin-role table in
`spec/decision-records/0010-protocol-pin-roles.md` and the places the
repository encodes pin assignments. A checker that silently stops noticing a
moved pin is worse than none, so every class of drift gets an executable case
that edits the REAL assignment site (an `LDI` immediate in an assembly file, a
bench constant, a generator string literal, a port connection in the top
level, an `info.yaml` key) -- not a comment.

Method (the same shape as `scripts/test_check_ratification_gate.py`): copy the
files the shipped table inventories into a throwaway tree, apply one mutation,
run the REAL shipped script as a subprocess against it via `--repo-root`, and
assert on the exit code and the diagnostic. Nothing is monkeypatched.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 scripts/test_check_protocol_pin_roles.py
Exit codes: 0 all cases behave as specified, 1 at least one did not.
"""

from __future__ import annotations

import ast
import functools
import importlib.util
import inspect
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CHECKER = SCRIPT_DIR / "check_protocol_pin_roles.py"
REPO_ROOT = SCRIPT_DIR.parent
RECORD = "spec/decision-records/0010-protocol-pin-roles.md"
FENCE = re.compile(r"(^```json pin-roles[ \t]*\n)(.*?)(^```[ \t]*$)", re.M | re.S)

_results: list[tuple[str, bool, str]] = []


def real_table() -> dict:
    text = (REPO_ROOT / RECORD).read_text(encoding="utf-8")
    return json.loads(FENCE.search(text).group(2))


@functools.lru_cache(maxsize=1)
def fixture_files() -> tuple[str, ...]:
    """The record plus every file the shipped table inventories, sorted. The
    table is constant for one run, so every `Fixture` copies the same list."""
    return tuple(sorted({RECORD} | {e["file"] for e in real_table()["inventory"]}))


def load_checker():
    """The shipped checker as a module object, imported by path because
    `python3 -I` does not put `scripts/` on `sys.path`; importing runs no check."""
    spec = importlib.util.spec_from_file_location("check_protocol_pin_roles", CHECKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fixture:
    """A throwaway tree holding exactly the inventoried files plus the record."""

    def __init__(self):
        self._tmp: tempfile.TemporaryDirectory | None = None
        self._root: Path | None = None
        self._dirty: set[str] = set()

    @property
    def root(self) -> Path:
        if self._root is None:
            self._tmp = tempfile.TemporaryDirectory()
            self._root = Path(self._tmp.name)
            for rel in fixture_files():
                dst = self._root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO_ROOT / rel, dst)
        return self._root

    def path(self, rel: str) -> Path:
        return self.root / rel

    def mutate(self, rel: str, old: str, new: str, count: int = 1) -> None:
        """Replace `old` with `new` in a fixture file; `old` MUST exist (so a
        refactor of the real source cannot turn a case into a no-op)."""
        p = self.path(rel)
        text = p.read_text(encoding="utf-8")
        assert old in text, f"mutation anchor {old!r} not found in {rel}"
        p.write_text(text.replace(old, new, count), encoding="utf-8")
        self._dirty.add(rel)

    def mutate_table(self, fn) -> None:
        p = self.path(RECORD)
        text = p.read_text(encoding="utf-8")
        table = json.loads(FENCE.search(text).group(2))
        fn(table)
        p.write_text(
            FENCE.sub(lambda m: m.group(1) + json.dumps(table, indent=1) + "\n" + m.group(3), text, count=1),
            encoding="utf-8",
        )
        self._dirty.add(RECORD)

    def reset(self) -> None:
        """Restore files modified via `mutate` / `mutate_table` back to the
        committed copy so one fixture can run independent mutations."""
        for rel in self._dirty:
            shutil.copy2(REPO_ROOT / rel, self._root / rel)
        self._dirty.clear()

    def run(self, *extra: str) -> tuple[int, str]:
        proc = subprocess.run(
            [sys.executable, "-I", str(CHECKER), "--repo-root", str(self.root), *extra],
            capture_output=True, text=True, check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def __enter__(self) -> Fixture:
        return self

    def __exit__(self, *_exc) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()


def pin(table: dict, label: str) -> dict:
    return next(p for p in table["pins"] if p["pin"] == label)


def case(name: str):
    def deco(fn):
        def runner():
            with Fixture() as fx:
                try:
                    fn(fx)
                    _results.append((name, True, ""))
                except AssertionError as exc:
                    _results.append((name, False, str(exc)))
        runner.case_name = name
        CASES.append(runner)
        return runner
    return deco


CASES: list = []


def expect_fail(fx: Fixture, needle: str, layer: str | None = None, *extra: str) -> str:
    code, out = fx.run(*extra)
    assert code == 1, f"expected exit 1, got {code}:\n{out}"
    assert needle in out, f"diagnostic {needle!r} missing from:\n{out}"
    if layer:
        assert f"[{layer}] FAIL" in out, f"layer {layer} did not fail:\n{out}"
    return out


def concrete_mutation_case(
    name: str, rel: str, old: str, new: str, needle: str,
    layer: str = "concrete-firmware-bench", count: int = 1,
) -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        fx.mutate(rel, old, new, count)
        expect_fail(fx, needle, layer)


def table_mutation_case(name: str, fn, needle: str, layer: str = "schema") -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        fx.mutate_table(fn)
        expect_fail(fx, needle, layer)


def table_move_case(
    name: str, phase: str, old_pin: str, new_pin: str, role: str, needle: str,
    *, pin_mode: tuple[str, str] | None = None, rationale: str | None = None,
) -> None:
    def mv(t: dict) -> None:
        pin(t, old_pin)["protocol_roles"][phase] = "unused"
        pin(t, new_pin)["protocol_roles"][phase] = role
        if rationale is not None:
            pin(t, new_pin)["shared_pin_rationale"] = rationale
        if pin_mode is not None:
            t["pin_modes"][phase][pin_mode[0]] = pin_mode[1]
    table_mutation_case(name, mv, needle, layer="concrete-firmware-bench")


def unwired_mutation_case(name: str, rel: str, old: str, new: str, reg: str) -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        fx.mutate(rel, old, new)
        out = expect_fail(fx, Path(rel).name, None, "--require-implemented")
        assert reg in out, out


def operand_spelling_case(name: str, rel: str, old: str, new: str) -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        clean_sites = clean_concrete_sites()
        fx.mutate(rel, old, new)
        code, out = fx.run("--require-implemented")
        assert code == 0, out
        assert concrete_sites(out) == clean_sites, out


def expect_ordered(fx: Fixture, *needles: str) -> None:
    """The run fails with every `needle` among the concrete layer's
    diagnostics, in this order."""
    code, out = fx.run()
    assert code == 1, f"expected exit 1, got {code}:\n{out}"
    assert "[concrete-firmware-bench] FAIL" in out, f"layer concrete-firmware-bench did not fail:\n{out}"
    at = [out.find(f"ERROR: {n}") for n in needles]
    missing = [n for n, i in zip(needles, at) if i < 0]
    assert not missing, f"diagnostic(s) {missing} missing from:\n{out}"
    assert at == sorted(at), f"diagnostics out of order {list(zip(needles, at))} in:\n{out}"


def expect_vocabulary_errors(fx: Fixture, phases: list[str]) -> None:
    code, out = fx.run()
    assert code == 1, f"expected exit 1, got {code}:\n{out}"
    assert "[schema] FAIL" in out, out
    reported = re.findall(
        r"ERROR: table\.phases\.(\w+): roles .*supported vocabulary\b", out
    )
    assert reported == phases, (
        f"expected vocabulary errors for {phases}, got {reported}:\n{out}"
    )


# ---------------------------------------------------------------- baseline
# Issue #135 (DR 0012): the committed top level now derives uio_oe from the
# core's UIO_OD / UIO_DIR control registers, and the committed I2C programs
# set the table's open-drain mask with `WCTL UIO_OD`. So the committed tree
# is implementation-COMPLETE, and the cases that used to start from
# `assign uio_oe = 8'h00;` first put that synthesis-time shape back.
TOP = "src/tt_um_2amlogic_protocol_emulator.v"
RUNTIME_OE = "assign uio_oe  = (uio_od & ~core_uio_out) | (~uio_od & uio_dir);"
# DR 0020 (issue #244): the pad data of an open-drain pin is tied to 0.
PAD_DATA = "assign uio_out = core_uio_out & ~uio_od;"


@case("committed tree: consistency passes, runtime pin mode is complete")
def _(fx):
    code, out = fx.run()
    assert code == 0, out
    for layer in ("schema", "metadata-capability", "concrete-firmware-bench"):
        assert f"[{layer}] PASS" in out, out
    assert "[implementation] COMPLETE" in out, out
    # DR 0012: the UART RX bench-debug writes (issue #154) enable no pin,
    # because those programs write no pin-mode register.
    assert "uart_rx program(s) write bench-debug values" not in out, out
    code, out = fx.run("--require-implemented")
    assert code == 0 and "--require-implemented: PASS" in out, out


@case("synthesis-time uio_oe = 0: consistency passes, implementation incomplete")
def _(fx):
    # Issue #155 / #907: SPI, I2C, SWD, PS/2, 1-Wire, DALI, and I2S RX sit on
    # uio[0..7], whose electrical role is set per firmware image (`runtime`).
    # No synthesis-time uio_oe can serve them.
    fx.mutate(TOP, RUNTIME_OE, "assign uio_oe = 8'h00;")
    code, out = fx.run()
    assert code == 0, out
    assert "[implementation] INCOMPLETE: 8" in out, out
    for bit in range(8):
        assert f"uio[{bit}] runtime: its electrical role is set per firmware image" in out, out
    # no pin is a fixed open-drain pin any more, so the UART RX debug
    # writes are no hazard under this shape and uio_out's reset is moot
    assert "uart_rx program(s) write bench-debug values" not in out, out
    assert "port_uio_out resets" not in out, out


concrete_mutation_case(
    "runtime pin mode: a top-level uio_oe that is not DR 0012's rule fails",
    TOP,
    RUNTIME_OE,
    # open-drain no longer wins over push-pull
    "assign uio_oe = (uio_od & ~core_uio_out) | uio_dir;",
    "is not DR 0012's pin-mode rule",
)


@case("DR 0020: the pre-#244 wiring (uio_oe from the pad data) is refused by name")
def _(fx):
    # The old top: the core's register straight onto the pads and the
    # open-drain enable derived from it. Under routed delays the pad saw
    # oe=1 with out=1 for about 100 ps on every release.
    fx.mutate(TOP, ".port_uio_out (eng0_core_uio_out),", ".port_uio_out (uio_out),")
    fx.mutate(TOP, PAD_DATA + "\n", "")
    fx.mutate(TOP, RUNTIME_OE, "assign uio_oe = (uio_od & ~uio_out) | (~uio_od & uio_dir);")
    expect_fail(fx, "is the pre-DR-0020 wiring", "concrete-firmware-bench")


concrete_mutation_case(
    "DR 0020: pad data that is not masked by ~uio_od fails",
    # uio_oe is right but an open-drain pin's pad data still follows the
    # register, so the release race of issue #244 is back.
    TOP,
    PAD_DATA,
    "assign uio_out = core_uio_out;",
    "the top must have `assign uio_out = core_uio_out & ~uio_od;`",
    layer="metadata-capability",
)

concrete_mutation_case(
    "DR 0020: pad data masked on only some pins fails",
    TOP,
    PAD_DATA,
    "assign uio_out = core_uio_out & ~(uio_od & 8'h0C);",
    "the top must have `assign uio_out = core_uio_out & ~uio_od;`",
    layer="metadata-capability",
)


# Issue #137 (DR 0013 layer 1): outside the run phase uo_out shows the load
# CRC, so the core's port reaches uo_out through a mux. The check accepts
# exactly one shape of it -- the run-phase arm is the core's port, whole.
UO_MUX_HEAD = "assign uo_out = run_phase ? core_uo_out :"


@case("load CRC readout: the committed run_phase mux on uo_out is accepted")
def _(fx):
    assert UO_MUX_HEAD in fx.path(TOP).read_text(encoding="utf-8"), (
        "fixture premise: the committed top has the readout mux")
    code, out = fx.run()
    assert code == 0 and "[metadata-capability] PASS" in out, out


@case("load CRC readout: a direct core-to-uo_out connection fails while the table declares CRC_READOUT")
def _(fx):
    # no special case for the readout: the table says uo_out is read out in load
    fx.mutate(TOP, ".port_uo_out  (eng0_core_uo_out),", ".port_uo_out  (uo_out),")
    fx.mutate(TOP, UO_MUX_HEAD, "wire [7:0] unused_readout = run_phase ? core_uo_out :")
    expect_fail(fx, "the table gives uo_out the CRC_READOUT load role", "metadata-capability")


@case("load CRC readout: a direct connection is accepted when the table has no readout roles")
def _(fx):
    fx.mutate(TOP, ".port_uo_out  (eng0_core_uo_out),", ".port_uo_out  (uo_out),")
    fx.mutate(TOP, UO_MUX_HEAD, "wire [7:0] unused_readout = run_phase ? core_uo_out :")

    def drop(t):
        for k in ("ui_in[1]",) + tuple(f"uo_out[{b}]" for b in range(8)):
            pin(t, k)["load_role"] = "none"
    fx.mutate_table(drop)
    code, out = fx.run()
    assert code == 0 and "[metadata-capability] PASS" in out, out


concrete_mutation_case(
    "load CRC readout: a byte select on a pin other than the table's CRC_BYTE_SEL fails",
    TOP,
    "ui_in[1]  ? pm_crc[15:8] :",
    "ui_in[2]  ? pm_crc[15:8] :",
    "the table gives uo_out the CRC_READOUT load role",
    layer="metadata-capability",
)

table_mutation_case(
    "load CRC readout: CRC_READOUT on a partial uo_out bus fails the schema",
    lambda t: pin(t, "uo_out[7]").update(load_role="none"),
    "CRC_READOUT placed on",
)

table_mutation_case(
    "load CRC readout: CRC_BYTE_SEL without the readout fails the schema",
    lambda t: [pin(t, f"uo_out[{b}]").update(load_role="none") for b in range(8)],
    "need the whole readout with exactly one byte-select pin",
)

table_mutation_case(
    "load CRC readout: CRC_READOUT on an input pin fails the schema",
    lambda t: pin(t, "ui_in[3]").update(load_role="CRC_READOUT"),
    "load role CRC_READOUT must be on uo_out",
)

concrete_mutation_case(
    "load CRC readout: a mux not selected by run_phase fails",
    TOP,
    UO_MUX_HEAD,
    "assign uo_out = !ui_in[7] ? core_uo_out :",
    "the table gives uo_out the CRC_READOUT load role",
    layer="metadata-capability",
)

concrete_mutation_case(
    "load CRC readout: a run-phase arm that is not the core's port fails",
    TOP,
    UO_MUX_HEAD,
    "assign uo_out = run_phase ? (core_uo_out & 8'h7F) :",
    "the table gives uo_out the CRC_READOUT load role",
    layer="metadata-capability",
)

concrete_mutation_case(
    "load CRC readout: the core's port left off uo_out altogether fails",
    TOP,
    UO_MUX_HEAD,
    "assign uo_out = run_phase ? pm_crc[7:0] :",
    "the table gives uo_out the CRC_READOUT load role",
    layer="metadata-capability",
)


concrete_mutation_case(
    "runtime pin mode: a pin-mode register that does not reset to 0 fails",
    "rtl/protocol_core.v",
    "uio_od       <= 8'h00;",
    "uio_od       <= 8'h81;",
    "uio_od resets to 8'h81",
)


@case("runtime pin mode: an I2C program without the WCTL UIO_OD preamble is unwired")
def _(fx):
    fx.mutate("firmware/asm/i2c_fast.asm",
              "        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)\n", "")
    code, out = fx.run()
    assert code == 0 and "[implementation] INCOMPLETE: 1" in out, out
    assert "i2c_fast.asm: drives open-drain pins (mask 0x0C) but has no `WCTL UIO_OD`" in out, out
    code, out = fx.run("--require-implemented")
    assert code == 1 and "--require-implemented: FAIL" in out, out


@case("runtime pin mode: WCTL UIO_OD before the releasing OUT is unwired")
def _(fx):
    fx.mutate("firmware/asm/i2c_std.asm",
              "        OUT   UIO_OUT, R3\n        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)\n",
              "        WCTL  UIO_OD, R3\n        OUT   UIO_OUT, R3\n")
    code, out = fx.run()
    assert code == 0 and "i2c_std.asm: `WCTL UIO_OD` precedes the first `OUT UIO_OUT`" in out, out


@case("runtime pin mode: a WCTL UIO_OD mask that differs from the table is unwired")
def _(fx):
    fx.mutate("firmware/asm/i2c_fast_sr.asm",
              "        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)\n",
              "        LDI   R2, 0x80\n        WCTL  UIO_OD, R2\n")
    code, out = fx.run()
    assert code == 0 and "i2c_fast_sr.asm: `WCTL UIO_OD` writes 0x80" in out, out


@case("runtime pin mode: a source register overwritten between its LDI and the WCTL is unwired")
def _(fx):
    fx.mutate("firmware/asm/i2c_fast.asm",
              "        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)\n",
              "        XOR   R3, R3\n        WCTL  UIO_OD, R3\n")
    code, out = fx.run()
    assert code == 0 and "[implementation] INCOMPLETE: 1" in out, out
    assert "i2c_fast.asm: `WCTL UIO_OD` writes None, table open-drain mask is 0x0C" in out, out
    code, out = fx.run("--require-implemented")
    assert code == 1 and "--require-implemented: FAIL" in out, out


@case("runtime pin mode: the WCTL source register matches its writer in either case")
def _(fx):
    fx.mutate("firmware/asm/i2c_fast.asm",
              "        WCTL  UIO_OD, R3      ; DR 0012: SCL|SDA open-drain (after the OUT)\n",
              "        WCTL  UIO_OD, r3\n")
    code, out = fx.run("--require-implemented")
    assert code == 0 and "[implementation] COMPLETE: 0" in out, out


@case("runtime pin mode: an SPI program without the WCTL UIO_DIR preamble is unwired")
def _(fx):
    fx.mutate("firmware/asm/spi_mode2.asm",
              "        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]\n", "")
    code, out = fx.run()
    assert code == 0 and "[implementation] INCOMPLETE: 1" in out, out
    assert "spi_mode2.asm: drives push-pull pins (mask 0x0B) but has no `WCTL UIO_DIR`" in out, out
    code, out = fx.run("--require-implemented")
    assert code == 1 and "--require-implemented: FAIL" in out, out


@case("runtime pin mode: SPI WCTL UIO_DIR before the idle image, or with the wrong mask, is unwired")
def _(fx):
    fx.mutate("firmware/asm/spi_mode0.asm",
              "        LDI   R2, 0x01          ; CS released, SCLK at CPOL idle\n"
              "        OUT   UIO_OUT, R2       ; the idle image, BEFORE the drivers are on\n"
              "        LDI   R3, 0x0B          ; CS|MOSI|SCLK: the pins this program drives\n"
              "        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]\n",
              "        LDI   R3, 0x0F\n        WCTL  UIO_DIR, R3\n"
              "        LDI   R2, 0x01\n        OUT   UIO_OUT, R2\n")
    code, out = fx.run()
    assert code == 0, out
    assert "spi_mode0.asm: `WCTL UIO_DIR` precedes the first `OUT UIO_OUT`" in out, out
    assert "spi_mode0.asm: `WCTL UIO_DIR` writes 0xf, table push-pull mask is 0x0B" in out, out


@case("runtime pin mode: an SPI program that also writes UIO_OD is unwired")
def _(fx):
    fx.mutate("firmware/asm/spi_mode1.asm",
              "        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]\n",
              "        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]\n"
              "        WCTL  UIO_OD, R3\n")
    code, out = fx.run()
    assert "spi_mode1.asm: writes UIO_OD, but the table's spi profile drives no open-drain pin" in out, out


@case("runtime pin mode: a UART RX program that also enables a uio pin is a hazard")
def _(fx):
    # Issue #154: the RX bench-debug writes to UIO_OUT are inert under DR 0012
    # only while the program writes no pin-mode register.
    p = fx.path("firmware/asm/uart_rx.asm")
    text = p.read_text(encoding="utf-8")
    anchor = next(l for l in text.splitlines() if l.strip().startswith("LDI"))
    fx.mutate("firmware/asm/uart_rx.asm", anchor + "\n", anchor + "\n        WCTL  UIO_OD, R1\n")
    code, out = fx.run()
    assert "uart_rx.asm writes bench-debug values to UIO_OUT and also writes UIO_OD" in out, out
    assert "[implementation] INCOMPLETE" in out, out


@case("runtime pin mode: an image is selected by the derived pin modes, not by its profile's name")
def _(fx):
    """Issue #767: the runtime check kept a second, hand-written list of six
    profiles beside the derived `pin_modes` (`prof not in (...) or prof not
    in modes`), so a profile added to `PIN_MODE_PROFILES` without that tuple
    had its images' pin-mode writes skipped without a word. The derived
    modes are the whole selection now: the same SPI image, under the same
    masks, is checked whatever its profile is called."""
    rel = "firmware/asm/spi_mode2.asm"
    fx.mutate(rel, "        WCTL  UIO_DIR, R3       ; DR 0012: push-pull on uio[0], uio[1], uio[3]\n", "")
    ck = load_checker().Checker(fx.root, RECORD)
    assert ck.load_table(), ck.schema.errors
    ck.run_inventory()
    ck.inv[rel]["profile"] = "added_profile"
    ck.pin_modes["added_profile"] = ck.pin_modes["spi"]
    ck.runtime_pin_mode(ck.uio_oe_expr)
    expected = (f"{rel}: drives push-pull pins (mask 0x0B) but has no `WCTL UIO_DIR` "
                "(DR 0012: the pins stay inputs and never reach the bus)")
    assert ck.unwired, "the image of a profile the derived pin modes cover was skipped"
    assert ck.unwired == [expected], ck.unwired


@case("--require-implemented fails while uio_oe = 0")
def _(fx):
    fx.mutate(TOP, RUNTIME_OE, "assign uio_oe = 8'h00;")
    code, out = fx.run("--require-implemented")
    assert code == 1 and "--require-implemented: FAIL" in out, out


@case("DR 0008's synthesis-time mask cannot serve the runtime pins")
def _(fx):
    # Issue #155 retired the cases that wired DR 0008's 0x81 mask: the table
    # has no fixed open-drain pin left, so SPI and I2C need DR 0012.
    fx.mutate(TOP, RUNTIME_OE, "assign uio_oe = 8'h00 | (8'h81 & ~uio_out);")
    code, out = fx.run("--require-implemented")
    assert code == 1 and "[implementation] INCOMPLETE: 8" in out, out
    assert "DR 0008's synthesis-time mask cannot serve it" in out, out


@case("a top-level uio_oe that drives a table input pin fails")
def _(fx):
    def make_uio4_input(t):
        for p in t["pins"]:
            if p["pin"] == "uio[4]":
                p["electrical_role"] = "input"
                p["protocol_roles"]["i2s_rx"] = "unused"
            elif p["pin"] == "uo_out[4]":
                p["protocol_roles"]["i2s_rx"] = "L_HI_STB"
                p["shared_pin_rationale"] = "fixture test"
        t["pin_modes"]["i2s_rx"]["uio_dir"] = "0xE0"
        t["inventory"] = [
            e for e in t["inventory"]
            if e["file"] not in ("firmware/asm/i2s_rx.asm", "verification/test_firmware_i2s_rx.py")
        ]

    fx.mutate_table(make_uio4_input)
    fx._dirty.add("firmware/asm/i2s_rx.asm")
    fx.path("firmware/asm/i2s_rx.asm").unlink()
    fx.mutate(TOP, RUNTIME_OE, "assign uio_oe = 8'h10;")
    code, out = fx.run()
    assert code == 1 and "uio[4] is an input in the table" in out, out


@case("no broad allow-mismatch switch exists")
def _(fx):
    fx.mutate("firmware/asm/uart_tx.asm", "LDI   R1, 1 ", "LDI   R1, 2 ")
    for flag in ("--allow-mismatch", "--ignore-mismatch", "--allow"):
        code, out = fx.run(flag)
        assert code == 2, f"{flag} should be a usage error, got {code}"


# ----------------------------------------------- concrete: assembly sites
concrete_mutation_case(
    "UART TX mask LDI mutated",
    "firmware/asm/uart_tx.asm",
    "LDI   R1, 1 ",
    "LDI   R1, 2 ",
    "firmware/asm/uart_tx.asm",
)

concrete_mutation_case(
    "UART program gains an OUT to uio_out",
    "firmware/asm/uart_tx.asm",
    "OUT   UO_OUT, R1       ; TX idles HIGH",
    "OUT   UIO_OUT, R1       ; TX idles HIGH",
    "OUT to port UIO_OUT",
)

concrete_mutation_case(
    "WS2812 DIN pin image LDI mutated",
    "firmware/asm/ws2812.asm",
    "LDI   R2, 0x80 ",
    "LDI   R2, 0x40 ",
    "DIN pin image LDI R2, 0x40",
)

concrete_mutation_case(
    "DALI receive samples must extract the isolated receiver pin",
    "firmware/asm/dali_master.asm",
    "SHF   R3, RIGHT",
    "SHF   R3, LEFT",
    "RX sample",
)

concrete_mutation_case(
    "WS2812 program drives uo_out from another register",
    "firmware/asm/ws2812.asm",
    "OUT   UO_OUT, R1       ; s20",
    "OUT   UO_OUT, R0       ; s20",
    "OUT UO_OUT from R0",
)

concrete_mutation_case(
    "WS2812 bench DIN bit moved",
    "verification/test_firmware_ws2812.py",
    'DIN_PIN, DIN_BIT = "uo_out", 7',
    'DIN_PIN, DIN_BIT = "uo_out", 6',
    "DIN_PIN/DIN_BIT is uo_out[6]",
)


table_move_case("WS2812 DIN moved in the table alone", "ws2812",
                "uo_out[7]", "uo_out[6]", "DIN", "firmware/asm/ws2812.asm")


concrete_mutation_case(
    "DMX512 TX mask LDI mutated",
    "firmware/asm/dmx512_tx.asm",
    "LDI   R1, 1 ",
    "LDI   R1, 2 ",
    "firmware/asm/dmx512_tx.asm",
)

concrete_mutation_case(
    "DMX512 bench TX pin mutated",
    "verification/test_firmware_dmx512.py",
    'TX_PIN, TX_BIT = "uo_out", 0',
    'TX_PIN, TX_BIT = "uo_out", 1',
    "TX_PIN/TX_BIT is uo_out[1]",
)

table_move_case("DMX512 TX moved in the table alone", "dmx512",
                "uo_out[0]", "uo_out[1]", "TX", "firmware/asm/dmx512_tx.asm")


concrete_mutation_case(
    "I2S SD mask LDI mutated",
    "firmware/asm/i2s_tx.asm",
    "LDI   R1, 0x80          ; s9\n        AND   R1, R0            ; s10  SD for the MSB",
    "LDI   R1, 0x40          ; s9\n        AND   R1, R0            ; s10  SD for the MSB",
    "firmware/asm/i2s_tx.asm",
)

concrete_mutation_case(
    "I2S WS mask LDI mutated",
    "firmware/asm/i2s_tx.asm",
    "LDI   R2, 0x20          ; s11\n        OR    R1, R2            ; s12  + WS\n        LDI   R3, 1",
    "LDI   R2, 0x10          ; s11\n        OR    R1, R2            ; s12  + WS\n        LDI   R3, 1",
    "firmware/asm/i2s_tx.asm",
)

concrete_mutation_case(
    "I2S pin driven from a register other than R1",
    "firmware/asm/i2s_tx.asm",
    "OUT   UO_OUT, R1        ; s8   BCLK rises\n        LDI   R1, 0x80          ; s9\n        AND   R1, R0            ; s10  SD for the MSB",
    "OUT   UO_OUT, R2        ; s8   BCLK rises\n        LDI   R1, 0x80          ; s9\n        AND   R1, R0            ; s10  SD for the MSB",
    "OUT UO_OUT from R2",
)

concrete_mutation_case(
    "I2S bench BCLK pin mutated",
    "verification/test_firmware_i2s.py",
    'BCLK_PIN, BCLK_BIT = "uo_out", 6',
    'BCLK_PIN, BCLK_BIT = "uo_out", 4',
    "BCLK_PIN/BCLK_BIT is uo_out[4]",
)

table_move_case("I2S WS moved in the table alone", "i2s",
                "uo_out[5]", "uo_out[4]", "WS", "firmware/asm/i2s_tx.asm")


concrete_mutation_case(
    "NEC IR carrier-image LDI mutated",
    "firmware/asm/nec_ir.asm",
    "LDI   R1, 0x80        ; 1   carrier-high image / bit-7 mask",
    "LDI   R1, 0x40        ; 1   carrier-high image / bit-7 mask",
    # the diagnostic must still identify the carrier image through the
    # #526 consolidation, not just any wrong mask
    "IR_TX mask LDI R1, 0x40",
)

concrete_mutation_case(
    "NEC IR bench TX pin mutated",
    "verification/test_firmware_nec_ir.py",
    'TX_PIN, TX_BIT = "uo_out", 7',
    'TX_PIN, TX_BIT = "uo_out", 6',
    "TX_PIN/TX_BIT is uo_out[6]",
)

table_move_case("NEC IR TX moved in the table alone", "nec_ir_tx",
                "uo_out[7]", "uo_out[6]", "IR_TX", "firmware/asm/nec_ir.asm")


concrete_mutation_case(
    "Modbus RX mask LDI mutated",
    "firmware/asm/modbus_rtu.asm",
    "main:   LDI   R1, 2            ; RX mask (ui_in bit 1) and decrement",
    "main:   LDI   R1, 4            ; RX mask (ui_in bit 1) and decrement",
    "RX bit mask LDI R1, 4",
)

concrete_mutation_case(
    "Modbus TX image writes a pin outside TX/DE",
    "firmware/asm/modbus_rtu.asm",
    "        LDI   R2, 1            ; idle image: TX high, DE low",
    "        LDI   R2, 5            ; idle image: TX high, DE low",
    "can write 0x05",
)

concrete_mutation_case(
    "Modbus bench DE pin mutated",
    "verification/test_firmware_modbus.py",
    "TX_BIT, DE_BIT = 0, 1",
    "TX_BIT, DE_BIT = 0, 2",
    "DE_BIT is uo_out[2]",
)

table_move_case("Modbus DE moved in the table alone", "modbus",
                "uo_out[1]", "uo_out[2]", "DE", "firmware/asm/modbus_rtu.asm")


concrete_mutation_case(
    "USB LS idle-J pin image LDI mutated to Full-Speed polarity",
    "firmware/asm/usb_ls_tx.asm",
    "        LDI   R1, 0x02          ; Low-Speed idle J: D- = 1 (bit 1), D+ = 0 (bit 0)",
    "        LDI   R1, 0x01          ; MUTATED: Full-Speed J",
    "Low-Speed idle-J pin image LDI R1, 0x01",
)

concrete_mutation_case(
    "USB LS LINE_CFG initial polarity mutated",
    "firmware/asm/usb_ls_tx.asm",
    "        LDI   R0, 0x65          ; P2: NRZI toggle-on-0, stuff-0-after-6-ones, lvl=0 (J)",
    "        LDI   R0, 0xE5          ; MUTATED: lvl=1",
    "`WCTL LINE_CFG` writes 0xE5, expected 0x65",
)

concrete_mutation_case(
    "USB LS pin driven from a register other than R1",
    "firmware/asm/usb_ls_tx.asm",
    "        OUT   UO_OUT, R1        ; drive idle J before configuring primitives",
    "        OUT   UO_OUT, R0        ; MUTATED: wrong register",
    "OUT UO_OUT from R0",
)

concrete_mutation_case(
    "USB LS bench DM pin mutated",
    "verification/test_firmware_usb_ls.py",
    'DM_PIN, DM_BIT = "uo_out", 1',
    'DM_PIN, DM_BIT = "uo_out", 2',
    "DM_PIN/DM_BIT is uo_out[2]",
)

table_move_case("USB LS DM moved in the table alone", "usb_ls_tx",
                "uo_out[1]", "uo_out[2]", "USB_DM", "firmware/asm/usb_ls_tx.asm")


concrete_mutation_case(
    "PS/2 released-bus image mutated",
    "firmware/asm/ps2_device.asm",
    "LDI   R3, 0x0C\n        OUT   UIO_OUT, R3      ; both lines released ...",
    "LDI   R3, 0x0D\n        OUT   UIO_OUT, R3      ; both lines released ...",
    "released-bus image 0x0D",
)

concrete_mutation_case(
    "PS/2 CLK mask mutated",
    "firmware/asm/ps2_device.asm",
    "LDI   R3, 0x04\n        OR    R3, R1\n        OUT   UIO_OUT, R3      ; CLK stays",
    "LDI   R3, 0x02\n        OR    R3, R1\n        OUT   UIO_OUT, R3      ; CLK stays",
    "CLK mask 0x02",
)

concrete_mutation_case(
    "PS/2 stop-bit image is not the DATA mask",
    "firmware/asm/ps2_device.asm",
    "LDI   R1, 8            ; stop bit",
    "LDI   R1, 0            ; stop bit",
    "the pure pin images in LDI R1 are [0]",
)

concrete_mutation_case(
    "PS/2 data bit moved by the wrong number of doublings",
    "firmware/asm/ps2_device.asm",
    "        ADD   R3, R3\n        ADD   R3, R3\n        ADD   R3, R3\n",
    "        ADD   R3, R3\n        ADD   R3, R3\n",
    "a bit is moved by 2 doubling(s)",
)

concrete_mutation_case(
    "PS/2 bit-isolation shifts do not match the table's pin",
    "firmware/asm/ps2_device.asm",
    "        SHF   R3, LEFT         ; CLK (bit 2) -> bit 7\n",
    "        SHF   R3, LEFT\n        SHF   R3, LEFT         ; CLK (bit 2) -> bit 7\n",
    "which is none of the recipes",
)

concrete_mutation_case(
    "PS/2 bench pin constants moved",
    "verification/test_firmware_ps2.py",
    "CLK_BIT, DATA_BIT = 2, 3",
    "CLK_BIT, DATA_BIT = 2, 4",
    "DATA_BIT is uio[4]",
)

table_move_case("PS/2 pins moved in the table alone", "ps2", "uio[2]", "uio[0]", "PS2_CLK",
                "firmware/asm/ps2_device.asm", pin_mode=("uio_od", "0x09"), rationale="moved for the test")

unwired_mutation_case(
    "PS/2 program does not write the table's UIO_OD value", "firmware/asm/ps2_device.asm",
    "WCTL  UIO_OD, R3       ; ... then", "NOP                    ; ... then", "UIO_OD")


concrete_mutation_case(
    "SWD preloaded image pair mutated",
    "firmware/asm/swd_probe.asm",
    "        LDI   R0, 0x08         ; image: SWCLK low, SWDIO high",
    "        LDI   R0, 0x09         ; (mutated)",
    "the preloaded images are R0=9",
)

concrete_mutation_case(
    "SWD per-bit pin image is not an SWCLK x SWDIO combination",
    "firmware/asm/swd_probe.asm",
    "        LDI   R3, 0x00\n        OUT   UIO_OUT, R3      ; SWDIO falls low",
    "        LDI   R3, 0x10         ; (mutated)\n        OUT   UIO_OUT, R3      ; SWDIO falls low",
    "is not one of",
)

concrete_mutation_case(
    "SWD sample isolation does not use the SWDIO-mask register",
    "firmware/asm/swd_probe.asm",
    "        AND   R3, R0           ; keep the SWDIO bit (R0 = 0x08)",
    "        AND   R3, R1           ; (mutated)",
    "IN UIO_IN must be followed by",
)

concrete_mutation_case(
    "SWD UIO_DIR release value mutated",
    "firmware/asm/swd_probe.asm",
    "        LDI   R3, 0x04         ; direction: SWCLK only",
    "        LDI   R3, 0x05         ; (mutated)",
    "WCTL UIO_DIR writes 0x05",
)

concrete_mutation_case(
    "SWD bench pin constants moved",
    "verification/test_firmware_swd.py",
    "SWCLK_BIT, SWDIO_BIT = 2, 3",
    "SWCLK_BIT, SWDIO_BIT = 2, 4",
    "SWDIO_BIT is uio[4]",
)

table_move_case("SWD pins moved in the table alone", "swd", "uio[2]", "uio[0]", "SWCLK",
                "firmware/asm/swd_probe.asm", pin_mode=("uio_dir", "0x09"))

unwired_mutation_case(
    "SWD program does not write the table's UIO_DIR value", "firmware/asm/swd_probe.asm",
    "        WCTL  UIO_DIR, R1      ; push-pull on SWCLK and SWDIO",
    "        NOP                    ; (mutated)", "UIO_DIR")


concrete_mutation_case(
    "1-Wire released-DQ image mutated",
    "firmware/asm/onewire_master.asm",
    "        LDI   R3, 0x08\n        OUT   UIO_OUT, R3      ; DQ released ...",
    "        LDI   R3, 0x09\n        OUT   UIO_OUT, R3      ; DQ released ...",
    "pin image 0x09",
)

concrete_mutation_case(
    "1-Wire assert image is not 0",
    "firmware/asm/onewire_master.asm",
    "wrent:  LDI   R3, 1            ; walk mask: bit 0 first (1-Wire is LSB first)\nwrbit:  LDI   R1, 0\n        OUT   UIO_OUT, R1      ; falling edge: the slot starts",
    "wrent:  LDI   R3, 1            ; walk mask: bit 0 first (1-Wire is LSB first)\nwrbit:  LDI   R1, 2\n        OUT   UIO_OUT, R1      ; falling edge: the slot starts",
    "pin image 2",
)

concrete_mutation_case(
    "1-Wire DQ sample mask mutated",
    "firmware/asm/onewire_master.asm",
    "        IN    R3, UIO_IN\n        LDI   R1, 0x08\n        AND   R3, R1           ; DQ (bit 3) isolated",
    "        IN    R3, UIO_IN\n        LDI   R1, 0x04\n        AND   R3, R1           ; DQ (bit 3) isolated",
    "masked with 0x04",
)

concrete_mutation_case(
    "1-Wire bench DQ_BIT moved",
    "verification/test_firmware_onewire.py",
    "DQ_BIT = 3",
    "DQ_BIT = 2",
    "DQ_BIT is uio[2]",
)

table_move_case("1-Wire DQ moved in the table alone", "onewire", "uio[3]", "uio[2]", "DQ",
                "firmware/asm/onewire_master.asm", pin_mode=("uio_od", "0x04"))

unwired_mutation_case(
    "1-Wire program does not write the table's UIO_OD value", "firmware/asm/onewire_master.asm",
    "        WCTL  UIO_OD, R3       ; ... then open-drain on DQ alone",
    "        NOP                   ; ... then open-drain on DQ alone", "UIO_OD")


RX_STEMS = ("uart_rx", "uart_rx_115200", "uart_rx_9600")


@case("UART RX mask LDI mutated in each RX program")
def _(fx):
    for stem in RX_STEMS:
        fx.reset()
        fx.mutate(f"firmware/asm/{stem}.asm", "LDI   R1, 2", "LDI   R1, 1")
        expect_fail(fx, f"firmware/asm/{stem}.asm", "concrete-firmware-bench")


concrete_mutation_case(
    "UART RX sampled from the wrong port",
    "firmware/asm/uart_rx.asm",
    "IN    R2, UI_IN        ; SAMPLE (bit centre)",
    "IN    R2, UIO_IN        ; SAMPLE (bit centre)",
    "IN from port UIO_IN",
)


@case("table moves UART RX back to ui_in[0]: RX programs fail by file")
def _(fx):
    def mv(t):
        pin(t, "ui_in[1]")["protocol_roles"]["uart_rx"] = "unused"
        pin(t, "ui_in[0]")["protocol_roles"]["uart_rx"] = "RX"
        pin(t, "ui_in[0]")["shared_pin_rationale"] = "UART RX shares PROG_SER (mutation)."
    fx.mutate_table(mv)
    code, out = fx.run()
    assert code == 1 and "[schema] PASS" in out and "[concrete-firmware-bench] FAIL" in out, out
    for stem in RX_STEMS:
        assert f"firmware/asm/{stem}.asm" in out, out


@case("UART RX received byte misrouted to uio_out in each RX program")
def _(fx):
    for stem in RX_STEMS:
        fx.reset()
        rel = f"firmware/asm/{stem}.asm"
        fx.mutate(rel, "OUT   UO_OUT, R0       ; emit the received byte",
                  "OUT   UIO_OUT, R0       ; emit the received byte")
        code, out = fx.run()
        assert code == 1 and "[concrete-firmware-bench] FAIL" in out, out
        assert re.search(rf"{re.escape(rel)}:\d+: OUT UIO_OUT, R0 is not a recognised bench-debug write", out), out
        assert f"{rel}: no `OUT UO_OUT, Rx` emits a received (computed) byte" in out, out


concrete_mutation_case(
    "UART RX received byte copied to uio_out as well as uo_out",
    "firmware/asm/uart_rx.asm",
    "OUT   UO_OUT, R0       ; emit the received byte",
    "OUT   UO_OUT, R0       ; emit the received byte\n        OUT   UIO_OUT, R0",
    "OUT UIO_OUT, R0 is not a recognised bench-debug write",
)

concrete_mutation_case(
    "UART RX arbitrary constant written to uio_out",
    "firmware/asm/uart_rx.asm",
    "LDI   R3, 0\n",
    "LDI   R3, 0x7E\n",
    "OUT UIO_OUT, R3 writes 0x7E; bench_debug.uart_rx allows only 0, "
    "SAMPLE_MARK 0x02 and FRAME_ERROR 0x04",
)

concrete_mutation_case(
    "UART RX frame-error flag shifted onto an undeclared uio_out bit",
    "firmware/asm/uart_rx.asm",
    "SHF   R2, LEFT         ; -> UIO_OUT bit 2 (SHF leaves Z alone)",
    "SHF   R2, RIGHT        ; -> UIO_OUT bit 2 (SHF leaves Z alone)",
    "is not a recognised bench-debug write",
)


@case("table moves the UART RX debug bits: RX programs fail by file")
def _(fx):
    fx.mutate_table(lambda t: t["bench_debug"]["uart_rx"]["bits"].update(SAMPLE_MARK=2, FRAME_ERROR=3))
    code, out = fx.run()
    assert code == 1 and "[schema] PASS" in out and "[concrete-firmware-bench] FAIL" in out, out
    for stem in RX_STEMS:
        assert f"firmware/asm/{stem}.asm" in out, out


table_mutation_case(
    "table drops bench_debug: any UART RX write to uio_out fails",
    lambda t: t.pop("bench_debug"),
    "firmware/asm/uart_rx.asm: OUT to port UIO_OUT",
    layer="concrete-firmware-bench",
)


@case("schema: bench_debug with an unknown bit name or out-of-range bit")
def _(fx):
    fx.mutate_table(lambda t: t["bench_debug"]["uart_rx"]["bits"].update(RESULT=4))
    expect_fail(fx, "table.bench_debug.uart_rx.bits: names", "schema")
    fx.reset()
    fx.mutate_table(lambda t: t["bench_debug"]["uart_rx"]["bits"].update(FRAME_ERROR=8))
    expect_fail(fx, "each bit must be a distinct integer 0..7", "schema")


concrete_mutation_case(
    "UART TX 9600 mask LDI mutated",
    "firmware/asm/uart_tx_9600.asm",
    "LDI   R1, 1",
    "LDI   R1, 2",
    "firmware/asm/uart_tx_9600.asm",
)


@case("SPI idle image (CS bit) mutated in each mode")
def _(fx):
    for n in range(4):
        fx.reset()
        anchor, wrong = ("0x09", "0x01") if n >= 2 else ("0x01", "0x09")
        rel = f"firmware/asm/spi_mode{n}.asm"
        fx.mutate(rel, f"LDI   R2, {anchor}", f"LDI   R2, {wrong}")
        expect_fail(fx, rel, "concrete-firmware-bench")


concrete_mutation_case(
    "SPI MISO mask LDI mutated",
    "firmware/asm/spi_mode0.asm",
    "LDI   R1, 0x04            ; MISO mask (uio_in bit 2)",
    "LDI   R1, 0x01            ; MISO mask (uio_in bit 2)",
    "firmware/asm/spi_mode0.asm",
)

concrete_mutation_case(
    "SPI pin image written to uo_out instead of uio_out",
    "firmware/asm/spi_mode0.asm",
    "OUT   UIO_OUT, R2          ; CS falls",
    "OUT   UO_OUT, R2          ; CS falls",
    "constant pin image 0x00 written to UO_OUT",
)


concrete_mutation_case(
    "SPI MISO sampled from the wrong port",
    "firmware/asm/spi_mode1.asm",
    "IN    R3, UIO_IN",
    "IN    R3, UI_IN",
    "IN from port UI_IN",
    count=100,
)


# Issue #702: `prof_spi` had drifted from the required-sample shape the other
# receiver profiles share. It scanned `UIO_IN` whatever port the table put
# MISO on, and took any `AND` in the image as the isolation site, so both of
# these shapes passed with 0 MISO sites checked (`prof_uart_rx` rejects the
# same shapes). Each case edits the real sample sites.
SPI_IMAGES = tuple(f"firmware/asm/spi_mode{n}.asm" for n in range(4)) + (
    "firmware/asm/spi_mode0_burst3.asm",)


@case("SPI MISO moved to ui_in[1]: the UI_IN sample is checked against the table's mask")
def _(fx):
    def f(t):
        pin(t, "uio[2]")["protocol_roles"]["spi_transfer"] = "unused"
        pin(t, "uio[2]")["protocol_roles"]["swd"] = "unused"
        pin(t, "uio[0]")["protocol_roles"]["swd"] = "SWCLK"
        t["pin_modes"]["swd"]["uio_dir"] = "0x09"
        pin(t, "uio[2]")["shared_pin_rationale"] = ""
        pin(t, "ui_in[1]")["protocol_roles"]["spi_transfer"] = "MISO"
    fx.mutate_table(f)
    # every image samples MISO on the input port the moved pin sits on
    for rel in SPI_IMAGES:
        fx.mutate(rel, "IN    R3, UIO_IN", "IN    R3, UI_IN", count=100)
    fx.mutate(SPI_MODE0, "LDI   R1, 0x04            ; MISO mask (uio_in bit 2)",
              "LDI   R1, 0x80            ; MISO mask (uio_in bit 2)")
    code, out = fx.run()
    assert code == 1 and "[concrete-firmware-bench] FAIL" in out, out
    # the wrong mask is reported at its LDI, as a UI_IN sample
    assert re.search(rf"ERROR: {re.escape(SPI_MODE0)}:\d+: IN UI_IN at line \d+ is masked with "
                     r"0x80 but the table's MISO pin mask is 0x02", out), out
    # and an image that kept the committed uio[2] mask is wrong on ui_in[1] too
    assert "is masked with 0x04 but the table's MISO pin mask is 0x02" in out, out


@case("SPI MISO isolation: an AND on another register is no sample site")
def _(fx):
    isolate = "AND   R3, R1            ; isolate MISO bit (uio bit 2)"
    fx.mutate(SPI_MODE0, isolate, isolate.replace("R3, R1", "R0, R0"), count=8)
    code, out = fx.run("--require-implemented")
    assert code == 1 and "[concrete-firmware-bench] FAIL" in out, out
    assert (f"ERROR: {SPI_MODE0}: no `IN Rx, UIO_IN` ... `AND Rx, Ry` MISO sample site found "
            "(pattern spi_miso_mask)") in out, out
    # the eight samples that isolate nothing leave the count
    assert concrete_sites(out) == clean_concrete_sites() - 8, out


@case("SPI mode 1: a sample into the image register between LDI and OUT breaks the pairing")
def _(fx):
    # issue #309: the functional burst's IN sits between the trailing image
    # LDI and its OUT. Only an IN into some other register is skipped; one
    # that overwrites the image register is not a pin-image pair, so that
    # LDI stops counting as an image site. Before issue #679 the trailing
    # images were the only MOSI-bearing ones, so the aggregate "no image
    # sets the MOSI pin" diagnostic was the observable; since #679 the
    # data-bearing images sit on the leading edge too, adjacent to their
    # OUT, and the site count is the observable. Moving the 8 functional
    # INs into the image register drops exactly 16 sites: the 8 trailing
    # images (unpaired) and the 8 MISO-mask sites those INs anchored (an
    # IN R2 no longer feeds the AND R3) -- no more (the leading pairs are
    # untouched) and no fewer (an IN into the image register is never
    # skipped). Since #702 the MISO sample is a required site as in every
    # other receiver: the INs into the image register no longer feed the
    # `AND R3, R1`, so the isolation AND left behind is not a sample and
    # the image fails -- before #702 it passed with 0 MISO sites checked.
    clean_sites = clean_concrete_sites()
    fx.mutate("firmware/asm/spi_mode1.asm", "IN    R3, UIO_IN        ; sample MISO (bit",
              "IN    r2, UIO_IN        ; sample MISO (bit", count=8)
    code, out = fx.run("--require-implemented")
    assert code == 1 and "[concrete-firmware-bench] FAIL" in out, (code, out)
    assert ("ERROR: firmware/asm/spi_mode1.asm: no `IN Rx, UIO_IN` ... `AND Rx, Ry` MISO sample "
            "site found (pattern spi_miso_mask)") in out, out
    assert concrete_sites(out) == clean_sites - 16, (concrete_sites(out), clean_sites, out)


concrete_mutation_case(
    "I2C idle image mutated (SDA moved)",
    "firmware/asm/i2c_fast.asm",
    "LDI   R3, 0x0C        ; both lines released",
    "LDI   R3, 0x0A        ; both lines released",
    "bus-idle image",
)

concrete_mutation_case(
    "I2C SDA mask register LDI mutated",
    "firmware/asm/i2c_std.asm",
    "LDI   R1, 0x08",
    "LDI   R1, 0x40",
    "firmware/asm/i2c_std.asm",
)

concrete_mutation_case(
    "I2C SCL poll mask mutated in a poll variant",
    "firmware/asm/i2c_fast_sr_poll.asm",
    "LDI   R3, 0x04       ; poll mask",
    "LDI   R3, 0x02       ; poll mask",
    "SCL poll mask",
)


@case("I2C SCL poll mask register overwritten between its LDI and the poll")
def _(fx):
    rel, poll = "firmware/asm/i2c_fast_sr_poll.asm", "        poll0: IN    R2, UIO_IN"
    fx.mutate(rel, poll, "        XOR   R3, R3\n" + poll)
    code, out = fx.run()
    assert code == 1, f"expected exit 1, got {code}:\n{out}"
    assert "[concrete-firmware-bench] FAIL" in out, f"layer concrete-firmware-bench did not fail:\n{out}"
    assert "consistency (schema + metadata + concrete): FAIL" in out, out
    sites = [n for n, l in enumerate(fx.path(rel).read_text(encoding="utf-8").splitlines(), 1)
             if l.startswith(poll)]
    assert len(sites) == 1, sites
    assert f"ERROR: {rel}:{sites[0]}: SCL poll mask " in out, out
    assert "`XOR R3, R3`" in out, out


@case("I2C adjacent ALU mask matches its LDI register in either case")
def _(fx):
    rel = "firmware/asm/i2c_fast_sr_poll.asm"
    ctx = (
        ".cyclesec i2c_tx1_low\n"
        "        OUT   UIO_OUT, R3   ; SCL falls, SDA = data bit\n"
        "        WAIT  66       ; 67 cycles\n"
    )
    anchor = ctx + (
        "        LDI   R2, 0x04\n"
        "        OR    R3, R2         ; raise SCL, SDA unchanged\n"
    )
    path, original, ldi_line = anchor_site(fx, rel, anchor, ctx)

    def run_pair(body: str) -> tuple[int, str]:
        path.write_text(original.replace(anchor, ctx + body, 1), encoding="utf-8")
        return fx.run("--require-implemented")

    clean_sites = clean_concrete_sites()

    for ldi_reg, alu_reg in (("R2", "R2"), ("R2", "r2"), ("r2", "R2")):
        code, out = run_pair(
            f"        LDI   {ldi_reg}, 0x04\n"
            f"        OR    R3, {alu_reg}         ; raise SCL, SDA unchanged\n"
        )
        assert code == 0 and "[concrete-firmware-bench] PASS" in out, out
        assert concrete_sites(out) == clean_sites, (
            ldi_reg, alu_reg, concrete_sites(out), clean_sites, out
        )

    expected_upper = (
        f"ERROR: {rel}:{ldi_line}: I2C mask LDI R2, 0x01 feeding OR is not a pin mask "
        "of this profile ['0x04', '0x08']"
    )
    outputs = {}
    for ldi_reg, alu_reg in (("R2", "R2"), ("R2", "r2"), ("r2", "R2")):
        code, out = run_pair(
            f"        LDI   {ldi_reg}, 0x01\n"
            f"        OR    R3, {alu_reg}         ; raise SCL, SDA unchanged\n"
        )
        assert code == 1 and "[concrete-firmware-bench] FAIL" in out, (
            ldi_reg, alu_reg, code, out
        )
        assert concrete_sites(out) == clean_sites, (
            ldi_reg, alu_reg, concrete_sites(out), clean_sites, out
        )
        want = expected_upper.replace("LDI R2,", f"LDI {ldi_reg},", 1)
        assert want in out, (ldi_reg, alu_reg, out)
        outputs[(ldi_reg, alu_reg)] = out
    assert outputs[("R2", "r2")] == outputs[("R2", "R2")], (
        outputs[("R2", "r2")], outputs[("R2", "R2")]
    )

    for body in (
        "        LDI   R2, 0x01\n"
        "        MOV   R1, R1\n"
        "        OR    R3, r2         ; raise SCL, SDA unchanged\n",
        "        LDI   R2, 0x01\n"
        "        OR    R3, R1         ; raise SCL, SDA unchanged\n",
        "        LDI   R2, 0x01\n"
        "        WAIT  1\n"
        "        OR    R3, r2         ; raise SCL, SDA unchanged\n",
    ):
        code, out = run_pair(body)
        assert code == 0 and "[concrete-firmware-bench] PASS" in out, (body, code, out)
        assert concrete_sites(out) == clean_sites - 1, (
            body, concrete_sites(out), clean_sites, out
        )


concrete_mutation_case(
    "I2C generator string literal mutated",
    "firmware/tools/gen_i2c_sr.py",
    '"LDI   R3, 0x04       ; poll mask"',
    '"LDI   R3, 0x02       ; poll mask"',
    "firmware/tools/gen_i2c_sr.py",
)


# Issue #638: `in_and_sites` took a sample's isolation mask from the nearest
# write of the AND's mask register and, unless that write was an `LDI`,
# skipped the site -- no error, no site counted. On `169fa5fd5` the
# read-byte SDA sample masked with zero by `XOR R3, R3` passed as consistent
# (792 sites against the clean fixture's 793, exit 0). A matched IN/AND
# pair must count once and name whatever leaves the mask unreadable; both
# cases compare the concrete site count with the clean fixture's, so a
# sample that vanishes from the count fails without a hard-coded total.
I2C_POLL = "firmware/asm/i2c_fast_sr_poll.asm"
SDA_SAMPLE = "        IN    R2, UIO_IN     ; sample the bus"
SDA_ISOLATE = "        AND   R2, R3         ; isolate SDA (bit 3)"


def only_line(fx: Fixture, rel: str, line: str) -> int:
    """The 1-based number of `line` in the fixture file; it MUST occur once."""
    nos = [n for n, l in enumerate(fx.path(rel).read_text(encoding="utf-8").splitlines(), 1)
           if l == line]
    assert len(nos) == 1, f"{line!r} occurs at lines {nos} in {rel}; expected exactly one"
    return nos[0]


def anchor_site(fx: Fixture, rel: str, anchor: str, ctx: str = "") -> tuple[Path, str, int]:
    """The fixture file `rel` as a path and as text, and the 1-based number of
    the site's own line: `anchor` MUST occur exactly once, and `ctx` is its
    leading lines (newlines included) that only make it unique."""
    path = fx.path(rel)
    original = path.read_text(encoding="utf-8")
    assert original.count(anchor) == 1, f"anchor {anchor!r} is not unique in {rel}"
    return path, original, original[:original.index(anchor)].count("\n") + ctx.count("\n") + 1


def concrete_sites(out: str) -> int:
    """The concrete layer's `N site(s) checked` count of one run."""
    m = re.search(r"\[concrete-firmware-bench\] (?:PASS|FAIL) \((\d+) site\(s\) checked\)", out)
    assert m, f"no concrete-layer site count in:\n{out}"
    return int(m.group(1))


@functools.lru_cache(maxsize=1)
def clean_concrete_sites() -> int:
    """The site count of an unmodified fixture, from one real run of the
    shipped script: the baseline every site-count case compares against."""
    with Fixture() as fx:
        code, out = fx.run("--require-implemented")
        assert code == 0 and "--require-implemented: PASS" in out, out
        return concrete_sites(out)


def concrete_errors(out: str) -> list[str]:
    """The concrete layer's diagnostics of one run, without the `ERROR: ` prefix."""
    block = out.split("[concrete-firmware-bench]", 1)[1].split("\n[", 1)[0]
    return [e.strip() for e in re.findall(r"^\s*ERROR: (.*)$", block, re.M)]


def unresolved_sample(rel: str, in_no: int, and_no: int, why: str) -> str:
    """The diagnostic of a read-byte SDA sample whose mask cannot be read."""
    return (f"ERROR: {rel}:{in_no}: IN UIO_IN at line {in_no} is masked by `AND R2, R3` "
            f"at line {and_no} with an unresolved mask: {why}; the table's SDA pin mask is 0x08")


def expect_consistency_fail(fx: Fixture) -> str:
    """The run exits 1 with the concrete layer and consistency both failing."""
    code, out = fx.run()
    assert code == 1, f"expected exit 1, got {code}:\n{out}"
    assert "[concrete-firmware-bench] FAIL" in out, (
        f"layer concrete-firmware-bench did not fail:\n{out}")
    assert "consistency (schema + metadata + concrete): FAIL" in out, out
    return out


@case("I2C read-byte SDA sample: the mask register overwritten before the AND fails")
def _(fx):
    xor = "        XOR   R3, R3"
    fx.mutate(I2C_POLL, SDA_ISOLATE, xor + "\n" + SDA_ISOLATE)
    out = expect_consistency_fail(fx)
    in_no, xor_no, and_no = (only_line(fx, I2C_POLL, l) for l in (SDA_SAMPLE, xor, SDA_ISOLATE))
    why = f"the nearest write of R3 is `XOR R3, R3` (line {xor_no}), not an `LDI`"
    assert unresolved_sample(I2C_POLL, in_no, and_no, why) in out, out
    assert concrete_sites(out) == clean_concrete_sites(), out


@case("I2C read-byte SDA sample: a lowercase XOR destination overwrites the mask")
def _(fx):
    fx.mutate(I2C_POLL, SDA_ISOLATE, "        XOR   r3, R3\n" + SDA_ISOLATE)
    expect_fail(fx, "the nearest write of R3 is `XOR r3, R3`",
                "concrete-firmware-bench", "--require-implemented")
    mixed_and = SDA_ISOLATE.replace("R2, R3", "r2, r3")
    fx.mutate(I2C_POLL, SDA_ISOLATE, mixed_and)
    and_no = only_line(fx, I2C_POLL, mixed_and)
    expect_fail(fx, f"`AND r2, r3` at line {and_no} with an unresolved mask: "
                "the nearest write of r3 is `XOR r3, R3`",
                "concrete-firmware-bench", "--require-implemented")


@case("I2C read-byte SDA sample: a lowercase AND mask operand finds the uppercase LDI")
def _(fx):
    fx.mutate(I2C_POLL, SDA_ISOLATE, SDA_ISOLATE.replace("R3", "r3"))
    code, out = fx.run("--require-implemented")
    assert code == 0, out
    # An incorrect immediate must still reach this sample's mask comparison.
    fx.mutate(I2C_POLL, "0x08       ; mask AND next SCL-low pins",
              "0x04       ; mask AND next SCL-low pins")
    expect_fail(fx, "is masked with 0x04 but the table's SDA pin mask is 0x08",
                "concrete-firmware-bench", "--require-implemented")


@case("I2C read-byte SDA sample: a mask register with no earlier write fails")
def _(fx):
    early = ("        IN    R2, UIO_IN     ; sample the bus, before any mask is written\n"
             "        AND   R2, R3         ; isolate SDA (bit 3), before any mask is written\n")
    setup = "        LDI   R3, 0x0C        ; both lines released: bus idle"
    fx.mutate(I2C_POLL, setup, early + setup)
    out = expect_consistency_fail(fx)
    in_no, and_no = (only_line(fx, I2C_POLL, l) for l in early.splitlines())
    assert unresolved_sample(I2C_POLL, in_no, and_no,
                             "R3 has no earlier write in this file") in out, out
    assert concrete_sites(out) == clean_concrete_sites() + 1, out


SPI_MODE0 = "firmware/asm/spi_mode0.asm"
SPI_IDLE_LOAD = "        LDI   R2, 0x01          ; CS released, SCLK at CPOL idle"
SPI_IDLE_OUT = "OUT   UIO_OUT, R2       ; the idle image"


operand_spelling_case("SPI idle OUT accepts a lowercase image register",
                      SPI_MODE0, SPI_IDLE_OUT, SPI_IDLE_OUT.replace("R2", "r2"))
operand_spelling_case("I2C SDA isolation accepts a lowercase sample destination",
                      I2C_POLL, SDA_ISOLATE, SDA_ISOLATE.replace("R2", "r2"))
operand_spelling_case("WS2812 DIN image accepts a lowercase LDI destination",
                      "firmware/asm/ws2812.asm", "LDI   R2, 0x80", "LDI   r2, 0x80")
operand_spelling_case("I2C generator idle OUT accepts a lowercase image register",
                      "firmware/tools/gen_i2c_sr.py", '"        OUT   UIO_OUT, R3"',
                      '"        OUT   UIO_OUT, r3"')
UART_RX_FRAME_ERROR = "SHF   R2, LEFT         ; -> UIO_OUT bit 2 (SHF leaves Z alone)"
operand_spelling_case("UART RX frame-error flag accepts a lowercase shift direction",
                      "firmware/asm/uart_rx.asm", UART_RX_FRAME_ERROR,
                      UART_RX_FRAME_ERROR.replace("LEFT", "left"))


@case("SPI reports the incorrect idle image at its LDI with either OUT spelling")
def _(fx):
    load_no = only_line(fx, SPI_MODE0, SPI_IDLE_LOAD)
    fx.mutate(SPI_MODE0, SPI_IDLE_LOAD, SPI_IDLE_LOAD.replace("0x01", "0x09"))
    error = f"ERROR: {SPI_MODE0}:{load_no}: idle image 0x09"
    code, upper = fx.run("--require-implemented")
    assert code == 1 and error in upper, upper
    fx.mutate(SPI_MODE0, SPI_IDLE_OUT, SPI_IDLE_OUT.replace("R2", "r2"))
    code, mixed = fx.run("--require-implemented")
    assert code == 1 and error in mixed, mixed
    assert concrete_sites(mixed) == concrete_sites(upper), mixed


@case("SPI idle OUT from a different register cannot consume the first LDI")
def _(fx):
    fx.mutate(SPI_MODE0, SPI_IDLE_OUT, SPI_IDLE_OUT.replace("R2", "r3"))
    code, out = fx.run("--require-implemented")
    assert code == 1 and "idle image 0x0A" in out, out
    assert concrete_sites(out) == clean_concrete_sites() - 1, out


# Issue #662: PR #645 gave `parse_lines` a `gap` flag (an unmodeled WAIT /
# NOP / branch occupies the slot before the next modeled instruction) but
# only `check_mask_sites` consulted it. At every other "immediately followed
# by" site the flag was ignored, so `LDI Rn, bad; WAIT 1; <consumer>` was
# counted as a pair and failed while `LDI Rn, bad; MOV Rx, Rx; <consumer>`
# was not. Each case edits one real site three ways and compares the
# concrete count with the clean fixture's own: the bad pair alone fails at
# that site with the count unchanged; with a `WAIT` or a modeled no-op
# interposed it passes at one site fewer.
def adjacency_case(name: str, rel: str, anchor: str, bad: str, error: str,
                   nop: str = "        MOV   R2, R2") -> None:
    """`anchor`: the file's exact text ending in the `LDI` line and its
    consumer line (any earlier lines only make it unique); `bad`: the
    mutated last two lines; `error`: that site's own diagnostic."""
    head, _, consumer = anchor.rpartition("\n")
    ctx, _, ldi = head.rpartition("\n")
    ctx = ctx + "\n" if ctx else ""
    bad_ldi, _, bad_consumer = bad.rpartition("\n")
    assert ldi.split()[0] == "LDI" and (bad_ldi != ldi or bad_consumer != consumer), (anchor, bad)

    @case(name)
    def check(fx: Fixture) -> None:
        n = clean_concrete_sites()
        path, original, ldi_no = anchor_site(fx, rel, anchor, ctx)

        def run_pair(body: str) -> tuple[int, str]:
            path.write_text(original.replace(anchor, ctx + body, 1), encoding="utf-8")
            return fx.run("--require-implemented")

        code, out = run_pair(bad)
        assert code == 1 and "[concrete-firmware-bench] FAIL" in out, out
        hit = [l for l in out.splitlines() if error in l]
        at = (f"ERROR: {rel}:{ldi_no}: ", f"ERROR: {rel}:{ldi_no + 1}: ")
        assert len(hit) == 1 and hit[0].strip().startswith(at), (hit, ldi_no, out)
        assert concrete_sites(out) == n, out
        for sep in ("        WAIT  1\n", nop + "\n"):
            code, out = run_pair(bad_ldi + "\n" + sep + bad_consumer)
            assert code == 0 and "[concrete-firmware-bench] PASS" in out, (sep, out)
            assert concrete_sites(out) == n - 1, (sep, out)


# The ceiling burst's pin-image sites (issue #675) are the per-bit restore
# `LDI R3` consumed by the next 1 bit's leading `OUT R3`: bit 2's is the
# first such pair in the file.
SPI_MODE0_RESTORE = "        LDI   R3, 0x0A          ; restore the MOSI=1 leading image\n"
SPI_MODE0_BIT2_LEAD = "        OUT   UIO_OUT, R3          ; bit 2: leading edge (sampling edge), MOSI 1"
adjacency_case(
    "SPI pin image: a WAIT between the LDI and its OUT is not an image site",
    SPI_MODE0, SPI_MODE0_RESTORE + SPI_MODE0_BIT2_LEAD,
    SPI_MODE0_RESTORE.replace("0x0A", "0x20") + SPI_MODE0_BIT2_LEAD,
    "pin image 0x20 uses bits outside the table's CS/SCLK/MOSI pins",
    nop="        MOV   R0, R0",
)
SPI_MODE0_CS = "        LDI   R2, 0x00          ; CS asserted, SCLK still idle\n"
SPI_MODE0_CS_FALLS = "        OUT   UIO_OUT, R2          ; CS falls"
# The functional burst's banner (issue #679: MOSI moves on the data edge
# there too) ends right before its CS-fall image.
SPI_MODE0_FUNC_BANNER_END = "; setup at every 1 bit. Every OUT is at its original cycle.\n"
adjacency_case(
    "SPI constant image on the wrong port: a WAIT before the OUT is not a pin image",
    SPI_MODE0,
    SPI_MODE0_FUNC_BANNER_END + SPI_MODE0_CS + SPI_MODE0_CS_FALLS,
    SPI_MODE0_CS + SPI_MODE0_CS_FALLS.replace("UIO_OUT", "UO_OUT"),
    "constant pin image 0x00 written to UO_OUT",
    nop="        MOV   R0, R0",
)
adjacency_case(
    "PS/2 released-bus image: a WAIT between the LDI and its OUT is not an image site",
    "firmware/asm/ps2_device.asm",
    "done:\n        LDI   R3, 0x0C\n        OUT   UIO_OUT, R3      ; release both lines",
    "        LDI   R3, 0x0D\n        OUT   UIO_OUT, R3      ; release both lines",
    "released-bus image 0x0D but the table's PS2_CLK|PS2_DATA is 0x0C",
)
adjacency_case(
    "PS/2 CLK mask: a WAIT between the LDI and its OR is not a mask site",
    "firmware/asm/ps2_device.asm",
    "pulse:\n        LDI   R3, 0x04\n        OR    R3, R1",
    "        LDI   R3, 0x05\n        OR    R3, R1",
    "CLK mask 0x05 but the table's PS2_CLK is 0x04",
)
adjacency_case(
    "1-Wire DQ image: a WAIT between the LDI and its OUT is not an image site",
    "firmware/asm/onewire_master.asm",
    "        LDI   R3, 0x08\n        OUT   UIO_OUT, R3      ; release DQ",
    "        LDI   R3, 0x09\n        OUT   UIO_OUT, R3      ; release DQ",
    "pin image 0x09 for OUT UIO_OUT",
)
adjacency_case(
    "SWD per-bit image: a WAIT between the LDI and its OUT is not an image site",
    "firmware/asm/swd_probe.asm",
    "        LDI   R3, 0x04\n        OUT   UIO_OUT, R3      ; idle rise 1",
    "        LDI   R3, 0x01\n        OUT   UIO_OUT, R3      ; idle rise 1",
    "pin image 0x01 is not one of",
)
adjacency_case(
    "SWD UIO_DIR value: a WAIT between the LDI and its WCTL is not a site",
    "firmware/asm/swd_probe.asm",
    "        LDI   R3, 0x04         ; direction: SWCLK only\n"
    "        WCTL  UIO_DIR, R3      ; release SWDIO for the target",
    "        LDI   R3, 0x05\n        WCTL  UIO_DIR, R3      ; release SWDIO for the target",
    "WCTL UIO_DIR writes 0x05",
)
I2S_A_L = "        OUT   UO_OUT, R1        ; s0   BCLK falls; WS = 0, SD = 0\n"
I2S_BCLK = "        LDI   R2, 0x40          ; s1\n"
I2S_RISE = "        OR    R1, R2            ; s2   the rising-BCLK image"
adjacency_case(
    "I2S BCLK mask: a WAIT between the LDI and its OR is not an ALU-mask site",
    "firmware/asm/i2s_tx.asm", I2S_A_L + I2S_BCLK + I2S_RISE,
    I2S_BCLK.replace("0x40", "0x60") + I2S_RISE,
    "ALU mask LDI R2, 0x60 feeding OR is not one of",
    nop="        MOV   R0, R0",
)

# One helper for every `IN` whose recipe must follow it at once (issues #664
# and #665): a separator is inserted inside the recipe, and the `IN` alone
# must carry the concrete layer's one diagnostic.
RECIPE_SEPARATORS = ("        WAIT  1\n", "        NOP\n", "        BNZ   elsewhere\n",
                     "        MOV   R2, R2\n")


def recipe_gap_case(name: str, rel: str, anchor: str, error: str, after: int = 1,
                    separators: tuple[str, ...] = RECIPE_SEPARATORS, then: str = "") -> None:
    """`anchor`: the file's exact text from an `IN` line through the lines of
    its recipe that follow (earlier lines only make it unique); `error`: that
    site's own diagnostic. A separator put `after` lines past the `IN` (1 =
    right after it), each of `separators`, must fail at the `IN` alone: the
    concrete layer's one error, the expected one. `then`, when given, is the
    mnemonic of the line right after the `IN`."""
    lines = anchor.split("\n")
    found = [i for i, l in enumerate(lines) if l.split()[0] == "IN"]
    assert len(found) == 1 and 0 < after < len(lines) - found[0], (anchor, after)
    assert not then or lines[found[0] + 1].split()[0] == then, anchor
    ctx, recipe = "".join(l + "\n" for l in lines[:found[0]]), lines[found[0]:]

    @case(name)
    def check(fx: Fixture) -> None:
        n = clean_concrete_sites()
        path, original, in_no = anchor_site(fx, rel, anchor, ctx)

        def run_pair(sep: str) -> tuple[int, str]:
            body = "\n".join(recipe[:after] + [sep.rstrip("\n")] + recipe[after:]) + "\n"
            path.write_text(original.replace(anchor, ctx + body, 1), encoding="utf-8")
            return fx.run("--require-implemented")

        for sep in separators:
            code, out = run_pair(sep)
            assert code == 1 and "[concrete-firmware-bench] FAIL" in out, (sep, out)
            errs = concrete_errors(out)
            assert len(errs) == 1 and errs[0].startswith(f"{rel}:{in_no}: {error}"), (
                errs, in_no, out)
            assert concrete_sites(out) == n, (sep, out)


# Issue #664: the `swd_sample` / `can_sample` requirement checks read
# `ins[idx + 1]`, the next *modeled* instruction, so an unmodeled WAIT between
# the `IN` and its `AND` was stepped over and the sample accepted, while a
# modeled no-op in that slot failed it. Each case edits one real sample with
# either separator: both fail at that sample alone with the existing
# diagnostic, and the count stays the clean fixture's own (a sample is a site
# whether or not its mask follows).
SAMPLE_SEPARATORS = ("        WAIT  1\n", "        MOV   R2, R2\n")
recipe_gap_case(
    "SWD sample: a WAIT between the IN and its AND is not a masked sample",
    "firmware/asm/swd_probe.asm",
    "        IN    R3, UIO_IN       ; sample while SWCLK is low\n"
    "        AND   R3, R0           ; keep the SWDIO bit (R0 = 0x08); Z = not OK",
    "IN UIO_IN must be followed by AND R3, R0 (R0 = 0x08, the SWDIO mask)",
    separators=SAMPLE_SEPARATORS, then="AND",
)
recipe_gap_case(
    "CAN sample: a WAIT between the IN and its AND is not a masked sample",
    "firmware/asm/can_2a.asm",
    "\tWAIT  255\t; to the sample point\n\tWAIT  40 \n\tIN    R1, UI_IN\n\tAND   R1, R3",
    "IN UI_IN must be followed by AND R1, R3 (R3 = 0x01, the CAN_RXD mask)",
    separators=SAMPLE_SEPARATORS, then="AND",
)


@case("structure: every zip-style adjacency check goes through adjacent_pairs")
def _(fx):
    # The root cause of #662: each site re-derived `zip(ins, ins[1:])` and
    # decided for itself whether to honour `gap`. One predicate now owns
    # the pairing, so a site written against the raw zip cannot come back.
    src = CHECKER.read_text(encoding="utf-8")
    lines = src.splitlines()
    hits = [i for i, l in enumerate(lines, 1) if "zip(ins, ins[1:])" in l]
    mod = load_checker()
    assert len(hits) == 1 and hasattr(mod, "adjacent_pairs"), hits
    owner = "\n".join(lines[:hits[0]]).rsplit("\ndef ", 1)[-1]
    assert owner.startswith("adjacent_pairs("), owner.splitlines()[0]
    shape = (("LDI", False), ("WAIT", False), ("OR", True))
    ldi, wait, or_ = ({"m": m, "gap": g} for m, g in shape)
    assert [(a["m"], b["m"]) for a, b in mod.adjacent_pairs([ldi, wait, or_])] == [("LDI", "WAIT")]


@case("structure: the swd and can sample checks go through one sample_masks helper")
def _(fx):
    # The root cause of #664: `prof_swd` and `prof_can` each hand-copied the
    # "IN <port> then AND <dst>, <mask>" rule, so #662's `gap` fix landed in
    # neither and #664 had to patch both. One helper owns the rule now, and it
    # reads the pairing from `adjacent_pairs` so the gap rule holds by
    # construction rather than by a `not nxt["gap"]` test remembered per site.
    src = CHECKER.read_text(encoding="utf-8")
    mod = load_checker()
    assert hasattr(mod, "sample_masks") and inspect.isfunction(mod.sample_masks), "no module-level sample_masks"
    helper = inspect.getsource(mod.sample_masks)
    assert "adjacent_pairs(" in helper, "sample_masks does not pair through adjacent_pairs"
    assert "ins[idx + 1]" not in helper and "zip(ins, ins[1:])" not in helper, helper
    assert src.count("must be followed by") == 1 and "must be followed by" in helper, (
        "the sample diagnostic is spelled outside sample_masks")
    for stale in ("IN UIO_IN must be followed by", "IN UI_IN must be followed by"):
        assert stale not in src, f"{stale!r} is still spelled out per profile"
    for prof in ("prof_swd", "prof_can"):
        body = inspect.getsource(getattr(mod.Checker, prof))
        assert body.count("sample_masks(") == 1, f"{prof} calls sample_masks {body.count('sample_masks(')} times"
        assert "ins[idx + 1]" not in body, f"{prof} still scans for the next instruction itself"


def _sample_ins(mod, *lines: str) -> list[dict]:
    return mod.Checker(REPO_ROOT, RECORD).asm_instrs("\n".join(lines))


@case("sample_masks: a masked sample counts one site and passes with its AND adjacent")
def _(fx):
    mod = load_checker()
    assert hasattr(mod, "sample_masks"), "no module-level sample_masks"
    layer = mod.Layer("concrete-firmware-bench")
    mod.sample_masks(layer, "fw.asm", _sample_ins(
        mod, "        IN    R3, UIO_IN", "        AND   R3, R0",
        "        MOV   R2, R2", "        IN    R2, uio_in", "        AND   r2, R0",
        "        IN    R1, UI_IN", "        OUT   UO_OUT, R1"), "UIO_IN", "R0",
        "R0 = 0x08, the SWDIO mask")
    assert layer.sites == 2 and layer.errors == [], (layer.sites, layer.errors)


@case("sample_masks: anything between the IN and its AND, or a wrong AND, fails at that site")
def _(fx):
    # Each program holds one `IN`; the separator cases are the #664 pair (an
    # unmodeled WAIT, which only sets `gap`, and a modeled no-op), plus the
    # end-of-program and wrong-operand shapes. The diagnostic is the exact text
    # the two profiles emitted before the dedupe, with the source's own
    # spelling of the destination register.
    mod = load_checker()
    assert hasattr(mod, "sample_masks"), "no module-level sample_masks"
    in_, and_ = "        IN    r3, UIO_IN       ; sample", "        AND   R3, R0"
    why = "R0 = 0x08, the SWDIO mask"
    want = (f"fw.asm:1: IN UIO_IN must be followed by AND r3, R0 ({why}) "
            "to isolate the sampled bit")
    for program in (
        [in_],                                        # nothing follows the IN
        [in_, "        WAIT  1", and_],               # unmodeled: gap flag only
        [in_, "        MOV   R2, R2", and_],          # modeled: a real instruction between
        [in_, "        AND   R3, R1"],                # the wrong mask register
        [in_, "        AND   R2, R0"],                # a different destination
    ):
        layer = mod.Layer("concrete-firmware-bench")
        mod.sample_masks(layer, "fw.asm", _sample_ins(mod, *program), "UIO_IN", "R0", why)
        assert layer.sites == 1 and layer.errors == [want], (program, layer.sites, layer.errors)
    layer = mod.Layer("concrete-firmware-bench")
    why = "R3 = 0x01, the CAN_RXD mask"
    mod.sample_masks(layer, "fw.asm", _sample_ins(mod, "\tIN    R1, UI_IN", "\tAND   R1, R2"),
                     "UI_IN", "R3", why)
    assert layer.sites == 1 and layer.errors == [
        f"fw.asm:1: IN UI_IN must be followed by AND R1, R3 ({why}) to isolate the sampled bit"
    ], layer.errors


@case("parse_lines: IN and OUT ports and the SHF direction compare in uppercase and display as written")
def _(fx):
    mod = load_checker()
    ck = mod.Checker(REPO_ROOT, RECORD)
    lines = ["IN r1, uio_in", "OUT uio_out, r2", "IN r0, Ui_In", "OUT Uo_OuT, r3",
             "SHF r1, right", "SHF R2, LeFt", "WCTL uio_dir, r2", "LDI r3, 0xaB"]
    expected = [["R1", "UIO_IN"], ["UIO_OUT", "R2"], ["R0", "UI_IN"], ["UO_OUT", "R3"],
                ["R1", "RIGHT"], ["R2", "LEFT"], ["uio_dir", "R2"], ["R3", "0xaB"]]
    for ins in (ck.asm_instrs("\n".join(lines)), ck.gen_instrs(repr(lines))):
        assert [i["ops"] for i in ins] == expected, ins
        assert [mod.format_instr(i) for i in ins] == lines, ins


# The two holes #662 measured in the flag itself: a generator's `WAIT*`
# placeholder and a modeled mnemonic the checker cannot read both occupy a
# slot, and neither set `gap`.
@case("parse_lines: a generator's WAIT* placeholder breaks adjacency like a WAIT")
def _(fx):
    ck = load_checker().Checker(REPO_ROOT, RECORD)
    for wait in ("WAIT*", "WAIT* NEGCTL-SUSTA", "        WAIT*"):
        ins = ck.asm_instrs(f"        LDI   R2, 0x04\n        {wait}\n        OR    R3, R2\n")
        assert [(i["m"], i["gap"]) for i in ins] == [("LDI", False), ("OR", True)], (wait, ins)
    # the same lines where gen_i2c_sr.py writes them: string literals
    ins = ck.gen_instrs('b.phase("x", 1, ["LDI   R2, 0x04", "WAIT*", "OR    R3, R2"])')
    assert [(i["m"], i["gap"]) for i in ins] == [("LDI", False), ("OR", True)], ins


@case("parse_lines: a modeled mnemonic the checker cannot read still occupies a slot")
def _(fx):
    ck = load_checker().Checker(REPO_ROOT, RECORD)
    lines = ["        LDI   R1, 0x08", '        LDI   R0, 0x%02X       ; a generator template',
             "        AND   R2, R1"]
    ins = ck.asm_instrs("\n".join(lines) + "\n")
    assert [(i["m"], i["gap"]) for i in ins] == [("LDI", False), ("AND", True)], ins
    # prose that merely starts with a mnemonic has the wrong operand count:
    # not an instruction, so no slot and nothing broken
    lines = ["        LDI   R1, 0x08", "        OUT of range", "        AND   R2, R1"]
    ins = ck.asm_instrs("\n".join(lines) + "\n")
    assert [(i["m"], i["gap"]) for i in ins] == [("LDI", False), ("AND", False)], ins


# Issue #698: `i2c_checks` located the idle/START images by dict equality
# against the first two `OUT UIO_OUT` (an inline copy of `prev_write`). Every
# line of one multi-line string literal carries the AST node's `lineno`, so a
# third `OUT UIO_OUT, R3` in that literal is an identical dict, matched as one
# of the first two, and its writer (`XOR R3, R3`) was read as the START image:
# a false failure on a valid generator. The sites are now taken by position.
@case("i2c_checks: a third OUT UIO_OUT in one multi-line generator string is not an idle/START site")
def _(fx):
    mod = load_checker()
    ck = mod.Checker(REPO_ROOT, RECORD)
    assert ck.load_table(), ck.schema.errors
    scl, sda = ck.mask_of("i2c_transfer", "SCL"), ck.mask_of("i2c_transfer", "SDA")
    src = ('b.raw("""\n'
           f'        LDI   R3, 0x{scl | sda:02X}        ; both lines released: bus idle\n'
           '        OUT   UIO_OUT, R3\n'
           f'        LDI   R3, 0x{scl:02X}        ; SCL high, SDA low: START\n'
           '        OUT   UIO_OUT, R3\n'
           '        XOR   R3, R3\n'
           '        OUT   UIO_OUT, R3\n'
           '""")\n')
    ins = ck.gen_instrs(src)
    assert [i["m"] for i in ins] == ["LDI", "OUT", "LDI", "OUT", "XOR", "OUT"], ins
    assert len({i["no"] for i in ins}) == 1, ins
    ck.i2c_checks("gen.py", ins)
    assert ck.concrete.errors == [], ck.concrete.errors
    assert ck.concrete.sites == 2, ck.concrete.sites


# Issue #721: `gen_instrs` read a generator f-string twice. `ast.walk` visits a
# `JoinedStr` as one template AND its literal fragments as strings of their
# own, so a fragment that is a complete instruction entered the stream twice.
# With only an `f` prefix on the first output write, the duplicated idle write
# took the second OUT's place and `i2c_checks` reported the bus-idle image as
# START (a false failure on a valid generator). Each complete string expression
# is now read once: a line reads the same as a plain string and as an f-string,
# while an instruction written twice keeps both positions.
@case("gen_instrs: an f-string is read once, with or without an interpolation")
def _(fx):
    ck = load_checker().Checker(REPO_ROOT, RECORD)
    plain = ck.gen_instrs('b.raw("        LDI   R3, 0x0C")\nb.raw("        OUT   UIO_OUT, R3")\n')
    fstring = ck.gen_instrs('b.raw(f"        LDI   R3, 0x0C")\nb.raw(f"        OUT   UIO_OUT, R3")\n')
    assert [(i["m"], i["raw_ops"], i["no"]) for i in plain] == [
        ("LDI", ["R3", "0x0C"], 1), ("OUT", ["UIO_OUT", "R3"], 2)], plain
    assert fstring == plain, (fstring, plain)
    # a complete instruction in the literal text of an interpolated template
    # (gen_i2c_sr.py's SCL poll): one IN, with its label, not a second bare one
    ins = ck.gen_instrs('b.phase("x", 1, [f"poll{n}: IN    R2, UIO_IN   ; sample"])\n')
    assert [(i["m"], i["label"], i["ops"]) for i in ins] == [("IN", "poll0", ["R2", "UIO_IN"])], ins
    # an f-string interpolated inside a line still occupies that line
    ins = ck.gen_instrs('b.raw(f"LDI   R0, 0x{inv:02X}       ; ~byte")\nb.raw("LDI   R1, 0x08")\n')
    assert [(i["m"], i["raw_ops"], i["no"]) for i in ins] == [
        ("LDI", ["R0", "0x0"], 1), ("LDI", ["R1", "0x08"], 2)], ins
    # a format specifier is text of its string, not a template of its own: the
    # instruction in it is a comment here, so there is one write, not two
    ins = ck.gen_instrs('b.raw(f"        OUT   UIO_OUT, R3 ; {stamp:OUT UIO_OUT, R3}")\n')
    assert [(i["m"], i["ops"]) for i in ins] == [("OUT", ["UIO_OUT", "R3"])], ins
    # an expression inside a dynamic specifier is still visited
    ins = ck.gen_instrs('''b.raw(f"; {v:{'LDI   R1, 0x08'}}")\n''')
    assert [(i["m"], i["raw_ops"]) for i in ins] == [("LDI", ["R1", "0x08"])], ins
    # the same instruction written in two string expressions keeps both positions
    ins = ck.gen_instrs('b.raw("OUT   UIO_OUT, R3")\nb.raw(f"OUT   UIO_OUT, R3")\n'
                        'b.raw(f"""XOR   R3, R3\nOUT   UIO_OUT, R3""")\n')
    assert [(i["m"], i["no"]) for i in ins] == [("OUT", 1), ("OUT", 2), ("XOR", 3), ("OUT", 3)], ins


GEN_I2C_SR = "firmware/tools/gen_i2c_sr.py"
GEN_IDLE_OUT = 'b.raw("        OUT   UIO_OUT, R3")'
GEN_START_LDI = 'b.raw("        LDI   R3, 0x04        ; SCL high, SDA low")'


@case("I2C generator: an f-string prefix on the idle OUT gives the plain spelling's result")
def _(fx):
    clean_sites = clean_concrete_sites()
    path, original, start_no = anchor_site(fx, GEN_I2C_SR, GEN_START_LDI)
    # str.replace leaves the source untouched when its anchor is gone, which
    # would make both runs the plain spelling and the case vacuous
    assert original.count(GEN_IDLE_OUT) == 1, f"idle-write anchor is not unique in {GEN_I2C_SR}"

    def run(prefix: str, start_image: str) -> tuple[int, int, list[str]]:
        path.write_text(original.replace(
            GEN_IDLE_OUT, GEN_IDLE_OUT.replace('b.raw("', f'b.raw({prefix}"', 1), 1
        ).replace(GEN_START_LDI, GEN_START_LDI.replace("0x04", start_image), 1), encoding="utf-8")
        code, out = fx.run("--require-implemented")
        return code, concrete_sites(out), concrete_errors(out)

    plain, fstring = run("", "0x04"), run("f", "0x04")
    assert plain == fstring == (0, clean_sites, []), (plain, fstring, clean_sites)
    # the real START is still the second write: a wrong image fails at its own line
    plain, fstring = run("", "0x00"), run("f", "0x00")
    assert fstring == plain, (fstring, plain)
    assert plain[0] == 1 and plain[2] == [
        f"{GEN_I2C_SR}:{start_no}: START image 0x00 (SCL high, SDA low) "
        "but the table's SCL mask is 0x04"], plain


# Issue #665: the ps2 shift-signature scan and the dali RX tail check read
# the next *modeled* instructions after an `IN` and never consulted `gap`,
# so an unmodeled WAIT / NOP / branch between the `IN` and its recipe was
# stepped over (accepted) while a modeled no-op in the same slot failed it.
# Both now stop at the first modeled instruction with an unmodeled slot
# before it, the strict reading #664 chose for the swd/can samples. Each
# case edits one real site with every separator: all fail at that `IN`
# alone with the existing diagnostic, and the count stays the clean
# fixture's own (the site is counted whether or not its recipe follows).
PS2_TX_POLL = ("tw_poll:\n        IN    R3, UIO_IN\n        SHF   R3, LEFT\n"
               "        SHF   R3, LEFT")
recipe_gap_case(
    "PS/2 shift recipe: a WAIT between the IN and its first shift is not a recipe",
    "firmware/asm/ps2_device.asm", PS2_TX_POLL,
    "IN UIO_IN is followed by shifts []",
)
recipe_gap_case(
    "PS/2 shift recipe: a WAIT inside the shift run is not a recipe",
    "firmware/asm/ps2_device.asm", PS2_TX_POLL,
    "IN UIO_IN is followed by shifts [('LEFT', 1)]", after=2,
)
PS2_CLK_ALONE = ("        SHF   R3, LEFT         ; CLK (bit 2) -> bit 7\n"
                 "        SHF   R3, RIGHT\n        SHF   R3, RIGHT\n        SHF   R3, RIGHT\n"
                 "        SHF   R3, RIGHT\n        SHF   R3, RIGHT\n        SHF   R3, RIGHT\n"
                 "        SHF   R3, RIGHT        ; R3 = CLK\n")
operand_spelling_case("PS/2 shift recipe accepts lowercase shift directions",
                      "firmware/asm/ps2_device.asm", PS2_CLK_ALONE,
                      PS2_CLK_ALONE.replace("LEFT", "left").replace("RIGHT", "right"))
DALI_EARLY_SAMPLE = ("early_poll:\n        WAIT  243\n        IN    R3, UIO_IN\n"
                     "        SHF   R3, RIGHT\n        AND   R3, R1")
DALI_ASM = "firmware/asm/dali_master.asm"
recipe_gap_case(
    "DALI RX sample: a WAIT between the IN and its SHF is not a masked sample",
    DALI_ASM, DALI_EARLY_SAMPLE,
    "RX sample must isolate the table's dali.RX bit",
)
recipe_gap_case(
    "DALI RX sample: a WAIT between the SHF and its AND is not a masked sample",
    DALI_ASM, DALI_EARLY_SAMPLE,
    "RX sample must isolate the table's dali.RX bit", after=2,
)

operand_spelling_case("DALI counts the first TX write with a lowercase output port",
                      DALI_ASM, "OUT   UIO_OUT, R1", "OUT   uio_out, R1")
operand_spelling_case("DALI counts the early RX sample with a lowercase input port",
                      DALI_ASM, DALI_EARLY_SAMPLE, DALI_EARLY_SAMPLE.replace("UIO_IN", "uio_in"))
operand_spelling_case("DALI counts the early RX sample with a lowercase shift direction",
                      DALI_ASM, DALI_EARLY_SAMPLE, DALI_EARLY_SAMPLE.replace("RIGHT", "right"))
operand_spelling_case("DALI counts the early RX sample with a mixed-case shift direction",
                      DALI_ASM, DALI_EARLY_SAMPLE, DALI_EARLY_SAMPLE.replace("RIGHT", "RiGhT"))

DALI_SHIFT_DIRECTIONS = ("RIGHT", "right", "RiGhT")
DALI_RX_ERROR = "RX sample must isolate the table's dali.RX bit"


@case("DALI shift direction: every spelling assembles to the committed hex")
def _(fx):
    committed = (REPO_ROOT / "firmware/build/dali_master.hex").read_text(encoding="utf-8")
    for direction in DALI_SHIFT_DIRECTIONS:
        fx.reset()
        fx.mutate(DALI_ASM, DALI_EARLY_SAMPLE, DALI_EARLY_SAMPLE.replace("RIGHT", direction))
        with tempfile.TemporaryDirectory() as out_dir:
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "firmware/tools/asm.py"),
                 str(fx.path(DALI_ASM)), "--out-dir", out_dir],
                capture_output=True, text=True, check=False,
            )
            assert proc.returncode == 0, (direction, proc.stderr[-1500:])
            image = (Path(out_dir) / "dali_master.hex").read_text(encoding="utf-8")
        assert image == committed, direction


def dali_port_fault_case(name: str, anchor: str, port: str, old: str, new: str, error: str) -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        before_port = anchor[:anchor.index(port)]
        path, original, port_line = anchor_site(fx, DALI_ASM, anchor, before_port)
        for spelling in (port, port.lower()):
            faulty = anchor.replace(old, new).replace(port, spelling)
            path.write_text(original.replace(anchor, faulty), encoding="utf-8")
            expect_fail(fx, f"{DALI_ASM}:{port_line}: {error}",
                        "concrete-firmware-bench", "--require-implemented")


dali_port_fault_case(
    "DALI rejects an invalid TX image at the OUT with either port spelling",
    "LDI   R3, 0\n        OUT   UIO_OUT, R3\n        JMP   first_wait",
    "UIO_OUT", "LDI   R3, 0", "LDI   R3, 2", "TX pin image must be zero or 0x01",
)
dali_port_fault_case(
    "DALI rejects a reversed RX shift at the IN with either port spelling",
    DALI_EARLY_SAMPLE, "UIO_IN", "RIGHT", "LEFT", "RX sample must isolate the table's dali.RX bit",
)


@case("DALI rejects a left shift at the IN with either direction or port spelling")
def _(fx):
    path, original, in_no = anchor_site(
        fx, DALI_ASM, DALI_EARLY_SAMPLE, "early_poll:\n        WAIT  243\n")
    for left in ("LEFT", "left"):
        for port in ("UIO_IN", "uio_in"):
            faulty = DALI_EARLY_SAMPLE.replace("RIGHT", left).replace("UIO_IN", port)
            path.write_text(original.replace(DALI_EARLY_SAMPLE, faulty), encoding="utf-8")
            out = expect_fail(fx, f"{DALI_ASM}:{in_no}: {DALI_RX_ERROR}",
                              "concrete-firmware-bench", "--require-implemented")
            assert concrete_errors(out) == [f"{DALI_ASM}:{in_no}: {DALI_RX_ERROR}"], (left, port, out)


# CAN 2.0A (issue #584): DR 0010's can section records that the image uses
# UIO_DIR as scratch, pinned by CAN_UIO_DIR_WRITE_SITES = 7 sites and the
# setup immediate LDI <reg>, 0x05 before the first write. Both guards need
# negative evidence: a silent drift between can_2a.asm and the record must
# not pass the checker.
concrete_mutation_case(
    "CAN UIO_DIR scratch: an 8th WCTL site fails the DR 0010 record",
    "firmware/asm/can_2a.asm",
    "\tWCTL  UIO_DIR, R2\n\tRCTL  R1, PM_DATA_HI\n",
    "\tWCTL  UIO_DIR, R2\n\tWCTL  UIO_DIR, R2\n\tRCTL  R1, PM_DATA_HI\n",
    "8 `WCTL UIO_DIR` sites but DR 0010's can section records 7",
)

concrete_mutation_case(
    "CAN UIO_DIR scratch: a deleted 6th WCTL site fails the DR 0010 record",
    "firmware/asm/can_2a.asm",
    # The first site (and its LDI R2, 0x05 setup) stays, so only the count
    # guard fires; the anchor is the unique XOR-zeroed release site.
    "\tXOR   R2, R2\n\tWCTL  UIO_DIR, R2\n",
    "\tXOR   R2, R2\n",
    "6 `WCTL UIO_DIR` sites but DR 0010's can section records 7",
)

concrete_mutation_case(
    "CAN UIO_DIR scratch: a wrong first-site setup immediate fails",
    "firmware/asm/can_2a.asm",
    "\tLDI   R2, 0x05\n\tWCTL  UIO_DIR, R2\n",
    "\tLDI   R2, 0x06\n\tWCTL  UIO_DIR, R2\n",
    "the first `WCTL UIO_DIR` is not preceded by `LDI <reg>, 0x05`",
)


# Issue #668: the setup check read `ins[idx0 - 1]`, the previous *modeled*
# instruction, and never consulted `gap`, so an unmodeled WAIT between the
# `LDI R2, 0x05` and the first `WCTL UIO_DIR, R2` was stepped over and the
# setup accepted, while a modeled no-op in that slot failed it. The forward
# sites (#662, #664) read the flag on the consumer after the slot; here the
# consumer is the anchor itself, so it is the anchor's own `gap`. Either
# separator fails at the site with the existing diagnostic, and the count
# stays the clean fixture's own (the setup is a site either way).
@case("CAN UIO_DIR setup: a WAIT between the LDI and the first WCTL is not a setup")
def _(fx):
    rel = "firmware/asm/can_2a.asm"
    ldi, wctl = "\tLDI   R2, 0x05\n", "\tWCTL  UIO_DIR, R2\n"
    error = "the first `WCTL UIO_DIR` is not preceded by `LDI <reg>, 0x05`"
    n = clean_concrete_sites()
    path, original, _ = anchor_site(fx, rel, ldi + wctl)
    for sep in ("\tWAIT  1\n", "\tMOV   R2, R2\n"):
        path.write_text(original.replace(ldi + wctl, ldi + sep + wctl, 1), encoding="utf-8")
        code, out = fx.run("--require-implemented")
        assert code == 1 and "[concrete-firmware-bench] FAIL" in out, (sep, out)
        errs = concrete_errors(out)
        assert len(errs) == 1 and errs[0].startswith(f"{rel}: {error}"), (errs, sep, out)
        assert concrete_sites(out) == n, (sep, out)
    # the anchor as a file's first instruction has no predecessor at all:
    # the same diagnostic, not an exception
    ck = load_checker().Checker(fx.root, RECORD)
    ck.prof_can(rel, {}, wctl)
    assert any(e.startswith(f"{rel}: {error}") for e in ck.concrete.errors), ck.concrete.errors


# Issue #698: `prof_bench_can` re-implemented `check_pb` inline for RX_BIT
# without its `if want is None:` guard, so a table that places can.CAN_RXD on
# no pin raised TypeError instead of recording a concrete-layer error.
@case("CAN bench RX_BIT: no can.CAN_RXD pin in the table is an error, not a crash")
def _(fx):
    fx.mutate_table(lambda t: pin(t, "ui_in[0]")["protocol_roles"].update(can="unused"))
    mod = load_checker()
    ck = mod.Checker(fx.root, RECORD)
    ck.load_table()
    assert ck.pins and ck.role_pin("can", "CAN_RXD") is None, "the table still places can.CAN_RXD"
    try:
        ck.prof_bench_can("verification/test_firmware_can.py", {},
                          'TX_PIN, TX_BIT = "uo_out", 0\nRX_BIT = 0\n')
    except TypeError as exc:
        raise AssertionError(f"prof_bench_can raised {exc!r} for the missing pin") from exc
    assert ck.concrete.errors == [
        "verification/test_firmware_can.py: table has no can.CAN_RXD pin to compare with RX_BIT"
    ], ck.concrete.errors
    assert ck.concrete.sites == 2, ck.concrete.sites


# ------------------------------------------------- concrete: bench sites
concrete_mutation_case(
    "SPI bench CS/SCLK swap",
    "verification/test_firmware_spi.py",
    "CS_BIT, SCLK_BIT, MOSI_BIT = 0, 3, 1",
    "CS_BIT, SCLK_BIT, MOSI_BIT = 3, 0, 1",
    "verification/test_firmware_spi.py",
)

concrete_mutation_case(
    "SPI bench MISO pin/bit mutated",
    "verification/test_firmware_spi.py",
    'MISO_PIN, MISO_BIT = "uio_in", 2',
    'MISO_PIN, MISO_BIT = "uio_in", 3',
    "MISO_PIN/MISO_BIT",
)

concrete_mutation_case(
    "SPI bench grades a line captured on uo_out",
    "verification/test_firmware_spi.py",
    '"sclk": (LINE_PIN, SCLK_BIT)',
    '"sclk": ("uo_out", SCLK_BIT)',
    "SCLK_BIT (captured on uo_out) is uo_out[3]",
)


@case("SPI bench board wired with a literal pin, or uio_in written directly")
def _(fx):
    fx.mutate("verification/test_firmware_spi.py",
              "spi_board(dut, cs=CS_BIT, sclk=SCLK_BIT, mosi=MOSI_BIT, miso=MISO_BIT)",
              "spi_board(dut, cs=CS_BIT, sclk=SCLK_BIT, mosi=MOSI_BIT, miso=2)")
    expect_fail(fx, "spi_board(dut, cs=CS_BIT", "concrete-firmware-bench")
    fx.reset()
    fx.mutate("verification/test_firmware_spi.py", "            pads.drive(MISO_BIT, write)",
              "            dut.uio_in.value = write << 2")
    expect_fail(fx, "writes dut.uio_in directly", "concrete-firmware-bench")


concrete_mutation_case(
    "UART bench TX pin mutated",
    "verification/test_firmware_uart.py",
    'TX_PIN, TX_BIT = "uo_out", 0',
    'TX_PIN, TX_BIT = "uo_out", 4',
    "TX_PIN/TX_BIT",
)

concrete_mutation_case(
    "I2C bench SCL/SDA constants mutated",
    "verification/test_firmware_i2c.py",
    'SDA_PIN, SDA_BIT = "uio_out", 3',
    'SDA_PIN, SDA_BIT = "uio_out", 6',
    "SDA_PIN/SDA_BIT",
)

concrete_mutation_case(
    "I2C bench line read on the wrong port",
    "verification/test_firmware_i2c.py",
    'LINE_PIN = "uio_in"',
    'LINE_PIN = "uio_out"',
    "LINE_PIN",
)

concrete_mutation_case(
    "I2C bench grades a line captured on the wrong bit",
    "verification/test_firmware_i2c.py",
    '"sda": (LINE_PIN, SDA_BIT)',
    '"sda": (LINE_PIN, 6)',
    '"sda": (LINE_PIN, SDA_BIT) capture spec',
)

concrete_mutation_case(
    "I2C bench board wired with a literal pin",
    "verification/test_firmware_i2c.py",
    "i2c_board(dut, scl=SCL_BIT, sda=SDA_BIT)",
    "i2c_board(dut, scl=SCL_BIT, sda=6)",
    "i2c_board(dut, scl=SCL_BIT, sda=SDA_BIT)",
)

concrete_mutation_case(
    "I2C bench peripheral names a pad by literal",
    "verification/test_firmware_i2c.py",
    "pads.pull_low(SDA_BIT)",
    "pads.pull_low(6)",
    "pads.pull_low(6, ...)",
)

concrete_mutation_case(
    "I2C bench bypasses the pad model by writing uio_in",
    "verification/test_firmware_i2c.py",
    "                pads.pull_low(SDA_BIT)",
    "                pads.pull_low(SDA_BIT)\n                dut.uio_in.value = 0x01",
    "writes dut.uio_in directly",
)

concrete_mutation_case(
    "I2C SR bench peripheral drives a pad named by literal",
    "verification/test_firmware_i2c_sr.py",
    "pads.set_open_drain(SDA_BIT, sda_drive)",
    "pads.set_open_drain(6, sda_drive)",
    "pads.set_open_drain(6, ...)",
)

concrete_mutation_case(
    "I2C SR bench wires its own board",
    "verification/test_firmware_i2c_sr.py",
    "    pads = i2c_pads(dut).start()",
    "    pads = i2c_board(dut, scl=0, sda=6).start()",
    "i2c_pads(dut)",
)

concrete_mutation_case(
    "I2C SR bench does not import the capture specs",
    "verification/test_firmware_i2c_sr.py",
    "    CAPTURE_SPECS,\n",
    "",
    "does not import CAPTURE_SPECS",
)


@case("load bench MODE literal and serial position mutated")
def _(fx):
    fx.mutate("verification/test_protocol_emulator.py", "dut.ui_in.value = 0x80 | serial",
              "dut.ui_in.value = 0x80 | (serial << 1)")
    expect_fail(fx, "serial data driven on ui_in[1]", "concrete-firmware-bench")
    fx.reset()
    fx.mutate("verification/test_protocol_emulator.py", "dut.ui_in.value = 0x80 | serial",
              "dut.ui_in.value = 0x40 | serial")
    expect_fail(fx, "PROG_MODE", "concrete-firmware-bench")


concrete_mutation_case(
    "top-level program-load wiring mutated",
    "src/tt_um_2amlogic_protocol_emulator.v",
    ".serial_in    (ui_in[0])",
    ".serial_in    (ui_in[1])",
    "PROG_SER wired to ui_in[1]",
    layer="metadata-capability",
)


concrete_mutation_case(
    "ISA port table code mutated",
    "firmware/tools/asm.py",
    '"UO_OUT":  (0b10,',
    '"UO_OUT":  (0b11,',
    "ISA port UO_OUT",
)


# ------------------------------------------------- metadata (info.yaml)
@case("info.yaml pin key renamed / missing")
def _(fx):
    fx.mutate("info.yaml", "  uo[3]:", "  uo[33]:")
    out = expect_fail(fx, "pinout key uo[3] missing", "metadata-capability")
    assert "unexpected pinout key uo[33]" in out, out


concrete_mutation_case(
    "info.yaml duplicate key",
    "info.yaml",
    '  ui[2]: "ISA input port 00 bit 2 (read by IN Rd, 00)"',
    '  ui[1]: "ISA input port 00 bit 1 (read by IN Rd, 00)"',
    "duplicate pinout key ui[1]",
    layer="metadata-capability",
)

concrete_mutation_case(
    "info.yaml pin under the wrong direction section",
    "info.yaml",
    "  # Outputs\n",
    "  # Bidirectional pins\n",
    "wrong direction section",
    layer="metadata-capability",
)

concrete_mutation_case(
    "info.yaml generic label replaced by a concrete claim the table lacks",
    "info.yaml",
    'ui[1]: "ISA input port 00 bit 1 (read by IN Rd, 00)"',
    'ui[1]: "ISA input port 00 bit 1 (read by IN Rd, 00); SPI MISO"',
    "claims protocol role MISO",
    layer="metadata-capability",
)


@case("info.yaml concrete claim that the table does assign is accepted")
def _(fx):
    fx.mutate("info.yaml", 'uo[0]: "ISA output port 10 bit 0 (driven by OUT 10, Rs;',
              'uo[0]: "ISA output port 10 bit 0, UART TX (driven by OUT 10, Rs;')
    code, out = fx.run()
    assert code == 0, out


concrete_mutation_case(
    "info.yaml keeps a moved SPI role on its old pin",
    "info.yaml",
    'uo[1]: "ISA output port 10 bit 1 (driven by OUT 10, Rs)"',
    'uo[1]: "ISA output port 10 bit 1 (driven by OUT 10, Rs); SPI SCLK"',
    "uo[1] claims protocol role SCLK",
    layer="metadata-capability",
)

concrete_mutation_case(
    "info.yaml load label missing",
    "info.yaml",
    "PROG_MODE:",
    "MODE:",
    "omits PROG_MODE",
    layer="metadata-capability",
)

concrete_mutation_case(
    "info.yaml generic port label wrong",
    "info.yaml",
    "ISA output port 10 bit 5",
    "ISA output port 01 bit 5",
    "generic ISA capability label",
    layer="metadata-capability",
)


# ---------------------------------------------------------- table schema
@case("schema: unsupported CAN role")
def _(fx):
    fx.mutate_table(lambda t: t["phases"]["can"].append("BOGUS"))
    expect_vocabulary_errors(fx, ["can"])


@case("schema: CAN vocabulary error precedes Modbus vocabulary error")
def _(fx):
    def add_unsupported_roles(table):
        for phase in ("modbus", "can"):
            table["phases"][phase].append("BOGUS")

    fx.mutate_table(add_unsupported_roles)
    expect_vocabulary_errors(fx, ["can", "modbus"])


table_mutation_case(
    "schema: missing pin",
    lambda t: t["pins"].remove(pin(t, "uio[3]")),
    "missing pin uio[3]",
)

table_mutation_case(
    "schema: duplicate pin",
    lambda t: t["pins"].append(dict(pin(t, "uio[3]"))),
    "duplicate entry for uio[3]",
)

table_mutation_case(
    "schema: unknown port",
    lambda t: pin(t, "uio[3]").update(port="uiox"),
    "unknown port 'uiox'",
)

table_mutation_case(
    "schema: bit out of range",
    lambda t: pin(t, "uio[3]").update(bit=9),
    "out of range",
)


@case("schema: contradictory electrical role")
def _(fx):
    # a fixed (non-runtime) role cannot carry push-pull SCLK and open-drain SDA
    fx.mutate_table(lambda t: pin(t, "uio[3]").update(electrical_role="push_pull"))
    out = expect_fail(fx, "uio[3]: SDA (i2c_transfer) needs open_drain", "schema")
    assert "contradictory driven roles" in out, out
    fx.reset()
    fx.mutate_table(lambda t: pin(t, "uo_out[0]").update(electrical_role="open_drain"))
    expect_fail(fx, "dedicated output must be push_pull", "schema")


table_mutation_case(
    "schema: declared mask disagrees with derived mask",
    lambda t: t.update(open_drain_mask="0x80"),
    "open_drain_mask 0x80 != 0x00",
)


@case("schema: declared pin_modes disagree with the runtime pins' roles")
def _(fx):
    fx.mutate_table(lambda t: t["pin_modes"]["spi"].update(uio_dir="0x0F"))
    expect_fail(fx, "table.pin_modes.spi.uio_dir 0x0F != 0x0B", "schema")
    fx.reset()
    fx.mutate_table(lambda t: t.pop("pin_modes"))
    expect_fail(fx, "runtime pins need a top-level `pin_modes`", "schema")


table_mutation_case(
    "schema: runtime electrical role off uio",
    lambda t: pin(t, "uo_out[5]").update(electrical_role="runtime"),
    "uo_out[5]: electrical_role runtime (DR 0012 pin mode) exists only on uio",
)


@case("schema: shared pad without rationale")
def _(fx):
    fx.mutate_table(lambda t: pin(t, "uio[2]").update(shared_pin_rationale=""))
    expect_fail(fx, "uio[2]: input role shares a driven pad but has no shared_pin_rationale", "schema")
    fx.reset()
    fx.mutate_table(lambda t: pin(t, "uio[3]").update(shared_pin_rationale=""))
    expect_fail(fx, "uio[3]: runtime pin is open_drain and push_pull in different phases", "schema")


table_mutation_case(
    "schema: unsupported extraction pattern",
    lambda t: t["inventory"][0]["patterns"].append("regex_everything"),
    "unsupported extraction pattern 'regex_everything'",
)


@case("schema: inventory file missing from the tree")
def _(fx):
    fx.path("firmware/asm/spi_mode2.asm").unlink()
    expect_fail(fx, "firmware/asm/spi_mode2.asm", "schema")


@case("schema: uninventoried committed firmware file")
def _(fx):
    fx.path("firmware/asm/uart_rx_57600.asm").write_text("HALT\n", encoding="utf-8")
    expect_fail(fx, "firmware/asm/uart_rx_57600.asm: committed firmware file is not in the inventory", "schema")


@case("schema: protocol role placed twice or not at all")
def _(fx):
    fx.mutate_table(lambda t: pin(t, "uo_out[3]")["protocol_roles"].update(spi_transfer="MOSI"))
    expect_fail(fx, "role MOSI placed on", "schema")
    fx.reset()
    fx.mutate_table(lambda t: pin(t, "uio[1]")["protocol_roles"].update(spi_transfer="unused"))
    expect_fail(fx, "role MOSI placed on no pin", "schema")


concrete_mutation_case(
    "schema: no pin-roles fence",
    RECORD,
    "```json pin-roles",
    "```json",
    "expected exactly one",
    layer="schema",
)


# ---------------------------------- proposed moves fail concrete, not schema
@case("table moves SCLK: schema passes, concrete firmware/bench fails (documented outcome)")
def _(fx):
    def f(t):
        pin(t, "uio[3]")["protocol_roles"]["spi_transfer"] = "unused"
        pin(t, "uio[5]")["protocol_roles"]["spi_transfer"] = "SCLK"
        pin(t, "uio[5]")["electrical_role"] = "runtime"
        t["pin_modes"]["spi"]["uio_dir"] = "0x23"
    fx.mutate_table(f)
    code, out = fx.run()
    assert code == 1, out
    assert "[schema] PASS" in out and "[concrete-firmware-bench] FAIL" in out, out
    assert "spi_mode0.asm" in out and "test_firmware_spi.py" in out, out


@case("table moves SPI MISO to ui_in[1]: SPI asm and bench fail by file")
def _(fx):
    def f(t):
        pin(t, "uio[2]")["protocol_roles"]["spi_transfer"] = "unused"
        # the rationale is emptied below, so the push-pull swd.SWCLK role
        # must move off uio[2] too (mixed drive kinds need the rationale,
        # and the phase still needs its pin; #452)
        pin(t, "uio[2]")["protocol_roles"]["swd"] = "unused"
        pin(t, "uio[0]")["protocol_roles"]["swd"] = "SWCLK"
        t["pin_modes"]["swd"]["uio_dir"] = "0x09"
        pin(t, "uio[2]")["shared_pin_rationale"] = ""
        pin(t, "ui_in[1]")["protocol_roles"]["spi_transfer"] = "MISO"
    fx.mutate_table(f)
    code, out = fx.run()
    assert code == 1 and "[schema] PASS" in out, out
    assert "MISO" in out and "spi_mode3.asm" in out, out


# ------------------------------------------------------ concrete: port roles
@case("SPI result write is optional: an image without it passes")
def _(fx):
    fx.mutate("firmware/asm/spi_mode0.asm", "OUT   UO_OUT, R0          ; ECHO the assembled RX byte",
              "OUT   UIO_OUT, R0          ; ECHO the assembled RX byte")
    code, out = fx.run()
    assert code == 0, out


concrete_mutation_case(
    "SPI transfer output is required: writing only the result port fails",
    "firmware/asm/spi_mode0.asm",
    "OUT   UIO_OUT, ",
    "OUT   UO_OUT, ",
    "firmware/asm/spi_mode0.asm: no OUT to port UIO_OUT; the table assigns pins on it",
    count=100,
)


@case("SPI on the wrong ports: all four port diagnostics report, in order")
def _(fx):
    fx.mutate("firmware/asm/spi_mode1.asm", "OUT   UIO_OUT, ", "OUT   UI_IN, ", count=100)
    fx.mutate("firmware/asm/spi_mode1.asm", "IN    R3, UIO_IN", "IN    R3, UI_IN", count=100)
    expect_ordered(fx,
                   "firmware/asm/spi_mode1.asm: OUT to port UI_IN; "
                   "the table allows ['UIO_OUT', 'UO_OUT'] for this profile",
                   "firmware/asm/spi_mode1.asm: no OUT to port UIO_OUT; the table assigns pins on it",
                   "firmware/asm/spi_mode1.asm: IN from port UI_IN; "
                   "the table allows ['UIO_IN'] for this profile",
                   "firmware/asm/spi_mode1.asm: no IN from port UIO_IN; the table assigns pins on it")


# ------------------------------------------- the Checker's state is declared
@case("structure: every Checker instance attribute is declared in __init__")
def _(fx):
    """Attributes created outside `__init__` make the layered order
    (`load_table` -> `run_inventory` -> `implementation`) a hidden protocol: no
    reader of a `prof_*` method can tell which state is live at that point
    without tracing `run()` by hand, and two readers of the same attribute can
    disagree about whether it exists. Declaring every attribute in `__init__`
    with its empty/None default is what makes that order checkable, so this
    case fails if a new attribute is introduced by assignment elsewhere."""
    cls = next(n for n in ast.walk(ast.parse(CHECKER.read_text(encoding="utf-8")))
               if isinstance(n, ast.ClassDef) and n.name == "Checker")

    def stores(node) -> list[tuple[str, int]]:
        """Every `self.X = ...` / `self.X: T = ...` / `self.X += ...` in `node`."""
        out = []
        for n in ast.walk(node):
            if isinstance(n, ast.Assign):
                targets = n.targets
            elif isinstance(n, (ast.AugAssign, ast.AnnAssign)):
                targets = [n.target]
            else:
                continue
            for t in targets:
                for sub in ast.walk(t):
                    if (isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name)
                            and sub.value.id == "self"):
                        out.append((sub.attr, sub.lineno))
        return out

    methods = [m for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
    init = next(m for m in methods if m.name == "__init__")
    declared = {attr for attr, _ in stores(init)}
    undeclared = sorted(
        f"self.{attr} ({m.name}:{line})"
        for m in methods if m.name != "__init__"
        for attr, line in stores(m) if attr not in declared
    )
    assert not undeclared, (
        f"{CHECKER.name}: Checker attribute(s) assigned outside __init__; declare "
        f"them there with their empty/None defaults: {undeclared}"
    )


@case("structure: every prof_* handler is classified by METADATA_PROFILES")
def _(fx):
    """`run_inventory` picks the layer a missing inventory file is reported on
    with one dispatch -- `self.meta if prof in METADATA_PROFILES else
    self.concrete` -- so the profile -> layer mapping is declared in that one
    constant. A wrong choice attributes the diagnostic to the wrong one of
    DR 0010's four reported results (the `info` profile's missing `info.yaml`
    would be blamed on `concrete-firmware-bench` instead of
    `metadata-capability`) while every behavioural case stays green: the CLI
    reports an absent file during schema validation and returns before this
    dispatch. So this case imports the shipped checker by path and calls
    `Checker.run_inventory()` itself, on one missing path per handler with a
    nonempty `patterns` list, and asserts which layer reports each filename.
    The two lists below stay independent of the shipped constant -- an
    explicit decision for every `prof_*` handler -- and an AST check keeps
    the dispatch reading that constant rather than a bare literal that would
    leave it, and this partition, dead code."""
    mod = load_checker()
    handlers = {n for n in dir(mod.Checker) if n.startswith("prof_")}

    # The committed ground truth (DR 0010): `info` reads `info.yaml`, a
    # metadata document; every other inventoried profile's source file is
    # firmware, bench or RTL, and its missing file reports on
    # concrete-firmware-bench.
    metadata = {"prof_info"}
    concrete = {
        "prof_uart_tx", "prof_uart_rx", "prof_spi", "prof_i2c", "prof_i2c_gen",
        "prof_demo", "prof_ws2812", "prof_ps2", "prof_onewire", "prof_dmx512", "prof_nec_ir",
        "prof_nec_ir_rx",
        "prof_swd", "prof_can", "prof_modbus", "prof_i2s", "prof_bench_i2s",
        "prof_bench_can", "prof_bench_uart", "prof_bench_dmx512", "prof_bench_ws2812",
        "prof_bench_nec_ir", "prof_bench_nec_ir_rx", "prof_bench_modbus",
        "prof_bench_ps2", "prof_bench_onewire", "prof_bench_swd", "prof_bench_spi",
        "prof_bench_i2c", "prof_bench_i2c_sr", "prof_bench_load", "prof_top",
        "prof_core", "prof_isa_ports", "prof_dali", "prof_bench_dali",
        "prof_usb_ls_tx", "prof_bench_usb_ls",
        "prof_i2s_rx", "prof_bench_i2s_rx",
    }

    classified = metadata | concrete
    assert classified == handlers, (
        f"{CHECKER.name}: prof_* handler name(s) {sorted(classified ^ handlers)} are "
        "classified here but have no method, or shipped but unclassified; add each new "
        "handler to `metadata` (metadata source) or `concrete` (firmware/bench/RTL "
        "source), and drop names whose method is gone"
    )
    declared = {f"prof_{p}" for p in getattr(mod, "METADATA_PROFILES", ())}
    assert declared == metadata, (
        f"{CHECKER.name}: METADATA_PROFILES names {sorted(declared)} where this case "
        f"classifies {sorted(metadata)} as metadata sources; reconcile the two"
    )

    fn = getattr(mod.Checker, "run_inventory", None)
    assert fn is not None, (
        f"{CHECKER.name}: Checker.run_inventory moved; teach this case its new home"
    )
    dispatch = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    assert any(isinstance(n, ast.Name) and n.id == "METADATA_PROFILES"
               for n in ast.walk(dispatch)), (
        f"{CHECKER.name}: Checker.run_inventory does not reference METADATA_PROFILES; "
        "the missing-file layer dispatch has drifted back to a literal and the "
        "constant -- with this case's handler partition -- is dead code"
    )

    empty = fx.path("empty-tree")
    empty.mkdir()
    ck = mod.Checker(empty, RECORD)
    ck.inv = {
        f"missing/{h}.txt": {"file": f"missing/{h}.txt",
                             "profile": h[len("prof_"):], "patterns": ["any"]}
        for h in sorted(handlers)
    }
    ck.run_inventory()

    def reported(layer) -> list[str]:
        """The inventory paths `layer` reports a missing file for, sorted."""
        return sorted(e.split(": ", 1)[0] for e in layer.errors)

    assert ck.schema.errors == [], ck.schema.errors
    for layer, expected in ((ck.meta, metadata), (ck.concrete, concrete)):
        want = sorted(f"missing/{h}.txt" for h in expected)
        assert reported(layer) == want, (
            f"{CHECKER.name}: [{layer.name}] reports missing {reported(layer)}; "
            f"expected {want}"
        )


@case("summary: a schema failure still prints a complete JSON summary")
def _(fx):
    """`--format json` reaches `summary()` even when `load_table()` failed and
    `run()` returned before the schema layer filled its derived state. The
    summary must still carry every key at its declared default -- this is the
    path the checker used to defend with a `getattr` on one of them."""
    fx.mutate_table(lambda t: t.pop("open_drain_mask"))
    code, out = fx.run("--format", "json")
    assert code == 1, out
    doc = json.loads(out)
    assert doc["open_drain_mask"] == "0x00", out
    assert doc["record"] == RECORD, out
    assert doc["layers"]["schema"]["ok"] is False, out
    assert "table: missing top-level key 'open_drain_mask'" in doc["layers"]["schema"]["errors"], out
    assert doc["layers"]["concrete-firmware-bench"]["sites_checked"] == 0, out
    assert doc["unwired_electrical_roles"] == [], out


# Issue #711: `firmware/tools/asm.py:_parse_ctl` assembles a `WCTL` control
# register written by name or by any decimal / `0x`-hex index to the same
# word (`WCTL 1, R3` IS `WCTL UIO_OD, R3`), but each WCTL check matched its
# own string (`== "PM_ADDR"`, `in ("UIO_OD", "0X01")`, ...), so an index
# spelling passed every one of them. All six sites now read the operand
# through `ctl_reg_name`, so the checker sees what the assembler assembles.
# Every case edits a real site and runs the REAL shipped script.
DIR_IDX = ("0", "00", "0x0", "0X00")
OD_IDX = ("1", "01", "0x1", "0X01")
PM_IDX = ("2", "02", "0x2", "0X02")


@case("ctl_reg_name: a control register's name and every index spelling the assembler accepts agree")
def _(fx):
    ctl_reg_name = load_checker().ctl_reg_name
    for name, indices in (("UIO_DIR", DIR_IDX), ("UIO_OD", OD_IDX), ("PM_ADDR", PM_IDX)):
        for tok in (name, name.lower(), *indices):
            assert ctl_reg_name(tok) == name, (tok, ctl_reg_name(tok))
    # a register no WCTL check names answers None by name and by index alike
    for tok in ("PM_DATA_HI", "3", "0x03", "LINE_CFG", "0x16", "0x", "0x1G", "UIO_DIRX", "-1"):
        assert ctl_reg_name(tok) is None, (tok, ctl_reg_name(tok))


def wctl_index_edits(fx: Fixture, rel: str, indices: tuple[str, ...], old: str, new_fmt: str,
                     *, want: int | None = 1, last: bool = False):
    """Rewrite `old` in `rel` for each index spelling, yielding `(idx, line_no)`."""
    path = fx.path(rel)
    original = path.read_text(encoding="utf-8")
    if last:
        head, sep, tail = original.rpartition(old)
        assert sep, f"{old!r} not found in {rel}"
        no, make = head.count("\n") + 1, lambda idx: head + new_fmt.format(idx=idx) + tail
    else:
        assert (old in original) if want is None else (original.count(old) == want), (rel, old)
        no = original[:original.index(old)].count("\n") + 1
        make = lambda idx: original.replace(old, new_fmt.format(idx=idx), 1 if want in (None, 1) else -1)
    try:
        for idx in indices:
            path.write_text(make(idx), encoding="utf-8")
            yield idx, no
    finally:
        path.write_text(original, encoding="utf-8")


def expect_wctl_incomplete(fx: Fixture, idx: str, needle: str, forbidden: str | None = None) -> None:
    _, out = fx.run()
    assert needle in out and "[implementation] INCOMPLETE: 1" in out, (idx, out)
    assert forbidden is None or forbidden not in out, (idx, out)
    expect_fail(fx, "--require-implemented: FAIL", None, "--require-implemented")


def wctl_index_accept_case(name: str, rel: str, old: str, new_fmt: str,
                           indices: tuple[str, ...], want) -> None:
    @case(name)
    def check(fx: Fixture) -> None:
        clean_sites = clean_concrete_sites()
        n = want() if callable(want) else want
        for idx, _ in wctl_index_edits(fx, rel, indices, old, new_fmt, want=n):
            code, out = fx.run("--require-implemented")
            assert code == 0 and "--require-implemented: PASS" in out, (idx, out)
            assert concrete_sites(out) == clean_sites, (idx, out)


@case("WCTL index: a UART RX program that enables a uio pin by index is a hazard")
def _(fx):
    # Issue #154's bench-debug guard matched the two-digit "0X00" / "0X01"
    # only, so `WCTL 1, R3` -- UIO_OD to the assembler -- passed
    # --require-implemented with the debug values free to reach the pads.
    rel = "firmware/asm/uart_rx.asm"
    anchor = next(l for l in fx.path(rel).read_text(encoding="utf-8").splitlines()
                  if l.strip().startswith("LDI")) + "\n"
    for indices, name in ((DIR_IDX, "UIO_DIR"), (OD_IDX, "UIO_OD")):
        for idx, _ in wctl_index_edits(fx, rel, indices, anchor, anchor + "        WCTL  {idx}, R1\n", want=None):
            expect_wctl_incomplete(
                fx, idx, f"uart_rx.asm writes bench-debug values to UIO_OUT and also writes {name}:",
                forbidden="also writes 0X")


@case("WCTL index: an SWD program that writes UIO_OD by index fails both layers")
def _(fx):
    # `WCTL 1, R3` in place of the probe's last `WCTL UIO_DIR, R3` was
    # neither a UIO_OD write (prof_swd) nor a pin-mode register write
    # (runtime_pin_mode): 0 errors, 0 unwired.
    rel = "firmware/asm/swd_probe.asm"
    for idx, _ in wctl_index_edits(fx, rel, OD_IDX, "WCTL  UIO_DIR, R3", "WCTL  {idx}, R3", last=True):
        out = expect_fail(fx, f"{rel}: writes WCTL UIO_OD; the swd profile drives push-pull only",
                          "concrete-firmware-bench")
        assert f"{rel}: writes UIO_OD, but the table's swd profile drives no open-drain pin" in out, (idx, out)


@case("WCTL index: an SWD UIO_DIR value written by index is checked")
def _(fx):
    # `LDI R3, 0xFF; WCTL 0, R3` was no UIO_DIR site at all, so the release
    # value walked past prof_swd (0 errors).
    rel = "firmware/asm/swd_probe.asm"
    old = ("        LDI   R3, 0x04         ; direction: SWCLK only\n"
           "        WCTL  UIO_DIR, R3      ; release SWDIO for the target\n")
    for _, no in wctl_index_edits(fx, rel, DIR_IDX, old,
                                  "        LDI   R3, 0xFF         ; (mutated)\n        WCTL  {idx}, R3\n"):
        expect_fail(fx, f"ERROR: {rel}:{no}: WCTL UIO_DIR writes 0xFF; the probe "
                        "uses 0x04 (SWDIO released) and 0x0C (both driven)", "concrete-firmware-bench")


@case("WCTL index: an SPI program that writes UIO_OD by index is unwired")
def _(fx):
    # runtime_pin_mode matched `in (name, CTL_INDEX[name])`, i.e. the
    # two-digit "0X00" / "0X01" only, so `WCTL 1, R3` was no pin-mode write.
    halt = "        HALT                   ; freeze the core with the echo held\n"
    for idx, _ in wctl_index_edits(fx, "firmware/asm/spi_mode0.asm", OD_IDX, halt,
                                   "        LDI   R3, 0xFF\n        WCTL  {idx}, R3\n" + halt):
        expect_wctl_incomplete(
            fx, idx, "spi_mode0.asm: writes UIO_OD, but the table's spi profile drives no open-drain pin")


@case("WCTL index: an 8th CAN UIO_DIR scratch write by index fails the DR 0010 count")
def _(fx):
    # prof_can matched `== "UIO_DIR"` only, so `WCTL 0x00, R3` and `WCTL 0, R3`
    # were invisible to CAN_UIO_DIR_WRITE_SITES.
    for _, _ in wctl_index_edits(fx, "firmware/asm/can_2a.asm", DIR_IDX,
                                 "\tWAIT  255\t; bus idle before this node's SOF\n", "\tWCTL  {idx}, R3\n"):
        expect_fail(fx, "8 `WCTL UIO_DIR` sites but DR 0010's can section records 7", "concrete-firmware-bench")


# Conversely `WCTL 0x00, R2` in place of the first `WCTL UIO_DIR, R2`
# assembles to the same hex yet failed the count and the setup check.
wctl_index_accept_case(
    "WCTL index: the CAN UIO_DIR scratch writes by index count and set up like their name",
    "firmware/asm/can_2a.asm", "\tWCTL  UIO_DIR, ", "\tWCTL  {idx}, ", DIR_IDX,
    lambda: load_checker().CAN_UIO_DIR_WRITE_SITES)

# prof_i2s matched `== "PM_ADDR"` only, so `WCTL 2, R1` (byte-identical
# hex) failed the pin-image check at the setup load and the ALU-mask
# check at the s12 wrap.
wctl_index_accept_case(
    "WCTL index: an I2S PM_ADDR write by index is the table-base write",
    "firmware/asm/i2s_tx.asm", "WCTL  PM_ADDR, R1", "WCTL  {idx}, R1", PM_IDX, 2)


# ----------------------------------------- issue #907: i2s_rx & bench_i2s_rx
concrete_mutation_case(
    "I2S RX BCLK mask LDI mutated",
    "firmware/asm/i2s_rx.asm",
    "LDI   R1, 0x08          ; BCLK bit mask on ui_in[3] (held constant in R1)",
    "LDI   R1, 0x02          ; BCLK bit mask on ui_in[3] (held constant in R1)",
    "RX_BCLK mask",
)

concrete_mutation_case(
    "I2S RX WS mask LDI mutated",
    "firmware/asm/i2s_rx.asm",
    "LDI   R2, 0x04          ; WS mask on ui_in[2]",
    "LDI   R2, 0x02          ; WS mask on ui_in[2]",
    "I2S RX mask",
)

concrete_mutation_case(
    "I2S RX one-hot byte strobe mutated",
    "firmware/asm/i2s_rx.asm",
    "LDI   R2, 0x80          ; R_LO_STB on uio[7] (1 cycle after UO_OUT)",
    "LDI   R2, 0x01          ; R_LO_STB on uio[7] (1 cycle after UO_OUT)",
    "pattern i2s_rx_strobes",
)

concrete_mutation_case(
    "I2S RX bench WS_BIT mutated",
    "verification/test_firmware_i2s_rx.py",
    'WS_PIN, WS_BIT = "ui_in", 2',
    'WS_PIN, WS_BIT = "ui_in", 1',
    "WS_PIN/WS_BIT is ui_in[1] but the table assigns i2s_rx.RX_WS to ui_in[2]",
)

concrete_mutation_case(
    "I2S RX bench strobe bit mutated",
    "verification/test_firmware_i2s_rx.py",
    "L_HI_STB_BIT, L_LO_STB_BIT, R_HI_STB_BIT, R_LO_STB_BIT = 4, 5, 6, 7",
    "L_HI_STB_BIT, L_LO_STB_BIT, R_HI_STB_BIT, R_LO_STB_BIT = 0, 5, 6, 7",
    "L_HI_STB_BIT is uio[0] but the table assigns i2s_rx.L_HI_STB to uio[4]",
)


@case("I2S RX UIO_DIR mismatch fails --require-implemented")
def _(fx):
    fx.mutate(
        "firmware/asm/i2s_rx.asm",
        "LDI   R2, 0xF0          ; L_HI_STB..R_LO_STB on uio[4..7]",
        "LDI   R2, 0x70          ; L_HI_STB..R_LO_STB on uio[4..7]",
    )
    code, out = fx.run("--require-implemented")
    assert code == 1 and "table push-pull mask is 0xF0" in out, out


def main() -> int:
    for run in CASES:
        run()
    failed = [r for r in _results if not r[1]]
    for name, ok, msg in _results:
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
        if not ok:
            print("     " + msg.replace("\n", "\n     "))
    print(f"{len(_results) - len(failed)}/{len(_results)} cases behave as specified")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
