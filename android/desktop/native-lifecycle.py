#!/usr/bin/env python3
"""Bounded, unprivileged lifecycle evidence for one verified Droidpc guest."""

import argparse
import errno
import json
import os
from pathlib import Path
import re
import stat
import sys
import time


SCHEMA = 1
MAX_REPORT = 65536
LIMIT_SECONDS = 3
LIMIT_PROCESSES = 8192
COMPOSER = b"/vendor/bin/hw/android.hardware.graphics.composer@2.1-service"
PHASES = ("before", "minimized", "restored", "closed")
WINDOWS = ("visible", "still-listed", "not-seen", "unknown")
FOCUS = ("settings", "jelly", "terminal", "other", "unknown")


def read_report(path):
    # Don't block on a FIFO or follow a symlink supplied as an input file.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as report:
        if not stat.S_ISREG(os.fstat(report.fileno()).st_mode):
            raise ValueError("Expected a regular report file")
        data = report.read(MAX_REPORT + 1)
    if len(data) > MAX_REPORT:
        raise ValueError("Report exceeds the 64 KiB limit")
    return data.decode("utf-8")


def guest_ref(value):
    for label in ("pid", "start_ticks"):
        if type(value.get(label)) is not int or not 0 < value[label] < 2**63:
            raise ValueError(f"Invalid guest {label}")
    return {key: value[key] for key in ("pid", "start_ticks")}


def read_guest(text):
    def one(pattern):
        values = re.findall(pattern, text, re.MULTILINE)
        return values[0] if len(values) == 1 else None

    if one(r"^DROIDPC_GUEST_IDENTITY_RECHECK=(matched)$") is None:
        raise ValueError("Expected a successful --native guest identity recheck")
    pid = one(r"^DROIDPC_GUEST_HOST_PID=([0-9]{1,10})$")
    ticks = one(r"^DROIDPC_GUEST_START_TICKS=([0-9]{1,19})$")
    if not pid or not ticks:
        raise ValueError("Expected one verified guest host PID and start time")
    ref = guest_ref({"pid": int(pid), "start_ticks": int(ticks)})
    return ref, {
        "active_apps": one(r"^waydroid\.active_apps=([A-Za-z0-9_.-]{1,92})$"),
        "open_windows": one(r"^waydroid\.open_windows=([0-9]{1,6})$"),
        "suspend": one(r"^persist\.waydroid\.suspend=(true|false|0|1)$"),
    }


def stat_fields(path):
    with path.open("rb") as source:
        row = source.read(4096)
    prefix, sep, tail = row.rpartition(b") ")
    fields = tail.split()
    if not sep or len(fields) < 20:
        raise ValueError("Invalid /proc stat")
    pid, sep, comm = prefix.partition(b" (")
    if not sep:
        raise ValueError("Invalid /proc stat command")
    return (int(pid), int(fields[1]), int(fields[19]), fields[0], comm)


def command_line(path):
    with path.open("rb") as source:
        return source.read(512).split(b"\0")


def verify_guest(proc, ref):
    path = proc / str(ref["pid"])
    try:
        pid, _, ticks, state, _ = stat_fields(path / "stat")
        if pid != ref["pid"] or ticks != ref["start_ticks"]:
            return "reused"
        if state in (b"Z", b"X", b"x"):
            return "gone"
        if command_line(path / "cmdline")[:2] != [
            b"/system/bin/init", b"second_stage",
        ]:
            return "unknown"
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ESRCH):
            # Signal zero delivers no signal. It distinguishes an exited PID
            # from procfs hiding a still-running process (e.g. hidepid=2).
            try:
                os.kill(ref["pid"], 0)
            except ProcessLookupError:
                return "gone"
            except OSError:
                pass
        return "unknown"
    except ValueError:
        return "unknown"
    return "verified"


def process_snapshot(proc, ref):
    current = verify_guest(proc, ref)
    result = {
        "guest": current, "system_server": None, "composer": None,
        "scan": "unavailable",
    }
    if current != "verified":
        return result

    children = {}
    deadline = time.monotonic() + LIMIT_SECONDS
    partial = False
    try:
        with os.scandir(proc) as entries:
            for i, entry in enumerate(entries):
                if i >= LIMIT_PROCESSES or time.monotonic() >= deadline:
                    result["scan"] = "bounded"
                    return result
                if not entry.name.isascii() or not entry.name.isdecimal():
                    continue
                try:
                    info = stat_fields(proc / entry.name / "stat")
                except PermissionError:
                    partial = True
                    continue
                except (OSError, ValueError):
                    continue
                pid, parent, ticks, state, name = info
                if pid == int(entry.name) and state not in (b"Z", b"X", b"x"):
                    children.setdefault(parent, []).append((pid, ticks, name))
    except OSError:
        return result

    found = {"system_server": [], "composer": []}
    todo = [(ref["pid"], ref["start_ticks"])]
    seen = {ref["pid"]}
    while todo:
        if time.monotonic() >= deadline:
            result["scan"] = "bounded"
            return result
        parent, born = todo.pop()
        for pid, ticks, name in children.get(parent, []):
            if pid in seen or ticks < born:
                continue
            seen.add(pid)
            todo.append((pid, ticks))
            candidate = proc / str(pid)
            if name == b"system_server":
                role = "system_server"
            else:
                # The full command, not a truncated kernproc comm, identifies
                # the pinned Waydroid service. Read only guest descendants.
                try:
                    command = command_line(candidate / "cmdline")[0]
                except PermissionError:
                    partial = True
                    continue
                except OSError:
                    continue
                if command != COMPOSER:
                    continue
                role = "composer"
            try:
                if stat_fields(candidate / "stat")[:3] != (pid, parent, ticks):
                    continue
            except (OSError, ValueError):
                continue
            found[role].append({"pid": pid, "start_ticks": ticks})

    result["guest"] = verify_guest(proc, ref)
    if result["guest"] == "verified":
        result["scan"] = "partial" if partial else "complete"
        for role in found:
            if len(found[role]) == 1:
                result[role] = found[role][0]
    return result


def read_boot_id(proc):
    try:
        value = (proc / "sys/kernel/random/boot_id").read_text().strip()
        return value if re.fullmatch(r"[0-9a-f-]{36}", value) else None
    except OSError:
        return None


def load_snapshot(path):
    data = json.loads(read_report(path))
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != SCHEMA:
        raise ValueError("Expected a native lifecycle snapshot")
    if data.get("phase") not in PHASES:
        raise ValueError("Invalid lifecycle phase")
    boot_id = data.get("boot_id")
    if boot_id is not None and not (
        isinstance(boot_id, str) and re.fullmatch(r"[0-9a-f-]{36}", boot_id)
    ):
        raise ValueError("Invalid host boot identity")
    guest_ref(data["guest_ref"])
    checks = data["processes"]
    if checks.get("guest") not in ("verified", "gone", "reused", "unknown", "unverified"):
        raise ValueError("Invalid guest process status")
    for role in ("system_server", "composer"):
        if checks[role] is not None:
            guest_ref(checks[role])
    desktop = data["desktop"]
    if any(desktop[name] not in WINDOWS for name in ("settings", "jelly")) or desktop["focus"] not in FOCUS:
        raise ValueError("Invalid window or focus observation")
    for name, pattern in (
        ("active_apps", r"[A-Za-z0-9_.-]{1,92}"),
        ("open_windows", r"[0-9]{1,6}"),
        ("suspend", r"true|false|0|1"),
    ):
        value = data["guest_properties"].get(name)
        if value is not None and not (isinstance(value, str) and re.fullmatch(pattern, value)):
            raise ValueError(f"Invalid property: {name}")
    return data


def compare(before, after):
    same_boot = before.get("boot_id") and before["boot_id"] == after.get("boot_id")
    was_alive = before["processes"]["guest"] == "verified"
    now_alive = after["processes"]["guest"] == "verified"
    if not same_boot or not was_alive:
        status = "unverified"
    elif before["guest_ref"] != after["guest_ref"]:
        status = "different-guest"
    elif now_alive:
        status = "same-guest"
    else:
        status = after["processes"]["guest"]
    print(f"Guest: {status}")
    for role in ("system_server", "composer"):
        first = before["processes"][role]
        second = after["processes"][role]
        change = "not established"
        if status == "same-guest" and first and second:
            change = "same process" if first == second else "different process"
        print(f"{role}: {change}")
    for app in ("settings", "jelly", "focus"):
        print(f"{app}: {before['desktop'][app]} -> {after['desktop'][app]}")
    for key in ("active_apps", "open_windows", "suspend"):
        first = before["guest_properties"].get(key) or "unverified"
        second = after["guest_properties"].get(key) or "unverified"
        print(f"{key}: {first} -> {second}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snap = commands.add_parser("snapshot")
    source = snap.add_mutually_exclusive_group(required=True)
    source.add_argument("--guest-report", type=Path)
    source.add_argument("--from-snapshot", type=Path)
    snap.add_argument("--phase", choices=PHASES, required=True)
    for app in ("settings", "jelly"):
        snap.add_argument(f"--{app}", choices=WINDOWS, default="unknown")
    snap.add_argument("--focus", choices=FOCUS, default="unknown")
    diff = commands.add_parser("compare")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "compare":
            compare(load_snapshot(args.before), load_snapshot(args.after))
            return 0
        proc = Path("/proc")
        boot_id = read_boot_id(proc)
        other_boot = False
        if args.guest_report:
            ref, properties = read_guest(read_report(args.guest_report))
        else:
            previous = load_snapshot(args.from_snapshot)
            ref = guest_ref(previous["guest_ref"])
            properties = {}
            other_boot = previous.get("boot_id") not in (None, boot_id)
        if other_boot:
            processes = {
                "guest": "unverified", "system_server": None, "composer": None,
                "scan": "different host boot",
            }
        else:
            processes = process_snapshot(proc, ref)
        print(json.dumps({
            "schema": SCHEMA,
            "phase": args.phase,
            "boot_id": boot_id,
            "guest_ref": ref,
            "processes": processes,
            "guest_properties": properties,
            "desktop": {app: getattr(args, app)
                        for app in ("settings", "jelly", "focus")},
        }, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(2, f"Unable to read native lifecycle evidence: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
