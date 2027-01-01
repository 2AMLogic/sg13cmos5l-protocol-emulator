"""Regrade archived gate-level and SDF runs after a CLI-only loadseq change.

Run from the repository root with Python 3.12 and cocotb 2.1.0. The old
loader is read from the reviewed commit, with its original input hash checked
before import. The archived netlist simulations supply the pin observations.
"""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from xml.etree import ElementTree

sys.path[:0] = ["verification", "firmware/tools", "flow", "scripts"]
import check_test_results
import loadseq
import post_layout_eth_10bt
import test_boot_uart as uart
import test_multi_engine_eth_10bt as eth

RECORDS = Path("verification/records")
GATE = RECORDS / "firmware-gate-level/artifacts/20261228-205300-222e0d4"
SDF = RECORDS / "post-layout-sdf-regression/artifacts/20261228-204600-222e0d4"
LOADER = "firmware/tools/loadseq.py"
PREVIOUS = "b99f490977adeee2e19ada366756b2f088b3630b"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def imported_code(source):
    """Exclude only the module docstring and the CLI validation path."""
    tree = ast.parse(source)
    return [ast.dump(node) for node in tree.body[1:]
            if not (isinstance(node, ast.FunctionDef) and node.name in {"main", "check_image"})]


def previous_loader():
    source = subprocess.check_output(["git", "show", f"{PREVIOUS}:{LOADER}"])
    digest = hashlib.sha256(source).hexdigest()
    require(digest == "cf52854bf1d00d17aec624265e965c8fd0a44c7cd171ee15f12c2cf05f624574",
            "original loader hash mismatch")
    current = Path(LOADER).read_bytes()
    require(imported_code(source) == imported_code(current), "imported loader logic changed")
    print("Identical loader AST outside the docstring, main and check_image")
    print("Previous SHA-256", digest)
    print("Current SHA-256", hashlib.sha256(current).hexdigest())
    old = ModuleType("previous_loadseq")
    old.__file__ = str(Path(LOADER).resolve())
    exec(compile(source, LOADER, "exec"), old.__dict__)
    return old


def grade_gate(old):
    # The exact image set in test_boot_image_chain_and_host_agreement.
    images = [[0], [0x1234, 0xABCD], uart.padded(uart.probe_image()[0], 40, 7)]
    images += [uart.committed_words(s) for s in ("uart_tx", "spi_mode0", "i2c_fast", "demo_roundtrip")]
    images.append(uart.padded([], 256, 9))
    for words in images:
        frame = loadseq.uart_frame(words)
        require(frame == old.uart_frame(words) == uart.host.frame(words), "UART frame mismatch")
        print("UART frame", len(words), "words", hashlib.sha256(frame).hexdigest())

    runs = json.loads((GATE / "summary.json").read_text())["runs"]
    tags = {"golden": "pass", "negative-control": "mutant", "negative-control-pad": "mutant-pad"}
    golden = controls = 0
    for run in runs:
        xml = (GATE / f"{tags[run['kind']]}-{run['module']}-results.xml").read_text()
        passed, _ = check_test_results.evaluate(xml)
        tests = ElementTree.fromstring(xml).findall(".//testcase")
        failures = sum(t.find("failure") is not None or t.find("error") is not None for t in tests)
        require(len(tests) > 0 and not any(t.find("skipped") is not None for t in tests), run)
        require(run["as_required"] and run["result"].startswith(f"tests={len(tests)} failed={failures} "), run)
        if run["kind"] == "golden":
            require(passed and failures == 0, run)
            golden += len(tests)
        else:
            require(not passed and failures > 0, run)
            controls += 1
        print(run["kind"], run["module"], len(tests), "tests", failures, "failures")
    require((len(runs), golden, controls) == (25, 79, 14), "incomplete gate-level archive")
    print("PASS: 79 golden tests and 14 negative controls")


def ethernet_cases():
    # test_multi_engine_eth_10bt supplies the program pair, repeat and five mutants.
    yield "frame", eth.SOURCES
    yield "repeat", {side: eth.replace_once(eth.replace_once(text, "LDI   R1, 13", "LDI   R1, 1"),
                                            "LDI   R2, 0\n", "LDI   R2, 1\n")
                     for side, text in eth.SOURCES.items()}
    for name, (side, before, after) in eth.MUTANTS.items():
        yield name, {**eth.SOURCES, side: eth.replace_once(eth.SOURCES[side], before, after)}
    yield "wrong CRC seed", {side: text.replace("WCTL  CRC_STATE, R0", "WCTL  CRC_POLY, R0", 1)
                             for side, text in eth.SOURCES.items()}
    yield "wrong CRC polynomial", {side: eth.replace_once(text, "LDI   R0, 0x20", "LDI   R0, 0x21")
                                   for side, text in eth.SOURCES.items()}


def grade_sdf(old):
    for name, sources in ethernet_cases():
        words = {0: eth.assemble(sources["p"]), 1: eth.assemble(sources["n"])}
        steps = loadseq.generate_multibank_steps(words)
        require(steps == old.generate_multibank_steps(words), name)
        print(name, len(steps), "pin steps", hashlib.sha256(b"".join(map(bytes, steps))).hexdigest())

    post_layout_eth_10bt.register()
    results = json.loads((SDF / "results.json").read_text())
    require(len(results["runs"]) == 3, "incomplete SDF archive")
    for run in results["runs"]:
        corner = run["corner"]
        envelope = json.loads((SDF / f"{corner}-klt-functional-verification.published.json").read_text())
        report = json.loads((SDF / f"{corner}-protocol-report.json").read_text())
        grade = post_layout_eth_10bt.grade(corner, envelope, run["run_rc"], report, run["elapsed_s"],
                                         results["alignment"]["output_delay_ns"])
        require(grade == run and grade["verdict"] == "pass", grade)
        print(corner, grade["verdict"], envelope["passed_count"], "tests")


if __name__ == "__main__":
    old = previous_loader()
    {"gate": grade_gate, "sdf": grade_sdf}[sys.argv[1]](old)
