"""Re-evaluate the frozen FPGA record from the two raw archives, offline."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT / "fpga/icepi_zero/examples"))
import capture_examples as library  # noqa: E402
import bundle  # noqa: E402


def main():
    if not __debug__:
        raise RuntimeError("enable assertions")
    data = json.loads((ROOT / "site/sample/icepi.json").read_text())
    assert library.archive(data["runs"]) == data  # checks every window against RTL
    programs, cases = library.inventory()
    assert set(data["programs"]) == set(programs)
    expected = {("A", "stock"): {k for k, v in cases.items() if not v.inputs},
                ("A", "replay"): set(cases), ("B", "replay"): set(cases)}
    assert len(programs) == 120 and len(cases) == 150
    print(len(programs), "programs,", len(cases), "distinct cases")
    builds = {}
    for run in data["runs"]:
        unit, fixture = run["unit"], run["fixture"]
        assert set(run["cases"]) == expected.pop((unit, fixture))
        assert builds.setdefault(fixture, run["bitstream"]) == run["bitstream"]
        windows = sum(len(v["windows"]) for v in run["cases"].values())
        assert (len(run["cases"]), windows) == ((58, 58) if fixture == "stock" else (150, 160))
        print(unit, fixture, len(run["cases"]), "cases,", windows, "executions")
    assert not expected

    report = bundle.check(ROOT / "site/sample/recognition.json")  # re-decodes A and B
    assert all(r["bitstream"] == builds["replay"] for r in report["boards"])
    total = before = 0
    for name, result in report["cases"].items():
        tick = result["tick"]
        if result["status"] != "ok":
            print(name, result["status"], tick)
            continue
        changes = result["records"][1:]  # exclude initial pin state
        prefix = sum(sample < tick for sample, _, _ in changes)
        assert all(emitted > tick for _, _, emitted in changes)
        print(name, "verdict", tick, "changes", len(changes), "before verdict", prefix)
        total += len(changes)
        before += prefix
    assert (total, before) == (322, 137)
    print("per board", total, "changes,", before, "before verdict")
    for name, passed in [("replay50", True), ("replay60", False), ("engine60", True)]:
        timing, = json.loads((HERE / (name + ".json")).read_text())["fmax"].values()
        assert (timing["achieved"] >= timing["constraint"]) == passed
        print(name, timing, "PASS" if passed else "FAIL (expected)")


if __name__ == "__main__":
    main()
