# Droidpc native Android app roadmap

The goal is to launch Android apps from the Linux desktop and give each
top-level Android task its own Wayland window. Closing Settings should leave
the browser running, with its tabs, downloads and focus behavior intact.

This plan follows the [15 audit findings](NATIVE_APP_AUDIT.md) and the
[container guide](ANDROID_CONTAINER_MASTER.md). The baseline is the Fedora
Wayland desktop and Android 13 x86_64 image reviewed at `5004285`.

## Current baseline

| Area | Evidence |
| --- | --- |
| Boot and devices | Android boot, Binder IPC, Intel GPU activity and delegated cgroup placement were observed. Repeatable recovery and resource limits remain unverified. |
| Networking and storage | Android validated Ethernet, HTTPS returned 204 and browser downloads worked after FUSE was exposed. |
| Presentation | The Rust viewer displays one captured screen. The user preferred continuous capture over snapshots. Host resizing scales the image. |
| Input and media | Basic keyboard, mouse and camera preview work. Unicode input, still capture and recording need fixes. Host audio remains unverified. |
| Isolation | The development launcher uses broad host privileges and a permissive SELinux domain. Restrict it to trusted development workloads. |

Keep this command as the performance baseline, run from the repository root
after the [release build](ANDROID_CONTAINER_MASTER.md#9-build-and-run).

```bash
# Source: crates/droidpc-cli/src/launch.rs and scripts/probe-android-init.sh
DROIDPC_CAPTURE_SOURCE=display ./target/release/droidpc-cli launch
```

## Proposed architecture

```mermaid
%% Source: docs/NATIVE_APP_AUDIT.md, proposed delivery steps 1–6
flowchart TD
    Desktop[Linux app launcher] --> Manager[Droidpc session manager]
    Manager --> Init[Android init]
    Manager --> Tasks[Android task and window management]
    Init --> Tasks
    Tasks --> Settings[Settings task]
    Tasks --> Browser[Browser task]
    Settings --> SF[SurfaceFlinger]
    Browser --> SF
    SF --> HWC[Guest Wayland composer]
    Tasks -. Task identity and bounds .-> HWC
    HWC -->|Task surfaces and DMA-BUFs| Host[Host Wayland compositor]
    Host --> A[Settings xdg_toplevel]
    Host --> B[Browser xdg_toplevel]
    Host -->|Configure, focus and input| Bridge[Guest window and input integration]
    Bridge --> Tasks
```

The selected vendor composer contains multi-window code and references to
`IWaydroidTask`, `xdg_toplevel` and `zwp_linux_dmabuf_v1`. The Android
framework contains Waydroid window interfaces. Live service registration,
task mapping and buffer transport still need proof. Start with the bundled
composer. If it fails, locate where task identity or independent pixels are
lost before adding framework hooks or building a replacement bridge.

## Eight delivery phases

| Phase | Work | Acceptance criteria |
| --- | --- | --- |
| 1. Stabilize the session | Prevent competing launches, verify images before privileged parsing, isolate diagnostics per boot and separate guest lifetime from viewer lifetime. Reduce privileges and enforce host policy. | A second request finds the same guest. An interrupted boot cannot reuse an old success marker. Stop and recovery preserve data and release owned resources. Verify confinement before third-party workloads. |
| 2. Prove native windows | Inspect live task and window services, input endpoints and Wayland capabilities. Enable multi-window mode on a disposable profile and check freeform support. | Pass the two-app experiment below. Record the first failing interface if blocked. |
| 3. Complete window behavior | Route configure events to task bounds. Handle decorations, focus, close, maximize, minimize, fullscreen, rotation and monitor scale changes. | Layouts reflow independently. Alt+Tab, dialogs and popups follow the correct task, including across monitors. |
| 4. Complete input | Deliver live pointer events, scroll, key releases, Unicode, input method composition, shortcuts, touch and multitouch. | Switching focus mid-drag or closing a window while typing leaves no stuck events or input in another task. |
| 5. Integrate with the desktop | Add package discovery, install, update, removal, desktop entries, icons, file and URL opening, notifications, clipboard and explicit file sharing. | Launch from GNOME, activate an existing task, open a shared file, respond to a notification and remove stale shortcuts after uninstall. |
| 6. Connect hardware and media | Check PipeWire playback and microphone routing, JPEG buffer locking, video encoding, Bluetooth, controllers and suspend/resume. | Verify playback, saved photos, decodable recordings, permission denial and device reconnection. Track each result separately. |
| 7. Measure performance and compatibility | Trace buffer formats, modifiers, synchronization and reuse. Compare CPU, GPU, memory, frame times and input latency with continuous capture. Qualify x86_64 first, then ARM translation and games. | Publish repeatable results for idle, scrolling, typing, video and overlapping windows. Document every observed copy and unsupported app behavior. |
| 8. Prepare releases | Package dependencies, diagnostics, updates, backup, restoration and rollback. Automate lifecycle and desktop acceptance checks. | A clean installation boots under enforcing policy. An interrupted upgrade recovers without losing user data. |

## First native-window experiment

Use one disposable guest profile with the bundled Settings and Jelly browser.
Record the image hashes, active allocator, service registrations and loaded
`persist.waydroid.multi_windows` value. Keep the original profile available for
the continuous-capture comparison.

- [ ] Disable the Rust viewer, `screenrecord` and `screencap` for the native run.
- [ ] Match two Android task IDs to two distinct host toplevels. Check a second task from one package separately to detect package grouping.
- [ ] Move and overlap both windows. Look for clipping, flicker, incorrect dialogs and pixels from the other task.
- [ ] Resize each window and compare its Android bounds and layout before and after.
- [ ] Switch focus and verify keyboard and pointer events reach only the intended task.
- [ ] Close Settings while Jelly downloads a file. Reopen Settings and confirm the same Android boot is still running.
- [ ] Trace DMA-BUF import and release. Record CPU readback, GPU copies and direct scanout separately.

The experiment is pending. Two visible windows alone cannot establish zero-copy
presentation or universal app compatibility. Track results by app, guest image,
GPU driver and compositor.
