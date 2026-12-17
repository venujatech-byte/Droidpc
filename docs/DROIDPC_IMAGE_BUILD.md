# Prepare an Ubuntu runner for the DroidPC Android image

The build produces a **matching** raw `system.img` and `vendor.img` from
LineageOS 20.0 (Android 13) with the Waydroid container device tree. It does
not turn the downloaded Waydroid ZIPs into a DroidPC release. Keep the
original 2026-09-27 images and your Android `/data` unchanged.

## Size the Ubuntu VM

Use an **x86_64** Ubuntu 22.04 LTS VM with a fast SSD. Attach a blank data
volume and mount it on this VM before starting. Use **400 GB free on the
build filesystem** as a planning target, separate from operating-system
space, swap and artifact copies. AOSP's guidance is for general Android
builds, not a measured minimum for this target.

Eight vCPUs and 16 GB RAM are a constrained development runner. [LineageOS
build guidance][lineage] recommends at least 32 GB for its older modern
branches. Try **two build jobs**, with **32 GiB swap** on the SSD if you
cannot resize. For out-of-memory failures try one job; if the same build
step still dies, use 32–64 GB of RAM. Swap can help, but it does not make a
16 GB build equivalent to a larger VM or guarantee completion. Do not
enable a large compiler cache on the first run.

Connect by SSH. Set the path to your **mounted data volume**, not a
directory on a small root filesystem. Replace the example if needed:

```bash
export BUILD_DISK=/mnt/android-build
uname -m
findmnt --target "$BUILD_DISK"
df -h "$BUILD_DISK"
free -h
swapon --show
```

The first command should report `x86_64`. Check the mount and size before
downloading source. The disk must support Unix permissions and symlinks.
Keep the source directory outside the DroidPC Git working tree and avoid
spaces in its path. Use `tmux new -s droidpc-build` before a long build
(reattach with `tmux attach -t droidpc-build` after an SSH disconnect).

### Optional: add temporary swap on a dedicated ext4 data volume

Skip this if the builder already has enough memory or swap. Check that
`$BUILD_DISK` is an ext4 mount with at least 32 GiB spare **after budgeting
for the build**. Do not run this on a shared or production machine. These
commands create a new private directory and file and refuse to overwrite
them. They do not edit `/etc/fstab`.

```bash
swap_dir="$BUILD_DISK/.droidpc-swap"
if [ "$(findmnt -n -o TARGET --target "$BUILD_DISK")" = "$BUILD_DISK" ] &&
   [ "$(findmnt -n -o FSTYPE --target "$BUILD_DISK")" = ext4 ]; then
  sudo mkdir -m 0700 -- "$swap_dir" &&
  sudo dd if=/dev/zero of="$swap_dir/swapfile" bs=1M count=32768 \
    oflag=excl conv=fsync status=progress &&
  sudo chmod 0600 "$swap_dir/swapfile" &&
  sudo mkswap "$swap_dir/swapfile" &&
  sudo swapon "$swap_dir/swapfile"
else
  printf '%s\n' 'Use a dedicated mounted ext4 data volume.' >&2
fi
swapon --show
```

After the job finishes, leave swap enabled if the VM still needs it. To
deactivate it, use `sudo swapoff "$swap_dir/swapfile"` only when there is
enough available RAM. The file remains on disk until you remove it.

## Install tools on Ubuntu 22.04

Enable the standard Ubuntu `universe` repository if your cloud image
omits it. Use the packaged `repo` launcher (`multiverse`) or the
[verified upstream install][aosp]. Do not fetch old compatibility
libraries from an unofficial mirror. LineageOS 20 provides its build JDK
in the source tree.

```bash
sudo apt update
sudo apt install bc bison build-essential ca-certificates curl e2fsprogs \
  erofs-utils flex g++-multilib gcc-multilib git git-lfs gnupg gperf \
  imagemagick kmod lib32ncurses5-dev lib32readline-dev lib32z1-dev \
  libdw-dev libelf-dev libgnutls28-dev libncurses5 libncurses5-dev \
  libsdl1.2-dev libssl-dev libxml2 libxml2-utils lz4 lzop pngcrush \
  protobuf-compiler python3 python3-protobuf rsync schedtool squashfs-tools \
  tmux unzip xsltproc xxd yasm zip zlib1g-dev
sudo apt install repo  # Skip if you used the verified upstream launcher.
git lfs install
repo version
```

Use an ordinary user for source sync and builds, not `sudo`. If Git asks
for a committer identity when applying upstream patches, set your normal
Git name and email on this dedicated VM. The build syncs several upstream
repositories. Save the whole build log and keep the resolved source lock
with the image pair. A lock records revisions, not a promise of a
byte-identical build or that an upstream server will keep every revision.

## Before handing images to the Linux desktop

- Keep `system.img` and `vendor.img` from the **same** build together with
  their sizes, SHA-256 hashes, and source lock. Check transferred images
  against the build machine's independently recorded hashes.
- The cloud VM is a builder. A valid artifact still needs a separate
  Binder/Wayland Linux boot test, using a disposable profile. Do not
  replace the working image pair, delete `/data`, or share a debug image
  as a production release.
- A source patch backs up code, not Android image binaries, build logs,
  app data, or signing keys. Keep those separately. Never put private
  signing keys or Android images into Git.

See the [upstream Waydroid source build guide][waydroid] for the x86_64
target and raw image format, and [DroidPC's image notes](IMAGE-BOOT.md) for
the existing runtime contract.

[aosp]: https://source.android.com/docs/setup/start/requirements
[lineage]: https://github.com/LineageOS/lineage_wiki/blob/main/_includes/templates/device_build_before_init.md
[waydroid]: https://docs.waydro.id/development/compile-waydroid-lineage-os-based-images
