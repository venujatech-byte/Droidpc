"""Exercise the wrapper with an actual Linux flock and a fake policy store."""

import os
from pathlib import Path
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

if sys.platform == "linux":
    import fcntl
    import pty
    import termios


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    Path("/proc/self/fd").is_dir() and shutil.which("flock"),
    "requires Linux and util-linux flock",
)
class ProbeLeaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = Path(temp.name)
        self.runtime = self.fixture / "run"
        self.runtime.mkdir(mode=0o755)
        self.lease = self.runtime / "droidpc-probe"
        self.policy = self.fixture / "policy.pp"
        self.inventory = self.fixture / "inventory"
        self.events = self.fixture / "events"
        scripts = self.fixture / "scripts"
        scripts.mkdir()
        bins = self.fixture / "bin"
        bins.mkdir()

        wrapper = (ROOT / "scripts/probe-android-init-selinux.sh").read_text()
        # Only relocate the fixed runtime path in this unprivileged fixture.
        self.assertEqual(wrapper.count("\nrun_base=/run\n"), 1)
        self.wrapper = scripts / "probe-android-init-selinux.sh"
        self.wrapper.write_text(wrapper.replace(
            "\nrun_base=/run\n",
            f"\nrun_base={shlex.quote(str(self.runtime))}\n",
        ))
        self.wrapper.chmod(0o700)
        self.env = dict(
            os.environ,
            PATH=f"{bins}:{os.environ['PATH']}",
            SUDO_USER="fixture",
            CASE_DIR=str(self.fixture),
            REAL_STAT=shutil.which("stat"),
        )

        self.script(bins / "id", """
            if [ "$1" = "-Z" ]; then
                printf '%s\\n' "${CASE_CONTEXT:-unconfined_u:unconfined_r:unconfined_t:s0}"
            else
                printf '%s\\n' "${CASE_UID:-0}"
            fi
        """)
        self.script(bins / "selinuxenabled", '[ "${CASE_SELINUX:-0}" = 1 ]')
        self.script(bins / "stat", """
            result=$("$REAL_STAT" "$@")
            printf '%s:%s\\n' "${CASE_OWNER:-0}" "${result#*:}"
        """)
        self.script(bins / "checkmodule", """
            printf '%s\\n' compile >> "$CASE_DIR/events"
            echo "fixture module" > "$4"
        """)
        self.script(bins / "semodule_package", """
            cp "$4" "$2"
        """)
        self.script(bins / "semodule", """
            event() { printf '%s\\n' "$1" >> "$CASE_DIR/events"; }
            pause() {
                while [ -f "$CASE_DIR/wait-$1" ]; do sleep 0.02; done
            }
            if [ "$1" = "--list-modules=full" ]; then
                event list
                [ "${CASE_LIST_FAIL:-0}" = 0 ] || exit 23
                [ ! -f "$CASE_DIR/inventory" ] || cat "$CASE_DIR/inventory"
                exit 0
            fi
            [ "$1" = "-X" ] && [ "$2" = 400 ] || exit 98
            case "$3" in
                -i)
                    event install
                    pause install
                    [ "${CASE_INSTALL_FAIL:-0}" = 0 ] || exit 24
                    cp "$4" "$CASE_DIR/policy.pp"
                    echo "400 droidpc_probe pp" > "$CASE_DIR/inventory"
                    if [ -f "$CASE_DIR/wait-install-result" ]; then
                        event install-result-pending
                        pause install-result
                    fi
                    ;;
                --hll)
                    [ "$4" = -E ] && [ "$5" = droidpc_probe ] || exit 98
                    event extract
                    cp "$CASE_DIR/policy.pp" droidpc_probe.pp
                    ;;
                -r)
                    [ "$4" = droidpc_probe ] || exit 98
                    event remove
                    pause remove
                    [ "${CASE_REMOVE_FAIL:-0}" = 0 ] || exit 26
                    rm "$CASE_DIR/policy.pp" "$CASE_DIR/inventory"
                    ;;
                *) exit 98 ;;
            esac
        """)
        self.script(scripts / "probe-android-init.sh", """
            [ "${DROIDPC_PROBE_SELINUX_DOMAIN:-0}" = 1 ]
            [ "${DROIDPC_PROBE_BPF_MEMLOCK:-0}" = 1 ]
            [ ! -e "/proc/$$/fd/9" ]
            [ -f "$CASE_DIR/policy.pp" ]
            trap 'echo probe-term >> "$CASE_DIR/events"; exit 143' TERM
            trap 'echo probe-hup >> "$CASE_DIR/events"; exit 129' HUP
            trap 'echo probe-winch >> "$CASE_DIR/events"' WINCH
            printf '%s\\n' probe >> "$CASE_DIR/events"
            while [ -f "$CASE_DIR/wait-probe" ]; do sleep 0.02; done
            exit "${CASE_PROBE_STATUS:-0}"
        """)

    def script(self, path, source):
        path.write_text("#!/bin/sh\nset -eu\n" + textwrap.dedent(source))
        path.chmod(0o700)

    def read_events(self):
        if not self.events.exists():
            return []
        return self.events.read_text().splitlines()

    def wait_for_event(self, event):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if event in self.read_events():
                return
            time.sleep(0.02)
        self.fail(f"No {event!r} among {self.read_events()}")

    def blocker(self, name):
        block = self.fixture / f"wait-{name}"
        block.touch()
        return block

    def start(self, *, stdin=subprocess.DEVNULL, command=None, **env):
        command = command or [self.wrapper]
        if isinstance(stdin, int) and stdin >= 0:
            # setsid in Popen detaches the bootstrap; TIOCSCTTY attaches only
            # the test slave, before exec replaces the bootstrap with wrapper.
            command = [
                sys.executable, "-B", "-c",
                "import fcntl, os, sys, termios;"
                "fcntl.ioctl(0, termios.TIOCSCTTY, 0);"
                "os.execv(sys.argv[1], sys.argv[1:])",
                *command,
            ]
        proc = subprocess.Popen(
            command,
            cwd=self.fixture,
            env={**self.env, **env},
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self.addCleanup(self.stop_process, proc)
        return proc

    @staticmethod
    def stop_process(proc):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate(timeout=5)

    def finish(self, proc, expected):
        _, stderr = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, expected, stderr)
        return stderr

    def test_refuses_insecure_runtime_base(self):
        self.runtime.chmod(0o775)
        stderr = self.finish(self.start(), 1)
        self.assertIn("not writable by others", stderr)
        self.assertEqual(self.read_events(), [])

    def test_refuses_symlink_lease(self):
        other = self.fixture / "other"
        other.mkdir(mode=0o700)
        self.lease.symlink_to(other)
        stderr = self.finish(self.start(), 1)
        self.assertIn("real root-owned directory", stderr)
        self.assertEqual(self.read_events(), [])

    def test_refuses_foreign_owners(self):
        stderr = self.finish(self.start(CASE_OWNER="1000"), 1)
        self.assertIn("owned by root", stderr)
        self.assertEqual(self.read_events(), [])

    def test_refuses_existing_module_even_if_disabled_at_other_priority(self):
        self.inventory.write_text("100 droidpc_probe pp disabled\n")
        stderr = self.finish(self.start(), 1)
        self.assertIn("already exists", stderr)
        self.assertEqual(self.read_events(), ["list"])
        self.assertEqual(
            self.inventory.read_text(), "100 droidpc_probe pp disabled\n"
        )

    def test_list_failure_does_not_install(self):
        self.finish(self.start(CASE_LIST_FAIL="1"), 1)
        self.assertEqual(self.read_events(), ["list"])

    def test_install_failure_does_not_remove_policy(self):
        self.finish(self.start(CASE_INSTALL_FAIL="1"), 24)
        self.assertEqual(self.read_events(), ["list", "compile", "install"])

    def test_lease_covers_probe_and_policy_teardown(self):
        probe_gate = self.blocker("probe")
        remove_gate = self.blocker("remove")
        first = self.start()
        self.wait_for_event("probe")
        stderr = self.finish(self.start(), 75)
        self.assertIn("already owns the host lease", stderr)
        self.assertEqual(
            self.read_events(), ["list", "compile", "install", "probe"]
        )
        probe_gate.unlink()
        self.wait_for_event("remove")
        self.finish(self.start(), 75)
        remove_gate.unlink()
        self.finish(first, 0)
        self.assertFalse(self.policy.exists())
        self.assertEqual(list(self.lease.iterdir()), [])
        self.finish(self.start(), 0)

    def test_replaced_policy_is_not_removed(self):
        gate = self.blocker("probe")
        first = self.start()
        self.wait_for_event("probe")
        self.policy.write_text("someone else's policy")
        gate.unlink()
        stderr = self.finish(first, 1)
        self.assertIn("Cannot confirm policy ownership", stderr)
        self.assertNotIn("remove", self.read_events())
        self.assertEqual(self.policy.read_text(), "someone else's policy")

    def test_reports_cleanup_error_after_success(self):
        stderr = self.finish(self.start(CASE_REMOVE_FAIL="1"), 26)
        self.assertIn("Could not remove", stderr)
        self.assertTrue(self.policy.exists())
        self.finish(self.start(), 1)

    def test_preserves_probe_failure_even_if_cleanup_fails(self):
        stderr = self.finish(
            self.start(CASE_PROBE_STATUS="41", CASE_REMOVE_FAIL="1"), 41
        )
        self.assertIn("Could not remove", stderr)

    def test_signal_during_install_does_not_skip_cleanup(self):
        gate = self.blocker("install")
        first = self.start()
        self.wait_for_event("install")
        first.send_signal(signal.SIGTERM)
        gate.unlink()
        self.finish(first, 143)
        self.assertNotIn("probe", self.read_events())
        self.assertEqual(self.read_events()[-2:], ["extract", "remove"])

    def start_on_pty(self, **options):
        try:
            master_fd, slave_fd = pty.openpty()
        except OSError as error:
            self.skipTest(f"No PTY available: {error}")
        master = os.fdopen(master_fd, "rb", buffering=0)
        self.addCleanup(master.close)
        try:
            proc = self.start(stdin=slave_fd, **options)
        finally:
            os.close(slave_fd)
        return proc, master

    @unittest.skipUnless(sys.platform == "linux", "requires a Linux PTY")
    def test_terminal_resize_keeps_probe_but_hangup_cleans_up(self):
        # There is no compositor here. Working with the open PTY models
        # a still-open terminal, and closing the master causes a real HUP.
        gate = self.blocker("probe")
        first, master = self.start_on_pty()
        self.wait_for_event("probe")

        size = struct.pack("HHHH", 37, 121, 0, 0)
        fcntl.ioctl(master.fileno(), termios.TIOCSWINSZ, size)
        self.wait_for_event("probe-winch")
        self.assertIsNone(first.poll())
        self.assertTrue(self.policy.exists())
        self.assertNotIn("remove", self.read_events())
        self.finish(self.start(), 75)

        master.close()
        self.finish(first, 129)
        events = self.read_events()
        self.assertIn(events[-3], ("probe-hup", "probe-term"))
        self.assertEqual(events[-2:], ["extract", "remove"])
        self.assertFalse(self.policy.exists())
        self.assertEqual(list(self.lease.iterdir()), [])
        gate.unlink()
        self.finish(self.start(), 0)

    def test_group_term_after_policy_visible_during_install_cleans_up(self):
        gate = self.blocker("install-result")
        first = self.start()
        self.wait_for_event("install-result-pending")
        self.assertTrue(self.policy.exists())
        # Model a scope stop: the wrapper and the installer both get TERM.
        os.killpg(first.pid, signal.SIGTERM)
        gate.unlink()
        self.finish(first, 143)
        self.assertNotIn("probe", self.read_events())
        self.assertEqual(self.read_events()[-2:], ["extract", "remove"])
        self.assertFalse(self.policy.exists())
        self.finish(self.start(), 0)

    def finish_detached_probe(self, gate):
        # Release the fake probe normally if an assertion fails.
        gate.unlink(missing_ok=True)
        deadline = time.monotonic() + 5
        while self.lease.is_dir() and time.monotonic() < deadline:
            fd = os.open(self.lease, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(0.02)
            else:
                return
            finally:
                os.close(fd)
        if self.lease.is_dir():
            self.fail("Detached fixture did not release its lease")

    @unittest.skipUnless(
        sys.platform == "linux" and shutil.which("setsid"),
        "requires Linux PTYs and util-linux setsid",
    )
    def test_detached_session_and_probe_survive_terminal_hangup(self):
        gate = self.blocker("probe")
        journal = self.fixture / "bin" / "systemd-cat"
        self.script(journal, """
            [ "$1" = "--identifier=droidpc-native-probe" ] && [ "$2" = "--" ]
            shift 2
            exec "$CASE_PYTHON" -B -c '
import os, pathlib, sys
assert os.getpid() == os.getsid(0)
assert all(os.path.samefile("/proc/self/fd/" + str(fd), "/dev/null")
           for fd in range(3))
pid_file = pathlib.Path(os.environ["CASE_DIR"]) / "detached-pid"
pid_file.write_text(str(os.getpid()))
os.execv(sys.argv[1], sys.argv[1:])
' "$@"
        """)
        launcher = self.fixture / "mock-scope-launcher"
        helper = self.fixture / "scripts" / "start-native-probe-detached.sh"
        helper.write_text((ROOT / "scripts/start-native-probe-detached.sh").read_text())
        helper.chmod(0o700)
        self.script(launcher, """
            trap 'exit 129' HUP
            "$CASE_DIR/scripts/start-native-probe-detached.sh"
            while :; do sleep 0.02; done
        """)
        parent, master = self.start_on_pty(
            command=[launcher], CASE_PYTHON=sys.executable,
            DROIDPC_NATIVE_PROBE="1", CASE_SELINUX="1",
        )
        self.addCleanup(self.finish_detached_probe, gate)
        self.wait_for_event("probe")
        pid = int((self.fixture / "detached-pid").read_text())
        self.assertNotEqual(os.getsid(pid), os.getsid(parent.pid))
        master.close()
        self.finish(parent, 129)
        self.assertTrue(self.policy.exists())
        self.assertNotIn("remove", self.read_events())
        self.finish(self.start(), 75)

        os.kill(pid, signal.SIGTERM)
        self.wait_for_event("remove")
        self.finish_detached_probe(gate)
        self.assertFalse(self.policy.exists())
        self.finish(self.start(), 0)

    def test_detached_probe_rejects_wrong_selinux_domain_before_policy(self):
        stderr = self.finish(self.start(
            DROIDPC_NATIVE_DETACHED="1", CASE_SELINUX="1",
            CASE_CONTEXT="system_u:system_r:unconfined_service_t:s0"
        ), 1)
        self.assertIn("cannot use this SELinux context", stderr)
        self.assertEqual(self.read_events(), [])
        self.assertFalse(self.lease.exists())

    def test_signals_stop_probe_before_cleanup(self):
        gate = self.blocker("probe")
        for sig, status in (
            (signal.SIGHUP, 129), (signal.SIGINT, 130), (signal.SIGTERM, 143)
        ):
            with self.subTest(sig=sig):
                self.events.write_text("")
                first = self.start()
                self.wait_for_event("probe")
                first.send_signal(sig)
                self.finish(first, status)
                self.assertEqual(
                    self.read_events()[-3:], ["probe-term", "extract", "remove"]
                )
                self.assertFalse(self.policy.exists())
        gate.unlink()


if __name__ == "__main__":
    unittest.main()
