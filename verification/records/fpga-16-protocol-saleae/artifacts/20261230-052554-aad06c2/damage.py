from pathlib import Path
import argparse, json, sys, tempfile

if not __debug__:
    raise RuntimeError("Use ordinary Python with assertions enabled")
parser = argparse.ArgumentParser(
    description="Damage copies of the S.6 captures and require the grader to flag them."
)
parser.add_argument(
    "capture_dir",
    type=Path,
    help="Directory containing rle_all16/ and saleae/ from both S.6 archives",
)
parser.add_argument("report", type=Path, help="Regraded all16_s6.json")
args = parser.parse_args()
root = args.capture_dir.resolve()
sys.path.insert(0, str(Path.cwd() / "fpga" / "icepi_zero"))
import grade_all_16_protocols as f

assert Path(f.__file__) == Path.cwd() / "fpga/icepi_zero/grade_all_16_protocols.py"
good = json.loads(args.report.read_text())
assert good["families_passed"] == good["families_tested"] == 16
n = m = 0
with tempfile.TemporaryDirectory() as directory:
    fault = Path(directory)
    for row in good["results"]:
        fam = row["family"]
        trace = fam + ".json"
        d = json.loads((root / "rle_all16" / trace).read_text())
        for fld, change in [("status", 1), ("hw_crc", 2), ("expected_crc", 8)]:
            (fault / trace).write_text(
                json.dumps({**d, fld: hex(int(d[fld], 16) ^ change)})
            )
            try:
                f.regrade_suite_traces(fault, [fam])
            except AssertionError as exc:
                assert "hardware PM_CRC mismatch" in str(exc), exc
                n += 1
            else:
                raise AssertionError((fam, fld))
        if "saleae" in row:
            assert row["saleae"]["saleae_pass"] is True
            path = fault / fam
            path.mkdir(exist_ok=True)
            for missing in f.SPEC_BY_FAMILY[fam].saleae_channels:
                for fp in (root / "saleae" / fam).iterdir():
                    if (path / fp.name).is_symlink():
                        (path / fp.name).unlink()
                    if fp.name != f"digital_{missing}.bin":
                        (path / fp.name).symlink_to(fp)
                r = f.grade_saleae_export(fam, path)
                assert r["saleae_pass"] is None and missing in r["missing_channels"], (
                    fam,
                    missing,
                    r,
                )
                m += 1
    print(
        n,
        "CRC/status controls,",
        m,
        "missing-channel controls,",
        sum("saleae" in r for r in good["results"]),
        "external passes",
    )
