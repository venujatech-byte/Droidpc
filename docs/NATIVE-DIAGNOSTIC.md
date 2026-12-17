# Read-only native-window diagnostic

With a trusted Droidpc development guest already running, run from the
reviewed repository checkout:

```sh
sudo ./scripts/diagnose-android-graphics.sh --native
```

Use the disposable test profile, with Settings and Jelly both open. Run the
command again after resizing or closing Settings. Compare the guest host PID,
start ticks (since this host boot), and leaf-task IDs, bounds and display IDs.
Discard snapshots if the diagnostic reports a changed guest identity.

The diagnostic finds the existing Droidpc init and runs only the fixed
[capability collector](../android/desktop/read-native-capabilities.sh) on
stdin through the existing namespace/SELinux diagnostic route. It does not
launch a guest, set properties, install an APK, start a capture or expose a
general shell. The route is for the approved development guest, not an
authorization boundary for untrusted workloads.

The collector reports live capture service properties, known capture file
paths, a point-in-time process check, and the current-run native skip marker
when one was recorded. Unavailable is distinct from not observed. Confirm the
host mirror viewer is off separately; this report cannot prove the absence
of all capture over time or that an Android task owns a host Wayland window.

Bounds come from the live Android leaf-task rows returned by the read-only
Activity Manager stack list. Only exact Settings/Jelly packages and expected
numeric fields are printed. Keep this check unverified if access is denied,
the target rows are missing, or the guest emits a different format. The
Android 13 references are
[ActivityManagerShellCommand](https://android.googlesource.com/platform/frameworks/base/+/android-13.0.0_r83/services/core/java/com/android/server/am/ActivityManagerShellCommand.java),
[RootTaskInfo formatting](https://android.googlesource.com/platform/frameworks/base/+/android-13.0.0_r83/core/java/android/app/ActivityTaskManager.java),
and
[RootWindowContainer task bounds](https://android.googlesource.com/platform/frameworks/base/+/android-13.0.0_r83/services/core/java/com/android/server/wm/RootWindowContainer.java).

Run the offline tests with fake namespace and Android commands:

```sh
python3 -B -m unittest discover -s scripts/tests -p test_diagnose_android_native.py
python3 -B -m unittest discover -s android/desktop -p test_read_native_capabilities.py
```
