# LineageOS window integration: choose the next test before rebuilding

**Decision:** keep LineageOS. The existing x86_64 LineageOS 20 boot is a
baseline, not a solution to multiple windows. Stock Waydroid's separate
windows did not work in the prior desktop test. The initial DroidPC image kit changes
identity, update packages and provenance, not how tasks become windows.
Do not spend a full Android compile just to test this behavior.

| Route | Decision | Build or runtime consequences |
| --- | --- | --- |
| **One virtual display per app** | First diagnostic or compatibility path | Start two independent secondary displays in the **existing** LineageOS guest. scrcpy creates Linux windows with encoded guest video, so this is not zero-copy and may not have enough encoder capacity. |
| **Task-aware LineageOS compositor** | Long-term native Wayland path | Prove task IDs, compositor surfaces, resize requests and input ownership before changing Android. The eventual change may be a small guest composer/framework component plus host session changes, not a replacement ROM. |
| **AnvilDroid** | Closest x86_64 reference | Its documented Android 13 path adds an HWC bridge and task helpers to a Waydroid-compatible guest. Its Linux compositor gets DMA-BUFs instead of a video stream. Tested images and custom overlay compatibility are narrower than the project's demo. Don't copy its entire preload or change an installed runtime for this proof. |
| **ChromeOS ARCVM** | Borrow the design only | ARCVM's VM/Wayland transport and task-to-window identity are useful references. Open ChromiumOS source does not provide a complete redistributable ARC Android guest and desktop setup for this project. A ChromeOS image would not meet the LineageOS requirement. |
| **apklayer** | Not a guest replacement | Upstream has reported an Intel x86_64 Linux test, but it uses LineageOS libraries and a different JVM/runtime model, not a booted full LineageOS guest. |

Sources: [AnvilDroid display path][anvil], [ARCVM architecture][arcvm],
[ChromiumOS FAQ][chromium-faq], [Chromium ARC task mapping][task-map],
[apklayer x86 results][apklayer], [Android activity launch restrictions][launch].

## Fast proof using the existing guest

Use the Linux desktop connected to your disposable LineageOS 20 guest,
not a headless VM used only to compile the source. This requires an
**already authorized** ADB connection to that test guest and an Android
video encoder. DroidPC's current shell launcher does not provide ADB
transport. If no authorized local connection is already available, stop
at that gate. Do not open or forward the debug image's ADB port or
disable authentication to run the test.

Download the pinned [official Linux x86_64 scrcpy 5.1 archive][scrcpy] to
the desktop, verify its SHA-256, and extract it. No Android build, root
install or separate ADB package is needed for this release:

```bash
file=scrcpy-linux-x86_64-v5.1.tar.gz
curl -fL -o "$file" \
  "https://github.com/Genymobile/scrcpy/releases/download/v5.1/$file"
printf '%s  %s\n' \
  2baf9aa7ce484f23fea9acde48dc9d339a271c04ba36df301a6741ffa96e769e \
  "$file" | sha256sum -c - && tar -xzf "$file"
```

From the DroidPC checkout, set `tool` to the absolute path of the
extracted folder. List devices and choose only your disposable guest:

```bash
tool="$HOME/Downloads/scrcpy-linux-x86_64-v5.1"
"$tool/adb" devices -l
read -r -p 'Exact serial of the authorized test guest: ' serial
ADB="$tool/adb" SCRCPY="$tool/scrcpy" \
  sh android/desktop/prove-virtual-displays.sh "$serial" settings
```

When the Settings window is visibly running, open a second terminal
from the same checkout. Set `tool` and `serial` to the same values and run:

```bash
ADB="$tool/adb" SCRCPY="$tool/scrcpy" \
  sh android/desktop/prove-virtual-displays.sh "$serial" jelly
```

Start them **one at a time**. This release uploads the server JAR to the
same guest path for each session. Wait until the first window is visible
before uploading the second. The proof script selects only Settings or
the installed Jelly package by name and disables audio and automatic
clipboard sync. It makes no ADB pairing, connect or tcpip request. There
is no production support claim.

Pass requires two visible windows from the same guest, real layout
reflow in each on resize, input to the focused app only, and Jelly
remaining open with its state when Settings closes. Capture window names,
`scrcpy` failure text, and guest version. Two separate windows with
encoded transport do not prove direct buffers, secure/DRM content, ARM
app support, per-task app lifecycle, IME behavior or gaming latency.
See [scrcpy's tagged virtual display docs][vd] and [build guide][scrcpy-build]
if you prefer compiling the host client.

## Native development gate

First make guest startup/lifetime independent of any one viewer.
Run the [native capability collector](../android/desktop/README.md) in a
disposable session with capture stopped. Correlate two **Android task IDs**
to two host surface IDs. Resize just one Android task and check whether
the host window reflows or stretches pixels. If stock HWC produces no
independent surface, separate **missing task metadata** from **failed
Wayland buffer submission** before modifying resize. Inspect the guest
build properties and ABI before a small composer-only overlay experiment.
Do not mount or preload an unrelated `.so` into the working image.

Verification here: official archive SHA-256, Linux binary/version and
CLI flags checked. The launcher is covered by offline stub-device tests.
No live DroidPC ADB transport or independent desktop windows were tested.

[anvil]: https://github.com/anvildroid/anvildroid/blob/a7b72e0951f47a9bf3b0fef624058c850eeefe94/docs/TECHNICAL.md#display-path
[arcvm]: https://chromeos.dev/en/posts/making-android-runtime-on-chromeos-more-secure-and-easier-to-upgrade-with-arcvm
[chromium-faq]: https://www.chromium.org/chromium-os/chromium-os-faq/
[task-map]: https://chromium.googlesource.com/chromium/src/+/e3ed81b4aeea523d041f3d62d4ae5779ca1c9fd2/chromeos/ash/experiences/arc/arc_util.cc
[apklayer]: https://github.com/erfanoabdi/apklayer/blob/main/docs/X86_64.md#verified-on-a-pc-2026-11-04
[launch]: https://source.android.com/docs/core/display/multi_display/activity-launch
[scrcpy]: https://github.com/Genymobile/scrcpy/releases/tag/v5.1
[vd]: https://github.com/Genymobile/scrcpy/blob/v5.1/doc/virtual-display.md
[scrcpy-build]: https://github.com/Genymobile/scrcpy/blob/v5.1/doc/build.md
