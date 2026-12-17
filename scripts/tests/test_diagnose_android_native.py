"""Exercise the --native entry point without sudo or a running Android guest."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import textwrap
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]


class DiagnoseNativeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.repo = self.base / "reviewed checkout"
        self.proc = self.base / "proc"
        self.proc.mkdir()
        self.report = self.base / "collector.txt"
        self.argv = self.base / "argv"
        self.timeout_trace = self.base / "timeout"
        self.runcon = self.base / "runcon"
        script_folder = self.repo / "scripts"
        script_folder.mkdir(parents=True)
        self.script = script_folder / "diagnose-android-graphics.sh"
        source = (SCRIPTS / self.script.name).read_text()
        self.assertEqual(source.count("\nproc_root=/proc\n"), 1)
        self.script.write_text(source.replace(
            "\nproc_root=/proc\n",
            f"\nproc_root={shlex.quote(str(self.proc))}\n",
        ))
        collector = self.repo / "android/desktop/read-native-capabilities.sh"
        collector.parent.mkdir(parents=True)
        self.collector = collector
        self.collector.write_text("# fixed collector from reviewed checkout\n")
        elsewhere = self.base / "android/desktop"
        elsewhere.mkdir(parents=True)
        other_source = elsewhere / self.collector.name
        other_source.write_text("# unexpected cwd source\n")

        self.mock_bin = self.base / "bin"
        self.mock_bin.mkdir()
        self.command("id", "echo 0")
        self.command("selinuxenabled", 'test "${CASE_RUNCON:-0}" = 1')
        self.command("runcon", """
            printf '%s\\n' "$1" "$2" "$3" > "$CASE_RUNCON_TRACE"
            shift 3
            exec "$@"
        """)
        self.command("timeout", """
            printf '%s\\n' "$1" "$2" "$3" > "$CASE_TIMEOUT_TRACE"
            while [ "$1" != nsenter ] && [ "$1" != runcon ]; do
                shift
            done
            exec "$@"
        """)
        self.command("nsenter", """
            printf '%s\\n' "$@" > "$CASE_ARGV"
            cat > "$CASE_REPORT"
            if [ "${CASE_RESTART:-0}" = 1 ]; then
                printf '%s\\n' bad-stat > "$CASE_PROC/341/stat"
            fi
            echo last-snapshot-line
            exit "${CASE_STATUS:-0}"
        """)

    def command(self, name, source):
        entry = self.mock_bin / name
        entry.write_text("#!/bin/sh\nset -eu\n" + textwrap.dedent(source))
        entry.chmod(0o700)

    def guest(self, pid=341, *, uids=(0, 0, 0, 0), command=None, marker=True):
        proc_dir = self.proc / str(pid)
        proc_dir.mkdir()
        (proc_dir / "cmdline").write_bytes(
            command or b"/system/bin/init\x00second_stage\x00"
        )
        fields = ["S"] + ["0"] * 18 + ["987654"] + ["0"] * 8
        (proc_dir / "stat").write_text(
            f"{pid} (init ) with spaces) {' '.join(fields)}\n"
        )
        (proc_dir / "status").write_text(
            "Uid:\t" + "\t".join(map(str, uids)) + "\n"
        )
        root_tmp = proc_dir / "root/tmp"
        root_tmp.mkdir(parents=True)
        if marker:
            (root_tmp / "droidpc-read-final-state.sh").touch()

    def run_probe(self, *args, **extra_env):
        return subprocess.run(
            ["sh", self.script, *args],
            cwd=self.base,
            env=dict(
                os.environ,
                PATH=f"{self.mock_bin}:{os.environ['PATH']}",
                CASE_ARGV=str(self.argv),
                CASE_REPORT=str(self.report),
                CASE_RUNCON_TRACE=str(self.runcon),
                CASE_TIMEOUT_TRACE=str(self.timeout_trace),
                CASE_PROC=str(self.proc),
                **extra_env,
            ),
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_native_joins_only_reviewed_guest_and_feeds_fixed_script(self):
        self.guest()
        self.guest(713, uids=(1000, 0, 0, 0))
        self.guest(810, marker=False)
        self.guest(900, command=b"unrelated\x00")
        result = self.run_probe("--native", CASE_RUNCON="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        for expected in (
            "DROIDPC_GUEST_HOST_PID=341",
            "DROIDPC_GUEST_START_TICKS=987654",
            "last-snapshot-line",
            "DROIDPC_GUEST_IDENTITY_RECHECK=matched",
        ):
            self.assertIn(expected, result.stdout)
        self.assertEqual(
            self.argv.read_text().splitlines(),
            ["--target", "341", "--mount", "--pid", "--net", "--root",
             "--wdns=/", "--", "/system/bin/sh", "-s"],
        )
        self.assertEqual(self.runcon.read_text(), "-t\ndroidpc_probe_t\n--\n")
        self.assertEqual(self.report.read_text(), self.collector.read_text())
        self.assertEqual(
            self.timeout_trace.read_text(), "--signal=TERM\n--kill-after=2s\n30s\n"
        )

    def test_rejects_unknown_and_extra_arguments(self):
        for args in (("--exec",), ("--native", "--exec")):
            with self.subTest(args=args):
                self.assertEqual(self.run_probe(*args).returncode, 2)
        self.assertFalse(self.argv.exists())

    def test_refuses_multiple_root_guests(self):
        self.guest()
        self.guest(900)
        report = self.run_probe("--native")
        self.assertEqual(report.returncode, 1)
        self.assertIn("Multiple Droidpc guests", report.stderr)
        self.assertFalse(self.argv.exists())

    def test_no_nonroot_guest_entry(self):
        self.guest(uids=(1000, 1000, 1000, 1000))
        report = self.run_probe("--native")
        self.assertEqual(report.returncode, 1)
        self.assertIn("No running Droidpc guest", report.stderr)
        self.assertFalse(self.argv.exists())

    def test_does_not_follow_guest_marker_symlink(self):
        self.guest(marker=False)
        marker = self.proc / "341/root/tmp/droidpc-read-final-state.sh"
        marker.symlink_to(self.collector)
        self.assertEqual(self.run_probe("--native").returncode, 1)
        self.assertFalse(self.argv.exists())

    def test_reports_missing_reviewed_collector_before_namespace_entry(self):
        self.guest()
        self.collector.unlink()
        report = self.run_probe("--native")
        self.assertEqual(report.returncode, 1)
        self.assertIn("collector is unavailable", report.stderr)
        self.assertFalse(self.argv.exists())

    def test_discards_snapshot_after_guest_change(self):
        self.guest()
        report = self.run_probe("--native", CASE_RESTART="1")
        self.assertEqual(report.returncode, 1)
        self.assertIn("discard this diagnostic snapshot", report.stderr)
        self.assertNotIn(
            "DROIDPC_GUEST_IDENTITY_RECHECK=matched", report.stdout
        )

    def test_returns_namespace_timeout_without_false_success(self):
        self.guest()
        report = self.run_probe("--native", CASE_STATUS="124")
        self.assertEqual(report.returncode, 124)
        self.assertIn("failed or timed out", report.stderr)


if __name__ == "__main__":
    unittest.main()
