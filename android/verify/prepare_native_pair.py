#!/usr/bin/env python3
"""Prepare an explicit native test pair from trusted local files; no sudo or network."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
import tempfile
import zipfile

from snapshot_image_pair import (
    BASELINE,
    CHUNK,
    NATIVE_VENDOR_PROFILES,
    ZERO,
    copy_image,
    directory,
    private_parent,
    regular_reader,
    verify_snapshot,
)

VENDOR_ZIPS = {
    "waydroid-20260428": {
        "size": 189_192_029,
        "sha256": "cba35433ffca73ed349e096b1daec495b3204e01c0e541c4203671e6d648e874",
    },
    "waydroid-20261022": {
        "size": 189_818_691,
        "sha256": "91663c337013145208b6c533d7e1fa2a915a9864ddc8fc56966f40cd759648ac",
    },
}


@contextmanager
def new_image(fd, name):
    image = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                    | os.O_CLOEXEC, 0o400, dir_fd=fd)
    try:
        yield image
        os.fchmod(image, 0o400)
    finally:
        os.close(image)


def copy_pinned(source, destination_fd, label, pin):
    with regular_reader(source) as (source_fd, metadata):
        if metadata.st_size != pin["size"]:
            raise ValueError(f"{label}: source size does not match its trusted pin")
        copy_image(source_fd, destination_fd, pin["size"])
    verify_snapshot(destination_fd, label, pin)


def extract_pinned_vendor(archive, destination_fd, pin):
    with zipfile.ZipFile(archive) as the_zip:
        members = the_zip.infolist()
        if len(members) != 1 or members[0].filename != "vendor.img":
            raise ValueError("expected exactly one vendor.img archive entry")
        member = members[0]
        if (member.file_size != pin["size"]
                or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)):
            raise ValueError("vendor.img member is not a regular file of the expected size")
        with the_zip.open(member) as payload:
            remaining = pin["size"]
            while remaining:
                chunk = payload.read(min(CHUNK, remaining))
                if not chunk:
                    raise ValueError("vendor.img member was truncated")
                if chunk == ZERO[:len(chunk)]:
                    os.lseek(destination_fd, len(chunk), os.SEEK_CUR)
                else:
                    view = memoryview(chunk)
                    while view:
                        written = os.write(destination_fd, view)
                        if written == 0:
                            raise OSError("short vendor image write")
                        view = view[written:]
                remaining -= len(chunk)
            if payload.read(1):
                raise ValueError("vendor.img member exceeded the expected size")
    os.ftruncate(destination_fd, pin["size"])
    verify_snapshot(destination_fd, "vendor.img", pin)


def require_unprivileged():
    if os.geteuid() == 0:
        raise ValueError("run this preparation as your normal user, without sudo")


def prepare(profile, system, vendor_zip, destination):
    require_unprivileged()
    if profile not in NATIVE_VENDOR_PROFILES or profile not in VENDOR_ZIPS:
        raise ValueError("unknown native vendor profile")
    destination = Path(destination)
    if ".." in destination.parts or destination.name in ("", ".", ".."):
        raise ValueError("supply a new snapshot directory beneath a private parent")
    with private_parent(destination.parent) as parent:
        os.mkdir(destination.name, 0o700, dir_fd=parent)
        complete = False
        try:
            with directory(destination.name, parent=parent) as target:
                try:
                    # Verify the private copy before interpreting even the ZIP
                    # directory; a mutable source path is never read again.
                    with tempfile.TemporaryFile(dir=f"/proc/self/fd/{target}") as archive:
                        copy_pinned(vendor_zip, archive.fileno(), "vendor ZIP", VENDOR_ZIPS[profile])
                        archive.seek(0)
                        with new_image(target, "vendor.img") as fd:
                            extract_pinned_vendor(archive, fd, NATIVE_VENDOR_PROFILES[profile])
                    with new_image(target, "system.img") as fd:
                        copy_pinned(system, fd, "system.img", BASELINE["system"])
                except BaseException:
                    for name in ("vendor.img", "system.img"):
                        try:
                            os.unlink(name, dir_fd=target)
                        except FileNotFoundError:
                            pass
                    raise
                complete = True
        finally:
            if not complete:
                os.rmdir(destination.name, dir_fd=parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=tuple(VENDOR_ZIPS))
    parser.add_argument("--system", required=True, type=Path, help="existing pinned September system.img")
    parser.add_argument("--vendor-zip", required=True, type=Path, help="downloaded official vendor ZIP")
    parser.add_argument("--destination", required=True, type=Path, help="new directory under a private parent")
    args = parser.parse_args(argv)
    try:
        prepare(args.profile, args.system, args.vendor_zip, args.destination)
    except (ValueError, OSError, zipfile.BadZipFile) as error:
        print(f"Native pair preparation refused: {error}", file=sys.stderr)
        return 1
    print(f"Prepared verified {args.profile} test images: {args.destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
