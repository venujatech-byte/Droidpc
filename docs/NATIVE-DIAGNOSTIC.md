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

The native-only launch creates a private guest `/dev/input` early in
Android init (`2770 root:system`). The Wayland composer runs as the host UID
with primary group `system` (1000) and creates group-accessible FIFOs on seat
capability events. The set-group-ID directory keeps the FIFOs in the system
group even when the host UID is not 1000. The host `/dev/input` is not forwarded.
The collector checks actual FIFO types and expected
ownership/modes, then looks only for their matching EventHub registrations.
Pointer and keyboard are the desktop prerequisites; touch and tablet depend
on the compositor and hardware. An observed marker does not prove a click
was delivered. If both endpoints register but clicks still fail, switch
between the individual host windows and check which guest task has focus
before changing any compositor or Android settings. `waydroid.open_windows`
and `persist.waydroid.suspend` are optional lifecycle clues, not input checks.

Upstream references: [Waydroid composer service](https://github.com/waydroid/android_vendor_waydroid/blob/4dced17d9528ba07f6a6eab11b78a8ed38a36067/rootdir/etc/init.waydroid.rc#L42-L49),
[Wayland seat handling](https://github.com/waydroid/android_hardware_waydroid/blob/lineage-20/hwcomposer/wayland-hwc.cpp#L1250-L1292),
and [Android 13 EventHub support](https://github.com/waydroid/android_vendor_waydroid/blob/4dced17d9528ba07f6a6eab11b78a8ed38a36067/waydroid-patches/base-patches-33/frameworks/native/0004-EventHub-Add-wayland-inputs-support.patch).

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
