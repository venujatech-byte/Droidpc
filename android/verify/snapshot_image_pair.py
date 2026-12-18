#!/usr/bin/env python3
"""Make a private, byte-verified snapshot of a DroidPC launch image pair."""

import argparse
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import hmac
import os
from pathlib import Path
import stat
import sys

from verify_image_pair import MAX_MANIFEST_BYTES, is_sha256, parse_manifest


# Identical to the recorded raw 2026-09-27 pair pinned by droidpc-container.
# These are digests of the unpacked images, not the upstream ZIPs.
BASELINE = {
    "system": {
        "size": 1_827_717_120,
        "sha256": "30c87ee44412fee4f50173716a6bb7c6941d3021853f0adab4a249da8a9455ab",
    },
    "vendor": {
        "size": 562_388_992,
        "sha256": "5cc4267517ded28f1cf60a5d2b6e8b88b15d8520de1f55a39de7764e7929a877",
    },
}
# Explicit experimental combinations, never selected by image presence.
# Vendor pins were derived from ZIPs checked against the official OTA digests.
NATIVE_VENDOR_PROFILES = {
    "waydroid-20260428": {
        "size": 561_504_256,
        "sha256": "5edafb92678c5abec7c8403c6873ce1de583009a57a6cb6de44d99f9b3f5c070",
    },
    "waydroid-20261022": {
        "size": 562_388_992,
        "sha256": "c49c75c0e703bac7f1495e6db0e9232390a6539b3d732999dd601c63cb01bdd3",
    },
}
NAMES = ("system", "vendor")
CHUNK = 1024 * 1024
ZERO = bytes(CHUNK)
# Linux include/uapi/linux/fs.h: _IOW(0x94, 9, int) on x86-64.
FICLONE = 0x40049409
NO_REFLINK = {errno.EINVAL, errno.ENOSYS, errno.ENOTTY, errno.EOPNOTSUPP, errno.EXDEV}


@contextmanager
def directory(path, *, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                 dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular_reader(path, *, parent=None):
    # O_PATH doesn't open a device or wait on a FIFO. Reject symlinks and
    # non-regular names before turning this exact inode into a readable fd.
    path_fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    try:
        identity = os.fstat(path_fd)
        if not stat.S_ISREG(identity.st_mode):
            raise ValueError(f"{str(path)!r}: expected a regular file, not a symlink")
        fd = os.open(f"/proc/self/fd/{path_fd}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            current = os.fstat(fd)
            if (identity.st_dev, identity.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError(f"{str(path)!r}: file identity changed while opening")
            yield fd, current
        finally:
            os.close(fd)
    finally:
        os.close(path_fd)


def limited_read(fd, length):
    """Read up to a byte limit, allowing short reads."""
    data = bytearray()
    while len(data) < length:
        chunk = os.read(fd, min(CHUNK, length - len(data)))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def select_pins(manifest, manifest_sha256, native_vendor_profile=None):
    if native_vendor_profile is not None:
        if manifest is not None or manifest_sha256 is not None:
            raise ValueError("native vendor profile cannot be combined with a custom manifest")
        if native_vendor_profile not in NATIVE_VENDOR_PROFILES:
            raise ValueError("unknown native vendor profile")
        return {"system": BASELINE["system"],
                "vendor": NATIVE_VENDOR_PROFILES[native_vendor_profile]}
    if manifest is None and manifest_sha256 is None:
        return BASELINE
    if manifest is None or not is_sha256(manifest_sha256):
        raise ValueError("custom images require --manifest and an independently trusted "
                         "lowercase --manifest-sha256")
    with regular_reader(manifest) as (fd, metadata):
        if metadata.st_size > MAX_MANIFEST_BYTES:
            raise ValueError("image manifest exceeds 64 KiB")
        body = limited_read(fd, MAX_MANIFEST_BYTES + 1)
    if len(body) > MAX_MANIFEST_BYTES:
        raise ValueError("image manifest exceeds 64 KiB")
    if not hmac.compare_digest(hashlib.sha256(body).hexdigest(), manifest_sha256):
        raise ValueError("image manifest SHA-256 does not match its trusted pin")
    pins = parse_manifest(body)["images"]
    if pins["system"]["sha256"] == pins["vendor"]["sha256"]:
        raise ValueError("the system and vendor pins must be different")
    return pins


@contextmanager
def private_parent(path):
    """Anchor a path whose ancestors cannot be replaced by another host UID."""
    path = Path(os.path.abspath(path))
    owner = os.geteuid()
    with directory(path.anchor) as root_fd:
        fd = os.dup(root_fd)
        try:
            for part in path.parts[1:]:
                child_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                   | os.O_CLOEXEC, dir_fd=fd)
                os.close(fd)
                fd = child_fd
                metadata = os.fstat(fd)
                mode = metadata.st_mode
                # A root/owner-owned sticky directory, e.g. /tmp, protects the
                # next component so long as that entry also has a trusted owner.
                if metadata.st_uid not in (0, owner) or (mode & 0o022 and not mode & stat.S_ISVTX):
                    raise ValueError("unsafe owner or writable ancestor for snapshot destination")
            metadata = os.fstat(fd)
            if metadata.st_uid != owner or metadata.st_mode & 0o077:
                raise ValueError("snapshot parent must be private to the invoking user (mode 0700)")
            yield fd
        finally:
            os.close(fd)


def copy_bounded(source, destination, size):
    remaining = size
    while remaining:
        chunk = os.read(source, min(CHUNK, remaining))
        if not chunk:
            raise ValueError("source became shorter while creating the snapshot")
        if chunk == ZERO[:len(chunk)]:
            os.lseek(destination, len(chunk), os.SEEK_CUR)
        else:
            rest = memoryview(chunk)
            while rest:
                count = os.write(destination, rest)
                if count == 0:
                    raise OSError(errno.EIO, "short snapshot write")
                rest = rest[count:]
        remaining -= len(chunk)
    if os.read(source, 1):
        raise ValueError("source grew while creating the snapshot")
    os.ftruncate(destination, size)


def copy_image(source, destination, size):
    try:
        fcntl.ioctl(destination, FICLONE, source)
    except OSError as error:
        if error.errno not in NO_REFLINK:
            raise
        copy_bounded(source, destination, size)


def verify_snapshot(fd, name, pin):
    size = pin["size"]
    if os.fstat(fd).st_size != size:
        raise ValueError(f"{name}: snapshot size does not match its trusted pin")
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = os.read(fd, min(CHUNK, remaining))
        if not chunk:
            raise ValueError(f"{name}: snapshot became shorter during verification")
        digest.update(chunk)
        remaining -= len(chunk)
    if os.read(fd, 1) or not hmac.compare_digest(digest.hexdigest(), pin["sha256"]):
        raise ValueError(f"{name}: snapshot SHA-256 does not match its trusted pin")


def snapshot_image(source_dir, destination_dir, name, pin):
    with regular_reader(name, parent=source_dir) as (source, metadata):
        if metadata.st_size != pin["size"]:
            raise ValueError(f"{name}: source size does not match its trusted pin")
        destination = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                              | os.O_CLOEXEC, 0o400, dir_fd=destination_dir)
        try:
            copy_image(source, destination, pin["size"])
            verify_snapshot(destination, name, pin)
            # Even an unusual inherited umask cannot make the image writable
            # or leave it unreadable for the invoking manager.
            os.fchmod(destination, 0o400)
        finally:
            os.close(destination)


def snapshot_pair(source, destination, manifest=None, manifest_sha256=None, *,
                  native_vendor_profile=None):
    pins = select_pins(manifest, manifest_sha256, native_vendor_profile)
    destination = Path(destination)
    if ".." in destination.parts or destination.name in ("", ".", ".."):
        raise ValueError("supply a new snapshot directory beneath a private parent")
    with directory(source) as source_dir, private_parent(destination.parent) as parent:
        os.mkdir(destination.name, 0o700, dir_fd=parent)
        complete = False
        try:
            with directory(destination.name, parent=parent) as snapshot_dir:
                try:
                    for kind in NAMES:
                        snapshot_image(source_dir, snapshot_dir, f"{kind}.img", pins[kind])
                except BaseException:
                    # This directory is exclusively ours. Never recurse or
                    # remove the source; undo only the two names we create.
                    for kind in NAMES:
                        try:
                            os.unlink(f"{kind}.img", dir_fd=snapshot_dir)
                        except FileNotFoundError:
                            pass
                    raise
                complete = True
        finally:
            if not complete:
                os.rmdir(destination.name, dir_fd=parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="original image directory")
    parser.add_argument("--destination", type=Path, required=True,
                        help="new snapshot directory within a protected private parent")
    parser.add_argument("--manifest", type=Path, help="explicit custom image-pair.json")
    parser.add_argument("--manifest-sha256", help="independently trusted digest of custom manifest")
    parser.add_argument("--native-vendor-profile", choices=tuple(NATIVE_VENDOR_PROFILES),
                        help="use an explicitly pinned native development vendor comparison")
    args = parser.parse_args(argv)
    try:
        snapshot_pair(args.source, args.destination, args.manifest, args.manifest_sha256,
                      native_vendor_profile=args.native_vendor_profile)
    except (OSError, ValueError) as error:
        print(f"Image snapshot refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
