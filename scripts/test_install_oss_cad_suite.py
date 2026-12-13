#!/usr/bin/env python3
"""Fixture tests for scripts/install-oss-cad-suite.sh and its workflow wiring."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "scripts" / "install-oss-cad-suite.sh"
FIXTURE_DATE = "20010203"
FIXTURE_URL = (
    "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/"
    "2001-02-03/oss-cad-suite-linux-x64-20010203.tgz"
)


def make_fixture_tarball(dest: Path) -> str:
    with tarfile.open(dest, "w:gz") as tf:
        for rel, payload, mode in (
            ("oss-cad-suite/bin/yosys", b"#!/bin/sh\necho fixture-yosys\n", 0o755),
            ("oss-cad-suite/lib/libfixture.so", b"fixture-lib\n", 0o644),
        ):
            info = tarfile.TarInfo(name=rel)
            info.size = len(payload)
            info.mode = mode
            tf.addfile(info, io.BytesIO(payload))
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def install_fake_curl(bin_dir: Path, fixture_tgz: Path, log_file: Path) -> None:
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/usr/bin/env python3\n"
        "import json, shutil, sys\n"
        f"open({str(log_file)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
        "out_idx = sys.argv.index('-o') + 1\n"
        f"shutil.copyfile({str(fixture_tgz)!r}, sys.argv[out_idx])\n",
        encoding="utf-8",
    )
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class InstallOssCadSuiteTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fixture_tgz = self.tmp / "fixture.tgz"
        self.fixture_sha = make_fixture_tarball(self.fixture_tgz)
        self.fake_bin = self.tmp / "fake-bin"
        self.fake_bin.mkdir()
        self.curl_log = self.tmp / "curl-args.json"
        install_fake_curl(self.fake_bin, self.fixture_tgz, self.curl_log)
        self.runner_temp = self.tmp / "runner-temp"
        self.runner_temp.mkdir()
        self.github_path = self.tmp / "github-path"
        self.github_path.write_text("", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _fixture_installer(self, digest: str) -> Path:
        source = INSTALLER.read_text(encoding="utf-8")
        for name, pattern, value in (
            ("OSS_CAD_DATE", r"[0-9]{8}", FIXTURE_DATE),
            ("OSS_CAD_SHA256", r"[0-9a-f]{64}", digest),
        ):
            source, count = re.subn(
                rf'^{name}="{pattern}"$', f'{name}="{value}"', source, flags=re.MULTILINE
            )
            self.assertEqual(count, 1, f"expected one literal {name} pin in the installer")
        installer = self.tmp / INSTALLER.name
        installer.write_text(source, encoding="utf-8")
        installer.chmod(0o755)
        return installer

    def _run_installer(self, installer: Path) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.fake_bin}:{os.environ.get('PATH', '')}",
            "RUNNER_TEMP": str(self.runner_temp),
            "GITHUB_PATH": str(self.github_path),
            "OSS_CAD_DATE": "inherited-date",
            "OSS_CAD_SHA256": self.fixture_sha,
        }
        return subprocess.run(
            [str(installer)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_installer_exists_and_is_executable(self) -> None:
        self.assertTrue(INSTALLER.is_file(), f"missing {INSTALLER}")
        self.assertTrue(os.access(INSTALLER, os.X_OK), f"not executable: {INSTALLER}")

    def test_fixture_success_extracts_and_records_path_in_order(self) -> None:
        proc = self._run_installer(self._fixture_installer(self.fixture_sha))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        curl_args = json.loads(self.curl_log.read_text(encoding="utf-8"))
        self.assertEqual(
            curl_args,
            [
                "-fsSL",
                "--retry",
                "3",
                "-o",
                str(self.runner_temp / "oss-cad.tgz"),
                FIXTURE_URL,
            ],
        )

        extract_dir = self.runner_temp / "oss-cad"
        self.assertTrue((extract_dir / "bin" / "yosys").is_file())
        self.assertTrue((extract_dir / "lib" / "libfixture.so").is_file())
        self.assertFalse((extract_dir / "oss-cad-suite").exists())

        path_lines = self.github_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            path_lines,
            [str(extract_dir / "bin"), str(extract_dir / "lib")],
        )

    def test_wrong_digest_stops_before_extraction_or_path_change(self) -> None:
        proc = self._run_installer(self._fixture_installer("0" * 64))
        self.assertNotEqual(proc.returncode, 0, "expected sha256 mismatch failure")

        curl_args = json.loads(self.curl_log.read_text(encoding="utf-8"))
        self.assertEqual(curl_args[-1], FIXTURE_URL)
        self.assertIn("--retry", curl_args)
        self.assertEqual(curl_args[curl_args.index("--retry") + 1], "3")

        extract_dir = self.runner_temp / "oss-cad"
        self.assertEqual(list(extract_dir.iterdir()), [])
        self.assertEqual(self.github_path.read_text(encoding="utf-8"), "")

    def test_production_pins_ignore_the_environment(self) -> None:
        proc = self._run_installer(INSTALLER)
        self.assertNotEqual(proc.returncode, 0, "installer accepted the fixture using the inherited digest")
        curl_args = json.loads(self.curl_log.read_text(encoding="utf-8"))
        self.assertNotIn("inherited-date", curl_args[-1])
        self.assertEqual(list((self.runner_temp / "oss-cad").iterdir()), [])
        self.assertEqual(self.github_path.read_text(encoding="utf-8"), "")

    def test_workflows_share_installer_and_fpga_filters_on_it(self) -> None:
        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        fpga_text = (REPO_ROOT / ".github" / "workflows" / "fpga.yaml").read_text(encoding="utf-8")

        for name, text in (("ci.yml", ci_text), ("fpga.yaml", fpga_text)):
            self.assertNotIn("OSS_CAD_DATE", text, f"{name} still defines OSS_CAD_DATE")
            self.assertNotIn("OSS_CAD_SHA256", text, f"{name} still defines OSS_CAD_SHA256")
            self.assertNotIn(
                "oss-cad-suite-build/releases/download",
                text,
                f"{name} still inlines the OSS CAD Suite URL",
            )
            self.assertIn(
                "./scripts/install-oss-cad-suite.sh",
                text,
                f"{name} does not invoke ./scripts/install-oss-cad-suite.sh",
            )

        self.assertIn("'scripts/install-oss-cad-suite.sh'", fpga_text)

    def test_item10_inventory_tracks_shared_installer(self) -> None:
        item10 = json.loads(
            (REPO_ROOT / "manifests" / "attest" / "item10.json").read_text(encoding="utf-8")
        )
        self.assertIn("scripts/install-oss-cad-suite.sh", item10["hygiene"])


if __name__ == "__main__":
    unittest.main()
