"""Run the real proof launcher with local fake adb and scrcpy executables."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("prove-virtual-displays.sh")
ADB = r"""#!/bin/sh
printf 'adb %s\n' "$*" >> "$STUB_LOG"
[ "$1" = -s ] && [ "$2" = emulator-5554 ] || exit 90
shift 2
case "$*" in
    'get-state') printf '%s\n' "${TARGET_STATE:-device}" ;;
    'shell getprop ro.lineage.version') printf '%s\r\n' "${LINEAGE_VERSION-20.0}" ;;
    'shell getprop ro.build.version.sdk') printf '%s\r\n' "${TARGET_SDK:-33}" ;;
    'shell pm list packages com.android.settings') echo 'package:com.android.settings' ;;
    'shell pm list packages org.lineageos.jelly')
        echo "package:${JELLY_PACKAGE:-org.lineageos.jelly}" ;;
    *) exit 91 ;;
esac
"""
SCRCPY = r"""#!/bin/sh
if [ "$1" = --help ]; then
    echo '--new-display --flex-display --start-app --vd-name --no-clipboard-autosync --no-vd-system-decorations'
    exit 0
fi
printf 'scrcpy %s\n' "$*" >> "$STUB_LOG"
case "$*" in
  *com.android.settings*) exit "${SETTINGS_STATUS:-0}" ;;
  *) exit 0 ;;
esac
"""


class VirtualDisplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.log = root / "calls"
        self.env = dict(os.environ)
        self.env.pop("ADB_SERVER_SOCKET", None)
        self.env.pop("ANDROID_ADB_SERVER_ADDRESS", None)
        self.env["STUB_LOG"] = str(self.log)
        for name, script in (("adb", ADB), ("scrcpy", SCRCPY)):
            path = root / name
            path.write_text(script)
            path.chmod(0o755)
            self.env[name.upper()] = str(path)

    def invoke(self, app="settings", serial="emulator-5554", **env):
        result = subprocess.run(
            ["sh", str(SCRIPT), serial, app],
            env=self.env | env,
            capture_output=True, text=True, timeout=5,
        )
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        return result, calls

    def test_explicit_target_and_distinct_display_identities(self):
        for app, package in (
            ("settings", "com.android.settings"),
            ("jelly", "org.lineageos.jelly"),
        ):
            with self.subTest(app=app):
                result, calls = self.invoke(app=app)
                self.assertEqual(result.returncode, 0, result.stderr)
                launch = calls[-1]
                for option in (
                    "--serial=emulator-5554", "--new-display=1024x768",
                    "--flex-display", "--no-audio", "--no-clipboard-autosync",
                    f"--vd-name=droidpc-{app}", f"--start-app={package}",
                ):
                    self.assertIn(option, launch)
                self.assertFalse(any(" connect " in x or " tcpip " in x for x in calls))

    def test_wrong_or_offline_image_starts_no_windows(self):
        for env in (
            {"TARGET_STATE": "offline"},
            {"LINEAGE_VERSION": ""},
            {"TARGET_SDK": "32"},
            {"JELLY_PACKAGE": "org.lineageos.jelly.fake"},
        ):
            with self.subTest(env=env):
                result, calls = self.invoke(app="jelly", **env)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(any(line.startswith("scrcpy ") for line in calls))

    def test_never_uses_remote_or_implicit_adb_target(self):
        for serial, kwargs in (
            ("--tcpip", {}),
            ("emulator-5554", {"ADB_SERVER_SOCKET": "tcp:example.invalid:5037"}),
        ):
            with self.subTest(serial=serial):
                result, calls = self.invoke(serial=serial, **kwargs)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(calls, [])

    def test_only_the_two_named_test_apps_are_accepted(self):
        result, calls = self.invoke(app="+com.android.settings")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(calls, [])

    def test_does_not_mask_server_error(self):
        result, _ = self.invoke(SETTINGS_STATUS="7")
        self.assertEqual(result.returncode, 7)


if __name__ == "__main__":
    unittest.main()
