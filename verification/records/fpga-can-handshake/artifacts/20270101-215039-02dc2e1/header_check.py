"""Replay the S.6 CAN log headers across the browser trimming change (#1145)."""

import hashlib
import json
import subprocess
import sys
import tarfile
from types import ModuleType

BEFORE = "36f7ebe30445ed4283308fa5ab3674eaae9af99a"
AFTER = "02dc2e18d6cf73d71f8b5fc6c5c4a447b233eb5c"


def load_builder(revision):
    path = f"{revision}:scripts/run_log.py"
    source = subprocess.check_output(["git", "show", path])
    print(path, "sha256", hashlib.sha256(source).hexdigest())
    module = ModuleType("run_log_" + revision)
    exec(compile(source, path, "exec"), module.__dict__)
    return module.RunLogBuilder


def check_headers(archive):
    builders = [load_builder(revision) for revision in (BEFORE, AFTER)]
    count = 0
    with tarfile.open(archive) as logs:
        for entry in logs:
            if not entry.name.endswith(".jsonl") or entry.name.endswith(".traces.jsonl"):
                continue
            line = logs.extractfile(entry).readline()
            saved = json.loads(line)
            args = {k: saved[k] for k in ("source_kind", "seed", "git_commit", "date_utc", "lanes", "clock_hz", "notes")}
            # icepi_pairs.run_pairs appends these fields after build_header().
            metadata = {k: saved[k] for k in ("bench", "platform", "is_silicon", "is_physical_fpga_run", "pairs")}
            for builder in builders:
                header = {**builder(**args).build_header(), **metadata}
                encoded = json.dumps(header, separators=(",", ":")) + "\n"
                if encoded.encode("utf-8") != line:
                    raise ValueError(f"header mismatch in {entry.name} with {builder.__module__}")
            count += 1
    if count != 21:
        raise ValueError(f"expected 21 logs, found {count}")
    print(f"PASS. Both versions reproduced all {count} archived headers byte for byte.")


if __name__ == "__main__":
    check_headers(sys.argv[1])
