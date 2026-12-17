import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from verify_image_pair import raw_ext4_layout


def image(fill, *, blocks=2, block_size=4096):
    # Deliberately not a mountable filesystem, only a synthetic header.
    data = bytearray([fill]) * (2 * block_size)
    sb = memoryview(data)[1024:]
    struct.pack_into("<I", sb, 0x04, blocks)
    struct.pack_into("<I", sb, 0x18, block_size.bit_length() - 11)
    struct.pack_into("<H", sb, 0x38, 0xEF53)
    struct.pack_into("<I", sb, 0x60, 0x40)
    struct.pack_into("<I", sb, 0x150, 0)
    return data


class Ext4HeaderTests(unittest.TestCase):
    def test_uses_high_block_count_when_feature_is_set(self):
        data = image(0)
        sb = memoryview(data)[1024:]
        struct.pack_into("<I", sb, 0x60, 0x40 | 0x80)
        struct.pack_into("<I", sb, 0x150, 1)
        header = data[:2048]
        with self.assertRaisesRegex(ValueError, "block count"):
            raw_ext4_layout(header, len(data))
        blocks = (1 << 32) + 2
        self.assertEqual(
            raw_ext4_layout(header, blocks * 4096)["ext4_block_count"], blocks
        )

    def test_rejects_bad_ext4_fields(self):
        for offset, value, message in (
            (0x18, 7, "block size"),
            (0x60, 0, "extents flag"),
            (0x04, 0, "block count"),
        ):
            with self.subTest(offset=offset):
                data = image(0)
                struct.pack_into("<I", data, 1024 + offset, value)
                with self.assertRaisesRegex(ValueError, message):
                    raw_ext4_layout(data[:2048], len(data))


class CliTests(unittest.TestCase):
    def setUp(self):
        working = tempfile.TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.system = Path(working.name) / "test system.img"
        self.vendor = Path(working.name) / "test vendor.img"
        self.manifest = Path(working.name) / "image-pair.json"
        self.system.write_bytes(image(0))
        self.vendor.write_bytes(image(1))
        self.metadata = {
            "schema_version": 1,
            "architecture": "x86_64",
            "release": "fixture-v1",
            "source_lock_sha256": "d" * 64,
            "images": {},
        }
        for name in ("system", "vendor"):
            data = getattr(self, name).read_bytes()
            self.metadata["images"][name] = {
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        self.write_manifest()

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.metadata), encoding="utf-8")

    def verify(self, *, manifest=True):
        cmd = [
            sys.executable,
            "-B",
            str(Path(__file__).with_name("verify_image_pair.py")),
            str(self.system),
            str(self.vendor),
        ]
        if manifest:
            cmd.extend(("--manifest", str(self.manifest)))
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10)

    def assert_failed(self, result, message):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_verifies_expected_pair(self):
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["manifest_comparison"], "matched")
        self.assertEqual(report["manifest_release"], "fixture-v1")
        vendor = report["images"]["vendor"]
        self.assertEqual(
            vendor["sha256"], self.metadata["images"]["vendor"]["sha256"]
        )
        self.assertEqual(vendor["size"], self.vendor.stat().st_size)
        self.assertEqual(vendor["ext4_block_size"], 4096)
        self.assertIn("do not establish provenance", result.stderr)

    def test_inspect_mode_does_not_claim_a_match(self):
        result = self.verify(manifest=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["manifest_comparison"], "not_requested")
        self.assertNotIn("manifest_release", report)

    def test_same_size_altered_bytes_rejected(self):
        data = self.vendor.read_bytes()
        self.vendor.write_bytes(data[:-1] + b"\xff")
        self.assert_failed(self.verify(), "SHA-256 mismatch")

    def test_size_mismatch_rejected(self):
        self.vendor.write_bytes(self.vendor.read_bytes() + b"\x00")
        self.assert_failed(self.verify(), "size mismatch")

    def test_swapping_roles_rejected(self):
        self.system, self.vendor = self.vendor, self.system
        self.assert_failed(self.verify(), "SHA-256 mismatch")

    def test_identical_images_rejected_without_manifest(self):
        self.vendor.write_bytes(self.system.read_bytes())
        self.assert_failed(self.verify(manifest=False), "must not be identical")

    def test_sparse_container_rejected(self):
        self.vendor.write_bytes(b"\x3a\xff\x26\xed")
        self.assert_failed(self.verify(manifest=False), "Android sparse format")

    def test_truncated_or_wrong_header_rejected(self):
        self.vendor.write_bytes(b"not ext4")
        self.assert_failed(self.verify(manifest=False), "too short")
        self.vendor.write_bytes(bytes(2048))
        self.assert_failed(self.verify(manifest=False), "superblock magic")

    def test_unsupported_or_malformed_manifest_rejected(self):
        for key, value, message in (
            ("schema_version", True, "schema_version"),
            ("architecture", "arm64", "architecture"),
            ("source_lock_sha256", "invalid", "source_lock_sha256"),
            ("images", {"system": {}}, "system and vendor"),
        ):
            with self.subTest(key=key):
                original = self.metadata[key]
                self.metadata[key] = value
                self.write_manifest()
                self.assert_failed(self.verify(), message)
                self.metadata[key] = original

    def test_duplicate_and_oversized_manifests_rejected(self):
        self.manifest.write_text(
            '{"release":"a","release":"b"}', encoding="utf-8"
        )
        self.assert_failed(self.verify(), "duplicate key")
        self.manifest.write_bytes(bytes(64 * 1024 + 1))
        self.assert_failed(self.verify(), "exceeds 64 KiB")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX FIFO support")
    def test_fifo_fails_without_blocking(self):
        self.vendor.unlink()
        os.mkfifo(self.vendor)
        self.assert_failed(
            self.verify(manifest=False), "expected a regular file"
        )


if __name__ == "__main__":
    unittest.main()
