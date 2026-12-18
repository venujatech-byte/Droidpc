# Native-window proof: Settings and Jelly

A custom system/vendor image is only one part of native desktop integration.
The first proof uses the pinned Android 13 pair and the existing guest Wayland
composer. The Rust viewer remains a known single-display baseline, not a
per-app window path. See the [roadmap](../../docs/NATIVE_APP_ROADMAP.md) and
[audit](../../docs/NATIVE_APP_AUDIT.md) for the recorded Fedora baseline.

## Host/guest boundary

- **Guest:** Android owns task IDs, bounds, lifecycle and input targets. The
  composer groups layers by task ID and publishes a Wayland toplevel per task.
  Track a task by guest boot, Android user and task ID; one package can own
  several tasks. Do not split the full Android screen by cropping it.
- **Host:** One session owns guest startup and teardown independently of any
  window. The logged-in desktop owns window placement, and Droidpc owns its
  app discovery, launch commands and per-user desktop entries. A Wayland client
  cannot assume it can position or focus arbitrary desktop windows.
- **Contract to verify:** A close or focus change must reach the matching
  Android task. An actual resize must change that task's bounds and layout.
  The reference Lineage 20 composer uses shared display geometry in its
  configure handler; its task interface has focus and removal, but no resize
  call. If resizing only stretches pixels or changes both apps, record the
  failing link before proposing a new per-task bounds hook.

## Start the native-only probe

From the repository root on the existing trusted Linux Wayland development
host, use the same pinned LineageOS system/vendor pair as the capture baseline.
Close any existing Droidpc probe first. Build just the controller:

```sh
cargo build --release -p droidpc-cli
./target/release/droidpc-cli launch --native-probe
```

The flag requires the current session's `WAYLAND_DISPLAY` and a built-in
verified image pair. It uses the existing temporary development policy, DRM and
Wayland socket. Do not use this probe for third-party APKs. It creates a fresh
disposable guest `/data`, does not reuse the mirror profile, and drops its data
on normal teardown. Networking defaults to off. If deliberately testing
Jelly's download survival, set `DROIDPC_PROBE_NETWORK=1` before the same launch
to use the existing private guest network, which adds no inbound port forwards.

The foreground launch prints `NATIVE_WINDOW_PROBE=1`. Keep that terminal
open, and stop the guest with Ctrl+C. A terminal close can hang up this
foreground command; a terminal minimize should not stop a Linux process.

To test with no connection to the launch terminal, use the optional detached
systemd scope **instead of** the foreground launch:

```sh
./target/release/droidpc-cli launch --native-probe --detach
./target/release/droidpc-cli native-session status
./target/release/droidpc-cli native-session logs
# After testing, and before logging out of this Wayland session:
./target/release/droidpc-cli native-session stop
```

Start it from the Wayland session you intend to use; it uses that desktop's
socket but detaches the worker from the terminal. This requires a running
system systemd manager and the same sudo approval as the foreground probe.
The scope preserves the sudo caller's execution context; don't disable
SELinux or change policy to make this mode work. Unset `DROIDPC_CGROUP_V2` for
this mode; the experimental delegated cgroups are foreground-only. A launch
returning only means the worker was started, not that Android is ready. Wait
for a successful native diagnostic before closing the terminal. Logs are the
latest 80 journal lines for this scope in the current host boot. The normal
host lease prevents running both modes at once. The worker doesn't restart or
reattach automatically after desktop logout. Stop it explicitly to clean up
the temporary policy and guest data.

Neither mode starts a Rust/GTK viewer, capture pipe, injected input pipe, or
IME-disabling helper. Closing an app window must not terminate the guest.
Detaching does not fix a guest composer or input failure. If either window
still disappears, record whether the scope and the guest identity survived.

## Retest with the October LineageOS vendor

For the unstable September multi-window run, try the verified **September
VANILLA system + October MAINLINE vendor** combination. It stays on the same
Android 13 LineageOS system, and you do not need to compile an Android image.
Follow the [unprivileged preparation command](../verify/README.md#verified-vendor-only-diagnostic-comparison)
with the October archive. This keeps the September pair untouched.

After stopping the previous guest, run this from the repository root on the
same Linux Wayland desktop:

```sh
profile=waydroid-20261022
DROIDPC_NATIVE_VENDOR_PROFILE="$profile" \
DROIDPC_IMAGES_DIR="$HOME/droidpc-image-tests/$profile" \
    ./target/release/droidpc-cli launch --native-probe
```

Add `--detach` for a separate terminal-lifetime comparison once the guest can
start. The launch log prints the exact verified vendor profile. Keep the
compositor, allocator and network setting the same between runs. If October
will not start, capture its launcher/journal error before changing settings.
The [April rollback comparison](../verify/README.md#verified-vendor-only-diagnostic-comparison)
is available separately; neither candidate silently replaces the baseline.
October contains the verified focus and unchanged-size hotplug fixes, but
independent resize and GBM support still need live validation.

## Observe the two windows

From a second host terminal, run the fixed, read-only diagnostic:

```bash
sudo ./scripts/diagnose-android-graphics.sh --native
```

Wait for `sys.boot_completed=1`, `persist.waydroid.multi_windows=true`,
the native capture-skip marker, and a matched guest identity recheck. Check
`DROIDPC_NATIVE_INPUT_PREREQUISITES=observed` for the guest pointer and
keyboard paths; this is not itself a successful click.
Keep only one probe running. Do not reuse a PID from a previous boot.
See [the diagnostic guide](../../docs/NATIVE-DIAGNOSTIC.md) for its limits.

To launch the test apps, enter only that **same live** development guest
from the trusted SELinux host. This does not start or expose ADB:

```bash
read -r -p 'DROIDPC_GUEST_HOST_PID from the snapshot: ' pid
case "$pid" in
  ''|*[!0-9]*) printf '%s\n' 'Expected the exact numeric guest PID.' >&2 ;;
  *) sudo runcon -t droidpc_probe_t -- nsenter --target "$pid" \
       --mount --pid --net --root --wdns=/ -- /system/bin/sh ;;
esac
```

The following commands run **inside** the guest shell, not on Linux.

Launch the two bundled apps in the same guest. The package-valued
`waydroid.active_apps` selects app mode instead of the full Android desktop;
`5` is the guest's freeform windowing mode in Android 13.

```sh
setprop waydroid.active_apps com.android.settings
cmd activity start-activity -W --windowingMode 5 \
    -a android.intent.action.MAIN -c android.intent.category.LAUNCHER \
    -n com.android.settings/.Settings
setprop waydroid.active_apps org.lineageos.jelly
cmd activity start-activity -W --windowingMode 5 \
    -a android.intent.action.MAIN -c android.intent.category.LAUNCHER \
    -n org.lineageos.jelly/.MainActivity
cmd activity stack list
```

If the task list has both apps but the compositor does not show two mapped
toplevels, record the two task IDs, service states and compositor observation;
do not treat the command's return status as a windowing success. Follow the
checklist below before changing the guest composer or promising native
window behavior.

Click inside Settings and Jelly, then minimize just the launch terminal on
the same workspace and check both windows again. Use the [before-and-after
lifecycle check](../../docs/NATIVE-LIFECYCLE.md) if either app disappears.
If using the detached scope, separately close the already-returned launch
terminal once the guest is ready, and confirm the same guest still answers.

## Read-only guest snapshot

On the approved disposable development profile, run this from a shell you
already have **inside the running guest**, by feeding the script on stdin to
that shell, or by running `/system/bin/sh read-native-capabilities.sh` if the
file is already visible there. No device setup, new shell transport, host
privileges or mode changes are performed by the collector.

Capture a snapshot with both apps open and again after closing Settings. It
prints the loaded multi-window property, selected service registrations,
PC/freeform declarations, input endpoint modes, and Android task/activity rows
for just the two test packages. The presence of a property, service or FIFO is
a clue, not proof of render, focus, freeform support or input delivery. A missing
service, permission-denied result or unavailable probe should be recorded
separately from a tested failure. Do not share unredacted logs from a personal
profile.

## Live proof checklist (not run by the collector)

Start only after session ownership and one-guest recovery are in place. Use the
documented development host first. Record Droidpc commit, system/vendor
SHA-256 hashes, kernel, compositor and version, GPU/driver, guest allocator and
the guest init PID plus start time on the host. A PID alone can be reused.
Use bundled apps: Settings (`com.android.settings`) and Jelly
(`org.lineageos.jelly`).

| Check | What to record |
| --- | --- |
| Native run, not the mirror | Verify the guest actually loaded its multi-window setting and the intended native Wayland path is active. Verify the Rust viewer, `screenrecord` and `screencap` are absent; keep the existing continuous capture baseline separate. |
| Two task surfaces | Open both apps in the same guest. Correlate their distinct Android task IDs with two concurrent `xdg_toplevel` identities using guest composer and compositor/client observations. Record the Wayland connection as well as object ID, since object IDs are connection-local and can be reused. Two screenshots or a Wayland globals listing cannot establish the mapping. |
| Independent resize and pixels | Move, overlap and resize each app. Record before/after Android task bounds and visible layout reflow, not just the host window size. The other app must not change size or leak pixels. Try a dialog or popup. If current guest bounds cannot be inspected, leave this check unverified. |
| Focus and input | Switch between windows using the desktop task switcher. Type into Settings search and into Jelly's address field. Click or scroll in each. Verify delivery only to the focused task and release held inputs on focus loss. |
| Independent close and guest survival | Start a known test-file download in Jelly. Close Settings; its toplevel must go away, Jelly must keep its state and transfer, and guest identity must not change. Reopen Settings without restarting Jelly or the guest. Record whether close removes or backgrounds the task. |
| Desktop entry pairing | The reference guest advertises `waydroid.<package>`. For a Droidpc desktop build use one agreed app-ID prefix and matching `<app-id>.desktop` file names. Launch both from the desktop and verify task-switcher icon/activation. Mark this follow-up unverified if launch only worked from a guest shell; that can prove the windows but not desktop integration. |

If possible, open two tasks from one package and record whether both get their
own toplevel while sharing the package's desktop ID. Record results per app,
image, GPU and compositor. This proof does not establish zero-copy rendering,
universal app support, ARM translation, audio, clipboard, notifications, or
game controls. Trace buffer import, synchronization and release separately
before making a copy or latency claim.

References: [Waydroid multi-window option](https://docs.waydro.id/usage/waydroid-prop-options),
[task grouping](https://github.com/waydroid/android_hardware_waydroid/blob/lineage-20/hwcomposer/modes/multi-window.cpp),
[configure, focus, close and app IDs](https://github.com/waydroid/android_hardware_waydroid/blob/lineage-20/hwcomposer/wayland-hwc.cpp),
[desktop entry spec](https://specifications.freedesktop.org/desktop-entry-spec/latest/file-naming.html).

Offline collector tests (simulated Android CLI output, no guest required):

```sh
python3 -B -m unittest discover -s android/desktop -p 'test_*.py'
```
