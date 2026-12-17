#!/usr/bin/env python3
"""Configure a pinned LineageOS 20 Waydroid x86_64 tree or inspect build output."""

import argparse
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

PRODUCT = Path(
    "device/waydroid/waydroid/waydroid_x86_64/lineage_waydroid_x86_64.mk"
)
DEVICE = Path("device/waydroid/waydroid/device.mk")
LINEAGE_COMMON = Path("vendor/lineage/config/common.mk")

UPSTREAM_IDENTITY = (
    "PRODUCT_BRAND := waydroid\n"
    "PRODUCT_DEVICE := waydroid_x86_64\n"
    "PRODUCT_MANUFACTURER := Waydroid\n"
    "PRODUCT_NAME := lineage_waydroid_x86_64\n"
    "PRODUCT_MODEL := WayDroid x86_64 Device\n"
)
DROIDPC_IDENTITY = UPSTREAM_IDENTITY + (
    "\n"
    "# DroidPC: Set the guest's visible identity, not the vendor/HAL ABI.\n"
    "PRODUCT_SYSTEM_BRAND := DroidPC\n"
    "PRODUCT_SYSTEM_MANUFACTURER := DroidPC\n"
    "PRODUCT_SYSTEM_MODEL := DroidPC\n"
    "\n"
    "PRODUCT_SYSTEM_PROPERTIES += \\\n"
    "    ro.product.brand=DroidPC \\\n"
    "    ro.product.manufacturer=DroidPC \\\n"
    "    ro.product.model=DroidPC\n"
)
WAYDROID_UPDATER = "# Updater\nPRODUCT_PACKAGES += \\\n    WaydroidUpdater\n"
LINEAGE_UPDATER = (
    "    LineageParts \\\n"
    "    LineageSettingsProvider \\\n"
    "    LineageSetupWizard \\\n"
    "    Updater\n"
    "\n"
    "PRODUCT_COPY_FILES += \\\n"
    "    vendor/lineage/prebuilt/common/etc/init/init.lineage-updater.rc:"
    "$(TARGET_COPY_OUT_SYSTEM_EXT)/etc/init/init.lineage-updater.rc\n"
)
WITHOUT_LINEAGE_UPDATER = (
    "    LineageParts \\\n"
    "    LineageSettingsProvider \\\n"
    "    LineageSetupWizard\n"
    "\n"
    "# DroidPC: Omit the inherited LineageOS updater and its init hook.\n"
)

EDITS = {
    PRODUCT: (UPSTREAM_IDENTITY, DROIDPC_IDENTITY),
    DEVICE: (
        WAYDROID_UPDATER,
        "# DroidPC: Omit the upstream Waydroid updater.\n",
    ),
    LINEAGE_COMMON: (LINEAGE_UPDATER, WITHOUT_LINEAGE_UPDATER),
}


def replace_block(text, old, new):
    # Count only whole-line blocks, including a block on the first line.
    text = "\n" + text
    old = "\n" + old
    new = "\n" + new
    old_count = text.count(old)
    new_count = text.count(new)
    if new_count == 1 and old_count == int(old in new):
        return text[1:]
    if new_count == 0 and old_count == 1:
        return text.replace(old, new, 1)[1:]
    raise ValueError("expected exactly one upstream or DroidPC block; review source drift")


def active_make(text):
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def verify_make(relative, contents):
    active = active_make(contents)
    if relative == PRODUCT:
        for name in (
            "PRODUCT_BRAND",
            "PRODUCT_DEVICE",
            "PRODUCT_MANUFACTURER",
            "PRODUCT_NAME",
            "PRODUCT_MODEL",
            "PRODUCT_SYSTEM_BRAND",
            "PRODUCT_SYSTEM_MANUFACTURER",
            "PRODUCT_SYSTEM_MODEL",
        ):
            pattern = rf"(?m)^[ \t]*(?:(?:export|override|private)[ \t]+)*{name}[ \t]*(?:::?=|[+?!]?=)"
            if len(re.findall(pattern, active)) != 1:
                raise ValueError(f"expected exactly one {name} assignment")
        for prop in ("brand", "manufacturer", "model"):
            pattern = rf"(?<![\w.])ro\.product\.{prop}[ \t]*\??[ \t]*="
            if len(re.findall(pattern, active)) != 1:
                raise ValueError(f"expected exactly one ro.product.{prop} assignment")
    elif re.search(
        r"(?<![\w.-])(?:WaydroidUpdater|Updater|init\.lineage-updater\.rc)(?![\w.-])",
        active,
    ):
        raise ValueError("an upstream updater is still referenced")


def apply(root):
    root = root.resolve(strict=True)
    pending = []
    for relative, (old, new) in EDITS.items():
        path = root / relative
        try:
            if path.resolve(strict=True) != path or not path.is_file():
                raise ValueError("expected a normal source file, not a symlink")
            original = path.read_bytes().decode("utf-8")
            revised = replace_block(original, old, new)
            verify_make(relative, revised)
            if revised != original:
                pending.append((path, revised, stat.S_IMODE(path.stat().st_mode)))
        except (OSError, ValueError) as exc:
            raise ValueError(f"{relative}: {exc}") from exc

    # Stage all edits before replacing anything; replace each source file atomically.
    staged = []
    try:
        for path, revised, mode in pending:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                staged.append((temporary, path))
                stream.write(revised.encode("utf-8"))
                os.fchmod(stream.fileno(), mode)
        for temporary, path in staged:
            os.replace(temporary, path)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
    return len(pending)


EXPECTED_SYSTEM_PROPERTIES = {
    f"ro.product.{prefix}{name}": "DroidPC"
    for prefix in ("", "system.")
    for name in ("brand", "manufacturer", "model")
}
EXPECTED_VENDOR_PROPERTIES = {
    "ro.product.vendor.brand": "waydroid",
    "ro.product.vendor.device": "waydroid_x86_64",
}
BLOCKED_PREFIXES = (
    "com.android.vending",
    "com.google.android.gsf",
    "com.google.android.gms",
    "com.google.android.play",
    "googleloginservice",
    "googleservicesframework",
    "gmscore",
    "libhoudini",
    "libndk_translation",
    "libwidevine",
    "mediadrmserver.widevine",
    "phonesky",
    "prebuiltgmscore",
    "waydroidupdater",
)
BLOCKED_NAMES = {
    "houdini",
    "init.lineage-updater.rc",
    "ndk_translation",
    "updater",
    "updater.apk",
    "updater.odex",
    "updater.vdex",
    "widevine",
}


def verify_properties(root, relative, expected):
    path = root / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"{relative}: expected a normal generated build.prop")
    values = {key: [] for key in expected}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key in values:
            values[key].append(value)
    for key, value in expected.items():
        if values[key] != [value]:
            raise ValueError(f"{relative}: expected one {key}={value}; got {values[key]!r}")


def fail_walk(error):
    raise error


def verify_product_out(root):
    root = root.resolve(strict=True)
    verify_properties(root, Path("system/build.prop"), EXPECTED_SYSTEM_PROPERTIES)
    verify_properties(root, Path("vendor/build.prop"), EXPECTED_VENDOR_PROPERTIES)
    for partition in ("system", "vendor", "product", "system_ext", "odm"):
        directory = root / partition
        if directory.is_symlink():
            raise ValueError(f"{partition}: expected a real partition staging directory")
        if not directory.exists():
            continue
        if not directory.is_dir():
            raise ValueError(f"{partition}: expected a partition staging directory")
        for parent, dirs, files in os.walk(directory, onerror=fail_walk):
            for name in sorted(dirs + files):
                lowered = name.lower()
                if lowered in BLOCKED_NAMES or lowered.startswith(BLOCKED_PREFIXES):
                    path = (Path(parent) / name).relative_to(root)
                    raise ValueError(f"unexpected updater or non-Vanilla payload path: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--android-root", type=Path)
    mode.add_argument("--verify-product-out", type=Path)
    args = parser.parse_args()
    try:
        if args.verify_product_out is not None:
            verify_product_out(args.verify_product_out)
            print("DroidPC guest identity and known Vanilla exclusions verified in staging.")
            return 0
        changed = apply(args.android_root)
    except (OSError, ValueError) as exc:
        print(f"DroidPC customization refused: {exc}", file=sys.stderr)
        return 1
    print(f"DroidPC image customization ready ({changed} files changed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
