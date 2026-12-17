#!/usr/bin/env python3
"""Read-only checks for Droidpc's raw ext4 Android system/vendor images."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys


# See https://docs.kernel.org/filesystems/ext4/super.html.
SUPERBLOCK_OFFSET = 1024
HEADER_SIZE = SUPERBLOCK_OFFSET + 1024
EXT4_MAGIC = 0xEF53
EXT4_EXTENTS = 0x40
EXT4_64BIT = 0x80
# Android platform/system/core/libsparse/sparse_format.h.
ANDROID_SPARSE_MAGIC = b"\x3a\xff\x26\xed"
MAX_MANIFEST_BYTES = 64 * 1024
READ_SIZE = 1024 * 1024


@contextmanager
def open_regular(path):
    # Avoid hanging before fstat if an image path resolves to a FIFO.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"{str(path)!r}: expected a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream, before
    finally:
        os.close(fd)


def unique_keys(entries):
    obj = {}
    for key, value in entries:
        if key in obj:
            raise ValueError(f"manifest contains duplicate key {key!r}")
        obj[key] = value
    return obj


def is_sha256(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{64}", value) is not None
    )


def parse_manifest(data):
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("manifest exceeds 64 KiB")
    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys)
    except RecursionError as error:
        raise ValueError("manifest nesting is too deep") from error
    if not isinstance(result, dict):
        raise ValueError("manifest must be a JSON object")
    version = result.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("manifest schema_version must be 1")
    if result.get("architecture") != "x86_64":
        raise ValueError("manifest architecture must be x86_64")
    release = result.get("release")
    if not isinstance(release, str) or not release.strip():
        raise ValueError("manifest must identify a release")
    images = result.get("images")
    if not isinstance(images, dict) or set(images) != {"system", "vendor"}:
        raise ValueError("manifest needs system and vendor image records")
    for name, image in images.items():
        if not isinstance(image, dict):
            raise ValueError(f"manifest {name} record must be an object")
        size = image.get("size")
        if type(size) is not int or size < HEADER_SIZE:
            raise ValueError(f"manifest {name} size must be in bytes")
        if not is_sha256(image.get("sha256")):
            raise ValueError(f"manifest {name} SHA-256 must be lowercase hex")
    if "source_lock_sha256" in result and not is_sha256(
        result["source_lock_sha256"]
    ):
        raise ValueError("manifest source_lock_sha256 must be lowercase hex")
    return result


def raw_ext4_layout(header, size):
    if header.startswith(ANDROID_SPARSE_MAGIC):
        raise ValueError("Android sparse format; expected the raw ext4 image")
    if len(header) != HEADER_SIZE:
        raise ValueError("too short for an ext4 superblock")
    superblock = memoryview(header)[SUPERBLOCK_OFFSET:]
    if struct.unpack_from("<H", superblock, 0x38)[0] != EXT4_MAGIC:
        raise ValueError("no ext-family superblock magic")

    features = struct.unpack_from("<I", superblock, 0x60)[0]
    if not features & EXT4_EXTENTS:
        raise ValueError("ext4 extents flag is missing")
    block_size_log = struct.unpack_from("<I", superblock, 0x18)[0]
    if block_size_log > 6:
        raise ValueError("invalid ext4 block size")
    block_size = 1024 << block_size_log
    blocks = struct.unpack_from("<I", superblock, 0x04)[0]
    if features & EXT4_64BIT:
        high_blocks = struct.unpack_from("<I", superblock, 0x150)[0]
        blocks |= high_blocks << 32
    if not HEADER_SIZE <= blocks * block_size <= size:
        raise ValueError("ext4 block count does not fit the file")
    return {"ext4_block_size": block_size, "ext4_block_count": blocks}


def inspect_image(path, expected=None):
    with open_regular(path) as (stream, before):
        size = before.st_size
        if expected is not None and size != expected["size"]:
            raise ValueError(
                f"size mismatch: got {size}, expected {expected['size']}"
            )
        header = stream.read(HEADER_SIZE)
        layout = raw_ext4_layout(header, size)
        digest = hashlib.sha256(header)
        remaining = size - HEADER_SIZE
        while remaining:
            chunk = stream.read(min(remaining, READ_SIZE))
            if not chunk:
                raise ValueError("file became shorter while reading")
            digest.update(chunk)
            remaining -= len(chunk)
        after = os.fstat(stream.fileno())
        if (
            size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ):
            raise ValueError("file changed while reading")

    sha256 = digest.hexdigest()
    if expected is not None and sha256 != expected["sha256"]:
        raise ValueError(
            f"SHA-256 mismatch: got {sha256}, expected {expected['sha256']}"
        )
    return {"size": size, "sha256": sha256, **layout}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("system", type=Path, help="raw Android system.img")
    parser.add_argument("vendor", type=Path, help="raw Android vendor.img")
    parser.add_argument(
        "--manifest",
        type=Path,
        help="version 1 image-pair.json with expected sizes and hashes",
    )
    args = parser.parse_args(argv)
    try:
        manifest = None
        if args.manifest is not None:
            with open_regular(args.manifest) as (stream, _):
                manifest = parse_manifest(stream.read(MAX_MANIFEST_BYTES + 1))
        images = {}
        for name in ("system", "vendor"):
            path = getattr(args, name)
            expected = manifest["images"][name] if manifest else None
            try:
                images[name] = inspect_image(path, expected)
            except (OSError, ValueError) as error:
                raise ValueError(
                    f"{name} image {str(path)!r}: {error}"
                ) from error
        if images["system"]["sha256"] == images["vendor"]["sha256"]:
            raise ValueError("system and vendor images must not be identical")
    except (OSError, ValueError) as error:
        print(f"Image check failed: {error}", file=sys.stderr)
        return 1

    report = {
        "manifest_comparison": "matched" if manifest else "not_requested",
        "images": images,
    }
    if manifest:
        report["manifest_release"] = manifest["release"]
        report["manifest_architecture"] = manifest["architecture"]
    print(json.dumps(report, indent=2))
    print(
        "Raw header and byte checks do not establish provenance, architecture, "
        "system/vendor compatibility, or bootability.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
