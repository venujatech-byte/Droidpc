#!/usr/bin/env python3
"""Copy bounded, plain guest diagnostics into a host-private report."""

import os
from pathlib import Path
import stat
import sys


FILES = tuple(("droidpc-" + name) for name in (
    "early-init", "init-trigger", "mounts", "controllers", "enabled",
    "devices", "dri-devices", "drm-access", "drm-launcher-access",
    "drm-systemui-access", "binder", "boringssl-status", "boringssl",
    "profile-cgroup", "bootmode", "crypto-state", "lcd-density",
    "hardware-egl", "hardware-gralloc", "hardware-vulkan", "use-memfd",
    "stub-sensors-hal", "host-uid", "host-gid", "uid-map", "gid-map",
    "final-state", "screenshot.png", "system-server-backtrace",
    "charger-trigger", "late-init-trigger", "boot-completed",
    "framework-ready", "logcat",
))
MAX_TEXT = 2 * 1024 * 1024
MAX_PNG = 32 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


def read_file(source, name):
    # Bind point is host-created. Do not follow any guest-created entry, or
    # open a device/FIFO while root. Reopen only the exact verified inode.
    fd = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=source)
    try:
        before = os.fstat(fd)
        png = name.endswith(".png")
        limit = MAX_PNG if png else MAX_TEXT
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_size > limit):
            raise ValueError("not a single regular file within the size limit")
        with open(f"/proc/self/fd/{fd}", "rb") as stream:
            after = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise ValueError("file identity changed")
            data = stream.read(limit + 1)
            final = os.fstat(stream.fileno())
            if (len(data) != before.st_size or final.st_size != before.st_size
                    or final.st_mtime_ns != before.st_mtime_ns
                    or final.st_nlink != 1):
                raise ValueError("file changed while reading")
        if png:
            if not data.startswith(PNG):
                raise ValueError("screenshot has no PNG signature")
            return data
        # Logs are produced by the guest. Do not emit ANSI control sequences.
        text = data.decode("utf-8", errors="replace")
        return "".join(c for c in text if c.isprintable() or c in "\n\t").encode()
    finally:
        os.close(fd)


def collect(source, output):
    src = os.open(source, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        output.mkdir(mode=0o700)
        for name in FILES:
            try:
                data = read_file(src, name)
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as error:
                print(f"Skipped diagnostic {name}: {error}", file=sys.stderr)
                continue
            with (output / name).open("xb") as stream:
                stream.write(data)
    finally:
        os.close(src)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: snapshot_probe_report.py INPUT_DIR NEW_OUTPUT_DIR")
    try:
        collect(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError) as error:
        sys.exit(f"Could not collect current-run diagnostics: {error}")
