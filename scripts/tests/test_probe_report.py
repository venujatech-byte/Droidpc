"""Test current-run-only diagnostics without a guest or privileged mounts."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "snapshot_probe_report.py"


class ProbeReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "run-current"
        self.output = self.root / "report"
        self.src.mkdir()

    def capture(self):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.src), str(self.output)],
            capture_output=True, text=True, timeout=3,
        )

    def test_old_data_cannot_make_a_new_run_look_booted(self):
        persistent = self.root / "persistent-data"
        persistent.mkdir()
        stale = persistent / "droidpc-boot-completed"
        stale.write_text("PASS")
        report = self.capture()
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertFalse((self.output / stale.name).exists())
        self.assertEqual(stale.read_text(), "PASS")

    def test_copy_only_named_regular_files_and_strip_terminal_controls(self):
        (self.src / "droidpc-final-state").write_bytes(b"status\x1b[8m=ready\n")
        (self.src / "unlisted").write_text("ignored")
        (self.src / "droidpc-logcat").symlink_to("/dev/null")
        os.mkfifo(self.src / "droidpc-early-init")
        (self.src / "droidpc-platform-link").write_text("ignored")
        secret = self.root / "secret"
        secret.write_text("would not read this")
        os.link(secret, self.src / "droidpc-binder")
        report = self.capture()
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("droidpc-logcat", report.stderr)
        self.assertIn("droidpc-early-init", report.stderr)
        self.assertIn("droidpc-binder", report.stderr)
        self.assertEqual(list(self.output.iterdir()), [self.output / "droidpc-final-state"])
        self.assertEqual((self.output / "droidpc-final-state").read_bytes(), b"status[8m=ready\n")

    def test_oversize_or_non_png_removed(self):
        with (self.src / "droidpc-logcat").open("wb") as log:
            log.truncate(2 * 1024 * 1024 + 1)
        (self.src / "droidpc-screenshot.png").write_text("not PNG")
        report = self.capture()
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("size limit", report.stderr)
        self.assertIn("no PNG signature", report.stderr)
        self.assertFalse(any(self.output.iterdir()))


if __name__ == "__main__":
    unittest.main()
