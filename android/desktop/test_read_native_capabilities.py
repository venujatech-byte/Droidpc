"""Exercise the guest collector with canned Android CLI output."""
from pathlib import Path
import subprocess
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
ls() {
    [ "$*" = '-ld /dev/input/wl_keyboard_events' ] || return 2
    echo 'prw-rw---- 1 system system /dev/input/wl_keyboard_events'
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


def run_collector(stubs):
    return subprocess.run(
        ["sh", "-s"],
        input=stubs + "\n" + COLLECTOR,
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
            "feature:android.hardware.type.pc",
            "activity_task:",
            "IWaydroidTask/default alive",
            "prw-rw---- 1 system system /dev/input/wl_keyboard_events",
            "/dev/input/wl_tablet_events [missing or inaccessible]",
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
                           "fake.org.lineageos.jelly", "com.example.other",
                           "secret configuration", "com.example.secret",
                           "bounds=[0,0][1000,1000]"):
            self.assertNotIn(irrelevant, result.stdout)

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
