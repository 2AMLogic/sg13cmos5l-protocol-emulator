"""Check that the CAN bench's log headers do not depend on the run_log.py change of #1115.

Run from the repository root: header_check.py ARCHIVE. The bench takes only the header from run_log.py.
"""
import hashlib, json, pathlib, re, subprocess, sys, tarfile, types
sys.path.insert(0, "scripts")
BEFORE = "768b66b5c50e96d7995287fcbae09812a707a6cf"
src = {"before": subprocess.check_output(["git", "show", f"{BEFORE}:scripts/run_log.py"]), "after": pathlib.Path("scripts/run_log.py").read_bytes()}
mods = []
for name, s in src.items():
    m = types.ModuleType("run_log_" + name); sys.modules[m.__name__] = m; exec(compile(s, name, "exec"), m.__dict__); mods.append(m)
    print(name, "sha256", hashlib.sha256(s).hexdigest())
assert src["before"] != src["after"]
used = sorted(set(re.findall(r"\bbuilder\.(\w+)", pathlib.Path("fpga/icepi_zero/icepi_pairs.py").read_text()))); assert used == ["build_header"], used
n = 0
with tarfile.open(sys.argv[1]) as tar:
    for f in sorted(tar.getnames()):
        if not f.endswith(".jsonl") or f.endswith(".traces.jsonl"): continue
        saved = json.loads(tar.extractfile(f).readline()); assert saved["type"] == "header", f
        kw = {k: saved[k] for k in ("source_kind", "seed", "git_commit", "date_utc", "lanes", "clock_hz", "notes") if k in saved}
        h = [m.RunLogBuilder(**kw).build_header() for m in mods]
        assert h[0] == h[1] and all(saved[k] == v for k, v in h[1].items()), f
        n += 1
assert n
print(f"{n} saved headers identical before and after the change, and equal to the saved ones")
