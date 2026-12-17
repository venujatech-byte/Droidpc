# Android Container Master Guide

This guide describes the checked-in Droidpc prototype and the developer's
reported running diagnostic session. It distinguishes implementation facts
from user-reported behavior and from things that remain unverified. It is a
rebuild guide for the available prototype, not a claim that Droidpc is a
production Android container runtime.

## Contents

1. [Overview](#1-overview)
2. [Android background](#2-android-background)
3. [Host requirements](#3-host-requirements)
4. [Container setup](#4-container-setup)
5. [Custom init script](#5-custom-init-script)
6. [Graphics stack](#6-graphics-stack)
7. [Chronological build and debug log](#7-chronological-build-and-debug-log)
8. [Problems and solutions](#8-problems-and-solutions)
9. [Build and run](#9-build-and-run)
10. [Debugging guide](#10-debugging-guide)
11. [Limitations and TODO](#11-limitations-and-todo)
12. [Glossary and references](#12-glossary-and-references)
13. [Verification notes](#verification-notes)

## 1. Overview

### What it is

Droidpc runs an Android 13 user space using the Linux host kernel. Its current
interactive launch is a **development probe**: a shell script creates Linux
namespaces, stages Android images read-only, starts Android init, and presents
captured Android frames in one Rust/egui desktop window. The window forwards
basic input through a FIFO. It is not a VM and does not boot a second kernel.

### Current status

| Area | Status and evidence |
| --- | --- |
| Android | The user reports the Android desktop/UI runs in the diagnostic launch. `docs/CONTAINER-PROGRESS.md` records `sys.boot_completed=1` and working ActivityManager/PackageManager checks in host-capability probe runs. Repeatable production lifecycle is not established. |
| Display | One Android display is shown in one host window. The user reports `DROIDPC_CAPTURE_SOURCE=display` feels smooth; snapshot mode was reported laggy. This remains a frame-capture bridge, not per-app windows. |
| GPU | The development host is documented as Intel UHD Graphics 605 (Gemini Lake), i915. Historical probes opened `/dev/dri/renderD128` and its matching `/dev/dri/card1`. The current agent shell has no `/dev/dri`; do not mistake that sandbox view for the user's desktop. |
| Network | User-reported internet works. A recorded diagnostic app received validated Ethernet and `HTTPS_OK 204`. |
| Storage | The user reports Android storage settings and browser downloads work after the FUSE device node was added. The underlying mount is Android's emulated storage over `/data/media`; host folder sharing is not implemented. |
| Camera | Preview works in the stock camera app according to the user and the recorded 10-frame diagnostic. JPEG capture still fails with `lock buffer failed for format 0x21`; video fails with `stop failed`. |
| Individual native app windows | Not implemented. Every app is still inside the single Android display/window. |
| Audio, adb, host file sharing | No verified host bridge is present. |
| Security/lifecycle | The normal interactive command uses host capabilities inside private namespaces and a temporary permissive SELinux diagnostic domain. This is not a production isolation boundary. |

The current source has no Dockerfile, Compose file, LXC config, nspawn unit,
or installed systemd service. The runtime backend is Bubblewrap (`bwrap`) plus
Android init; `systemd-run` is used only by the optional delegated cgroup-v2
launch path. The Rust `ImageMount` and `BinderFs` types are experiments/examples,
not the active launch backend.

### Host and guest facts

| Item | Recorded value | Confidence |
| --- | --- | --- |
| Host | Fedora Linux 44 Workstation, x86_64 | Read from this host during documentation work; `docs/CGROUP-PROBE.md` also records Fedora 44. |
| Kernel | `7.2.15-200.fc44.x86_64` | Read from this host during documentation work. |
| CPU/RAM | Intel Pentium Silver N5030, 4 CPUs; 7.3 GiB visible in this tool session | Host snapshot; RAM may be the tool environment's limit. |
| GPU | Intel Gemini Lake / UHD Graphics 605, PCI `8086:3184`, i915 | Recorded host hardware and prior probe documents. Device nodes were hidden from this agent shell. |
| Desktop | Wayland session; environment identifies GNOME | Read from current environment. Exact compositor version is ⚠️ UNVERIFIED. |
| Android | LineageOS 20.0, Android 13/API 33, x86_64 | Read-only image inspection and guest properties. |
| System image | `os_images/verified-20260927/system.img`; SHA-256 `30c87ee44412fee4f50173716a6bb7c6941d3021853f0adab4a249da8a9455ab` | Recorded and pinned by `droidpc-container`. |
| Vendor image | `os_images/verified-20260927/vendor.img`; SHA-256 `5cc4267517ded28f1cf60a5d2b6e8b88b15d8520de1f55a39de7764e7929a877` | Recorded and pinned by `droidpc-container`. |
| Image release | LineageOS `20.0-20260927`, `VANILLA` system plus `MAINLINE` vendor, x86_64 | Local image metadata/provenance notes. Full VINTF certification is ⚠️ UNVERIFIED. |
| Rust | Edition 2024 workspace; exact compiler version is machine-dependent | `Cargo.toml`; use `rustc --version`. |
| Android Mesa version | ⚠️ UNVERIFIED | Mesa library is present and selected by properties, but the exact guest Mesa build version was not captured in the retained records. |

Source: `docs/START-HERE.md`, `docs/IMAGE-BOOT.md`,
`docs/CONTAINER-PROGRESS.md`, and the host snapshot recorded during this guide.

```mermaid
%% Source: scripts/probe-android-init.sh, crates/droidpc-cli/src/launch.rs,
%% crates/droidpc-window/src/main.rs, docs/CONTAINER-PROGRESS.md
flowchart LR
    H[Linux host: kernel, i915, Wayland] --> L[droidpc-cli launch]
    L --> B[bwrap namespaces and mounts]
    B --> I[LineageOS init and Android services]
    I --> A[Android apps and SurfaceFlinger]
    A --> C[screenrecord frame stream or screencap snapshots]
    C --> F[private FIFO]
    F --> W[Rust droidpc-window]
    W --> E[host OpenGL texture and egui window]
    E --> H
    W --> Q[input FIFO]
    Q --> I
    I --> N[pasta network namespace link]
    H --> N
    I -. host Wayland socket is also mounted into guest .-> H
```

### What is not available for a clean-machine rebuild

The selected images are intentionally ignored by Git. The exact upstream
archive paths/manifests used to obtain them are not retained in the repository,
and there is no image downloader/provisioning script. `docs/IMAGE-BOOT.md`
records matching archive and image hashes, but a new engineer must obtain the
same files from a trusted source before following the run steps. **⚠️ UNVERIFIED:**
the original download URLs and an automated, reproducible image-fetch command.

No saved build log files exist under the checked `target/` directory. The build
and runtime errors below are drawn from Git history, repository notes, filtered
shell history, and the user-provided terminal output in this project session.

## 2. Android background

### The layers in this project

Android apps do not call a Linux desktop window manager directly. They use
Android framework APIs; native services and HALs communicate with the kernel
and devices. Here, the Android binaries run on the host Linux kernel inside
namespaces and a restricted mount view.

| Layer | Role here |
| --- | --- |
| Linux kernel | Supplies processes, memory, namespaces, cgroups, Binder, filesystems, networking, DRM/GPU, and device interfaces. It is the Fedora host kernel. |
| Android init and `.rc` files | PID 1 in the guest namespace. Reads properties, executes actions, mounts Android services/filesystems, and starts service processes. |
| HALs and native daemons | Vendor graphics composer/allocator, camera provider, audio HAL, `vold`, `netd`, `logd`, and other Android native services. A manifest entry does not prove the service works. |
| Binder service managers | Broker Android Binder services: `servicemanager` for framework/AIDL Binder, `hwservicemanager` for HIDL HALs, and `vndservicemanager` for vendor Binder. The probe allocates separate BinderFS devices. |
| ART and zygote | ART runs Android Java/Kotlin bytecode. Zygote preloads framework classes and forks app processes. The selected image starts 64-bit and 32-bit zygotes. |
| Android framework | `system_server` hosts Activity/Task, Package, Window, Input, Storage, Connectivity and other managers. It owns Android activity/task policy. |
| Apps | Settings, launcher, browser, camera, and other APKs run as Android UIDs inside the guest namespace. |

### Boot chain: device versus this container

A physical Android device typically has firmware/bootloader, verified boot,
kernel and ramdisk, first-stage init, partition mounts, second-stage init,
Android services, zygote, `system_server`, and apps. Droidpc does not boot
firmware, a kernel, or recovery. It mounts the Android system image as the
guest root, supplies `/proc`, `/dev`, `/sys`, Binder, properties/overrides,
and invokes the image's init binary directly as a namespace PID 1 using
`/system/bin/init second_stage`.

Source: `scripts/probe-android-init.sh` (the final Bubblewrap command and
generated `init.rc` overlay).

```mermaid
%% Source: scripts/probe-android-init.sh, docs/IMAGE-BOOT.md
flowchart TD
    H[Host kernel already running] --> NS[unshare private mount namespace]
    NS --> M[read-only system and vendor images]
    M --> BW[bwrap: private PID IPC UTS network views]
    BW --> P1[/system/bin/init second_stage as PID 1/]
    P1 --> EI[early-init and BinderFS setup]
    EI --> LI[init actions, APEX/linker setup, late-init]
    LI --> Z[zygote and zygote_secondary]
    Z --> SS[system_server and Android services]
    SS --> UI[launcher, SystemUI, Android apps]
    UI --> SC[SurfaceFlinger and display capture]
```

### Important services

| Component | Function | Project-specific note |
| --- | --- | --- |
| `init` / `init.rc` | Android service manager and init language. | The probe reads the stock primary `init.rc` from the image, appends diagnostics and binds the temporary copy over the source path. It also binds temporary `build.prop`, `lmkd.rc`, zygote rc, and `ueventd.rc` copies. |
| `servicemanager` | Framework Binder service registry. | Requires guest `/dev/binder`. |
| `hwservicemanager` | HIDL hardware service registry. | Requires guest `/dev/hwbinder`. |
| `vndservicemanager` | Vendor Binder service registry. | Requires guest `/dev/vndbinder`. |
| `zygote`, `zygote_secondary` | Fork Android app processes. | The image uses `zygote64_32`; it is not reduced to 64-bit-only. |
| `system_server` | Android framework managers. | `sys.boot_completed=1` and `service check activity/package` are the probe's framework readiness signals. |
| `surfaceflinger` | Composites Android display layers and coordinates display output. | Frame capture is started when `init.svc.surfaceflinger=running`. |
| `logd` | Android log buffers and logcat. | The probe starts bounded logcat capture after `logd` becomes available. |
| `netd` | Android networking services. | `pasta` supplies the guest network link; an Ethernet default network and HTTPS test were observed. |
| `adbd` | Android Debug Bridge daemon. | Whether it starts is image-dependent; no host ADB transport/port forwarding is configured or verified. |
| `vold` | Android volumes, emulated storage, FUSE mounts. | `/dev/fuse` was absent in an early run. The probe now stages the FUSE char node (major 10, minor 229); the user then reported storage/downloads working. |
| Property service | Stores Android system/vendor properties used during init and runtime. | The probe creates temporary build/vendor property files and injects host identity, display dimensions, graphics selection, and `sys.use_memfd=true`. |

### Images and mount layout

Only one system and one vendor image are used. No separate `product.img`,
`odm.img`, `vendor_boot.img`, `boot.img`, or `recovery.img` is selected in
this launch. The system image contains a root tree and `/system`; its `/init`
links to `/system/bin/init`. The vendor image is mounted at `/vendor`, not
merged as another system root overlay. Android's persistent writable `/data`
is outside those read-only source images.

| Guest path | Source/mode | Purpose |
| --- | --- | --- |
| `/` and `/system` | `system.img`, ext4, read-only, `norecovery` | Android system-as-root tree, framework and binaries. |
| `/vendor` | `vendor.img`, ext4, read-only, `norecovery` | Device-specific HALs, properties, Mesa/gralloc/HWC and vendor init files. |
| `/data` | `~/.local/share/droidpc-probe/data`, writable and persistent in window mode | Android user state, apps, settings, logs, and captured diagnostic reports. |
| `/proc`, `/dev`, `/sys` | Bubblewrap-created or private temporary mounts | Guest-specific process/device/sysfs views; selected DRM discovery metadata is staged read-only. |
| `/apex`, `/linkerconfig` | Guest tmpfs mountpoints populated by Android init | Android APEX and linker bootstrap/runtime configuration. |
| `/run/user/<uid>` | Private temporary `/run`, with host Wayland socket bound read-only | HWC's host Wayland connection path. |
| `/storage/emulated/0` | Created/managed by Android `vold` and FUSE over `/data/media/0` | User-visible Android shared storage. It is not a host Downloads bind mount. |

## 3. Host requirements

### Kernel and host facilities

The current host's `/boot/config-$(uname -r)` was available for inspection.
The following values were observed for kernel `7.2.15-200.fc44.x86_64`.
Loadable items are modules, not necessarily built in.

| Kernel option | Observed | Why this probe uses it |
| --- | --- | --- |
| `CONFIG_NAMESPACES`, `CONFIG_UTS_NS`, `CONFIG_IPC_NS`, `CONFIG_PID_NS`, `CONFIG_NET_NS`, `CONFIG_USER_NS` | `y` | Isolate guest process, mount, IPC, hostname, network, and user views. |
| `CONFIG_CGROUPS`, `CONFIG_CGROUP_PIDS`, `CONFIG_CGROUP_SCHED`, `CONFIG_MEMCG`, `CONFIG_CGROUP_DEVICE` | `y` | cgroup-v2 delegated launch path and guest process grouping. |
| `CONFIG_ANDROID_BINDER_IPC`, `CONFIG_ANDROID_BINDERFS` | `y` | Private Binder device filesystem used by Android framework/HAL processes. |
| `CONFIG_EXT4_FS` | `y` | Selected system/vendor image filesystem. |
| `CONFIG_BLK_DEV_LOOP` | `m` | Read-only image mounts and Rust loop-device experiment. |
| `CONFIG_OVERLAY_FS` | `m` | Bubblewrap read-only vendor compatibility overlays; not a persistent rootfs design. |
| `CONFIG_MEMFD_CREATE`, `CONFIG_DMA_SHARED_BUFFER`, `CONFIG_DMABUF_HEAPS` | `y` | Android memfd fallback and graphics/media shared buffers. Presence does not prove zero-copy. |
| `CONFIG_FUSE_FS` | `m` | Android emulated storage. The guest still needs `/dev/fuse`. |
| `CONFIG_VETH`, `CONFIG_BRIDGE`, `CONFIG_NF_NAT` | `m`; `CONFIG_NETFILTER=y` | Host kernel networking features. The current `pasta` path does not require Droidpc to create a bridge/veth manually. |
| ION / ashmem | ⚠️ Not established as enabled | The probe sets `sys.use_memfd=true`; it passes `/dev/dma_heap/system` only if available. It does not prove all image paths work without ION/ashmem. |

Source: verified host config during documentation plus `docs/DOCTOR.md`,
`scripts/probe-android-init.sh`, and `docs/CGROUP-PROBE.md`.

```bash
# Source: docs/DOCTOR.md and host kernel config inspection
uname -a
grep -E '^(CONFIG_NAMESPACES|CONFIG_USER_NS|CONFIG_ANDROID_BINDER_IPC|CONFIG_ANDROID_BINDERFS|CONFIG_EXT4_FS|CONFIG_BLK_DEV_LOOP|CONFIG_OVERLAY_FS|CONFIG_MEMFD_CREATE|CONFIG_DMA_SHARED_BUFFER|CONFIG_DMABUF_HEAPS|CONFIG_FUSE_FS)=' \
  "/boot/config-$(uname -r)"
test -c /dev/binderfs/binder-control || true
ls -l /dev/dri /dev/loop-control /dev/fuse 2>&1
```

`/dev/binderfs/binder-control` may not exist until BinderFS is mounted. The
probe allocates BinderFS itself. `droidpc-cli doctor` is read-only and reports
visible kernel features, namespaces, cgroups, Wayland and render-node access;
it does not mount, launch Android, or test a GPU workload.

### Packages and tools

`docs/START-HERE.md` lists the Fedora bootstrap package command. Runtime also
needs a working Wayland desktop, GPU/Mesa host driver, and `pasta` from `passt`
when networking is enabled. The Android input jar and device-check APK build
scripts require JDK plus Android SDK platform/build-tools. The NDK is required
to build the GBM compatibility libraries. Exact SDK/NDK release numbers are
⚠️ UNVERIFIED; scripts select the newest installed version.

Source: `docs/START-HERE.md`, `scripts/build-android-input.sh`,
`scripts/build-android-device-check.sh`, `scripts/build-gbm-compat.sh`.

```bash
# Source: docs/START-HERE.md
sudo dnf install rust cargo python3 bubblewrap e2fsprogs \
  util-linux-core systemd
cargo --version
python3 --version
command -v bwrap debugfs unshare systemd-run pasta runuser nsenter
```

The current project uses `systemd-run` only when `DROIDPC_CGROUP_V2=1`.
Other init systems/delegation contracts have not been qualified.

### Guest device nodes

| Device | Passed/created by current probe? | Purpose and caveat |
| --- | --- | --- |
| `/dev/binder`, `/dev/hwbinder`, `/dev/vndbinder` | Private BinderFS mount and device creation during early init | Android framework/HAL IPC. Do not reuse the host's Android Binder device nodes. |
| `/dev/dri/renderD128` | Private device node for detected host Intel render node; owner `root:1003`, mode `0666` inside private guest | Mesa GPU rendering. `1003` is Android graphics group. This broad guest mode is scoped to private guest device nodes, but is not a production policy. |
| `/dev/dri/card1` | Matching DRM card is staged when discovered | Required by this image's device discovery/HWC path; observed on the host. Name may change on another machine. |
| `/dev/video*`, `/dev/media*` | Detected character devices are staged in a private `dev` tmpfs, owner `root:1006`, mode `0660` | External camera HAL. The current adapter has camera capture limitations. |
| `/dev/fuse` | Created as char major 10/minor 229 | Required for Android emulated storage. |
| `/dev/dma_heap/system` | Passed read-only by node permissions if the host node exists | Codec allocation only; other heaps remain private. |
| `/dev/input/event*` | Not passed directly in the current interactive path | Host viewer sends translated Android input through a FIFO/helper instead. |
| `/dev/snd/*` | Not passed by the current script | No verified audio bridge. |
| `/dev/kvm`, `/dev/vhost-vsock` | Not used | This is a container sharing the host kernel, not a VM. |

Camera tests and input helper behavior are in `scripts/diagnose-android-graphics.sh`,
`scripts/probe-android-init.sh`, and `scripts/android/DroidpcInput.java`.

## 4. Container setup

### The actual launch wrapper

There is no declarative LXC/Docker configuration to explain. `droidpc-cli
launch` checks that the repository-relative probe and release window exist,
then executes `sudo env ... scripts/probe-android-init-selinux.sh`. That
wrapper compiles/loads a temporary host SELinux module, runs the probe in a
temporary domain, and removes the module on exit. The Rust CLI is a launcher,
not a complete container manager.

Source: `crates/droidpc-cli/src/launch.rs`.

```rust
// Source: crates/droidpc-cli/src/launch.rs
let cgroup_v2 = env::var("DROIDPC_CGROUP_V2").as_deref() == Ok("1");
let mut command = Command::new("sudo");
command.args(["env", "DROIDPC_PROBE_HOST_CAPS=1", "DROIDPC_PROBE_WINDOW=1"]);
```

The probe creates a private mount namespace first, then `bwrap` adds private
PID, IPC, UTS and network namespaces. Without the optional cgroup path it also
creates a cgroup namespace. With cgroup-v2 mode it creates a systemd delegated
scope, moves the scope's processes into a manager leaf, creates a guest subtree,
and starts Android from an `android-init` leaf inside a cgroup namespace.
The guest receives its cgroup namespace root mounted at `/sys/fs/cgroup`.

No host bridge/veth/NAT rules are authored by Droidpc for the current path.
For window-mode networking, `pasta` configures an Ethernet link in the guest
network namespace:

| Value | Current setting |
| --- | --- |
| Interface | `eth0` |
| Guest address | `10.0.2.15/24` |
| Gateway | `10.0.2.2` |
| Guest DNS proxy | `10.0.2.3`, forwarded to the host resolver |
| Port forwards | Disabled (`--tcp-ports none --udp-ports none`) |
| Host route changes | None |

The helper mounts fresh, guest-network-namespace `sysfs` and `proc` views for
network interface metadata and `/proc/sys/net`. It does not bind the host's
network namespace into Android. The diagnostic app's HTTPS request and the
user's browser download are the evidence that outbound network works.

### Data, image prep, and cleanup

`os_images/selected/system.img` and `vendor.img` are symlinks to verified local
images. The system and vendor source images are mounted ext4 read-only with
`norecovery`; init/build-property/compatibility changes are temporary overlays
in the probe's `/tmp/droidpc-init.*` tree. Android data persists at
`~/.local/share/droidpc-probe/data`. Stop the guest before manually resetting
that data. Deleting it removes installed apps, settings, downloads, and other
Android user state.

Normal shell cleanup terminates network helper, monitor, guest, and viewer,
removes FIFOs and temporary configuration, unmounts private mounts, and removes
the temporary directory. `SIGKILL`, host crash, or power loss cannot run shell
traps. Stale process/cgroup recovery must be checked after abnormal termination;
the probe has experienced stale helper processes during cgroup experiments.

### Privileges and policy

This is the most important security limitation. `launch.rs` requests
`DROIDPC_PROBE_HOST_CAPS=1`. `probe-android-init.sh` runs Bubblewrap with
`--cap-add ALL` and drops only selected capabilities (including
`CAP_SYS_BOOT`, `CAP_SYS_MODULE`, `CAP_SYS_RAWIO`, `CAP_SYS_TIME`, and
`CAP_SYS_PTRACE`). It explicitly prints:

> `WARNING: Android init has host-level capabilities inside private namespaces.`

The SELinux wrapper loads `scripts/droidpc-probe.te`, whose diagnostic domain
is marked `permissive`. This permits investigating startup; it is not a narrow,
enforcing production policy. Do not describe this launch as safely confined
for untrusted APKs. No AppArmor/seccomp production profile is included.

## 5. Custom init script

The central script is `scripts/probe-android-init.sh` (1,250 lines at the time
of inspection). The following follows its runtime order; optional branches
are called out separately.

### Execution order

1. **Validate invocation and modes.** Requires root invoked through sudo with
   `SUDO_USER`; validates booleans and capture/gralloc choices. It defaults to
   snapshot capture in the script, but the interactive CLI supplies the
   selected capture source (default is defined in `launch.rs`).
2. **Validate network prerequisites.** When window networking is enabled,
   requires `pasta` and `nsenter`. Network defaults on in window mode.
3. **Create a private mount namespace.** Re-execs itself under
   `unshare --mount --propagation private` so cleanup and mounts do not alter
   the host mount tree.
4. **Find image, DRM, Wayland and camera resources.** Resolves
   `os_images/selected/{system,vendor}.img`; detects renderD128, its matching
   DRM card, `WAYLAND_DISPLAY`, and camera nodes. The render-node name is
   currently fixed as renderD128 for this Intel host.
5. **Prepare window/data resources.** Builds the C compatibility libraries
   and Java input jar when stale/missing; validates Rust window binary; creates
   persistent user-owned data directory and mode-0600 stream/input FIFOs.
6. **Optionally set up cgroup v2.** Resolves current delegated membership via
   `/proc/self/mountinfo`, empties the private scope into `manager`, enables
   `cpu memory pids`, creates guest/init/droidpc-init leaves, and generates
   an entry helper that moves the launcher before creating the cgroup namespace.
7. **Create private staging mounts.** Builds DRM nodes in tmpfs; snapshots only
   needed PCI/DRM discovery metadata to avoid exposing writable host sysfs;
   creates camera and FUSE nodes in a `dev` tmpfs; prepares temporary files.
8. **Prepare init/property overrides.** Reads stock files with `debugfs` without
   modifying source images. Adjusts `ueventd_socket_rcvbuf_size` from `16M` to
   `256K` (the larger `SO_RCVBUFFORCE` failed under the probe), enables
   `sys.use_memfd`, creates BinderFS and links its devices, captures diagnostics,
   then appends those actions to stock `init.rc`.
9. **Set graphics properties.** With a render node, writes Mesa EGL, Intel
   Vulkan and selected GBM allocator properties to a temporary `/system/build.prop`.
   Default interactive backend is `gbm`, with
   `gralloc.gbm.legacy=true` and render node property. Without DRM, the script
   selects SwiftShader/default/Pastel fallback; that fallback is not the
   verified accelerated desktop path.
10. **Mount images and build Bubblewrap command.** Mounts system at guest `/`
    and vendor at `/vendor`, both read-only; sets private proc/dev/sys/tmpfs,
    `/data`, `/run`, `/apex`, `/linkerconfig`, Wayland socket, FIFO and optional
    cgroup mounts. It passes only the selected devices.
11. **Start the Rust window as the desktop user.** `droidpc-window` connects
    to host Wayland and starts reading the stream FIFO; temporary display-size
    config is prepared for guest properties. This starts before Android, so the
    viewer can show a waiting state.
12. **Run Android init as PID 1.** The final command is
    `/system/bin/init second_stage`. The probe overlays init configuration and
    runs it within private namespaces. In optional cgroup mode the helper
    creates the namespace from the correct child cgroup.
13. **Start capture after SurfaceFlinger.** Appended init rule starts
    `droidpc-screen` on `init.svc.surfaceflinger=running`. The `display` source
    runs `screenrecord --output-format=frames -`; if that exits, the script
    falls back to repeated raw `screencap` calls. Snapshot uses raw screencap.
14. **Start networking after rootfs is ready.** Waits for guest PID/root paths,
    verifies the network namespace differs from host, mounts guest-private
    network metadata, then starts `pasta` with the fixed private subnet.
15. **Stop and report.** Viewer exit requests guest stop. Shell traps terminate
    helpers, wait for children, clean cgroups/mounts/FIFOs/temp data and print
    bounded boot, logcat, binder, DRM, and service reports.

### Environment variables

| Variable | Default/accepted values | Effect |
| --- | --- | --- |
| `DROIDPC_PROBE_HOST_CAPS` | `0`/`1`; CLI sets `1` | Use the host-capability diagnostic path. Required for current window mode. Security-sensitive. |
| `DROIDPC_PROBE_WINDOW` | `0`/`1`; CLI sets `1` | Start Rust viewer/FIFOs/input and preserve data. |
| `DROIDPC_PROBE_CGROUP_V2` | `0`/`1` | Select delegated systemd cgroup-v2 launch path. CLI translates `DROIDPC_CGROUP_V2=1` into this. |
| `DROIDPC_CAPTURE_SOURCE` | `snapshot` or `display` | Continuous `screenrecord` raw display stream or snapshot capture. |
| `DROIDPC_GRALLOC` | `gbm` or `minigbm_gbm_mesa`; CLI defaults `gbm` | Select image allocator property and compatibility overlay. |
| `DROIDPC_WINDOW_FPS` | CLI default `60`, accepted 1–240 by window | Capture/update limit, not a guaranteed frame rate. |
| `DROIDPC_PROBE_NETWORK` | Defaults to enabled in window mode | Starts `pasta`; `0` gives offline mode. |
| `WAYLAND_DISPLAY` | Environment, else `wayland-0` | Host Wayland socket selected and mounted into guest. |
| `ANDROID_HOME`, `ANDROID_SDK_ROOT`, `ANDROID_NDK_HOME` | SDK defaults to `~/Android/Sdk` | SDK/NDK lookup for Java/native helper builds. |
| `DROIDPC_WINDOW_BACKEND` | `rust` or `screenshots` | Rust is default; GTK screenshot viewer is a slower fallback. |

`DROIDPC_CGROUP_V2` is different from the internal
`DROIDPC_PROBE_CGROUP_V2`: the CLI maps one to the other and wraps the probe in
`systemd-run --scope --collect --property=Delegate=cpu memory pids`.

Source: `crates/droidpc-cli/src/launch.rs` and
`scripts/probe-android-init.sh`.

```mermaid
%% Source: scripts/probe-android-init.sh cleanup(), cgroup setup, guest launch,
%% capture startup, network startup, and EXIT/HUP/INT/TERM traps
flowchart TD
    A[CLI and sudo] --> B[private mount namespace]
    B --> C{optional delegated cgroup v2?}
    C -->|yes| D[manager leaf and guest/init tree]
    C -->|no| E[standard diagnostic launch]
    D --> F[stage images devices properties FIFOs]
    E --> F
    F --> G[launch host viewer as desktop user]
    G --> H[bwrap and Android init second_stage]
    H --> I[SurfaceFlinger running]
    I --> J[screenrecord frames or screencap]
    H --> K[guest rootfs ready]
    K --> L[guest-private sysfs/proc net and pasta]
    J --> M[interactive window]
    M -->|close or Ctrl-C| N[terminate children and cleanup]
    L --> N
```

The probe modifies no source image. It binds temporary copies over selected
guest files and adds temporary overlays. Its interaction with the image's
stock Android `init.rc` is to append additional init actions and a capture
service; it does not replace the normal boot sequence with a custom Android
build. `sys.use_memfd=true` is set early because the guest runs without a
traditional `/dev/ashmem` device.

## 6. Graphics stack

### What is actually rendered

| Stage | Implementation/evidence |
| --- | --- |
| App rendering | Android app HWUI/Skia, GLES/Vulkan or software paths as provided by the image. Exact per-app renderer is not captured. |
| Android buffers | Guest GBM/gralloc allocator. Normal interactive selection is `gbm`; the legacy wrapper delegates to the vendor image's original gralloc and supplies the compatibility behavior described below. |
| Android display composition | Image's vendor `android.hardware.graphics.composer@2.1-service` and `hwcomposer.waydroid.so`, with SurfaceFlinger. User logs show service and Wayland-related components; exact vendor binary versions are ⚠️ UNVERIFIED. |
| Guest GPU | Host Intel i915 render/card nodes are exposed in private guest `/dev/dri`; generated properties select `ro.hardware.egl=mesa`, `ro.hardware.vulkan=intel`, `ro.hardware.gralloc=gbm`. This is device-node access, not a VM PCI passthrough device. |
| Host frame window | `screenrecord --output-format=frames -` produces Android display packets to `/data/droidpc-screen.pipe`; Rust parses RGB/RGBA frame bytes and uploads them with `glTexSubImage2D` to a host OpenGL texture managed by egui/eframe. |
| Desktop | eframe has Wayland and X11 features, but the launch requires a Wayland socket and runs in the user's Wayland session. |

Source: `scripts/probe-android-init.sh`,
`crates/droidpc-window/src/frame.rs`, `crates/droidpc-window/src/texture.rs`,
`crates/droidpc-window/src/main.rs`, and `crates/droidpc-window/Cargo.toml`.

```mermaid
%% Source: scripts/probe-android-init.sh stream-screen service and
%% crates/droidpc-window/src/frame.rs and texture.rs
flowchart LR
    APP[Android app] --> HW[HWUI/Skia and GLES/Vulkan]
    HW --> GR[guest gralloc/GBM buffers]
    GR --> SF[SurfaceFlinger]
    SF --> HWC[vendor HWC]
    HWC --> WAY[host Wayland connection is available to guest]
    SF --> CAP[screenrecord virtual-display frame output]
    CAP --> FIFO[private FIFO: raw packet bytes]
    FIFO --> PARSE[Rust frame parser]
    PARSE --> CPU[host memory pixel buffer]
    CPU --> UP[OpenGL texture upload]
    UP --> EF[eframe/egui window]
    EF --> COMP[host Wayland compositor]
```

The diagram intentionally shows two output-related paths: the guest HWC has a
Wayland socket, while the Droidpc viewer path is independently observed to
capture raw pixels and upload them to a host texture. Direct HWC DMA-BUF
presentation to per-app toplevels is **not** implemented or verified.

### Copying, acceleration, and why modes differ

The `display` capture source avoids launching `screencap` for every frame and
streams uncompressed frame packets. The host retains only the newest pending
frame and reuses a GL texture. It still reads pixel data through CPU memory and
uploads it to the host GPU; this is not zero-copy DMA-BUF sharing. Snapshot
mode repeatedly runs `screencap`; it is a fallback and the user found it more
laggy. The user's `intel_gpu_top` screenshots showed total Render/3D activity
varying roughly 24–72%, while they reported low host CPU and smoother output in
`display` mode. These were spot checks, not a controlled benchmark or per-app
GPU attribution.

The user tried `minigbm_gbm_mesa`, but a preview test in that run timed out and
logs included a native RenderThread crash at `DeferredLayerUpdater::apply()`;
another earlier graphics attempt logged SurfaceFlinger aborting with
`Unable to generate SkImage. isTextureValid:0 dataspace:0`. Causality between
those events and every allocator attempt is ⚠️ UNVERIFIED. The legacy `gbm`
path later passed the GPU TextureView preview check for ten frames and is the
CLI's normal allocator selection.

### Compatibility overlays and properties

The vendor image has 32-bit and 64-bit GBM/gralloc interfaces. The project
builds two small native compatibility libraries for both ABIs:

* `scripts/native/gbm_compat.c` wraps the GBM operation table for the
  `minigbm_gbm_mesa` selection.
* `scripts/native/legacy_gralloc.c` wraps the legacy Android gralloc 0.x ABI.
* Both retain and delegate to the original vendor implementation. The probe
  checks ABI table sizes before placing a read-only overlay over vendor files.
* The camera compatibility work reconstructs packed buffer row geometry and
  adapts YUV/JPEG allocations. It did not resolve current JPEG capture or video
  recording failures.

The property generator finds the vendor image's empty root property file and
derives vendor property namespace from the image brand. It adds host UID/GID,
user, stub sensors and, at viewer startup, guest display dimensions. The system
build property override selects Mesa, GBM, Intel Vulkan, and density 160 by
default; `gbm` also sets `gralloc.gbm.legacy=true` and the device path. Exact
guest Mesa version and Vulkan application success remain ⚠️ UNVERIFIED.

There is no checked-in change to the image's vendor `.rc`/manifest. The probe
uses the stock image files plus temporary property/init overrides. Do not add
unverified properties such as freeform flags and infer that they create
independent Wayland windows: task-to-surface integration is a separate,
unimplemented architecture feature.

### Input, resizing, and audio

The Rust viewer maps host coordinates into the displayed Android frame. Clicks
and drags become tap/swipe commands. Basic navigation keys and printable ASCII
text are sent through the input FIFO; Java `DroidpcInput` uses Android's input
command for common events and reflected `InputManager.injectInputEvent` for
mouse wheel events. This is global display input, not per-window demultiplexing.
The viewer reports initial window dimensions and density to temporary guest
properties; the current implementation reports only once at startup. Resizing
the host viewer scales the current display and does not resize an Android task.

There is no verified audio forwarding path. The probe does not bind host
`/dev/snd` or PipeWire into Android. Historical `vendor.audio-hal` startup
messages include capability/rlimit failures; playback and microphone behavior
are ⚠️ UNVERIFIED.

## 7. Chronological build and debug log

This is a grouped chronology of significant work, not a claim that every
one-line documentation commit is a separate runtime feature. Commit history is
available through `git log --oneline --reverse`. The user session added the
runtime findings listed below; filtered shell history contains the commands
but not full terminal output, so error text is quoted only where preserved in
the conversation or repo notes.

| # | Goal and action | Result / root cause / fix |
| --- | --- | --- |
| 1 | Bootstrap Rust CLI/workspace and read-only `doctor`; collect Fedora/kernel/image facts. | `doctor` checks host prerequisites only. Image provenance/layout was documented before boot work. |
| 2 | Pin the LineageOS 20 x86_64 system/vendor image pair, verify hashes and inspect ext4 contents read-only. | Pair matches recorded 20260927 image hashes. The LineageOS 23.2 `ohm` OTA is a payload, not a matching system/vendor pair, and is explicitly excluded. |
| 3 | Probe BinderFS, loop mounts, user namespaces, guest shell/APEX/linker and Android init in disposable Bubblewrap namespaces. | Found that mounting BinderFS alone is insufficient; devices must be allocated. Init also needs standard `/dev`, linker/APEX setup, and the image's stock `init.rc` sequence. |
| 4 | Resolve Fedora host SELinux and cgroup-v2 differences for init probes. | Init image tries cgroup-v1 controllers and legacy `schedtune`; host is cgroup v2. The simple custom init probe initially hid or replaced stock startup actions. Follow-up probes append diagnostics to stock init and exercise delegated cgroup setup. |
| 5 | Boot Android with a host-capability diagnostic and capture service state. | Multiple user-provided/recorded runs reached `sys.boot_completed=1`, ActivityManager/PackageManager responded, and a screenshot showed the lock screen. Earlier incomplete starts and host-level capability warnings mean boot reliability/security are not production-qualified. |
| 6 | Add Rust frame viewer, direct GL texture uploads, raw frame parser, input FIFO, display sizing and camera/network checks. | The first GTK PNG viewer is retained as fallback. Rust viewer uses raw frames, newest-frame replacement and reusable texture. `DROIDPC_CAPTURE_SOURCE=display` was reported smooth; snapshots were reported laggier. |
| 7 | Add guest Wayland socket and GPU nodes, Mesa properties, GPU sysfs metadata snapshot. | Host DRM node and card mapping were checked; staged PCI metadata is read-only and avoids exposing writable host sysfs controls. Historical checks opened render/card nodes as Android system, launcher and SystemUI. |
| 8 | Try `minigbm_gbm_mesa`, then inspect graphics-config and test legacy GBM. | Minigbm runs showed allocator-4.x unsupported and preview timeout/crash logs. Runtime showed generated/current settings did not always match; the `gbm` configuration was selected and later preview passed. The CLI defaults to `gbm`. |
| 9 | Test camera still, preview and video independently. | Preview passed (`CAMERA_PREVIEW_OK frames=10`, `CHECK_COMPLETE`). Current still test reports `lock buffer failed for format 0x21`; video reports `stop failed`. Camera provider/device registration by itself was not treated as capture success. |
| 10 | Configure outbound connectivity with `pasta`, guest DHCP/gateway/DNS and guest-private network metadata. | Early network helper raced the guest filesystem (`bwrap: execvp /system/bin/sh: No such file or directory` / “Guest filesystem was not ready for network setup”). Waiting for guest rootfs/linker files and entering the guest network namespace resolved startup. Android diagnostic got validated Ethernet and HTTPS 204; user confirms internet. |
| 11 | Diagnose storage settings/download failure. | `--storage` showed FUSE node absent (`ls: /dev/fuse: No such file or directory`) and `VolumeInfo{emulated;0}` in `UNMOUNTABLE` state. Probe now creates/binds guest `/dev/fuse` (10:229); user reports storage settings and browser downloads work afterward. |
| 12 | Add optional delegated cgroup-v2 launch and fix systemd scope/namespace placement. | Failed iterations included `Delegated cgroup must contain only this launcher process`, `Expected a private transient systemd scope`, `Could not resolve delegated cgroup ... through ... hierarchy`, `--wait may not be combined with --scope`, missing cgroup files, `Could not empty the delegated cgroup`, leftover `probe-android-i` PID, and `Device or resource busy`. Fixes moved scope processes into a manager leaf, corrected mount-root resolution, stopped combining `--wait`/`--scope`, and created the cgroup namespace rooted at the Android init child. |
| 13 | Verify live cgroup placement after successful launch. | User output showed host init at `.../guest/init/droidpc-init/android-init`, guest `/proc/1/cgroup` `0::/android-init`, and `cpu memory pids` enabled in guest root. This verifies placement shape, not meaningful CPU/memory throttling under workload. |
| 14 | Inspect CPU/GPU lag and compare capture modes. | Screenshots showed Render/3D utilization changing between samples. No controlled frame-time/CPU benchmark was run. User's practical comparison favored `display`; capture path still copies frames through CPU memory. |
| 15 | Discuss individual Linux windows for Android apps. | `Agents.md` now records the product goal and cautions that HWC layers do not carry a reliable Android Task ID mapping. Per-task framework/buffer integration remains future work. `Agents.md` is ignored and untracked; no commit contains that update. |

### File inventory

The following is the checked-in source inventory at the time of writing,
including its one-line role. `target/` and `os_images/` are ignored generated
or local data and are not tracked. `Agents.md`, `architecture.md`, and
`architecture.pdf` are also ignored local files; they are not part of the
tracked source baseline.

| Path | Purpose |
| --- | --- |
| `Cargo.toml`, `Cargo.lock`, `rustfmt.toml` | Rust workspace membership, pinned dependency resolution, formatting settings. |
| `.gitignore`, `LICENSE`, `package.json` | Ignore local images/builds, project license, legacy npm metadata (no npm test suite is defined). |
| `crates/droidpc-cli/Cargo.toml` | CLI crate manifest. |
| `crates/droidpc-cli/src/main.rs` | Dispatches `doctor` and `launch`. |
| `crates/droidpc-cli/src/doctor.rs` | Read-only host/image prerequisite report. |
| `crates/droidpc-cli/src/launch.rs` | Builds privileged launch environment and starts diagnostic shell. |
| `crates/droidpc-cli/tests/doctor.rs` | Doctor report/exit behavior checks. |
| `crates/droidpc-container/Cargo.toml` | Container/image helper crate manifest. |
| `crates/droidpc-container/src/lib.rs` | Pinned image size/SHA-256 validation. |
| `crates/droidpc-container/src/loop_device.rs` | Read-only autoclearing loop device helper. |
| `crates/droidpc-container/src/mounts.rs` | Owned read-only ext4 mount helper and cleanup. |
| `crates/droidpc-container/src/binder.rs` | Private BinderFS mount and Binder device allocation. |
| `crates/droidpc-container/examples/verify.rs` | Verify the pinned images without mounting them. |
| `crates/droidpc-container/examples/stage.rs` | Exercise read-only system/vendor staging. |
| `crates/droidpc-container/examples/binder.rs` | Exercise BinderFS device creation/open/cleanup. |
| `crates/droidpc-window/Cargo.toml` | eframe/glow Wayland/X11 viewer dependencies. |
| `crates/droidpc-window/src/main.rs` | Viewer, frame display, input routing and lifecycle. |
| `crates/droidpc-window/src/display.rs` | One-time guest display size/density report. |
| `crates/droidpc-window/src/frame.rs` | Validates/parses snapshot and continuous raw packets. |
| `crates/droidpc-window/src/texture.rs` | Reusable native OpenGL texture uploads. |
| `crates/droidpc-window/src/wheel.rs` | Coalesces and scales mouse/touchpad wheel deltas. |
| `docs/DOCTOR.md` | Doctor scope and limitations. |
| `docs/START-HERE.md` | Current hands-on guide and later probe results. |
| `docs/IMAGE-BOOT.md` | Image provenance/layout and boot requirements. |
| `docs/DEVICE-NODES.md` | Guest device inventory and safety boundary. |
| `docs/CGROUP-PROBE.md` | Host/guest cgroup experiments and remaining profile limitations. |
| `docs/SHELL-PROBE.md` | Isolated Android shell probe. |
| `docs/STAGING-PROBE.md` | Image staging probe. |
| `docs/CONTAINER-PROGRESS.md` | Runtime progress/current evidence and limitations. |
| `docs/CONTAINER-IMPLEMENTATION-GUIDE.md` | Engineering handoff and proposed milestones. |
| `docs/ANDROID_CONTAINER_MASTER.md` | This consolidated system/rebuild guide. |
| `scripts/probe-android-init.sh` | Main diagnostic Android init/container/window/network script. |
| `scripts/probe-android-init-selinux.sh` | Temporary SELinux module wrapper for diagnostic launch. |
| `scripts/droidpc-probe.te` | Temporary permissive diagnostic SELinux policy. |
| `scripts/prepare_android_vendor_properties.py` | Reads vendor identity and generates host/display property overrides. |
| `scripts/android-network-setup.sh` | Mounts guest-private network sysfs/proc metadata. |
| `scripts/android-window.py` | GTK PNG screenshot-viewer fallback. |
| `scripts/android/DroidpcInput.java` | Persistent Android-side input FIFO receiver and wheel injection. |
| `scripts/android/devicecheck/AndroidManifest.xml` | Diagnostic app permissions/activity declaration. |
| `scripts/android/devicecheck/DeviceCheck.java` | Network, camera preview/photo/video diagnostic app. |
| `scripts/build-android-input.sh` | Build the Android input jar from installed SDK/JDK. |
| `scripts/build-android-device-check.sh` | Build/sign temporary diagnostic APK. |
| `scripts/build-gbm-compat.sh` | Build 32-bit/64-bit allocator compatibility shared libraries with NDK. |
| `scripts/native/gbm_compat.h`, `scripts/native/gbm_compat.c` | GBM operation-table wrapper. |
| `scripts/native/legacy_gralloc.h`, `scripts/native/legacy_gralloc.c` | Legacy gralloc wrapper. |
| `scripts/stage-gpu-sysfs.py` | Snapshot safe PCI/DRM identification metadata into a private view. |
| `scripts/probe-shell.py` | Run a fixed Android shell check in a disposable sandbox. |
| `scripts/probe-android-userns.sh` | Check subordinate UID/GID mapping for Android IDs. |
| `scripts/probe-cgroups.py` | Check temporary user systemd controller delegation and limit readback. |
| `scripts/probe-cgroup-placement.py` | Check guest cgroup namespace root and child placement. |
| `scripts/diagnose-android-graphics.sh` | Read-only live guest graphics/storage/camera/cgroup diagnostics and device checks. |
| `scripts/tests/test_android_camera_mount.py` | Verify camera-node staging rules. |
| `scripts/tests/test_android_device_check.py` | Verify diagnostic APK/device-check structure. |
| `scripts/tests/test_android_drm_probe.py` | Verify DRM node/property probe rules. |
| `scripts/tests/test_android_final_state_probe.py` | Verify init, frame, input and final-state probe behavior. |
| `scripts/tests/test_android_gralloc.py` | Verify allocator property selection. |
| `scripts/tests/test_android_input.py` | Verify Java input validation/routing expectations. |
| `scripts/tests/test_android_network.py` | Verify network helper configuration. |
| `scripts/tests/test_android_vendor_properties.py` | Verify property generation and display bounds. |
| `scripts/tests/test_android_window.py` | Verify screenshot window input/scaling. |
| `scripts/tests/test_gbm_compat.py` | Exercise GBM wrapper against a small fake backend. |
| `scripts/tests/test_legacy_gralloc.py` | Exercise legacy gralloc wrapper against a fake backend. |
| `scripts/tests/test_gpu_sysfs.py` | Verify safe GPU sysfs snapshot contents. |
| `scripts/tests/test_probe_shell.py` | Verify isolated shell probe behavior. |
| `skills/droidpc-coach/SKILL.md`, `skills/droidpc-debug/SKILL.md` | Project coaching/debug workflow notes; not runtime components. |

## 8. Problems and solutions

| Symptom | Preserved message/evidence | Root cause or status | Fix/workaround | File(s) |
| --- | --- | --- | --- | --- |
| Android init exited before startup | `No such file or directory` for `/dev/null` in an early PID-1 probe | Private `/dev` lacked standard devices. | Use Bubblewrap private device setup; stage only additional required nodes. | `scripts/probe-android-init.sh` |
| Guest shell helper never executes | `execv ... ENOENT`; later `bwrap: execvp /system/bin/sh: No such file or directory` | Android root/APEX/linker files were not ready or linker bootstrap was skipped. | Wait until guest root and runtime linker are visible; include normal linkerconfig/APEX init actions. | `scripts/probe-android-init.sh`, `scripts/android-network-setup.sh` |
| Init actions report success but services fail/cgroups absent | Image attempts v1 mounts; `SetupCgroups` may say “succeeded” despite mount failures. | Selected API-28 image config uses v1 controllers and schedtune on a v2 host. | Use delegated v2 hierarchy for host placement; treat Android legacy task-profile mapping as unresolved. | `docs/CGROUP-PROBE.md`, `scripts/probe-cgroup-placement.py` |
| Cgroup launch refuses scope or loses child directories | Errors listed in chronology (`Expected a private transient systemd scope`, no cgroup file, `Could not empty ...`). | systemd scope membership/mount root and process ownership did not match assumptions. | Use fixed systemd-run scope path, move supervisor/launcher PIDs to manager leaf, map mount root from mountinfo, root cgroup namespace in `droidpc-init`. | `crates/droidpc-cli/src/launch.rs`, `scripts/probe-android-init.sh` |
| Display blank/SurfaceFlinger graphics abort | `Unable to generate SkImage. isTextureValid:0 dataspace:0`; EGL loader failed driver info in earlier runs. | Early runs lacked compatible allocator/device/sysfs discovery and had graphics buffer failures. The exact causal combination is not fully isolated. | Stage matching render/card nodes plus safe PCI discovery metadata; choose Mesa/legacy `gbm`; verify displayed frames. | `scripts/stage-gpu-sysfs.py`, `scripts/probe-android-init.sh` |
| Android graphics process crashes on alternate allocator trial | `DeferredLayerUpdater::apply()` SIGSEGV; minigbm diagnostic timed out preview. | Seen during `minigbm_gbm_mesa` trial; exact root cause is ⚠️ UNVERIFIED. | Use normal `gbm` backend that later passed preview on this host. | `scripts/probe-android-init.sh`, `scripts/native/gbm_compat.c` |
| Camera node permission denied despite correct owner | Camera provider could not open host video node; earlier mount had `nodev`. | Device node was staged under a nodev tmp path. | Dedicated tmpfs with `dev,nosuid,noexec`; preserve camera GID and 0660 mode. | `scripts/probe-android-init.sh`, `scripts/tests/test_android_camera_mount.py` |
| Camera app preview works but photo capture fails | `lock buffer failed for format 0x21` | JPEG/flexible YUV buffer lock/import path remains incompatible. Storage was separately fixed; it is not established as the camera cause. | Keep preview working with legacy GBM; photo capture remains unresolved. | `scripts/native/legacy_gralloc.c`, `scripts/diagnose-android-graphics.sh` |
| Camera video recording fails | `CAMERA_FAIL video java.lang.RuntimeException: stop failed.` | Recorder stop/finalization path fails; root cause unverified. | No fix established; video remains unsupported. | `scripts/android/devicecheck/DeviceCheck.java` |
| Storage app shows no primary root / downloads fail | `ls: /dev/fuse: No such file or directory`; `VolumeInfo ... state=UNMOUNTABLE`; external storage provider returned no roots. | Guest had no FUSE device for emulated storage. | Create/bind `/dev/fuse` char 10:229; user subsequently reports storage settings and downloads work. | `scripts/probe-android-init.sh`, `scripts/diagnose-android-graphics.sh` |
| Android has Ethernet but apps have no internet | Earlier network config could have missing gateway/DNS; helper could race boot. | A link alone does not mean Android validated the default network. | Configure `pasta` address/gateway/DNS; use guest-private `/sys` and `/proc/sys/net`; wait for guest filesystem before helper. HTTPS 204 confirms current outbound path. | `scripts/android-network-setup.sh`, `scripts/probe-android-init.sh` |
| Diagnostic runcon says invalid context | `runcon: invalid context: ... droidpc_probe_t ... Invalid argument` | Temporary SELinux module was already removed or not loaded for that separate diagnostic command. | Keep SELinux wrapper/temporary policy lifecycle active for the diagnostic session; don't treat the transient type as permanent. | `scripts/probe-android-init-selinux.sh`, `scripts/droidpc-probe.te` |
| SystemServer/zygote dies in userns trial | `SecurityException: No permission to set the priority of <pid>` | Android's priority/capability expectations were not satisfied in that user-namespace run. | Current interactive CLI selects host-capability diagnostic mode; this bypass is security-sensitive, not a production fix. | `crates/droidpc-cli/src/launch.rs`, `scripts/probe-android-init.sh` |
| Composer restarts/crashes in logs | `Binder threadpool cannot be shrunk after starting` | Composer/HWC service failure observed in one run; it did not describe the later passing GBM camera preview run. Root cause unresolved. | Inspect `--graphics` logs after a clean launch; do not assume it is harmless on other images. | `scripts/diagnose-android-graphics.sh` |
| Browser download or external-storage picker unusable | No primary DocumentsProvider root in early storage diagnostic. | Same missing emulated FUSE storage path. | Fix `/dev/fuse`; user reports fixed behavior. | `scripts/probe-android-init.sh` |
| Audio HAL restarts | Logs include `setrlimit(14) ... Operation not permitted`, service status 6. | Host capability/resource policy does not satisfy image audio service; no audio bridge is implemented. | Audio remains unverified; do not infer sound works from Android boot. | `scripts/probe-android-init.sh`, `docs/CONTAINER-PROGRESS.md` |
| BPF/iptables warnings | Missing BPF paths or `iptables-restore ... unable to initialize table 'mangle'`. | Host/guest networking feature mismatch and restricted BPF setup; not proof of failed normal outbound HTTPS. | Check actual Android validated network/HTTPS, not warning presence alone. | `scripts/diagnose-android-graphics.sh` |
| Camera provider reports `/dev/video1` not VIDEO_CAPTURE | `deviceAdded device /dev/video1 does not support VIDEO_CAPTURE` | One host node isn't a capture device for this provider. | Treat available node capabilities as device-specific; the provider may use another V4L2 node. | `scripts/diagnose-android-graphics.sh` |

## 9. Build and run

### Prerequisites check

Run from a normal desktop terminal (not this coding agent's restricted
namespace). Check Fedora, Rust, required tools, session socket, GPU nodes and
the selected image links. The current machine's `/dev/dri` was hidden from the
agent sandbox, even though host-session probes recorded it successfully; run
these checks in the user's actual desktop session.

Source: `docs/START-HERE.md`, `DOCTOR.md`, `scripts/probe-android-init.sh`.

```bash
# Source: docs/START-HERE.md and DOCTOR.md
cd /home/venujasilva/Documents/Coding/Droidpc
cat /etc/os-release
uname -r
cargo --version
python3 --version
command -v bwrap debugfs unshare systemd-run pasta nsenter runuser
printf 'session=%s desktop=%s wayland=%s\n' \
  "$XDG_SESSION_TYPE" "$XDG_CURRENT_DESKTOP" "$WAYLAND_DISPLAY"
ls -l os_images/selected/system.img os_images/selected/vendor.img
ls -l /dev/dri/renderD128
```

Do not proceed if image symlinks are missing or the hashes fail. Obtain the
exact selected files from a trusted release source; the project has no
automated fetch command. Check image provenance and hashes in
`docs/IMAGE-BOOT.md`.

### Compile

The launch command requires both the CLI and viewer in release mode. Runtime
may build the Java input jar and NDK compatibility libraries on first start.

Source: `docs/START-HERE.md`, `crates/droidpc-cli/src/launch.rs`,
`scripts/build-android-input.sh`, and `scripts/build-gbm-compat.sh`.

```bash
# Source: docs/START-HERE.md
cargo build --release -j 1 -p droidpc-cli -p droidpc-window
```

### Start the interactive Android session

`display` is the mode the user said felt best. Optional cgroup v2 placement is
enabled in the command that later passed the cgroup diagnostics. Use the
Wayland desktop session and expect a sudo password prompt.

Source: `docs/START-HERE.md` and `crates/droidpc-cli/src/launch.rs`.

```bash
# Source: docs/START-HERE.md and the user's successful launch command
DROIDPC_CGROUP_V2=1 DROIDPC_CAPTURE_SOURCE=display \
  ./target/release/droidpc-cli launch
```

If the host does not support the delegated cgroup path, omit
`DROIDPC_CGROUP_V2=1`. To explicitly use legacy GBM:

```bash
# Source: docs/START-HERE.md and scripts/probe-android-init.sh
DROIDPC_GRALLOC=gbm DROIDPC_CAPTURE_SOURCE=display \
  ./target/release/droidpc-cli launch
```

Press Ctrl+C or close the viewer to stop. Guest app state persists. There is no
separate daemon, `stop` command, service unit, `adb shell` wrapper, or restart
subcommand in this workspace. Restart by running the launch command again.

For a temporary shell in a running guest, the diagnostics script prints its host
PID; use that PID with the same namespaces it enters. This depends on the
temporary SELinux probe policy still being loaded.

Source: `scripts/diagnose-android-graphics.sh` (guest discovery and `nsenter` flags).

```bash
# Source: scripts/diagnose-android-graphics.sh
sudo ./scripts/diagnose-android-graphics.sh --devices
sudo nsenter --target <GUEST_PID_FROM_DIAGNOSTIC> --mount --pid --net --root --wdns=/ -- /system/bin/sh
```

### Reset Android data (destructive)

Only do this with the Android session stopped. It erases app installs, settings,
browser downloads, and guest user data. It does not delete the base images.

Source: `scripts/probe-android-init.sh` (`data_dir` assignment).

```bash
# Source: scripts/probe-android-init.sh
rm -rf -- "$HOME/.local/share/droidpc-probe/data"
```

### Layer verification

| Layer | Command/check | Success means |
| --- | --- | --- |
| Image | `cargo run -p droidpc-cli -- doctor --images os_images/selected` | Image signatures and visible host prerequisites reported; not Android boot proof. |
| Guest boot | `sudo ./scripts/diagnose-android-graphics.sh` | Read guest init/service snapshots, SurfaceFlinger/HWC logs and stacks. |
| Live cgroup | `sudo ./scripts/diagnose-android-graphics.sh --cgroup` | Compare host init cgroup with guest cgroup namespace/mount and controller state. |
| Graphics props | `sudo ./scripts/diagnose-android-graphics.sh --graphics-config` | Live gralloc properties and allocator service states. |
| Android storage | `sudo ./scripts/diagnose-android-graphics.sh --storage` | Vold/FUSE/mount state and storage errors. |
| Network + still camera | `sudo ./scripts/diagnose-android-graphics.sh --verify` | Requires HTTPS and a JPEG frame; current still capture is known to fail. |
| Preview | `sudo ./scripts/diagnose-android-graphics.sh --verify-preview` | Requires ten displayed camera preview frames. |
| Video | `sudo ./scripts/diagnose-android-graphics.sh --verify-video` | Requires encoded sample and successful recorder stop; current video fails. |

Diagnostics require the guest window to remain open and the SELinux launch
wrapper's temporary policy to remain available. They identify the running
guest by its `/system/bin/init second_stage` command line and private root.

## 10. Debugging guide

### Logs and reports

| Log/report | Location |
| --- | --- |
| Android logcat | `/tmp/droidpc-run/droidpc-logcat*` inside the active guest |
| Camera/network service logs | `/tmp/droidpc-run/droidpc-devices.log*` inside the active guest |
| Frame capture stderr | `~/.local/share/droidpc-probe/data/droidpc-capture.log` |
| Input helper | `~/.local/share/droidpc-probe/data/droidpc-input.log` |
| Storage/device check | `~/.local/share/droidpc-probe/data/droidpc-device-check.log` |
| Init `kmsg` and temporary window/network logs | Printed `/tmp/droidpc-init.XXXXXX/...` path; temporary tree is removed on normal exit. |
| SELinux audit | Host audit log (`ausearch -m AVC,USER_AVC -ts recent -i`) when available; current probe domain is permissive. |
| Android screenshot | Temporary `/tmp/droidpc-screen.*.png` if boot completed and screencap succeeded. |

Source: `scripts/probe-android-init.sh`, `scripts/diagnose-android-graphics.sh`,
and `scripts/probe-android-init-selinux.sh`.

```bash
# Source: scripts/diagnose-android-graphics.sh and docs/START-HERE.md
sudo ./scripts/diagnose-android-graphics.sh --devices
sudo ./scripts/diagnose-android-graphics.sh --graphics-config
sudo ./scripts/diagnose-android-graphics.sh --storage
sudo ./scripts/diagnose-android-graphics.sh --cgroup
```

Useful Android-side commands once in the guest namespace are
`getprop`, `logcat -d -b all -v threadtime`, `service list`, `dumpsys
SurfaceFlinger`, `dumpsys mount`, `dumpsys connectivity`, `wm size`, and
`wm density`. The checked-in diagnostic script already runs a bounded subset.
There is no supported user-facing guest shell/ADB command in the CLI.

### Checklist

* **Android won't boot:** inspect initial and final state in
  `--graphics` output; check `sys.boot_completed`, zygote, system_server,
  APEX/linker and first init failure. Do not treat `INIT_PROBE_STATUS=124`
  alone as boot failure; it may be the outer timeout after boot completed.
* **Black/laggy window:** confirm `screenrecord` starts after SurfaceFlinger;
  inspect `droidpc-capture.log`, selected capture mode and viewer log. Try the
  user-preferred `display` stream. Check actual GPU nodes/properties before
  blaming CPU or cgroup limits.
* **No GPU:** inspect `/dev/dri` access as system/launcher/SystemUI,
  `ro.hardware.*`, allocator services, and `/sys/dev/char`/PCI discovery links.
  Device node opening is not proof that Mesa created accelerated contexts.
* **No network:** check guest `eth0`, default route, `dumpsys connectivity`,
  DNS, `network.log`, and HTTPS test. `pasta` is the current outbound path;
  host routes are not changed.
* **Storage unavailable:** run `--storage`; look for `/dev/fuse`, vold volume
  state and primary DocumentsProvider roots. User's fixed run succeeded after
  FUSE device staging.
* **Camera issues:** test still, preview and video separately. Use
  `--camera-errors`, `--camera-crash`, `--camera-access`, and explicit verify
  modes. Preview success does not imply photo/video success.
* **Cgroup placement mismatch:** run `--cgroup`; compare `/proc/<init>/cgroup`
  and guest `/proc/1/cgroup`, plus cgroup mount root and enabled controllers.
* **Binder errors:** verify private BinderFS has `binder`, `hwbinder`,
  `vndbinder` and symlinks, then inspect SELinux labels/denials. Never point
  guest services at another running Android instance's Binder devices.
* **ADB offline:** ⚠️ No Droidpc ADB transport is configured; there is no
  project-specific fix yet. Use printed diagnostics while the launch is active.

## 11. Limitations and TODO

1. **Individual app windows:** no Android task lifecycle/bounds/buffer API is
   bridged to host `xdg_toplevel`. HWC layers are display composition objects;
   don't assume they expose Android Task IDs. Freeform feature flags alone do
   not produce one host window per app. Investigate framework/task integration
   before designing a custom buffer transport.
2. **Zero-copy:** current raw frame pipeline copies pixels to host memory and
   uploads a host GL texture. DMA-BUF import, modifiers, buffer release and
   synchronization are not implemented in the host viewer.
3. **Camera:** preview works on the tested path; still capture and video fail.
4. **Security:** host-capability, permissive SELinux diagnostic; no production
   confinement profile, reviewable threat model, or untrusted APK boundary.
5. **Lifecycle:** shell traps cover ordinary exit but not every crash/reboot
   recovery case. No persistent service/unit or full Rust lifecycle manager.
6. **Android cgroups:** host delegated placement is verified; image's legacy
   task profiles are not fully translated to cgroup v2 and workload limits
   have not been benchmarked.
7. **Host support:** Fedora 44, x86_64 and Intel UHD 605 are the tested target.
   Other distributions, GPU vendors, Wayland compositors and kernels are not
   claimed compatible.
8. **Audio, clipboard, app launcher sync, host folder sharing, Bluetooth,
   gamepad, native per-app resize/focus, ARM translation, notifications:** not
   implemented or not verified.
9. **Image provisioning:** local images are ignored by Git and no clean-machine
   trusted download/install tool is included. Original archive source URLs are
   ⚠️ UNVERIFIED.
10. **Measurements:** user-provided GPU utilization screenshots are point
    observations, not reproducible performance results. No standardized
    frame-time, latency, CPU, memory, power, or GPU benchmark is included.

Next useful engineering steps are a production security/lifecycle boundary,
then experimental Android freeform/task integration, then a minimal per-task
host surface prototype. Keep capture mode as fallback until independent task
windows work.

## 12. Glossary and references

| Term | Meaning |
| --- | --- |
| APEX | Android Pony EXpress module, a separately delivered system component loaded during boot. |
| ART | Android Runtime; executes app bytecode. |
| Binder / BinderFS | Android IPC mechanism and its Linux device filesystem. |
| cgroup | Linux process grouping/resource controller. cgroup v2 uses a unified hierarchy. |
| DMA-BUF | Linux shared-buffer file descriptor used by graphics/media; passing one does not guarantee zero-copy. |
| EGL / GLES | Interfaces for creating graphics contexts/surfaces and OpenGL ES rendering. |
| FUSE | Filesystem in Userspace; Android uses it for emulated shared storage on this image. |
| GBM / gralloc | Generic Buffer Management / Android graphics buffer allocator interfaces. |
| HAL / HIDL | Hardware Abstraction Layer / Android's older HAL IPC interface. |
| HWC | Hardware Composer; Android interface for display-layer composition. It is not a ready-made app-task export API. |
| i915 | Linux DRM driver for Intel integrated graphics. |
| init `.rc` | Android init configuration/action language. |
| namespace | Linux isolation of process, mount, network, IPC, user or other resource views. |
| pasta | `passt` user-mode networking helper used to connect the isolated guest network to host outbound networking. |
| SurfaceFlinger | Android display compositor. |
| Task / Activity | Android task is an activity stack; an activity is one Android UI/lifecycle unit. |
| Wayland | Linux desktop display protocol; here used by the host viewer and passed to the guest HWC. |
| zygote | Android process that preloads runtime classes and forks app processes. |

References recorded by the project:

* [Android graphics architecture](https://source.android.com/docs/core/graphics/architecture)
* [Android Hardware Composer](https://source.android.com/docs/core/graphics/implement-hwc)
* [Android cgroup abstraction](https://source.android.com/docs/core/perf/cgroups)
* [Android init README, Android 13](https://android.googlesource.com/platform/system/core/+/refs/tags/android-13.0.0_r34/init/README.md)
* [Linux cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html)
* [Linux BinderFS](https://docs.kernel.org/admin-guide/binderfs.html)
* [systemd cgroup delegation](https://systemd.io/CGROUP_DELEGATION/)
* [Bubblewrap](https://github.com/containers/bubblewrap)
* [pasta/passt](https://passt.top/)
* Local docs: [doctor](../DOCTOR.md), [start here](START-HERE.md),
  [image inspection](IMAGE-BOOT.md), [device inventory](DEVICE-NODES.md),
  [cgroup results](CGROUP-PROBE.md), [progress](CONTAINER-PROGRESS.md).

## Verification notes

* Re-read the generated guide against `scripts/probe-android-init.sh`,
  `scripts/probe-android-init-selinux.sh`, `scripts/android-network-setup.sh`,
  `scripts/diagnose-android-graphics.sh`, `crates/droidpc-cli/src/launch.rs`,
  the Rust window source, and the helper/build scripts.
* Verified exact image names, sizes, hashes, Android release/API/ABI against
  `docs/IMAGE-BOOT.md` and `crates/droidpc-container/src/lib.rs`.
* Verified Fedora/kernel/CPU/GPU and kernel option values from the available
  host snapshot and kernel config. The agent shell did not expose `/dev/dri`;
  the document distinguishes that from prior developer-host probe results.
* Checked all tracked paths with `git ls-files`; confirmed no Docker/LXC/nspawn
  or systemd service configuration exists. Checked for build log files under
  `target/`; none were present. Read filtered Bash history for relevant launch,
  graphics, storage and cgroup commands; no passwords were printed or included.
* `git diff` and `git diff --cached` were empty before this document was added.
  `Agents.md`, `architecture.md`, images and build output are ignored local
  paths; the earlier `Agents.md` update is not represented by Git history.
* No tests or Android runtime commands were run for this documentation change.
  Every command shown above is traced to a checked-in guide/script or to a
  command present in the user's filtered shell history. Host-specific results
  remain subject to change.
