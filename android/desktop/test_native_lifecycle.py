"""Read synthetic proc snapshots without privileged namespace operations."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SPEC = spec_from_file_location(
    "droidpc_native_lifecycle", Path(__file__).with_name("native-lifecycle.py")
)
LIFECYCLE = module_from_spec(SPEC)
SPEC.loader.exec_module(LIFECYCLE)
GUEST = {"pid": 302, "start_ticks": 500}
REPORT = """DROIDPC_GUEST_HOST_PID=302
DROIDPC_GUEST_START_TICKS=500
waydroid.active_apps=org.lineageos.jelly
waydroid.open_windows=2
persist.waydroid.suspend=true
DROIDPC_GUEST_IDENTITY_RECHECK=matched
"""


def process(root, pid, parent, ticks, name, *command, state="S"):
    proc = root / str(pid)
    proc.mkdir(exist_ok=True)
    fields = [state, str(parent)] + ["0"] * 17 + [str(ticks)]
    (proc / "stat").write_text(f"{pid} ({name}) {' '.join(fields)}\n")
    (proc / "cmdline").write_bytes(b"\0".join(command) + b"\0")


def guest(root, ticks=500):
    process(root, 302, 42, ticks, "android ) init",
            b"/system/bin/init", b"second_stage")


def report(processes, visible="visible"):
    return {
        "boot_id": "fixture", "guest_ref": GUEST, "processes": processes,
        "desktop": {"settings": visible, "jelly": visible, "focus": "unknown"},
        "guest_properties": {},
    }


class NativeLifecycleTests(unittest.TestCase):
    def test_only_exact_identity_checked_guest_evidence_is_accepted(self):
        ref, props = LIFECYCLE.read_guest(REPORT)
        self.assertEqual(ref, GUEST)
        self.assertEqual(props["open_windows"], "2")
        self.assertEqual(props["suspend"], "true")
        for bad in (REPORT.replace("matched", "changed"), REPORT + REPORT):
            with self.assertRaises(ValueError):
                LIFECYCLE.read_guest(bad)

    def test_scan_distinguishes_composer_restart_inside_same_guest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            guest(root)
            process(root, 303, 302, 502, "zygote", b"zygote")
            process(root, 304, 303, 503, "system_server", b"system_server")
            # A host compositor service with the same executable is unrelated.
            process(root, 305, 101, 520, "android.hardware", LIFECYCLE.COMPOSER)
            process(root, 306, 302, 523, "android.hardware", LIFECYCLE.COMPOSER)
            before = LIFECYCLE.process_snapshot(root, GUEST)
            process(root, 306, 302, 810, "android.hardware", LIFECYCLE.COMPOSER)
            after = LIFECYCLE.process_snapshot(root, GUEST)
        self.assertEqual(before["guest"], "verified")
        self.assertEqual(before["system_server"], {"pid": 304, "start_ticks": 503})
        self.assertEqual(before["composer"], {"pid": 306, "start_ticks": 523})
        self.assertEqual(after["composer"], {"pid": 306, "start_ticks": 810})
        output = io.StringIO()
        with redirect_stdout(output):
            LIFECYCLE.compare(report(before), report(after, "still-listed"))
        self.assertIn("Guest: same-guest", output.getvalue())
        self.assertIn("system_server: same process", output.getvalue())
        self.assertIn("composer: different process", output.getvalue())
        self.assertIn("settings: visible -> still-listed", output.getvalue())

    def test_disappearance_and_hidden_procfs_are_not_conflated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for error, result in ((ProcessLookupError(), "gone"),
                                  (PermissionError(), "unknown")):
                with patch.object(LIFECYCLE.os, "kill", side_effect=error) as check:
                    sample = LIFECYCLE.process_snapshot(root, GUEST)
                    check.assert_called_once_with(302, 0)
                    self.assertEqual(sample["guest"], result)
            guest(root, 902)
            self.assertEqual(LIFECYCLE.process_snapshot(root, GUEST)["guest"],
                             "reused")

    def test_multiple_or_unreadable_service_identities_are_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            guest(root)
            for pid in (303, 304):
                process(root, pid, 302, 510, "android.hardware", LIFECYCLE.COMPOSER)
            self.assertIsNone(LIFECYCLE.process_snapshot(root, GUEST)["composer"])
            process(root, 304, 302, 510, "android.hardware", state="Z")
            (root / "303/cmdline").unlink()
            self.assertIsNone(LIFECYCLE.process_snapshot(root, GUEST)["composer"])

    def test_comparison_snapshot_rejects_unexpected_text(self):
        data = report({
            "guest": "verified", "system_server": None, "composer": None,
        })
        data.update(schema=1, phase="before", boot_id="0" * 36)
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "report.json"
            file.write_text(json.dumps(data))
            self.assertEqual(LIFECYCLE.load_snapshot(file), data)
            data["guest_properties"]["active_apps"] = "jelly\x1b[2J"
            file.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                LIFECYCLE.load_snapshot(file)

    def test_report_file_reader_bounds_and_does_not_follow_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "sample"
            file.write_text("x" * (LIFECYCLE.MAX_REPORT + 1))
            with self.assertRaises(ValueError):
                LIFECYCLE.read_report(file)
            alias = root / "alias"
            alias.symlink_to(file)
            with self.assertRaises(OSError):
                LIFECYCLE.read_report(alias)


if __name__ == "__main__":
    unittest.main()
