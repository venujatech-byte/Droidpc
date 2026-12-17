"""Offline tests for apk_abi.py. ZIP fixtures are not installable APKs."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import apk_abi

SCRIPT = Path(__file__).with_name("apk_abi.py")


class ApkAbiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.apk = Path(temp.name) / "synthetic app.apk"

    def write_zip(self, *entries, manifest=True):
        with zipfile.ZipFile(self.apk, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if manifest:
                archive.writestr("AndroidManifest.xml", b"synthetic fixture")
            for entry in entries:
                archive.writestr(entry, b"not executable code")

    def run_cli(self, *options):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *options, str(self.apk)],
            capture_output=True, text=True, check=False, timeout=5,
        )

    def test_universal_app_lists_matches_in_guest_order(self):
        self.write_zip("lib/x86_64/libdemo.so", "lib/x86/libdemo.so",
                       "lib/arm64-v8a/libdemo.so", "lib/x86_64/libsecond.so")
        result = self.run_cli("--json", "--guest-abis", "x86,x86_64")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["packaged_abis"], ["arm64-v8a", "x86", "x86_64"])
        self.assertEqual(report["guest_abis"], ["x86", "x86_64"])
        self.assertEqual(report["matching_abis"], ["x86", "x86_64"])
        self.assertEqual(report["status"], "abi_candidate")

    def test_x86_requires_explicit_guest_support(self):
        self.write_zip("lib/x86/libdemo.so")
        default = self.run_cli()
        self.assertEqual(default.returncode, 1)
        self.assertIn("Guest ABIs: x86_64", default.stdout)
        self.assertIn("No matching library paths", default.stdout)
        enabled = self.run_cli("--guest-abis", "x86_64,x86")
        self.assertEqual(enabled.returncode, 0, enabled.stderr)
        self.assertIn("Matching ABI paths: x86", enabled.stdout)

    def test_arm_and_unknown_abi_do_not_disappear(self):
        self.write_zip("lib/arm64-v8a/libdemo.so", "lib/future-abi/libdemo.so")
        result = self.run_cli("--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "no_matching_abi")
        self.assertEqual(report["packaged_abis"], ["arm64-v8a", "future-abi"])
        self.assertEqual(report["matching_abis"], [])

    def test_no_matching_paths_is_not_installability(self):
        self.write_zip("classes.dex", "assets/lib/x86_64/libdemo.so",
                       "lib/x86_64/notjni.so", "lib/x86_64/more/libdemo.so")
        result = self.run_cli("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "no_standard_native_libraries")
        self.assertEqual(report["packaged_abis"], [])
        self.assertIn("splits", report["note"])

    def test_base_and_split_are_only_reported_individually(self):
        self.write_zip("classes.dex")
        base = self.run_cli("--json")
        self.assertEqual(json.loads(base.stdout)["status"], "no_standard_native_libraries")
        self.write_zip("lib/arm64-v8a/libdemo.so")
        split = self.run_cli("--json")
        self.assertEqual(json.loads(split.stdout)["status"], "no_matching_abi")

    def test_invalid_guest_flag_is_a_usage_error(self):
        self.write_zip()
        for value in ("x86_64,x86_64", "arm64-v8a", "x86_64,", ""):
            with self.subTest(value=value):
                result = self.run_cli("--guest-abis", value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("distinct x86_64/x86 ABIs", result.stderr)

    def test_corrupt_zip_rejected(self):
        self.apk.write_bytes(b"not a ZIP")
        result = self.run_cli("--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("Cannot inspect", result.stderr)

    def test_bundle_without_root_manifest_rejected(self):
        self.write_zip("base/manifest/AndroidManifest.xml", manifest=False)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("missing root AndroidManifest.xml", result.stderr)

    def test_duplicate_or_noncanonical_member_rejected(self):
        for entry, expected in (
            ("AndroidManifest.xml", "duplicate ZIP member"),
            ("lib/./x86_64/libdemo.so", "noncanonical ZIP member"),
        ):
            with self.subTest(entry=entry), warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:")
                self.write_zip(entry)
                result = self.run_cli()
                self.assertEqual(result.returncode, 2)
                self.assertIn(expected, result.stderr)

    def test_nonregular_candidate_member_rejected(self):
        member = zipfile.ZipInfo("lib/x86_64/libdemo.so")
        member.create_system = 3
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.write_zip(member)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid metadata", result.stderr)

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"), "requires FIFO support")
    def test_filesystem_fifo_is_not_read(self):
        os.mkfifo(self.apk)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("expected a regular APK file", result.stderr)

    def test_members_are_never_opened(self):
        self.write_zip("lib/x86_64/libdemo.so")
        with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("payload read")):
            self.assertEqual(apk_abi.inspect(self.apk), {"x86_64"})

    def test_metadata_read_limit(self):
        self.write_zip(*(f"assets/{i}.txt" for i in range(12)))
        with patch.object(apk_abi, "MAX_METADATA", 256):
            with self.assertRaisesRegex(ValueError, "ZIP metadata exceeds"):
                apk_abi.inspect(self.apk)


if __name__ == "__main__":
    unittest.main()
