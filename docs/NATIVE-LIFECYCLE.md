# Separate terminal hiding, Android exit, and composer restart

Use the trusted disposable native probe, and keep a **second host terminal**
open for tests. Closing the launch terminal can send SIGHUP to the foreground
wrapper, which forwards stop to the guest. Do not use terminal close as a
workaround for broken clicks. Once you have recorded the foreground result,
repeat with the [optional detached probe](../android/desktop/README.md#start-the-native-only-probe)
to isolate terminal lifetime from Wayland presentation.

## One run, three observations

1. Start the existing native-only probe from the first terminal. Leave both
   Settings and Jelly open in separate windows. In the second terminal run
   the existing approved read-only diagnostic. Save a **fresh** report; the
   snapshot refuses files without the guest identity recheck.

```sh
sudo ./scripts/diagnose-android-graphics.sh --native > before-guest.txt
python3 android/desktop/native-lifecycle.py snapshot \
    --guest-report before-guest.txt --phase before \
    --settings visible --jelly visible --focus other > before.json
```

2. **Minimize just the launch terminal** using its own minimize button or
   window menu, not Show Desktop or a workspace switch. Leave it minimized;
   check whether each Android window is still visible, only listed in the
   compositor's window switcher, or not seen. Click each app's own content
   (e.g. Settings search and Jelly's address bar) and note whether it received
   the click separately from which desktop window became active. Use the same
   desktop session and workspace. In particular, record the visual state
   before opening a compositor inspector, which can change focus.
3. While still minimized, run the same fixed diagnostic in the second
   terminal. If it succeeds, use the new report. If it cannot find the
   original guest, snapshot against the previous identity instead; don't
   restart Android to obtain the "after" report.

```sh
sudo ./scripts/diagnose-android-graphics.sh --native > after-guest.txt
python3 android/desktop/native-lifecycle.py snapshot \
    --guest-report after-guest.txt --phase minimized \
    --settings not-seen --jelly not-seen --focus other > minimized.json
python3 android/desktop/native-lifecycle.py compare before.json minimized.json
```

The window and focus values above are examples; replace them with your
observations. Window choices are `visible`, `still-listed`, `not-seen`, and
`unknown`. Focus choices are `settings`, `jelly`, `terminal`, `other`,
and `unknown`. If the fixed diagnostic fails, use
`--from-snapshot before.json` instead of `--guest-report after-guest.txt`.
That rechecks only the original host process identity, without sudo.

Repeat after restoring the terminal with `--phase restored`. Only then, on
a disposable run with nothing to save, **close** the launch terminal as a
separate test and record `--phase closed` against the original snapshot.
Keep the observer terminal open. Closing the foreground launcher can stop
the guest; minimizing it should not.

## Interpret the results

- **Same guest init, system_server and composer:** no process restart was
  observed. If the same windows are still listed, investigate compositor
  visibility, workspace or activation. If they are not seen, inspect whether
  Android lost its open windows or changed app mode; unchanged processes do
  not tell us whether the compositor unmapped a particular surface.
- **Same init, different system_server or composer:** the guest did not exit,
  but Android or the hardware composer restarted. That is not explained by
  a terminal transient relationship alone.
- **Gone, reused or different guest:** investigate launcher exit and signal
  handling first. For a terminal close, that is expected in this foreground
  probe. For minimize, record the exact desktop action and the other
  terminal's output. A hidden or inaccessible identity is **unverified**,
  not proof of exit.

The helper does not enumerate the compositor's private state, send events,
or change global settings. Its window/focus fields are your observations.
`not-seen` isn't proof of destruction, and app IDs are not unique task IDs.
The helper checks PID **and** process start time within one host boot, then
reads only fixed process metadata for descendants. It needs no privilege
of its own. A child identity that is hidden, ambiguous or missed during a
restart remains unverified. These are point-in-time observations.

GNOME's built-in Looking Glass Windows tab can help check app identity
(Alt+F2, type `lg`, then choose **Windows**). Do not enable unsafe mode
or run evaluator code. Use distinct host app identities for Settings and
Jelly; guest freeform task bounds are not host window positions.
[GNOME window inspector](https://gitlab.gnome.org/GNOME/gnome-shell/-/blob/main/js/ui/lookingGlass.js)
and [Wayland toplevel roles](https://gitlab.freedesktop.org/wayland/wayland-protocols/-/blob/main/stable/xdg-shell/xdg-shell.xml).

Stock Waydroid's `waydroid.active_apps=none` selects closed presentation
mode, while a package selects app mode. Its separate idle suspension path
requires a true suspend policy and zero open windows before asking the host
hardware service to suspend. Droidpc's foreground probe does not run
Waydroid's freeze/stop host manager. A missing property is not an observed
zero or a suspend event. [Waydroid HWC mode selection](https://github.com/waydroid/android_hardware_waydroid/blob/6e898e9d18f442873305f4992df6e6148aa1e693/hwcomposer/hwcomposer.cpp)
and [Android 13 Waydroid idle policy](https://github.com/waydroid/android_vendor_waydroid/blob/1b95b85221f4faaa357932fa5e93eacb7430f636/waydroid-patches/base-patches-33/frameworks/base/0006-Power-Add-proper-suspender.patch).

Offline tests: `python3 -B -m unittest discover -s android/desktop -p test_native_lifecycle.py`.
