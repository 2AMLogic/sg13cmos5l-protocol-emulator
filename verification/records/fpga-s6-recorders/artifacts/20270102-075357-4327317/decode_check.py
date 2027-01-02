"""Decode every archived raw event log with follow_demo.py before and after the change.

usage: decode_check.py OLD_follow_demo.py LOG.jsonl[.gz]...   (from the repository root)
"""
import gzip, importlib.util, json, sys
from pathlib import Path
root = Path.cwd(); here = root / "fpga/icepi_zero"
sys.path.insert(0, str(here))
import follow_demo as new
src = Path(sys.argv[1]).read_text()
old = type(sys)("old"); old.__file__ = str(here / "follow_demo.py")
exec(compile(src, old.__file__, "exec"), old.__dict__)
for p in map(Path, sys.argv[2:]):
    logs = events = 0
    for line in (gzip.open if p.suffix == ".gz" else open)(p, "rt"):
        r = json.loads(line)
        log = r.get("log_reply", r.get("log"))
        if not isinstance(log, str): continue
        raw = bytes.fromhex(log)
        if raw[:2] != b"\x5a\xb0":
            raw = b"\x5a\xb0" + (len(raw) // 5).to_bytes(2, "big") + raw
            x = 0
            for b in raw[2:]: x ^= b
            raw += bytes([x])
        a, b = old.decode_log(raw), new.decode_log(raw)
        assert a == b and old.split_damaged(a) == new.split_damaged(b), (p, r)
        logs += 1; events += len(a)
    print(f"{p.name}: {logs} logs, {events} events identical")
