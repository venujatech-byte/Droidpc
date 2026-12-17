#!/usr/bin/env python3
"""Inspect standard APK native-library paths without opening ZIP members."""

import argparse
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import zipfile

NATIVE_LIBRARY = re.compile(r"lib/([A-Za-z0-9_-]+)/lib[A-Za-z0-9_+,=.-]+\.so")
GUEST_ABIS = ("x86_64", "x86")
MANIFEST = "AndroidManifest.xml"
MAX_METADATA = 8 * 1024 * 1024


class _MetadataFile(io.FileIO):
    """Bound the reads zipfile uses for the end record and central directory."""

    def read(self, size=-1):
        if size > MAX_METADATA:
            raise ValueError("ZIP metadata exceeds 8 MiB")
        data = super().read(MAX_METADATA + 1 if size < 0 else size)
        if len(data) > MAX_METADATA:
            raise ValueError("ZIP metadata exceeds 8 MiB")
        return data


def _check_member(info):
    """Reject implausible manifest/library entries using only ZIP metadata."""
    mode = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
    if (mode not in (0, stat.S_IFREG) or info.external_attr & 0x10
            or info.flag_bits & 1 or info.file_size == 0
            or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
        raise ValueError(f"invalid metadata for {info.orig_filename!r}")


def inspect(path: Path) -> set[str]:
    """Return ABIs found in the central directory of one APK."""
    # On Linux a wrong path such as a FIFO must not block waiting for a writer.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with _MetadataFile(os.open(path, flags)) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("expected a regular APK file")
        with zipfile.ZipFile(handle) as archive:
            names = set()
            abis = set()
            for info in archive.infolist():
                name = info.orig_filename
                if (name != info.filename or "\\" in name
                        or any(p in ("", ".", "..") for p in name.removesuffix("/").split("/"))):
                    raise ValueError(f"noncanonical ZIP member {name!r}")
                if name in names:
                    raise ValueError(f"duplicate ZIP member {name!r}")
                names.add(name)
                library = NATIVE_LIBRARY.fullmatch(name)
                if name == MANIFEST or library:
                    _check_member(info)
                if library:
                    abis.add(library.group(1))
            if MANIFEST not in names:
                raise ValueError(f"missing root {MANIFEST}; supply an APK, not a bundle")
    return abis


def _guest_abis(raw: str) -> tuple[str, ...]:
    abis = tuple(part.strip() for part in raw.split(","))
    if len(set(abis)) != len(abis) or any(abi not in GUEST_ABIS for abi in abis):
        raise argparse.ArgumentTypeError("use a comma-separated list of distinct x86_64/x86 ABIs")
    return abis


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Screen one local APK for standard native-library ABI paths, not installability."
    )
    parser.add_argument("apk", type=Path)
    parser.add_argument(
        "--guest-abis", type=_guest_abis, default="x86_64",
        help="guest ABIs in preference order (default: x86_64; add x86 only if verified)",
    )
    parser.add_argument("--json", action="store_true", help="write a JSON report")
    args = parser.parse_args()
    try:
        found = inspect(args.apk)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Cannot inspect {str(args.apk)!r}: {exc}", file=sys.stderr)
        return 2

    matched = [abi for abi in args.guest_abis if abi in found]
    if matched:
        status = "abi_candidate"
        takeaway = "Matching library paths found. Verify installation and behavior in the guest."
    elif found:
        status = "no_matching_abi"
        takeaway = "No matching library paths for this guest's selected ABIs."
    else:
        status = "no_standard_native_libraries"
        takeaway = "No standard library paths found here; check any splits or downloaded components."

    if args.json:
        print(json.dumps({
            "schema_version": 1,
            "apk": str(args.apk),
            "guest_abis": args.guest_abis,
            "packaged_abis": sorted(found),
            "matching_abis": matched,
            "status": status,
            "note": takeaway,
        }))
    else:
        print(f"APK: {str(args.apk)!r}")
        print(f"Guest ABIs: {', '.join(args.guest_abis)}")
        print(f"Packaged ABI paths: {', '.join(sorted(found)) or 'none found'}")
        if matched:
            print(f"Matching ABI paths: {', '.join(matched)}")
        print(takeaway)
    return 1 if status == "no_matching_abi" else 0


if __name__ == "__main__":
    sys.exit(main())
