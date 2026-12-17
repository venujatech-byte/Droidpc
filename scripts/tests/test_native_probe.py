"""Mock shell fragments only: never start a guest, sudo, or device mounts."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = (Path(__file__).resolve().parents[1] /
          "probe-android-init.sh").read_text()


def block(start, stop):
    return SOURCE.split(start, 1)[1].split(stop, 1)[0]


def run_shell(code, **env):
    return subprocess.run(
        ["/bin/sh", "-eu", "-c", code],
        env={"PATH": os.defpath} | env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )


class NativeProbeTests(unittest.TestCase):
    def test_profile_switch_and_offline_default(self):
        code = block(
            "# Native presentation uses",
            'case "$network_enabled" in',
        )
        code = "# Native presentation uses" + code
        code += '\nprintf "%s %s\\n" "$mirror_enabled" "$network_enabled"'
        cases = [
            ({}, "0 0"),
            ({"DROIDPC_PROBE_WINDOW": "1"}, "1 1"),
            ({"DROIDPC_PROBE_WINDOW": "1", "DROIDPC_NATIVE_PROBE": "1",
              "WAYLAND_DISPLAY": "wayland-9"}, "0 0"),
            ({"DROIDPC_PROBE_WINDOW": "1", "DROIDPC_NATIVE_PROBE": "1",
              "DROIDPC_PROBE_NETWORK": "1", "WAYLAND_DISPLAY": "wayland-9"},
             "0 1"),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                result = run_shell(code, **values)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
        for invalid in (
            {"DROIDPC_PROBE_WINDOW": "0", "DROIDPC_NATIVE_PROBE": "1",
             "WAYLAND_DISPLAY": "wayland-9"},
            {"DROIDPC_PROBE_WINDOW": "1", "DROIDPC_NATIVE_PROBE": "1"},
            {"DROIDPC_PROBE_WINDOW": "1", "DROIDPC_NATIVE_PROBE": "foo"},
        ):
            result = run_shell(code, **invalid)
            self.assertNotEqual(result.returncode, 0, result.stderr)

    def test_native_uses_new_private_data_instead_of_existing_profile(self):
        start = 'tmp=$(mktemp -d /tmp/droidpc-init.XXXXXX)\n'
        code = block(start, '\ncleanup() {')
        # Run the real mode-to-data selection twice with a unique scratch path.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "data"
            existing.mkdir()
            sentinel = existing / "keep"
            sentinel.write_text("normal profile")
            isolated = []
            for _ in range(2):
                run = tempfile.mkdtemp(dir=root, prefix="private.")
                result = run_shell(
                    code + '\nprintf "%s\\n" "$data_dir"',
                    native_probe="1", tmp=run, data_dir=str(existing),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                isolated.append(Path(result.stdout.strip()))
                self.assertEqual(isolated[-1], Path(run) / "native-data")
            self.assertNotEqual(*isolated)
            self.assertEqual(sentinel.read_text(), "normal profile")

    def test_generated_native_rc_excludes_both_capture_and_input(self):
        code = "final_state_arg=\n" + block(
            "final_state_arg=\n",
            "\ndebugfs -R 'cat /system/etc/init/hw/init.rc'",
        )
        for native in (True, False):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as d:
                path = Path(d)
                props = path / "vendor-properties.prop"
                props.write_text("waydroid.host.uid=1000\n")
                result = run_shell(
                    code, tmp=d, native_probe=str(int(native)),
                    mirror_enabled=str(int(not native)), capture_source="display",
                    vendor_namespace="waydroid",
                    vendor_property_path="/vendor/waydroid.prop",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                rc = (path / "probe.rc").read_text()
                self.assertIn("read-final-state.sh", rc)
                self.assertEqual("read-final-state.sh no-capture" in rc,
                                 native)
                for service in ("service droidpc-screen", "start droidpc-screen",
                                "droidpc-read-input.sh",
                                "droidpc-disable-ime.sh"):
                    self.assertEqual(service in rc, not native, service)
                self.assertEqual("persist.waydroid.multi_windows=true" in
                                 props.read_text(), native)

    def test_native_rejects_an_incompatible_vendor_property_import(self):
        code = "final_state_arg=\n" + block(
            "final_state_arg=\n",
            "\nprintf '%s\\n' \\\n    'on early-init'",
        )
        with tempfile.TemporaryDirectory() as d:
            result = run_shell(
                code, tmp=d, native_probe="1", vendor_namespace="waydroid",
                vendor_property_path="/vendor/unrelated.prop",
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Waydroid vendor boot property path", result.stderr)

    def test_native_creates_no_viewer_fifos_and_sets_no_capture_binds(self):
        start = '''if [ "$mirror_enabled" = 1 ]; then
    attempt=0
    while [ "$attempt" -lt 1000 ]; do'''
        alloc = start + block(start, "\nif [ -n \"$render_node\" ]; then")
        bind = '''if [ "$mirror_enabled" = 1 ]; then
    set -- "$@" --ro-bind "$tmp/stream-screen.sh"'''
        actions = bind + block(bind, '\nset -- "$@" \\\n')
        fifo = '''if [ "$mirror_enabled" = 1 ]; then
    set -- "$@" \\
        --bind "$stream_fifo"'''
        actions += "\n" + fifo + block(fifo, '\nif [ -n "$render_node" ]; then')
        for native in (True, False):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as d:
                result = run_shell(
                    ''': > "$tmp/fifo-calls"
                    mkfifo() { echo "$1" >> "$tmp/fifo-calls"; }
                    id() { echo 1000; }
                    chown() { :; }
                    chmod() { :; }
                    set -- bwrap
                    ''' + alloc + "\n" + actions +
                    '\nprintf "%s\\n" "$@"',
                    tmp=d, guest_runtime_dir=d, stream_fifo="", input_fifo="",
                    mirror_enabled=str(int(not native)), SUDO_USER="nobody",
                    window_backend="screenshots",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for target in ("droidpc-stream-screen.sh", "droidpc-read-input.sh",
                               "droidpc-disable-ime.sh", "droidpc-screen.pipe",
                               "droidpc-input.pipe"):
                    self.assertEqual(target in result.stdout, not native,
                                     target)
                calls = (Path(d) / "fifo-calls").read_text().splitlines()
                self.assertEqual(len(calls), 0 if native else 2)


    def test_foreground_native_session_waits_on_guest_not_viewer(self):
        begin = '    if [ -n "$viewer_pid" ]; then\n        (\n'
        code = begin + block(
            begin, '\nelse\n    if [ -n "$cgroup_manager" ]; then',
        )
        stubs = """
        kill() { echo "kill $*" >> "$calls"; return 1; }
        wait() { echo "wait $*" >> "$calls"; }
        """
        with tempfile.TemporaryDirectory() as d:
            calls = Path(d) / "calls"
            result = run_shell(
                stubs + code, calls=str(calls),
                viewer_pid="", monitor_pid="", guest_pid="12345",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls.read_text().splitlines(), ["wait 12345"])

    def test_native_skips_only_final_screenshot(self):
        code = block('cat > "$tmp/read-final-state.sh" <<\'SH\'\n', "\nSH\n")
        for native in (True, False):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as d:
                path = Path(d)
                report_root = path / "reports"
                report_root.mkdir()
                resolved = code.replace("/tmp/droidpc-run", str(report_root))
                resolved = resolved.replace("/data", str(report_root))
                resolved = resolved.replace("/system/bin/service", "service")
                resolved = resolved.replace("/system/bin/screencap", "screencap")
                stubs = '''
                getprop() {
                    if [ "$1" = sys.boot_completed ]; then echo 1
                    else echo running; fi
                }
                pidof() { echo 1234; }
                service() { echo "Service $2: found"; }
                screencap() { printf fake-screenshot > "$2"; }
                '''
                mode = "no-capture" if native else "capture"
                result = run_shell(stubs + f"\nset -- {mode}\n" + resolved)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = (report_root / "droidpc-final-state").read_text()
                self.assertIn("Final boot/service snapshot", report)
                self.assertIn("Service activity: found", report)
                self.assertIn("Service package: found", report)
                self.assertEqual("SCREEN_CAPTURE_SKIPPED_NATIVE_PROBE" in report,
                                 native)
                self.assertEqual((report_root / "droidpc-screenshot.png").exists(),
                                 not native)


if __name__ == "__main__":
    unittest.main()
