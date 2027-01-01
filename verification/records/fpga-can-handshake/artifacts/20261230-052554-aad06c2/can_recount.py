"""Reconstruct every S.6 CAN frame from pins and verify the archived score.

Run from the repository root with python3. No serial devices are opened.
"""

import json, tarfile, sys, subprocess, tempfile
from pathlib import Path

if not __debug__:
    raise RuntimeError("Use ordinary Python with assertions enabled")
sys.path.insert(0, "fpga/icepi_zero")
from run_icepi_zero import RleRecord, CanReceiver, reconstruct_captured_pins

r = Path("verification/records/fpga-can-handshake/artifacts")
src = r / "20261230-040700-608dbbe"

with tempfile.TemporaryDirectory() as directory:
    out = Path(directory)
    seen = set()
    total = [0, 0]
    logs = []
    with tarfile.open(src / "run_logs.tar.gz") as tar:
        names = tar.getnames()
        assert len(set(names)) == len(names)
        for idx in range(1, 22):
            name = f"pair2_{idx:02d}"

            def get(ext):
                file = name + "." + ext
                data = tar.extractfile("campaign_s6/" + file).read()
                (out / file).write_bytes(data)
                return list(map(json.loads, data.splitlines()))

            packets = get("jsonl")
            raw = get("traces.jsonl")
            logs.append(str(out / (name + ".jsonl")))
            assert len(packets) == 52 and len(raw) == 75
            assert [x["kind"] for x in raw] == ["trace", "trace", "board_b"] * 25
            for i in range(25):
                assert raw[i * 3 + 2]["uo_out"] == 0xC1
                for k, phase, status in (
                    (0, "solo_no_ack", 0x61),
                    (1, "connected_ack", 0x41),
                ):
                    frame = packets[1 + 2 * i + k]
                    row = raw[i * 3 + k]
                    assert (
                        frame["phase"] == phase
                        and frame["pass"]
                        and frame["verified_frames"] == 1
                        and frame["is_physical_fpga_run"]
                        and not frame["is_silicon"]
                    )
                    assert frame["iteration"] == i + 1 and row["t"] not in seen
                    seen.add(row["t"])
                    trace = [RleRecord(*x) for x in row["records"]]
                    assert trace[-1].uo_out == status
                    tx = reconstruct_captured_pins(trace)["uo0"].signal
                    decoded = CanReceiver(8000).decode(
                        tx, 0, sum(x.run_cycles for x in trace) * 20
                    )
                    assert not decoded.violations and len(decoded.frames) == 1
                    f = decoded.frames[0]
                    assert (f.can_id, f.dlc, f.rtr, f.data, f.crc_ok) == (
                        0x5A5,
                        3,
                        0,
                        [17, 31, 34],
                        True,
                    )
                    total[k] += 1
    assert total == [525, 525] and len(seen) == 1050
    got = subprocess.check_output(
        [
            sys.executable,
            "-B",
            str(r / "20261227-190958-20bd873/score_can.py"),
            str(out),
        ]
    )
    assert got == (src / "score_can.txt").read_bytes()
    with open(out / "summary.txt", "w") as f:
        subprocess.run(
            [sys.executable, "-B", "scripts/check_run_log.py", *logs],
            check=True,
            stdout=f,
        )
    print(
        "PASS",
        len(logs),
        "logs,",
        len(seen),
        "distinct captures redecoded from raw pins, CRC and statuses checked",
        total,
    )
