"""Test where actual launcher sources hand inputs to privileged filesystem tools."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "scripts/probe-android-init.sh").read_text()


class ProbeImageTests(unittest.TestCase):
    def launch_fixture(self, *, snapshot_fails, custom=False, native=False,
                       vendor_profile="", images_dir=True):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "android/verify").mkdir(parents=True)
            bin_dir = work / "bin"
            bin_dir.mkdir()
            calls = work / "calls"
            script = work / "probe.sh"
            # Force a device-free fixture even if the machine has a GPU.
            source = SOURCE.replace(
                "if [ -c /dev/dri/renderD128 ]; then", "if false; then",
            )
            if native:
                # Bypass only prerequisite discovery in the fixture. Do not
                # create a socket or let the script reach any real mount.
                source = source.replace("render_node=\n", "render_node=/dev/null\n", 1).replace(
                    'if [ -S "$wayland_display" ]; then',
                    'if [ -n "$wayland_display" ]; then',
                    1,
                )
                for lib in ("lib", "lib64"):
                    fixtures = work / "target/gbm-compat" / lib
                    fixtures.mkdir(parents=True)
                    (fixtures / "libdroidpc_legacy_gralloc.so").touch()
            script.write_text(source)
            (work / "android/verify/snapshot_image_pair.py").write_text(
                "import json, os, sys\n"
                "with open(os.environ['FIXTURE_LOG'], 'a') as log:\n"
                "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "sys.exit(int(os.environ['CHECK_STATUS']))\n"
            )
            for name, body in {
                "id": "echo 0",
                "runuser": "exit 98",
                "debugfs": """printf 'debugfs|%s|%s|%s\\n' "$1" "$2" "$3" >> "$FIXTURE_LOG"
exit 2""",
                "mount": """echo unexpected-mount >> "$FIXTURE_LOG"; exit 33""",
            }.items():
                command = bin_dir / name
                command.write_text("#!/bin/sh\n" + body + "\n")
                command.chmod(0o700)
            env = {
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "SUDO_USER": "fixture",
                "DROIDPC_PRIVATE_MOUNT_NS": "1",
                "CHECK_STATUS": "1" if snapshot_fails else "0",
                "FIXTURE_LOG": str(calls),
            }
            if custom:
                env.update(
                    DROIDPC_IMAGES_DIR="/fixture/source pair",
                    DROIDPC_IMAGE_MANIFEST="/fixture/independent manifest.json",
                    DROIDPC_IMAGE_MANIFEST_SHA256="b" * 64,
                )
            if vendor_profile:
                env["DROIDPC_NATIVE_VENDOR_PROFILE"] = vendor_profile
                if images_dir:
                    env["DROIDPC_IMAGES_DIR"] = "/fixture/native comparison"
            if native:
                env.update(DROIDPC_PROBE_HOST_CAPS="1", DROIDPC_PROBE_WINDOW="1",
                           DROIDPC_NATIVE_PROBE="1", WAYLAND_DISPLAY="/fixture/wayland-1")
            result = subprocess.run(
                ["sh", str(script)], cwd=work, env=env,
                capture_output=True, text=True, timeout=5,
            )
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_refusal_stops_before_first_filesystem_parser_or_mount(self):
        result, calls = self.launch_fixture(snapshot_fails=True)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        args = json.loads(calls[0])
        self.assertIn("os_images/verified-20260927", args[1])
        self.assertNotIn("--manifest", args)

    def test_custom_launch_parses_only_the_private_verified_copy(self):
        result, calls = self.launch_fixture(snapshot_fails=False, custom=True)
        # Stop after the first stub filesystem parser; no image is opened.
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 2)
        args = json.loads(calls[0])
        self.assertEqual(args[:2], ["--source", "/fixture/source pair"])
        self.assertEqual(args[4:], [
            "--manifest", "/fixture/independent manifest.json",
            "--manifest-sha256", "b" * 64,
        ])
        self.assertTrue(calls[1].endswith(f"|{args[3]}/system.img"))


    def test_native_vendor_requires_explicit_checked_source(self):
        for profile in ("waydroid-20260428", "waydroid-20261022"):
            with self.subTest(profile=profile):
                result, calls = self.launch_fixture(
                    native=True, snapshot_fails=True, vendor_profile=profile,
                )
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(calls), 1, result.stderr)
                args = json.loads(calls[0])
                self.assertEqual(args[:2], ["--source", "/fixture/native comparison"])
                self.assertEqual(args[4:], ["--native-vendor-profile", profile])

    def test_profile_wrong_mode_missing_source_or_custom_refuses_pre_parse(self):
        for options in (
            dict(native=False, vendor_profile="waydroid-20261022"),
            dict(native=True, vendor_profile="waydroid-20261022", images_dir=False),
            dict(native=True, vendor_profile="waydroid-20261022", custom=True),
            dict(native=True, vendor_profile="../unknown"),
        ):
            with self.subTest(options=options):
                result, calls = self.launch_fixture(snapshot_fails=False, **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [], result.stderr)


if __name__ == "__main__":
    unittest.main()
