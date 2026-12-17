import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import snapshot_image_pair as snapshot


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.source = self.root / "original"
        self.source.mkdir()
        self.parent = self.root / "private"
        self.parent.mkdir(mode=0o700)
        self.destination = self.parent / "snapshot"
        self.bytes = {
            "system": b"system" * 700 + bytes(snapshot.CHUNK + 71),
            "vendor": b"vendor" * 600,
        }
        self.pins = {
            kind: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for kind, data in self.bytes.items()
        }
        for kind, data in self.bytes.items():
            (self.source / f"{kind}.img").write_bytes(data)
        self.manifest = self.root / "image-pair.json"
        self.digest = self.write_manifest(self.pins)

    def write_manifest(self, pins):
        value = json.dumps({
            "schema_version": 1, "architecture": "x86_64", "release": "fixture", "images": pins,
        }).encode()
        self.manifest.write_bytes(value)
        return hashlib.sha256(value).hexdigest()

    def take(self):
        snapshot.snapshot_pair(self.source, self.destination, self.manifest, self.digest)

    def test_default_uses_compiled_in_pins_not_colocated_manifest(self):
        (self.source / "image-pair.json").write_text("NOT TRUSTED")
        with patch.object(snapshot, "BASELINE", self.pins):
            snapshot.snapshot_pair(self.source, self.destination)
        self.assertEqual((self.destination / "system.img").read_bytes(), self.bytes["system"])

    def test_missing_custom_hash_or_manifest_is_not_a_bypass(self):
        for manifest, digest in ((self.manifest, None), (None, self.digest), (self.manifest, "a")):
            with self.subTest(manifest=manifest, digest=digest), self.assertRaisesRegex(
                ValueError, "independently trusted"
            ):
                snapshot.snapshot_pair(self.source, self.destination, manifest, digest)
        self.assertFalse(self.destination.exists())

    def test_wrong_manifest_hash_rejected_before_parsing(self):
        self.manifest.write_bytes(b"not even JSON")
        with patch.object(snapshot, "parse_manifest") as parser:
            with self.assertRaisesRegex(ValueError, "manifest SHA-256"):
                self.take()
            parser.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_custom_pair_rejects_identical_image_pins(self):
        self.digest = self.write_manifest({"system": self.pins["system"], "vendor": self.pins["system"]})
        with self.assertRaisesRegex(ValueError, "pins must be different"):
            self.take()
        self.assertFalse(self.destination.exists())

    def test_fallback_copy_creates_private_verified_images(self):
        with patch.object(snapshot.fcntl, "ioctl", side_effect=OSError(errno.EXDEV, "fixture")):
            self.take()
        self.assertEqual(stat.S_IMODE(self.destination.stat().st_mode), 0o700)
        for kind, data in self.bytes.items():
            original = self.source / f"{kind}.img"
            copied = self.destination / f"{kind}.img"
            self.assertEqual(copied.read_bytes(), data)
            self.assertNotEqual(copied.stat().st_ino, original.stat().st_ino)
            self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o400)
        (self.source / "vendor.img").write_bytes(b"X" * len(self.bytes["vendor"]))
        self.assertEqual((self.destination / "vendor.img").read_bytes(), self.bytes["vendor"])

    def test_source_name_swap_cannot_change_snapshot(self):
        replacement = self.source / "new-system"
        replacement.write_bytes(b"X" * len(self.bytes["system"]))
        original_copy = snapshot.copy_image
        switch = True

        def copy(source, destination, size):
            nonlocal switch
            if switch:
                replacement.replace(self.source / "system.img")
                switch = False
            original_copy(source, destination, size)

        with patch.object(snapshot, "copy_image", side_effect=copy):
            self.take()
        self.assertEqual((self.destination / "system.img").read_bytes(), self.bytes["system"])
        self.assertNotEqual((self.source / "system.img").read_bytes(), self.bytes["system"])

    def test_wrong_bytes_cleanup_does_not_modify_source(self):
        wrong = b"X" * len(self.bytes["vendor"])
        bad = self.source / "vendor.img"
        bad.write_bytes(wrong)
        with self.assertRaisesRegex(ValueError, "snapshot SHA-256"):
            self.take()
        self.assertFalse(self.destination.exists())
        self.assertEqual(bad.read_bytes(), wrong)

    def test_wrong_size_and_special_input_fail_closed(self):
        vendor = self.source / "vendor.img"
        vendor.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "source size"):
            self.take()
        vendor.unlink()
        vendor.symlink_to(self.source / "system.img")
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.take()
        vendor.unlink()
        os.mkfifo(vendor)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.take()
        self.assertFalse(self.destination.exists())

    def test_existing_output_not_modified(self):
        self.destination.mkdir()
        sentinel = self.destination / "leave"
        sentinel.write_text("don't touch")
        with self.assertRaises(FileExistsError):
            self.take()
        self.assertEqual(sentinel.read_text(), "don't touch")

    def test_destination_rejects_untrusted_parent_and_symlink(self):
        self.parent.chmod(0o777)
        with self.assertRaisesRegex(ValueError, "unsafe owner or writable ancestor"):
            self.take()
        self.parent.chmod(0o700)
        alias = self.root / "directory-link"
        alias.symlink_to(self.parent, target_is_directory=True)
        with self.assertRaises(OSError):
            snapshot.snapshot_pair(self.source, alias / "snapshot", self.manifest, self.digest)
        with self.assertRaisesRegex(ValueError, "new snapshot directory"):
            snapshot.snapshot_pair(self.source, self.parent / ".." / "snapshot",
                                   self.manifest, self.digest)
        self.assertFalse(self.destination.exists())

    def test_cli_with_custom_pair(self):
        result = subprocess.run([
            sys.executable, "-B", str(Path(snapshot.__file__)),
            "--source", str(self.source), "--destination", str(self.destination),
            "--manifest", str(self.manifest), "--manifest-sha256", self.digest,
        ], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.destination / "vendor.img").read_bytes(), self.bytes["vendor"])


if __name__ == "__main__":
    unittest.main()
