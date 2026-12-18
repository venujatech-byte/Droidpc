# Check a Droidpc Android image pair

Use the release-specific, unpacked `system.img` and `vendor.img`, not the ZIPs.
The default check uses Python 3's standard library and does not mount, change,
or execute anything from the images. It does not need root.

From the repository root:

```sh
python3 android/verify/verify_image_pair.py \
  --manifest /path/to/trusted/image-pair.json \
  /path/to/system.img /path/to/vendor.img
```

Use a manifest obtained or authenticated independently of the image downloads.
The check compares the **unpacked** image sizes and SHA-256 values against that
manifest. A manifest generated beside local build outputs describes their bytes;
it does not authenticate the source, toolchain or publisher. The optional
`source_lock_sha256` field is only checked for valid syntax here. Check it
against the actual source lock separately.

Omit `--manifest` to record observations for a candidate. On success, the
command prints JSON to stdout with both image sizes, hashes and ext4 header
fields. `manifest_comparison` is `matched` or `not_requested`. In either mode
it rejects Android sparse images, absent ext-family magic or extents, impossible
block geometry, and identical system/vendor contents. Exit 1 means validation
or reading failed, and exit 2 means incorrect CLI use.

The format check is not a filesystem integrity check. The manifest architecture
is an expectation, not a finding from the image. A hash is not a signature, a
passing check is not permission for privileged parsing, and a match does not
prove that the images boot or that the guest can expose two native windows.
This tool does not install images or change the current launcher.

## Before using a candidate on a Linux desktop

1. Keep the known working image pair and Android user data unchanged. Use a
   separate, disposable profile. Record the candidate release, source lock,
   trusted image hashes, host distro/kernel, GPU/driver, and compositor.
2. In an isolated development environment, inspect independently verified images
   with the existing Linux `debugfs` tool, without `-w` or `sudo`:

   ```sh
   images=/path/to/disposable/image-directory
   debugfs -R 'stat /system/bin/init' "$images/system.img"
   debugfs -R 'cat /system/build.prop' "$images/system.img"
   debugfs -R 'cat /build.prop' "$images/vendor.img"
   debugfs -R 'ls /etc/vintf' "$images/vendor.img"
   ```

   For the initial target, check system-as-root and separate vendor layout,
   Android 13/API 33, the expected x86_64 ABI and matching device/target
   identities. Confirm framework/vendor manifests and compatibility matrices
   match as part of the build. Property values alone are not proof of
   architecture or functional services.
3. From the disposable Linux Wayland session, run the existing read-only
   [doctor](../../DOCTOR.md) with `--images "$images"`:

   ```sh
   cargo run -p droidpc-cli -- doctor --images "$images"
   ```

   Check BinderFS support, ext4/loop devices, private namespaces, cgroup v2,
   the Wayland socket and DRM render-node access. Doctor does not allocate
   Binder devices, check effective resource limits, or boot Android.
4. Treat runtime validation as a separate gate. Do not expose untrusted apps
   to the development probe. Under an enforcing, suitably confined test setup,
   verify a fresh Android boot and framework readiness, clean stop/restart with
   persistent data, and recovery from a failed boot. Then follow the
   [two-app native-window experiment](../../docs/NATIVE_APP_ROADMAP.md) with
   the capture viewer off. A visible captured display does not pass this gate.

## Launch input snapshots

The ext4 inspection command above is not the launcher trust check. Before
running any filesystem parser or attaching a loop device for launch, the
manager calls the snapshot helper and uses **only the resulting paths**:

```sh
python3 android/verify/snapshot_image_pair.py \
  --source "$original_images" --destination "$private_session/image-pair"
```

With no other options the helper accepts only DroidPC's recorded raw pins
for the known 2026-09-27 development pair. It never discovers a manifest next
to the inputs. For a custom pair, pass both `--manifest "$trusted_manifest"`
and `--manifest-sha256 "$trusted_manifest_sha256"`. Obtain that expected
digest independently, for example by recording it on the trusted machine
that built the images before transferring files. Calculating a new digest
from untrusted metadata beside downloaded images is not authentication.

Use a new destination under a protected, private session directory owned by
the manager's effective UID. The helper checks the path's ancestors and
refuses links, preexisting destinations, special input files, and incorrect
hashes or sizes. It copies from open regular-file descriptors, using a CoW
reflink where available, then checks the complete copied bytes. Otherwise it
copies a bounded number of bytes and preserves all-zero chunks as holes.
The process sees only bounded buffers, but the fallback filesystem must have
space for the images. The output has two owner-read-only files in a private
directory; the lifecycle owner removes the snapshot after its last use.

The helper itself does not need privilege, mount anything, parse ext4, or
run guest code. The privileged manager creates its own protected snapshot;
a verification result for a user-writable source path cannot be reused as
authority to mount that path. This assumes the manager's UID and the host
administrator are trusted, and does not establish Android bootability.

### Use a trusted custom pair in the development launcher

The normal launcher automatically snapshots the recorded raw baseline files
at `os_images/verified-20260927`. It does not trust the legacy `selected`
symlinks. Custom image inputs must contain raw regular `system.img` and
`vendor.img` files and be supplied explicitly.

Record the digest of `image-pair.json` on the trusted builder **before**
transferring it. On the desktop, run from your trusted DroidPC checkout
with the normal CLI and viewer built. Substitute the actual paths and
the independently recorded digest:

```sh
DROIDPC_IMAGES_DIR=/path/to/candidate \
DROIDPC_IMAGE_MANIFEST=/path/to/trusted/image-pair.json \
DROIDPC_IMAGE_MANIFEST_SHA256=your_independently_recorded_digest \
./target/release/droidpc-cli launch
```

The current checked-out scripts are run with sudo: this is a development
probe, not an enforcing application sandbox. For a custom image pair, the
normal viewer persists data in an image-digest-specific directory next
to the baseline `data` directory. It does not mount or migrate the
baseline's `/data`. A snapshot uses temporary disk space until the probe's
cleanup. No supplied digest authorizes an image from an untrusted source.



## Verified vendor-only diagnostic comparison

The opt-in profile `waydroid-20260428` keeps the pinned September 2026
x86-64 Android 13 VANILLA system image and uses the official April x86-64
MAINLINE vendor image. It is a comparison, not a default downgrade or a
guarantee of compatibility: the upstream report demonstrated a vendor-only
rollback with a **GAPPS** system, and DroidPC's launcher differs from Waydroid.
[Waydroid issue #2436](https://github.com/waydroid/waydroid/issues/2436) describes
a September vendor multi-window regression and the April comparison.

Download only the [Waydroid April vendor archive](https://sourceforge.net/projects/waydroid/files/images/vendor/waydroid_x86_64/lineage-20.0-20260428-MAINLINE-waydroid_x86_64-vendor.zip/download).
Compare the ZIP size and digest with the
[official OTA manifest](https://raw.githubusercontent.com/waydroid/OTA/master/vendor/waydroid_x86_64/MAINLINE.json)
**before** extracting a new image. The verified archive contains exactly
one regular entry named `vendor.img`. It was streamed to EOF and checked
against the following raw pin; no image was mounted or booted.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| April vendor ZIP | 189192029 | `cba35433ffca73ed349e096b1daec495b3204e01c0e541c4203671e6d648e874` |
| April raw vendor.img | 561504256 | `5edafb92678c5abec7c8403c6873ce1de583009a57a6cb6de44d99f9b3f5c070` |
| October vendor ZIP | 189818691 | `91663c337013145208b6c533d7e1fa2a915a9864ddc8fc56966f40cd759648ac` |
| October raw vendor.img | 562388992 | `c49c75c0e703bac7f1495e6db0e9232390a6539b3d732999dd601c63cb01bdd3` |
| September raw system.img (unchanged) | 1827717120 | `30c87ee44412fee4f50173716a6bb7c6941d3021853f0adab4a249da8a9455ab` |

After downloading the official ZIP, prepare a **new** pair directory from
the repository root, **without sudo**. For the October comparison:

```sh
profile=waydroid-20261022
parent="$HOME/droidpc-image-tests"
mkdir -p -m 0700 "$parent"
python3 android/verify/prepare_native_pair.py \
  --profile "$profile" \
  --system os_images/verified-20260927/system.img \
  --vendor-zip "$HOME/Downloads/lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip" \
  --destination "$parent/$profile"
```

For April, use `profile=waydroid-20260428` and its corresponding ZIP.
The helper validates a private copy of the archive before opening it, verifies
its single unpacked image and the baseline system, does not fetch anything,
and refuses an existing destination. Keep the baseline directory and its
data intact. For this explicit disposable native comparison, the launch
manager passes `--native-vendor-profile` and the matching prepared directory
to `snapshot_image_pair.py`. The helper rejects a manifest or manifest digest
alongside the profile. It snapshots and verifies both raw files before any filesystem
parser may use the copies. The profile never searches for alternatives,
selects by filename alone, downloads, or silently falls back. For the
reported September instability, follow the [native test launch instructions](../desktop/README.md#retest-with-the-october-lineageos-vendor).
The untouched September pair remains available to isolate host changes.

The second explicit profile `waydroid-20261022` keeps that same September
system and uses the [official October vendor archive](https://sourceforge.net/projects/waydroid/files/images/vendor/waydroid_x86_64/lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip/download),
whose ZIP and one raw image entry were verified the same way. Static checks
of its x86-64 composer show the lock released before task focus, no duplicate
Binder threadpool configuration, and no hotplug for unchanged dimensions.
These match Waydroid's
[focus](https://github.com/waydroid/android_hardware_waydroid/pull/87),
[threadpool](https://github.com/waydroid/android_hardware_waydroid/pull/88), and
[configure](https://github.com/waydroid/android_hardware_waydroid/pull/89)
fixes, respectively. The October profile is a better match for testing the
window-stability fix, not a verified DroidPC boot. Check the actual compositor
and allocator on the test host. A different October setup reported a
[GBM/minigbm allocator mismatch](https://github.com/waydroid/waydroid/issues/2457);
this profile does not override the launcher allocator.


## Tests

```sh
python3 -B -m unittest discover -s android/verify
```

The fixtures are small synthetic files. These tests do not use a real Android
image, mount a filesystem, or run the launcher.
