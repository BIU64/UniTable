"""Tests for standalone frozen-bundle runtime paths, lock reuse, and packaging script."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server
from unitable import runtime_paths
from unitable.data_lock import DataDirLock


def _load_build_standalone():
    spec = importlib.util.spec_from_file_location("unitable_build_standalone", ROOT / "scripts" / "build_standalone.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build_standalone = _load_build_standalone()


class TestStandalonePackaging(unittest.TestCase):
    def test_01_runtime_paths_source_vs_frozen_mode(self) -> None:
        # 1. Source mode resolves against repo root
        self.assertFalse(runtime_paths.is_frozen())
        self.assertEqual(runtime_paths.get_web_dir(), ROOT / "web")
        self.assertEqual(runtime_paths.get_package_data_dir(), ROOT / "unitable" / "data")
        self.assertTrue((runtime_paths.get_package_data_dir() / "model_eval_baseline.json").is_file())

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("UNITABLE_DATA_DIR", None)
            self.assertEqual(runtime_paths.get_default_data_dir(), ROOT / ".unitable_data")

        # 2. Frozen mode resolves read-only assets from _MEIPASS and user data in ~/UniTableData
        with tempfile.TemporaryDirectory() as td:
            fake_meipass = pathlib.Path(td) / "_internal"
            fake_meipass.mkdir()
            fake_exe = pathlib.Path(td) / "UniTable"
            fake_exe.write_text("", encoding="utf-8")

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(fake_meipass), create=True),
                mock.patch.object(sys, "executable", str(fake_exe)),
                mock.patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("UNITABLE_DATA_DIR", None)
                self.assertTrue(runtime_paths.is_frozen())
                self.assertEqual(runtime_paths.get_bundle_root(), fake_meipass.resolve())
                self.assertEqual(runtime_paths.get_install_root(), fake_exe.resolve().parent)
                self.assertEqual(runtime_paths.get_web_dir(), fake_meipass.resolve() / "web")
                self.assertEqual(runtime_paths.get_package_data_dir(), fake_meipass.resolve() / "unitable" / "data")
                self.assertEqual(runtime_paths.get_default_data_dir(), pathlib.Path.home() / "UniTableData")

                # Explicit UNITABLE_DATA_DIR still overrides frozen default
                custom_dir = pathlib.Path(td) / "custom_data"
                with mock.patch.dict(os.environ, {"UNITABLE_DATA_DIR": str(custom_dir)}):
                    self.assertEqual(runtime_paths.get_default_data_dir(), custom_dir)

    def test_02_double_click_existing_instance_opens_browser_instead_of_failing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td) / "data"
            lock = DataDirLock(data_dir, host="127.0.0.1", port=8799)
            lock.acquire()
            try:
                with mock.patch("server.webbrowser.open") as m_open:
                    server.main(["--data-dir", str(data_dir), "--port", "8799", "--open", "--skip-boot-scan"])
                    m_open.assert_called_once_with("http://127.0.0.1:8799")
            finally:
                lock.release()

    def test_03_packaging_helpers_and_release_workflow_integrity(self) -> None:
        ver = build_standalone.read_project_version()
        self.assertRegex(ver, r"^\d+\.\d+\.\d+")

        notice = build_standalone.build_first_run_notice(ver, "macos-arm64")
        self.assertIn("xattr -dr com.apple.quarantine", notice)
        self.assertIn("More info", notice)
        self.assertIn("UniTableData", notice)

        with tempfile.TemporaryDirectory() as td:
            bundle_dir = pathlib.Path(td) / "UniTable"
            bundle_dir.mkdir()
            bin_file = bundle_dir / "UniTable"
            bin_file.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            os.chmod(bin_file, 0o755)
            build_standalone.write_platform_launchers(bundle_dir, ver, build_standalone.detect_platform_tag())
            self.assertTrue((bundle_dir / "FIRST_RUN.txt").is_file())

            zip_path = pathlib.Path(td) / f"UniTable-v{ver}-test.zip"
            build_standalone.create_zip_archive(bundle_dir, zip_path)
            sha_path = build_standalone.write_sha256_file(zip_path)
            self.assertTrue(zip_path.is_file())
            self.assertTrue(sha_path.is_file())
            sha_text = sha_path.read_text(encoding="utf-8").strip()
            self.assertIn(zip_path.name, sha_text)

            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("UniTable/FIRST_RUN.txt", names)
                self.assertIn("UniTable/LICENSE", names)
                self.assertIn("UniTable/NOTICE", names)
                self.assertIn("UniTable/UniTable", names)
                self.assertIn("LicenseRef-MITNC-1.1", zf.read("UniTable/LICENSE").decode("utf-8"))

        wf_path = ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(wf_path.is_file())
        wf_text = wf_path.read_text(encoding="utf-8")
        for expected in (
            "macos-latest",
            "windows-latest",
            "ubuntu-latest",
            "scripts/build_standalone.py",
            "--smoke-test",
            "xattr -dr com.apple.quarantine",
            "More info",
            "SHA256SUMS.txt",
        ):
            self.assertIn(expected, wf_text)


if __name__ == "__main__":
    unittest.main()
