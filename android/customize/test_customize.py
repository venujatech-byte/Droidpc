import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import apply as customize


class CustomizeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for relative, (upstream, _) in customize.EDITS.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Upstream attribution remains.\n" + upstream, encoding="utf-8")

    def run_tool(self):
        return subprocess.run(
            [
                sys.executable,
                str(Path(customize.__file__).resolve()),
                "--android-root",
                str(self.root),
            ],
            text=True,
            capture_output=True,
        )

    def snapshot(self):
        return {name: (self.root / name).read_bytes() for name in customize.EDITS}

    def test_cli_sets_guest_identity_without_changing_vendor_input(self):
        result = self.run_tool()
        self.assertEqual(result.returncode, 0, result.stderr)
        product = (self.root / customize.PRODUCT).read_text()
        self.assertIn(customize.UPSTREAM_IDENTITY, product)
        for name in ("brand", "model", "manufacturer"):
            self.assertIn(f"ro.product.{name}=DroidPC", product)
            self.assertIn(f"PRODUCT_SYSTEM_{name.upper()} := DroidPC", product)
        self.assertIn("# Upstream attribution remains.", product)
        for path in (customize.DEVICE, customize.LINEAGE_COMMON):
            text = customize.active_make((self.root / path).read_text())
            self.assertNotRegex(text, r"(?i)waydroidupdater|\bupdater\b")
        self.assertIn("LineageSetupWizard\n", (self.root / customize.LINEAGE_COMMON).read_text())

    def test_second_application_is_a_noop(self):
        self.assertEqual(self.run_tool().returncode, 0)
        prior = self.snapshot()
        result = self.run_tool()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0 files changed", result.stdout)
        self.assertEqual(self.snapshot(), prior)

    def test_updater_source_drift_does_not_modify_any_target(self):
        path = self.root / customize.LINEAGE_COMMON
        path.write_text(path.read_text().replace("    Updater\n", "    NewUpdater\n"))
        prior = self.snapshot()
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(customize.LINEAGE_COMMON), result.stderr)
        self.assertEqual(self.snapshot(), prior)

    def test_duplicate_updater_reference_is_rejected(self):
        path = self.root / customize.DEVICE
        path.write_text(path.read_text() + "PRODUCT_PACKAGES += WaydroidUpdater\n")
        prior = self.snapshot()
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("still referenced", result.stderr)
        self.assertEqual(self.snapshot(), prior)

    def test_duplicate_identity_assignment_is_rejected(self):
        path = self.root / customize.PRODUCT
        path.write_text(path.read_text() + "PRODUCT_BRAND := unexpected\n")
        prior = self.snapshot()
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PRODUCT_BRAND assignment", result.stderr)
        self.assertEqual(self.snapshot(), prior)

    def test_symlink_is_rejected(self):
        relative = customize.LINEAGE_COMMON
        target = self.root / relative
        moved = self.root / "unexpected-source"
        target.rename(moved)
        target.symlink_to(moved)
        prior = self.snapshot()
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a symlink", result.stderr)
        self.assertEqual(self.snapshot(), prior)


class VerifyProductOutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for partition, values in (
            ("system", customize.EXPECTED_SYSTEM_PROPERTIES),
            ("vendor", customize.EXPECTED_VENDOR_PROPERTIES),
        ):
            path = self.out / partition / "build.prop"
            path.parent.mkdir()
            path.write_text("".join(f"{key}={value}\n" for key, value in values.items()))

    def run_tool(self):
        return subprocess.run(
            [
                sys.executable,
                str(Path(customize.__file__).resolve()),
                "--verify-product-out",
                str(self.out),
            ],
            text=True,
            capture_output=True,
        )

    def test_verifies_staged_identity(self):
        result = self.run_tool()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_vendor_namespace_fails(self):
        path = self.out / "vendor/build.prop"
        path.write_text(path.read_text().replace("brand=waydroid", "brand=DroidPC"))
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ro.product.vendor.brand=waydroid", result.stderr)

    def test_expected_identity_cannot_have_duplicate_values(self):
        path = self.out / "system/build.prop"
        path.write_text(path.read_text() + "ro.product.brand=DroidPC\n")
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected one ro.product.brand=DroidPC", result.stderr)

    def test_detects_known_updater_proprietary_translation_and_gapps_paths(self):
        for relative in (
            "product/priv-app/PrebuiltGmsCoreSc/PrebuiltGmsCoreSc.apk",
            "system_ext/priv-app/Updater/Updater.apk",
            "system_ext/priv-app/WaydroidUpdater/WaydroidUpdater.apk",
            "vendor/lib64/libhoudini.so",
            "vendor/lib64/libndk_translation.so",
            "vendor/lib64/libwidevinecdm.so",
        ):
            with self.subTest(relative=relative):
                path = self.out / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                result = self.run_tool()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("non-Vanilla payload path", result.stderr)
                path.unlink()
                # Remove the now-empty dirs: the check also rejects these
                # known package directory names without seeing an APK.
                parent = path.parent
                while parent != self.out and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent


if __name__ == "__main__":
    unittest.main()
