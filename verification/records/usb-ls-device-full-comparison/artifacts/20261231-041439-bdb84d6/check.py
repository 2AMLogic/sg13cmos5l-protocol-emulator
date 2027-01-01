"""Regrade full S.6 EP0 pin streams. Success confirms the observed disagreement."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
VERIFICATION = HERE.parents[3]
PRIOR = VERIFICATION / "records/usb-ls-device-routed-enumeration/artifacts/20261230-183521-6fbd604"
sys.path.insert(0, str(VERIFICATION))
from usb_ls_device_commands import grade_trace, write_commands

# The original CVC checker grades only complete windows before an abort.
regrade_cvc = runpy.run_path(str(PRIOR / "cvc/check_cvc.py"))["regrade"]


def read_json(path):
    return json.loads(path.read_bytes())


def pins(path, receipt):
    raw = gzip.decompress(path.read_bytes())
    assert sha256(raw).hexdigest() == receipt["trace_sha256"], path
    return raw.decode()


def descriptor(report):
    """The host retries the first IN, then acknowledges the retry."""
    replies = {row["packet"]: (row["pid"], row["data"]) for row in report["replies"]}
    assert replies[3] == replies[4] == ("DATA1", "1201000200000008")
    assert replies[6] == ("DATA0", "0912010000010000")
    assert replies[8] == ("DATA1", "0001")
    return bytes.fromhex("".join(replies[n][1] for n in (4, 6, 8)))


def main():
    if not __debug__:
        raise SystemExit("Run without -O to keep decoder checks enabled.")
    with TemporaryDirectory() as directory:
        work = Path(directory)
        write_commands(work)
        commands = sha256((work / "commands.txt").read_bytes()).hexdigest()
        expected_bytes = (work / "expected.json").read_bytes()
    expected = json.loads(expected_bytes)
    print("Full command SHA-256", commands)
    for leg in ("slow", "typ", "fast"):
        ref = read_json(PRIOR / leg / "simulator.json")
        prep = read_json(PRIOR / leg / "prepare.json")
        packet_log = read_json(HERE / leg / "receipt.json")
        cvc = read_json(PRIOR / "cvc" / (leg + ".json"))
        assert packet_log["command_sha256"] == cvc["command_sha256"] == commands
        assert packet_log["expected_sha256"] == sha256(expected_bytes).hexdigest()
        assert packet_log["sdf_corner"] == ref["corner"]
        sdf = prep["sdf"][ref["corner"]]
        assert packet_log["normalized_sdf_sha256"] == ref["normalized_sdf_sha256"] == sdf["normalized_sha256"]
        assert packet_log["sram_output_paths"] == sdf["sram_output_paths"] == 96
        assert packet_log["simulated_ps"] > 42_000_000_000
        assert packet_log["warnings_timing_checks_unsupported"] > 0
        text = pins(HERE / leg / "pins.txt.gz", packet_log)
        assert [int(s.split()[2]) for s in text.splitlines() if s.startswith("R ")] == list(map(int, expected))
        bus = grade_trace(text, expected)
        assert len(bus["replies"]) == 30 and bus["contention"] == 0
        assert bus["host_reset_ms"] == bus["host_recovery_ms"] == 10
        assert all(min(r["floor_margin_ns"], r["ceiling_margin_ns"]) > 0 for r in bus["replies"])
        data = descriptor(bus)
        assert len(data) == data[0] == 18
        other = pins(PRIOR / "cvc" / (leg + ".pins.txt.gz"), cvc)
        closed, repeats, last = regrade_cvc(other, expected)
        assert cvc["result"] == "failure" and cvc["timing_checks"] is False
        if leg == "fast":
            assert len(closed) == 11 and repeats == [6, 8] and last == 21
            assert "packet 21 unexpected response" in cvc["diagnostic"]
        else:
            assert not closed and not repeats and last == 2
            assert "packet 2 missing response" in cvc["diagnostic"]
        print(leg, "Icarus 30/30", data.hex(), "CVC complete", len(closed), "repeats", repeats, "stop", last)
    print("Disagreement reproduced. Routed EP0 remains unresolved.")


if __name__ == "__main__":
    main()
