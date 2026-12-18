"""Exercise the guest collector with canned Android CLI output."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


COLLECTOR = Path(__file__).with_name("read-native-capabilities.sh").read_text()
COLLECTOR = COLLECTOR.replace(
    "report=/tmp/droidpc-run/droidpc-final-state", "report=/dev/null"
)
ANDROID = r"""
getprop() {
    case "$1" in
        ro.build.version.sdk) echo 33 ;;
        sys.boot_completed) echo 1 ;;
        persist.waydroid.multi_windows) echo true ;;
        ro.hardware.gralloc) echo gbm ;;
        waydroid.open_windows) echo 2 ;;
        persist.waydroid.suspend) echo true ;;
        waydroid.host.uid) printf '%s\n' "$DROIDPC_TEST_HOST_UID" ;;
        init.svc.vendor.hwcomposer-2-1) echo running ;;
    esac
}
pm() {
    [ "$*" = 'list features' ] || return 91
    printf '%s\n' 'feature:android.hardware.type.pc' 'feature:unrelated'
}
service() {
    [ "$*" = 'list' ] || return 91
    printf '%s\n' '0 activity_task: [android.app.IActivityTaskManager]' \
        '1 notification: [android.app.INotificationManager]'
}
lshal() {
    [ "$*" = 'list --types=binderized -i -S' ] || return 91
    echo 'vendor.waydroid.task@1.0::IWaydroidTask/default alive'
}
logcat() {
    echo 'I/hwcomposer: window event'
    echo 'E/hwcomposer: Failed to open pipe to InputFlinger: No such file or directory'
}
pidof() {
    case "$1" in
        screenrecord) return 1 ;;
        screencap) echo 62 ;;
        *) return 91 ;;
    esac
}
cmd() {
    [ "$*" = 'activity stack list' ] || return 91
    cat <<'END_STACK'
RootTask id=41 bounds=[0,0][1000,1000] displayId=0 userId=0
 configuration={secret configuration}
  taskId=42: com.android.settings/.Settings bounds=[-5,20][700,800] userId=0 visible=true
  taskId=44: fake.org.lineageos.jelly/.Fake bounds=[1,1][100,100] userId=0
  taskId=46: com.example.secret/.Hidden bounds=[0,0][11,11] userId=0
RootTask id=99 bounds=[0,0][800,600] displayId=19 userId=10
  taskId=101: org.lineageos.jelly bounds=[0,0][800,600] userId=10 visible=true
END_STACK
}
dumpsys() {
    if [ "$*" = '-t 5 input' ]; then
        cat <<'END_INPUT'
INPUT MANAGER (dumpsys input)
Event Hub State:
  Devices:
    5: wayland_pointer
      Path: /dev/input/wl_pointer_events
    6: wayland_keyboard
      Path: /dev/input/wl_keyboard_events
Input Dispatcher State:
  Private queue contents
  Path: /dev/input/wl_touch_events
END_INPUT
        return
    fi
    [ "$*" = '-t 5 activity activities' ] || return 91
    cat <<'END_ACTIVITY'
  * Task{14 #42 type=standard A=1000:com.android.settings}
    * Hist #0: ActivityRecord{1ab u0 com.android.settings/.Settings t42}
  * Task{15 #43 type=standard A=10142:org.lineageos.jelly}
    * Hist #0: ActivityRecord{1ba u0 org.lineageos.jelly/.MainActivity t43}
  * Task{17 #45 type=standard A=10143:fake.org.lineageos.jelly}
  * Task{19 #46 type=standard A=10100:com.example.other}
    Intent { dat=https://example.invalid/private }
END_ACTIVITY
}
"""


def create_fifo(path, mode=0o660):
    os.mkfifo(path, mode)
    path.chmod(mode)


def run_collector(stubs, input_dir=None, system_uid=None, host_uid=''):
    if input_dir is None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "input"
            directory.mkdir()
            directory.chmod(0o2770)
            for name in ("pointer", "keyboard"):
                create_fifo(directory / f"wl_{name}_events")
            return run_collector(stubs, directory, system_uid, host_uid)

    # Exercise real stat/type checks without privileged chown. Only remap
    # the Android UID/GID expectations to the fixture account.
    system_uid = os.getuid() if system_uid is None else system_uid
    collector = COLLECTOR.replace(
        "native_input_dir=/dev/input",
        f"native_input_dir={shlex.quote(str(input_dir))}",
    ).replace("2770:0:1000", f"2770:{os.getuid()}:{os.getgid()}").replace(
        "660:1000:1000", f"660:{system_uid}:{os.getgid()}"
    ).replace("660:$native_input_uid:1000", f"660:$native_input_uid:{os.getgid()}")
    return subprocess.run(
        ["sh", "-s"],
        input=stubs + "\n" + collector,
        env=os.environ | {"DROIDPC_TEST_HOST_UID": host_uid},
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )


class NativeCapabilitiesTests(unittest.TestCase):
    def test_qualified_probes_and_filtered_tasks(self):
        result = run_collector(ANDROID)
        self.assertEqual(result.returncode, 0, result.stderr)
        for clue in (
            "sys.boot_completed=1",
            "persist.waydroid.multi_windows=true",
            "waydroid.active_apps=[unset]",
            "waydroid.open_windows=2",
            "persist.waydroid.suspend=true",
            "feature:android.hardware.type.pc",
            "activity_task:",
            "IWaydroidTask/default alive",
            f"wl_keyboard_events [FIFO; mode:uid:gid=660:{os.getuid()}:{os.getgid()}]",
            "wl_tablet_events [missing]",
            "EventHub registered: pointer",
            "EventHub registered: keyboard",
            "DROIDPC_NATIVE_INPUT_PREREQUISITES=observed",
            "Failed to open pipe to InputFlinger: No such file or directory",
            "com.android.settings/.Settings t42",
            "org.lineageos.jelly/.MainActivity t43",
            "init.svc.droidpc-screen=[unset]",
            "screenrecord process [not observed in this snapshot]",
            "screencap process [observed]",
            "package=com.android.settings taskId=42 "
            "bounds=[-5,20][700,800] userId=0 displayId=0",
            "package=org.lineageos.jelly taskId=101 "
            "bounds=[0,0][800,600] userId=10 displayId=19",
        ):
            self.assertIn(clue, result.stdout)
        for irrelevant in ("feature:unrelated", "notification:", "/private",
                           "Private queue", "EventHub registered: touch", "window event",
                           "fake.org.lineageos.jelly", "com.example.other",
                           "secret configuration", "com.example.secret",
                           "bounds=[0,0][1000,1000]"):
            self.assertNotIn(irrelevant, result.stdout)

    @unittest.skipIf(os.getuid() == 0, 'fixture needs a non-root host UID')
    def test_fifo_can_remain_owned_by_non_system_host_uid(self):
        other_uid = os.getuid() + 1
        allowed = run_collector(ANDROID, system_uid=other_uid, host_uid=str(os.getuid()))
        self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=observed", allowed.stdout)
        mismatched = run_collector(ANDROID, system_uid=other_uid, host_uid=str(other_uid))
        self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed", mismatched.stdout)

    def test_rejects_real_non_fifo_and_overpermissive_fifo(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            directory.chmod(0o2770)
            pointer = directory / "wl_pointer_events"
            pointer.write_text("do not read or modify this")
            keyboard = directory / "wl_keyboard_events"
            create_fifo(keyboard, mode=0o666)
            result = run_collector(ANDROID, directory)
            self.assertIn("wl_pointer_events [wrong type, expected FIFO]", result.stdout)
            self.assertIn("wl_keyboard_events [FIFO; unexpected mode:uid:gid=666:", result.stdout)
            self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed", result.stdout)
            self.assertEqual(pointer.read_text(), "do not read or modify this")
            self.assertTrue(keyboard.is_fifo())

    def test_symlink_parent_is_not_followed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            real.chmod(0o2770)
            create_fifo(real / "wl_pointer_events")
            link = root / "input"
            link.symlink_to(real, target_is_directory=True)
            result = run_collector(ANDROID, link)
            self.assertIn(f"{link} [unexpected symlink]", result.stdout)
            self.assertNotIn(f"{link}/wl_pointer_events", result.stdout)
            self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed", result.stdout)

    def test_missing_parent_distinct_from_stat_access_denial(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "input"
            result = run_collector(ANDROID, directory)
            self.assertIn(f"{directory} [missing]", result.stdout)
            self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed", result.stdout)
            denied = run_collector(ANDROID + r'''
stat() { echo "stat: Permission denied" >&2; return 1; }
''', directory)
            self.assertIn(f"{directory} [inaccessible]", denied.stdout)
            self.assertNotIn(f"{directory} [missing]", denied.stdout)

    def test_partial_eventhub_read_does_not_mark_prerequisites(self):
        result = run_collector(ANDROID + r'''
dumpsys() {
    [ "$*" = '-t 5 input' ] || return 0
    printf '%s\n' 'Event Hub State:' '  Path: /dev/input/wl_pointer_events'
}
''')
        self.assertIn("EventHub registered: pointer", result.stdout)
        self.assertNotIn("EventHub registered: keyboard", result.stdout)
        self.assertIn("DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed", result.stdout)

    def test_partial_failure_is_not_absence(self):
        result = run_collector(
            ANDROID + """
lshal() {
    echo 'vendor.waydroid.task@1.0::IWaydroidTask/default alive'
    return 13
}
dumpsys() { echo 'Permission Denial: missing DUMP'; }
"""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lshal: probe failed (exit 13)", result.stdout)
        self.assertIn("IWaydroidTask/default alive", result.stdout)
        self.assertNotIn("lshal: no matching output", result.stdout)
        self.assertIn("Permission Denial: missing DUMP", result.stdout)

    def test_success_without_matching_rows(self):
        result = run_collector(ANDROID + "\nlshal() { :; }\ndumpsys() { :; }\n")
        self.assertIn("lshal: no matching output", result.stdout)
        self.assertIn("dumpsys: no matching output", result.stdout)
        self.assertNotIn("probe failed", result.stdout)

    def test_permission_denial_does_not_mean_no_tasks_or_recorder(self):
        result = run_collector(ANDROID + """
cmd() {
    echo 'RootTask id=1 bounds=[0,0][100,100] displayId=0 userId=0'
    echo 'Permission Denial: private detail'
}
pidof() { echo 'Permission denied' >&2; return 1; }
""")
        self.assertIn("task bounds probe unavailable", result.stdout)
        self.assertIn("screencap process [probe unavailable", result.stdout)
        self.assertNotIn("no Settings/Jelly leaf-task rows", result.stdout)
        self.assertNotIn("private detail", result.stdout)

    def test_unrecognized_bounds_are_not_substituted_by_root_bounds(self):
        result = run_collector(ANDROID + """
cmd() {
    echo 'RootTask id=1 bounds=[0,0][100,100] displayId=0 userId=0'
    echo '  taskId=2: com.android.settings/.Settings userId=0'
}
""")
        self.assertIn("lacked usable bounds", result.stdout)
        self.assertNotIn("bounds=[0,0][100,100]", result.stdout)

    def test_task_bounds_output_is_limited(self):
        result = run_collector(ANDROID + """
cmd() {
    echo 'RootTask id=1 bounds=[0,0][100,100] displayId=0 userId=0'
    for n in $(seq 1 23); do
        echo "  taskId=$n: com.android.settings bounds=[0,0][9,9] userId=0"
    done
}
""")
        self.assertEqual(result.stdout.count("package=com.android.settings"), 16)
        self.assertIn("limited to 16 rows", result.stdout)

    def test_refuses_non_android_shell(self):
        result = run_collector("getprop() { return 127; }\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("already running Android guest", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
