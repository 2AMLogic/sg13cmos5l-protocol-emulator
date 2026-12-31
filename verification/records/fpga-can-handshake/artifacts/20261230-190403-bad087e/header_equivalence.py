#!/usr/bin/env python3
"""Check that the #1105 (PR #1115) run_log.py change cannot affect the CAN bench campaign.

Run from the repository root. The bench (`fpga/icepi_zero/icepi_pairs.py`) uses
`RunLogBuilder` only to make the log header. This script checks that, then
builds every saved header with the bench-revision module, the module the
20261227-190958-20bd873 record lists, the module the
20261228-051900-a891540 record lists, and the current one.
No hardware is touched.
"""
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tarfile
import types

BENCH_REV = "20bd87376d447cae7bd13d3a931e01b7742d1903"
CITED_REV = "524a0d6dcc1c5284d6711e0166246928dfe5d3b0"
# run_log.py at the bench's git revision, and the (later) versions that records
# 20261227-190958-20bd873 and 20261228-051900-a891540 list as their input.
PRIOR_REV = "c4bf567b51be"
EXPECTED = {
    BENCH_REV: "ff7c1ae5ce55d4ed",
    CITED_REV: "03d82bf688e8f663",
    PRIOR_REV: "bf253387b79d509a",
}
LOGS = "verification/records/fpga-can-handshake/artifacts/20261227-190958-20bd873/run_logs.tar.gz"
ARGS = ("source_kind", "seed", "git_commit", "date_utc", "lanes", "clock_hz", "notes")

sys.path.insert(0, "scripts")


def load(name, source):
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(source, name, "exec"), module.__dict__)
    return module


sources = {}
for rev, prefix in EXPECTED.items():
    sources[rev[:9]] = subprocess.check_output(["git", "show", f"{rev}:scripts/run_log.py"])
    assert hashlib.sha256(sources[rev[:9]]).hexdigest().startswith(prefix), rev
sources["current"] = pathlib.Path("scripts/run_log.py").read_bytes()
modules = [load(f"run_log_{name}", source) for name, source in sources.items()]

pairs_source = pathlib.Path("fpga/icepi_zero/icepi_pairs.py").read_text()
used = sorted(set(re.findall(r"\bbuilder\.(\w+)", pairs_source)))
assert used == ["build_header"], used
users = sorted(p.name for p in pathlib.Path("fpga/icepi_zero").glob("*.py")
               if re.search(r"^\s*(from|import) run_log\b", p.read_text(), re.M))
assert users == ["icepi_pairs.py"], users

count = {}
with tarfile.open(LOGS) as tar:
    for member in sorted(tar.getmembers(), key=lambda m: m.name):
        if not member.name.endswith(".jsonl") or member.name.endswith(".traces.jsonl"):
            continue
        saved = json.loads(tar.extractfile(member).readline())
        assert saved["type"] == "header", member.name
        kwargs = {k: saved[k] for k in ARGS if k in saved}
        headers = [m.RunLogBuilder(**kwargs).build_header() for m in modules]
        assert len({json.dumps(h) for h in headers}) == 1, member.name
        assert all(saved[k] == v for k, v in headers[-1].items()), member.name
        campaign = member.name.split("/")[0]
        count[campaign] = count.get(campaign, 0) + 1

assert count, "no run logs found"
for name, source in sources.items():
    print(f"run_log.py {name}: sha256 {hashlib.sha256(source).hexdigest()}")
print(f"RunLogBuilder methods called by the bench: {used}")
for campaign, n in sorted(count.items()):
    print(f"{campaign}: {n} saved headers identical under all four modules")
print("PASS")
