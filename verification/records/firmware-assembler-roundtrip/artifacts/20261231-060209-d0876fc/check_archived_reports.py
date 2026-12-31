"""Check the RTL reports cited by a predecessor's assembler comparison.

Run at the repository root with one or more record paths. Each output row
describes an archived measurement. The firmware comparison is run separately.
"""
import hashlib
import json
from pathlib import Path
import sys


def digest(path):
    with path.open("rb") as source:
        return "sha256:" + hashlib.file_digest(source, "sha256").hexdigest()


def check(record):
    input_check = record.parents[1] / "artifacts" / record.stem / "input-check.json"
    previous = json.loads(input_check.read_text())
    original = Path(previous["predecessor"])
    if digest(original) != previous["sha256"]:
        raise ValueError(f"original record changed: {original}")
    reports = []
    for item in previous["archived_passing_rtl_reports"]:
        path = Path(item["file"])
        report = json.loads(path.read_text())
        tests = report["tests"]
        if (digest(path) != item["sha256"] or report["status"] != "pass"
                or len(tests) != item["tests"] or not tests
                or any(test["status"] not in {"passed", "skipped"} for test in tests)):
            raise ValueError(f"archived measurement differs: {path}")
        passed = sum(test["status"] == "passed" for test in tests)
        if passed != report["passed_count"] or not passed:
            raise ValueError(f"test counts differ: {path}")
        reports.append({**item, "passed": passed, "skipped": len(tests) - passed})
    if not reports:
        raise ValueError(f"no archived measurements: {record}")
    return {"record": str(record), "input_check": str(input_check), "original": str(original), "reports": reports}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Pass one or more predecessor record paths.")
    for name in sys.argv[1:]:
        print(json.dumps(check(Path(name)), sort_keys=True))
