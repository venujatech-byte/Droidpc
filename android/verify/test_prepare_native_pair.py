import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import prepare_native_pair as recipe


def pin(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class PrepareNativeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.system = self.root / "original-system"
        self.vendor = self.root / "original-vendor.zip"
        self.dest = self.root / "pair"
        self.system_bytes = b"baseline-system" * 100
        self.vendor_bytes = bytes(recipe.CHUNK) + b"official-vendor" * 100
        self.system.write_bytes(self.system_bytes)
        self.archive()
        self.addCleanup(patch.stopall)
        patch.object(recipe, "BASELINE", {"system": pin(self.system_bytes)}).start()
        patch.object(recipe, "NATIVE_VENDOR_PROFILES", {"fixture": pin(self.vendor_bytes)}).start()
        self.require_unprivileged = recipe.require_unprivileged
        patch.object(recipe, "require_unprivileged").start()

    def archive(self, name="vendor.img", *, extra=False):
        with zipfile.ZipFile(self.vendor, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, self.vendor_bytes)
            if extra:
                z.writestr("extra", b"extra")

    def prepare(self):
        recipe.prepare("fixture", self.system, self.vendor, self.dest)

    def test_synthetic_pair_is_verified_and_never_overwrites(self):
        with patch.object(recipe, "VENDOR_ZIPS", {"fixture": pin(self.vendor.read_bytes())}):
            self.prepare()
            self.assertEqual((self.dest / "system.img").read_bytes(), self.system_bytes)
            self.assertEqual((self.dest / "vendor.img").read_bytes(), self.vendor_bytes)
            with self.assertRaises(FileExistsError):
                self.prepare()
        self.assertEqual(self.system.read_bytes(), self.system_bytes)

    def test_incorrect_archive_not_parsed_and_destination_removed(self):
        wrong = b"X" * self.vendor.stat().st_size
        with patch.object(recipe, "VENDOR_ZIPS", {"fixture": pin(wrong)}), patch.object(
            recipe.zipfile, "ZipFile"
        ) as parser:
            with self.assertRaisesRegex(ValueError, "ZIP: snapshot SHA-256"):
                self.prepare()
            parser.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_expected_archive_entry_only(self):
        for filename, extra in (("../vendor.img", False), ("vendor.img", True)):
            with self.subTest(filename=filename, extra=extra):
                self.archive(filename, extra=extra)
                with patch.object(recipe, "VENDOR_ZIPS", {"fixture": pin(self.vendor.read_bytes())}):
                    with self.assertRaisesRegex(ValueError, "exactly one"):
                        self.prepare()
                self.assertFalse(self.dest.exists())

    def test_wrong_system_hash_cleans_vendor_copy(self):
        self.system.write_bytes(b"X" * len(self.system_bytes))
        with patch.object(recipe, "VENDOR_ZIPS", {"fixture": pin(self.vendor.read_bytes())}):
            with self.assertRaisesRegex(ValueError, "system.img: snapshot SHA-256"):
                self.prepare()
        self.assertFalse(self.dest.exists())

    def test_no_sudo_or_unknown_profile(self):
        with patch.object(recipe.os, "geteuid", return_value=0), patch.object(
            recipe, "require_unprivileged", self.require_unprivileged
        ):
            with self.assertRaisesRegex(ValueError, "without sudo"):
                self.prepare()
        with self.assertRaisesRegex(ValueError, "unknown"):
            recipe.prepare("unknown", self.system, self.vendor, self.dest)
        self.assertFalse(self.dest.exists())

    def test_zip_and_raw_profile_names_match(self):
        module = __import__("snapshot_image_pair")
        self.assertEqual(set(recipe.VENDOR_ZIPS), set(module.NATIVE_VENDOR_PROFILES))


if __name__ == "__main__":
    unittest.main()
