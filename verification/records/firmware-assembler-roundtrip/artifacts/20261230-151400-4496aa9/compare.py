"""Compare the encoder at the reviewed head with the DR 0037 lint correction.

Run from the repository root at the successor revision. The AST check covers
generated sources too. The corpus check exercises both implementations and
compares their complete instruction listings, labels and cycle sections.
"""
import ast
import hashlib
import functools
import json
import subprocess
import sys
import tarfile
import types
from dataclasses import asdict
from pathlib import Path

BASE = "c592bf87118db2811e0cf3808359fa00691fed4a"
TOOLS = Path("firmware/tools")
ARCHIVE = Path("verification/records/random-regression/artifacts/20261228-122100-02a0f10/seed-20261009.tar.gz")


def source(name, before):
    path = TOOLS / (name + ".py")
    if before:
        return subprocess.check_output(["git", "show", f"{BASE}:{path}"], text=True)
    return path.read_text()


def encoding_ast(name, before):
    tree = ast.parse(source(name, before))
    del tree.body[0]  # module documentation
    ignored = {"_CTL_STORED", "_CTL_PM_READ" if before else "_CTL_EXTERNAL_READ"}
    lint = "_lint_data_dependent_branches" if before else "lint_data_dependent_branches"
    keep = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ignored for t in node.targets):
            continue
        if isinstance(node, ast.FunctionDef):
            if node.name in {lint, "is_run", "_run_entries"}:
                continue
            if node.name == "assemble_text":
                call = next(n for n in node.body if isinstance(n, ast.Expr)
                            and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)
                            and n.value.func.id == lint)
                node.body[node.body.index(call)] = ast.Pass()
            if node.name == "link" and not before:
                # The added block only applies the lint to the resolved programs.
                expected = ast.parse(
                    "ordered = list(programs.values())\n"
                    "for program, entries in zip(ordered, _run_entries(ordered)):\n"
                    "    if entries:\n"
                    "        asm.lint_data_dependent_branches(program, entries)\n"
                ).body
                at = next(i for i,n in enumerate(node.body) if ast.dump(n) == ast.dump(expected[0]))
                assert list(map(ast.dump, node.body[at:at+2])) == list(map(ast.dump, expected))
                del node.body[at:at+2]
        keep.append(node)
    tree.body = keep
    return ast.dump(tree)


def assembler(before):
    name = "previous_asm" if before else "current_asm"
    module = types.ModuleType(name)
    module.__file__ = str(TOOLS / "asm.py")
    sys.modules[name] = module
    exec(compile(source("asm", before), module.__file__, "exec"), module.__dict__)
    return module


def assemble(module, text):
    try:
        program = module.assemble_text(text)
    except module.AsmError as exc:
        return str(exc), None
    listing = asdict(program)
    warnings = listing.pop("warnings")
    return listing, warnings


@functools.cache
def digest(path):
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def record_inputs(record):
    """Verify the predecessor's pins and identify its archived test reports."""
    sys.path.insert(0, str(Path("verification").resolve()))
    import check_records
    meta = check_records._extract_meta_block(record.read_text(), record)
    tools = {str(TOOLS / name) for name in ("asm.py", "pages.py", "test_pages.py", "test_asm.py")}
    changed = {}
    unchanged = 0
    for item in meta["provenance"]["inputs"]:
        path = Path(item["path"])
        if str(path) in check_records.FRESHNESS_EXEMPT_INPUT_PATHS:
            continue
        current = digest(path)
        if current == item["content_hash"]:
            unchanged += 1
            continue
        assert str(path) in tools, f"additional changed input: {path}"
        old = subprocess.check_output(["git", "show", f"{BASE}:{path}"])
        assert "sha256:" + hashlib.sha256(old).hexdigest() == item["content_hash"], path
        changed[str(path)] = current
    assert changed, record
    artifacts = record.parent.parent / "artifacts" / record.stem
    reports = []
    for path in sorted(artifacts.glob("*.json")):
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or data.get("engine") != "icarus" or "tests" not in data:
            continue
        cases = data["tests"]
        assert data["test_count"] == len(cases) and data["status"] == "pass", path
        assert all(test["status"] == "passed" for test in cases), path
        reports.append({"file": str(path), "sha256": digest(path), "tests": len(cases)})
    return {"predecessor": str(record), "sha256": digest(record), "matching_input_pins": unchanged,
            "reviewed_tool_changes": changed, "archived_passing_rtl_reports": reports}


def main():
    for name in ("asm", "pages"):
        assert encoding_ast(name, True) == encoding_ast(name, False), name
        print(name, "encoding AST matches outside the diagnostic calls and their implementation")

    old, new = assembler(True), assembler(False)
    changed = []
    seen = {}
    def compare(path, data):
        key = hashlib.sha256(data).digest()
        if key not in seen:
            prev, diagnostics = assemble(old, data.decode())
            cur, warnings = assemble(new, data.decode())
            assert prev == cur, path
            seen[key] = (warnings is not None, warnings != diagnostics)
        if seen[key][1]:
            changed.append(str(path))

    paths = subprocess.check_output(["git", "ls-files", "-z", "*.asm"]).split(b"\0")[:-1]
    for path in paths:
        path = Path(path.decode())
        compare(path, path.read_bytes())
    archive_cases = 0
    with tarfile.open(ARCHIVE) as archive:
        for member in archive:
            if member.isfile() and member.name.endswith(".asm"):
                data = archive.extractfile(member).read()
                compare(member.name, data)
                # Also reproduce the actual word stream used in the recorded sweep.
                program = new.assemble_text(data.decode())
                expected = archive.extractfile(member.name[:-4] + ".hex").read()
                assert new.render_hex(program).encode() == expected, member.name
                archive_cases += 1
    print(json.dumps({"tracked_sources": len(paths), "archived_seed_programs": archive_cases,
                      "distinct_texts": len(seen), "standalone_programs": sum(v[0] for v in seen.values()),
                      "standalone_warning_changes": changed}, indent=2))


if __name__ == "__main__":
    if sys.argv[1:]:
        for arg in sys.argv[1:]:
            print(json.dumps(record_inputs(Path(arg)), indent=2))
    else:
        main()
