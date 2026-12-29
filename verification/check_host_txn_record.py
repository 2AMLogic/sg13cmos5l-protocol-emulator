"""Check the live host-transaction record against the assembler and, in RTL CI, the run log."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from pathlib import Path

from _repo_utils import REPO_ROOT
from results_report import resolve_results_xml

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import host_txn as ht

EXPERIMENT = "firmware-host-txn"
HEADER = "| Request | Image SHA-256 | Reply and timing |\n| --- | --- | --- |\n"
ROW = re.compile(r"\| `([^`|]+)` \| `([a-f0-9]{64})` \| `([^`|]+)` \|")
LOG_CASE = re.compile(r"\b((?:i2c|swd) [^:]+): image ([0-9a-f]{64}) reply (.+)$")


def build_request(label: str):
    """The prefix is host_txn.describe(request); the bench can append a fault or timing case."""
    match = re.fullmatch(r"i2c address=(0x[\dA-F]+) write=(-|[\dA-F]+) read=(\d+)(?: .+)?", label)
    if match:
        address, write, read = match.groups()
        return ht.I2cRequest(int(address, 16), tuple(bytes.fromhex(write)) if write != "-" else (), int(read))
    match = re.fullmatch(
        r"swd (?:(read|write) address=(0x[0-9A-F]+)"
        r"(?: value=(0x[0-9A-F]+))?(?: csw=(0x[0-9A-F]+))?|(status|connect))(?: (.+))?", label)
    if match:
        op, address, value, csw, power_op, case = match.groups()
        if case and re.search(r"\b(?:address|value|csw)=", case, re.IGNORECASE):
            raise ValueError(f"invalid SWD request field in case {label!r}")
        if op is None:
            return ht.SwdRequest(power_op)
        return ht.SwdRequest(op, int(address, 16), int(value, 16) if value else None,
                             int(csw, 16) if csw else ht.SWD_CSW_WORD)
    raise ValueError(f"unrecognised transaction: {label!r}")


def table_parts(record: str) -> tuple[str, str, str]:
    """Split around the transaction rows, retaining any text after the table."""
    if record.count(HEADER) != 1:
        raise ValueError("expected one host-transaction table")
    before, _, rest = record.partition(HEADER)
    rows = re.match(r"(?:\|[^\n]*\n?)*", rest).group()
    return before + HEADER, rows, rest[len(rows):]


def check_images(rows: str) -> int:
    lines = rows.splitlines()
    if not lines:
        raise ValueError("empty host-transaction table")
    for line in lines:
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError(f"invalid transaction row: {line!r}")
        label, digest, _ = match.groups()
        image = build_request(label).build_image()
        if label != image.request and not label.startswith(image.request + " "):
            raise ValueError(f"noncanonical request in case {label!r}")
        if image.sha256 != digest:
            raise ValueError(f"{label}: recorded {digest}, assembled {image.sha256}")
    return len(lines)


def rows_from_run(envelope: dict, log_path: Path | None = None) -> str:
    """Read the exact log identified by the passing KLT run, before another bench can replace it."""
    if (envelope.get("testbench") != "test_firmware_host_txn" or envelope.get("status") != "pass"
            or not envelope.get("test_count") or envelope.get("passed_count") != envelope["test_count"]):
        raise ValueError("expected all host-transaction tests in the run to pass")
    log = envelope.get("environment", {}).get("test_log")
    if not isinstance(log, dict) or not log.get("sha256"):
        raise ValueError("the host-transaction envelope has no test log digest")
    if log_path is None:
        log_path = resolve_results_xml(log)
    if log_path is None:
        raise ValueError("missing host-transaction test log")
    raw = log_path.read_bytes()
    if "sha256:" + hashlib.sha256(raw).hexdigest() != log["sha256"]:
        raise ValueError("host-transaction test log differs from its KLT envelope")
    rows = []
    for line in raw.decode().splitlines():
        if ": image " in line:
            match = LOG_CASE.search(line)
            if not match:
                raise ValueError(f"invalid transaction log line: {line}")
            label, digest, reply = match.groups()
            rows.append(f"| `{label}` | `{digest}` | `{reply}` |\n")
    result = "".join(rows)
    check_images(result)
    return result


def compare_run(record_rows: str, run_rows: str) -> None:
    if record_rows != run_rows:
        diff = difflib.unified_diff(record_rows.splitlines(), run_rows.splitlines(),
                                    fromfile="record", tofile="RTL run", lineterm="")
        raise ValueError("\n".join(diff))


def main() -> int:
    from remint_records import live_records

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", type=Path, help="compare every row with this KLT envelope's test log")
    ap.add_argument("--log", type=Path, help="path to the test log when the run used an external outdir")
    args = ap.parse_args()
    if args.log and not args.run:
        ap.error("--log requires --run")
    try:
        records = live_records(EXPERIMENT)
        if not records:
            raise ValueError("no live host-transaction evidence")
        observed = rows_from_run(json.loads(args.run.read_text()), args.log) if args.run else None
        for record, _ in records:
            _, rows, _ = table_parts(record.read_text())
            count = check_images(rows)
            if observed is not None:
                compare_run(rows, observed)
            print(f"{record.name}: verified {count} transaction rows")
    except (OSError, ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
