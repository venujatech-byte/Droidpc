import io
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import build as recipe


REVISIONS = ["1" * 40, "2" * 40, "3" * 40]
FIXTURE = (
    '<manifest><remote name="github" fetch=".."/>'
    '<remote name="ghub" fetch="https://github.com/"/>'
    '<default remote="github" revision="refs/heads/lineage-20.0"/>'
    '<superproject name="unused" remote="github" revision="refs/heads/main"/>'
    f'<project name="LineageOS/android_build" path="build/make" revision="{REVISIONS[0]}"/>'
    '<project name="WayDroid/android_device_waydroid_waydroid"'
    f' path="device/waydroid/waydroid" remote="ghub" revision="{REVISIONS[1]}"/>'
    '<project name="WayDroid/android_vendor_waydroid"'
    f' path="vendor/extra" remote="ghub" revision="{REVISIONS[2]}"/>'
    '</manifest>'
)


class Response(io.BytesIO):
    def __init__(self, text, url):
        super().__init__(text.encode())
        self.url = url


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)

    def test_manifest_absolute_fetch_and_no_superproject(self):
        with patch.object(recipe, "run", return_value=FIXTURE.encode()):
            root = ET.fromstring(recipe.dump_manifest(self.root))
        self.assertIsNone(root.find("superproject"))
        self.assertEqual(recipe.manifest_projects(root)["build/make"],
                         ("LineageOS/android_build", "https://github.com/", REVISIONS[0]))

    def test_invalid_paths_and_non_sha_revisions_rejected(self):
        for path in (".", "../outside", "/absolute", ".repo/repo", "build//make"):
            tree = ET.fromstring(FIXTURE.replace('path="build/make"', f'path="{path}"'))
            with self.subTest(path=path), self.assertRaisesRegex(recipe.BuildError, "safe relative"):
                recipe.manifest_projects(tree)
        tree = ET.fromstring(FIXTURE.replace(REVISIONS[0], "refs/heads/lineage-20.0"))
        with self.assertRaisesRegex(recipe.BuildError, "Unpinned"):
            recipe.manifest_projects(tree)

    def test_lock_requires_reviewed_hash_and_detects_xml_changes(self):
        data = {
            "schema_version": 1,
            "architecture": "x86_64",
            "target": recipe.TARGET,
            "lineage_manifest_commit": "4" * 40,
            "repo_commit": "5" * 40,
            "waydroid_vendor_commit": REVISIONS[2],
            "manifest_sha256": recipe.sha(FIXTURE.encode()),
        }
        lock_file = self.root / recipe.LOCK
        xml = self.root / recipe.MANIFEST
        lock_file.write_bytes(recipe.json_bytes(data))
        xml.write_text(FIXTURE)
        signed_off = recipe.file_sha(lock_file)
        with self.assertRaisesRegex(recipe.BuildError, "Review"):
            recipe.read_lock(self.root, "a" * 64)
        self.assertEqual(recipe.read_lock(self.root, signed_off)[0], data)
        xml.write_bytes(FIXTURE.encode() + b" ")
        with self.assertRaisesRegex(recipe.BuildError, "checksum"):
            recipe.read_lock(self.root, signed_off)

    def test_immutable_fragments_and_optional_removals(self):
        (self.root / ".repo").mkdir()
        fragments = {
            "00-remotes.xml": '<manifest><remote name="ghub" fetch="https://github.com/"/></manifest>',
            "01-removes.xml": '<manifest><remove-project name="absent"/></manifest>',
            "02-waydroid.xml": '<manifest><project path="vendor/extra"'
                ' name="WayDroid/android_vendor_waydroid" revision="refs/heads/lineage-20"/></manifest>',
        }

        def fetch(url, timeout):
            self.assertIn(f"/{REVISIONS[2]}/manifest_scripts/manifests-33/", url)
            self.assertEqual(timeout, 60)
            return Response(fragments[url.split("/")[-1]], url)

        with patch.object(recipe, "urlopen", side_effect=fetch):
            recipe.install_fragments(self.root, REVISIONS[2])
        dest = self.root / ".repo/local_manifests"
        self.assertEqual(ET.parse(dest / "01-removes.xml").find("remove-project").get("optional"), "true")
        self.assertEqual(ET.parse(dest / "02-waydroid.xml").find("project").get("revision"), REVISIONS[2])
        self.assertEqual(set(recipe.fragment_checksums(self.root)), set(fragments))

    def test_worktree_fingerprint_rejects_untracked_or_clean_drift(self):
        projects = {"vendor/extra": ("vendor", "https://github.com/", REVISIONS[2])}
        with patch.object(recipe, "git", return_value=b"?? stray\n\0"):
            with self.assertRaisesRegex(recipe.BuildError, "Unexpected source changes"):
                recipe.worktree_fingerprint(self.root, projects, clean=False)
        with patch.object(recipe, "git", side_effect=[b" M file\0", b"diff one"]):
            one = recipe.worktree_fingerprint(self.root, projects, clean=False)
        with patch.object(recipe, "git", side_effect=[b" M file\0", b"diff two"]):
            two = recipe.worktree_fingerprint(self.root, projects, clean=False)
        self.assertNotEqual(one, two)
        with patch.object(recipe, "git", return_value=b" M file\0"):
            with self.assertRaisesRegex(recipe.BuildError, "Unexpected source changes"):
                recipe.worktree_fingerprint(self.root, projects, clean=True)

    def test_raw_files_reject_sparse_or_wrong_magic(self):
        f = self.root / "image.img"
        f.write_bytes(recipe.SPARSE_MAGIC + bytes(4092))
        with self.assertRaisesRegex(recipe.BuildError, "sparse"):
            recipe.raw_ext4(f)
        f.write_bytes(bytes(4096))
        with self.assertRaisesRegex(recipe.BuildError, "raw ext"):
            recipe.raw_ext4(f)
        f.write_bytes(bytes(1080) + recipe.EXT_MAGIC + b"fixture")
        recipe.raw_ext4(f)

    def test_package_paths_hashes_and_verification_gate(self):
        product = self.root / "product"
        output = self.root / "output"
        product.mkdir()
        for name in ("system.img", "vendor.img"):
            (product / name).write_bytes(bytes(1080) + recipe.EXT_MAGIC + name.encode())
        verification = []

        def run(tree, *args, **kwargs):
            if args[0] == "cp":
                shutil.copyfile(args[-2], args[-1])
            else:
                verification.append(args)
                self.assertFalse(output.exists())
                self.assertEqual(Path(args[-2]).name, "system.img")
                self.assertEqual(Path(args[-1]).name, "vendor.img")
                self.assertEqual(Path(args[-3]).name, "image-pair.json")

        with patch.object(recipe, "run", side_effect=run):
            recipe.package(self.root, product, output, "dev1", "f" * 64, {"schema_version": 1})
        self.assertEqual(len(verification), 1)
        pair = json.loads((output / "image-pair.json").read_bytes())
        self.assertEqual((pair["architecture"], pair["release"]), ("x86_64", "dev1"))
        for name in ("system", "vendor"):
            file = output / f"{name}.img"
            expected = pair["images"][name]
            self.assertEqual(recipe.file_sha(file), expected["sha256"])
            self.assertEqual(file.stat().st_size, expected["size"])


    def test_package_runs_real_verifier_on_staged_ext4_headers(self):
        product = self.root / "product"
        output = self.root / "output"
        product.mkdir()
        for n, name in enumerate(("system.img", "vendor.img")):
            raw = bytearray(8192)
            raw[-1] = n
            struct.pack_into("<I", raw, 1024 + 0x04, 2)
            struct.pack_into("<I", raw, 1024 + 0x18, 2)
            struct.pack_into("<H", raw, 1024 + 0x38, 0xEF53)
            struct.pack_into("<I", raw, 1024 + 0x60, 0x40)
            (product / name).write_bytes(raw)

        recipe.package(
            self.root, product, output, "fixture", "f" * 64,
            {"schema_version": 1},
        )
        self.assertTrue((output / "build-provenance.json").is_file())
        report = json.loads((output / "image-pair.json").read_bytes())
        self.assertNotEqual(
            report["images"]["system"]["sha256"],
            report["images"]["vendor"]["sha256"],
        )

    def test_build_env_does_not_pick_up_alien_gapps_or_out_dir(self):
        with patch.dict("os.environ", {"WITH_GMS": "true", "OUT_DIR": "/old"}):
            env = recipe.build_env(self.root)
        self.assertNotIn("WITH_GMS", env)
        self.assertEqual(env["LINEAGE_BUILDTYPE"], "VANILLA")
        self.assertEqual(env["TARGET_USE_MESA"], "true")
        self.assertEqual(env["OUT_DIR"], str(self.root / "out"))


if __name__ == "__main__":
    unittest.main()
