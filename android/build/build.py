#!/usr/bin/env python3
"""Capture, replay, and build a DroidPC Android 13 source lock (Linux x86-64)."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urljoin
from urllib.request import urlopen
import xml.etree.ElementTree as ET

LINEAGE_URL = "https://github.com/LineageOS/android.git"
LINEAGE_REF = "refs/heads/lineage-20.0"
WAYDROID_URL = "https://github.com/waydroid/android_vendor_waydroid.git"
WAYDROID_REF = "refs/heads/lineage-20"
REPO_URL = "https://gerrit.googlesource.com/git-repo"
TARGET = "lineage_waydroid_x86_64-userdebug"
ANDROID_KIT = Path(__file__).resolve().parents[1]
CUSTOMIZER = ANDROID_KIT / "customize" / "apply.py"
VERIFIER = ANDROID_KIT / "verify" / "verify_image_pair.py"
LOCK = "source-lock.json"
MANIFEST = "manifest.xml"
CAPTURE_STATE = "droidpc-capture.json"
FRAGMENTS = {
    "00-remotes.xml": "remote",
    "01-removes.xml": "remove-project",
    "02-waydroid.xml": "project",
}
EXT_MAGIC = b"\x53\xef"
SPARSE_MAGIC = b"\x3a\xff\x26\xed"


class BuildError(Exception):
    pass


def run(tree, *cmd, capture=False, env=None):
    return subprocess.run(
        cmd, cwd=tree, check=True, env=env,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def git(tree, *args):
    return run(tree, "git", *args, capture=True)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def commit_id(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{40}", value)


def sha256_id(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)


def remote_ref(tree, url, ref):
    rows = git(tree, "ls-remote", "--exit-code", url, ref).decode().splitlines()
    if len(rows) != 1:
        raise BuildError(f"Expected exactly one result for {url} {ref}")
    parts = rows[0].split()
    if len(parts) != 2 or parts[1] != ref or not commit_id(parts[0]):
        raise BuildError(f"Not a Git commit for {url} {ref}")
    return parts[0]


def head(tree):
    return git(tree, "rev-parse", "HEAD").decode().strip()


def check_path(path):
    if any(character.isspace() for character in str(path)):
        raise BuildError(f"Use paths without whitespace: {path}")
    return path


def check_separate(*paths):
    for i, left in enumerate(paths):
        for right in paths[i + 1:]:
            if left == right or left in right.parents or right in left.parents:
                raise BuildError(f"Use separate, non-nested locations: {left}, {right}")


def new_tree(tree):
    tree.mkdir(parents=True, exist_ok=True)
    if any(tree.iterdir()):
        raise BuildError(f"Source directory must be empty: {tree}")


def fragment_checksums(tree):
    directory = tree / ".repo/local_manifests"
    if {path.name for path in directory.iterdir()} != FRAGMENTS.keys():
        raise BuildError("Local Repo manifest list changed since capture started")
    return {name: file_sha(directory / name) for name in FRAGMENTS}


def install_fragments(tree, waydroid_commit):
    dest = tree / ".repo/local_manifests"
    dest.mkdir(exist_ok=True)
    if any(dest.iterdir()):
        raise BuildError("Unexpected preexisting local Repo manifests")
    prefix = (
        "https://raw.githubusercontent.com/waydroid/android_vendor_waydroid/"
        f"{waydroid_commit}/manifest_scripts/manifests-33"
    )
    vendor_found = False
    for name, tag in FRAGMENTS.items():
        url = f"{prefix}/{name}"
        with urlopen(url, timeout=60) as response:
            if response.url != url:
                raise BuildError(f"Unexpected redirect for {url}")
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise BuildError(f"Unexpectedly large manifest fragment: {name}")
        root = ET.fromstring(data)
        if root.tag != "manifest" or any(item.tag != tag for item in root):
            raise BuildError(f"Unexpected Waydroid SDK 33 manifest fragment: {name}")
        for item in root:
            if tag == "remove-project":
                # Some upstream projects may already be absent from this base.
                item.set("optional", "true")
            if tag == "project" and item.get("path") == "vendor/extra":
                if item.get("name", "").lower() != "waydroid/android_vendor_waydroid":
                    raise BuildError("Unexpected Waydroid vendor project")
                item.set("revision", waydroid_commit)
                item.set("upstream", WAYDROID_REF)
                vendor_found = True
        ET.ElementTree(root).write(dest / name, encoding="utf-8", xml_declaration=True)
    if not vendor_found:
        raise BuildError("Waydroid SDK 33 manifest is missing vendor/extra")


def source_sync(tree, jobs):
    run(tree, "repo", "sync", "--detach", "--no-manifest-update",
        "--no-use-superproject", "--fail-fast", f"-j{jobs}")


def manifest_projects(root):
    if root.tag != "manifest" or root.findall("./project/project"):
        raise BuildError("Unsupported locked Repo manifest layout")
    remotes = {item.get("name"): item.get("fetch") for item in root.findall("remote")}
    default = root.find("default")
    default_remote = default.get("remote") if default is not None else None
    result = {}
    for project in root.findall("project"):
        name = project.get("name")
        path = project.get("path", name)
        revision = project.get("revision")
        remote = remotes.get(project.get("remote", default_remote))
        if not path or not name or not commit_id(revision) or not remote:
            raise BuildError(f"Unpinned or malformed project: {path}")
        rel = PurePosixPath(path)
        if rel.is_absolute() or not rel.parts or str(rel) != path or {"..", ".repo"} & set(rel.parts):
            raise BuildError(f"Project path is not a safe relative path: {path}")
        if path in result:
            raise BuildError(f"Duplicate project path: {path}")
        result[path] = (name, remote, revision)
    if not {"build/make", "device/waydroid/waydroid", "vendor/extra"} <= result.keys():
        raise BuildError("Locked manifest lacks required LineageOS/Waydroid projects")
    return result


def dump_manifest(tree):
    root = ET.fromstring(run(tree, "repo", "manifest", "-r", capture=True))
    for remote in root.findall("remote"):
        # Lineage's normal GitHub remote uses fetch="..". Resolve before
        # replaying through a local manifest Git repository.
        remote.set("fetch", urljoin(LINEAGE_URL, remote.attrib["fetch"]))
    for superproject in root.findall("superproject"):
        root.remove(superproject)
    manifest_projects(root)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def read_lock(lock, accepted):
    meta = (lock / LOCK).read_bytes()
    if not sha256_id(accepted) or accepted != sha(meta):
        raise BuildError("Review source-lock.json and supply its SHA-256 with --accept-lock-sha256")
    manifest = (lock / MANIFEST).read_bytes()
    value = json.loads(meta)
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("architecture") != "x86_64" or value.get("target") != TARGET
            or value.get("manifest_sha256") != sha(manifest)
            or not all(commit_id(value.get(key)) for key in
                       ("lineage_manifest_commit", "waydroid_vendor_commit", "repo_commit"))):
        raise BuildError("Invalid lock metadata or manifest checksum")
    projects = manifest_projects(ET.fromstring(manifest))
    if projects["vendor/extra"][2] != value["waydroid_vendor_commit"]:
        raise BuildError("Waydroid vendor commit in lock and manifest disagrees")
    return value, manifest, projects


def check_synced(tree, expected, data):
    if head(tree / ".repo/repo") != data["repo_commit"]:
        raise BuildError("Repo tool commit differs from the reviewed lock; use replay")
    current = manifest_projects(ET.fromstring(dump_manifest(tree)))
    if expected != current:
        raise BuildError("Current project sources differ from the lock; use replay")
    return current


def capture_sources(args, tree, lock):
    if lock.exists():
        raise BuildError(f"Lock directory already exists: {lock}")
    marker = tree / ".repo" / CAPTURE_STATE
    if args.resume:
        if not marker.is_file():
            raise BuildError("Capture did not reach the resumable sync stage; use a new empty tree")
        state = json.loads(marker.read_bytes())
        lineage, waydroid = state["lineage"], state["waydroid"]
        if head(tree / ".repo/manifests") != lineage or fragment_checksums(tree) != state["fragments"]:
            raise BuildError("Manifest or local fragments changed since capture started")
    else:
        new_tree(tree)
        lineage = remote_ref(tree, LINEAGE_URL, LINEAGE_REF)
        waydroid = remote_ref(tree, WAYDROID_URL, WAYDROID_REF)
        run(tree, "repo", "init", "-u", LINEAGE_URL, "-b", lineage,
            "--manifest-upstream-branch", LINEAGE_REF, "--git-lfs", "--no-clone-bundle",
            "--repo-url", REPO_URL)
        install_fragments(tree, waydroid)
        marker.write_bytes(json_bytes({"lineage": lineage, "waydroid": waydroid,
                                       "fragments": fragment_checksums(tree)}))
    source_sync(tree, args.jobs)
    if head(tree / ".repo/manifests") != lineage:
        raise BuildError("Lineage manifest HEAD changed while capturing sources")
    manifest = dump_manifest(tree)
    projects = manifest_projects(ET.fromstring(manifest))
    if projects["vendor/extra"][2] != waydroid:
        raise BuildError("Waydroid vendor HEAD changed while capturing sources")
    sdk_file = tree / "build/make/core/version_defaults.mk"
    if not re.search(r"^\s*PLATFORM_SDK_VERSION\s*:=\s*33\s*$",
                     sdk_file.read_text(), flags=re.MULTILINE):
        raise BuildError("Expected an Android 13 / SDK 33 source tree")
    data = {
        "schema_version": 1,
        "architecture": "x86_64",
        "target": TARGET,
        "lineage_manifest_commit": lineage,
        "waydroid_vendor_commit": waydroid,
        "repo_commit": head(tree / ".repo/repo"),
        "manifest_sha256": sha(manifest),
    }
    meta = json_bytes(data)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".droidpc-lock-", dir=lock.parent) as temp:
        staging = Path(temp) / "lock"
        staging.mkdir()
        (staging / MANIFEST).write_bytes(manifest)
        (staging / LOCK).write_bytes(meta)
        if lock.exists():
            raise BuildError(f"Lock directory already exists: {lock}")
        staging.rename(lock)
    print(f"Source lock SHA-256: {sha(meta)}")
    print(f"Review {lock} and {tree / 'vendor/extra/waydroid-patches'} before building.")


def replay_sources(args, tree, lock):
    data, manifest, expected = read_lock(lock, args.accept_lock_sha256)
    new_tree(tree)
    # Repo expects its manifest to come from Git. This small local checkout
    # contains only the reviewed XML. It is not a commit in DroidPC's repo.
    local = tree / ".droidpc-locked-manifest"
    local.mkdir()
    run(local, "git", "init", "-q", "-b", "locked")
    (local / "default.xml").write_bytes(manifest)
    run(local, "git", "add", "default.xml")
    run(local, "git", "-c", "user.name=DroidPC build", "-c",
        "user.email=build@droidpc.invalid", "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=/dev/null",
        "commit", "-q", "-m", "Load reviewed Android source lock")
    run(tree, "repo", "init", "-u", local.as_uri(), "-b", "locked",
        "--git-lfs", "--no-clone-bundle", "--repo-url", REPO_URL,
        "--repo-rev", data["repo_commit"])
    source_sync(tree, args.jobs)
    check_synced(tree, expected, data)


def worktree_fingerprint(tree, projects, *, clean):
    digest = hashlib.sha256(json_bytes(projects))
    for name in sorted(projects):
        project = tree / name
        # Avoid user-configured external diff programs and fsmonitor hooks.
        status = git(project, "-c", "core.fsmonitor=false",
                     "status", "--porcelain=v1", "-z", "--untracked-files=normal")
        if not status:
            continue
        if clean or any(row.startswith(b"?? ") for row in status.split(b"\0")):
            raise BuildError(f"Unexpected source changes in {name}; use an isolated clean tree")
        changes = git(project, "diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--")
        digest.update(json_bytes([name, sha(status), sha(changes)]))
    return digest.hexdigest()


def build_env(tree):
    env = {key: os.environ[key] for key in ("HOME", "PATH", "USER", "LOGNAME", "TERM")
           if key in os.environ}
    env.update(
        LC_ALL="C.UTF-8",
        TERM=env.get("TERM", "dumb"),
        OUT_DIR=str(tree / "out"),
        TARGET_USE_MESA="true",
        LINEAGE_BUILDTYPE="VANILLA",
        GIT_COMMITTER_NAME="DroidPC build",
        GIT_COMMITTER_EMAIL="build@droidpc.invalid",
        GIT_CONFIG_COUNT="2",
        GIT_CONFIG_KEY_0="core.hooksPath",
        GIT_CONFIG_VALUE_0="/dev/null",
        GIT_CONFIG_KEY_1="commit.gpgsign",
        GIT_CONFIG_VALUE_1="false",
    )
    return env


def shell(tree, command, *args):
    run(tree, "bash", "--noprofile", "--norc", "-c", command, "droidpc-build",
        *args, env=build_env(tree))


def raw_ext4(path):
    if path.is_symlink() or not path.is_file():
        raise BuildError(f"Expected a regular image: {path}")
    with path.open("rb") as stream:
        if stream.read(4) == SPARSE_MAGIC:
            raise BuildError(f"Android sparse image cannot be installed directly: {path}")
        stream.seek(1080)
        if stream.read(2) != EXT_MAGIC:
            raise BuildError(f"Expected a raw ext-family filesystem: {path}")


def package(tree, product, output, release, accepted, record):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".droidpc-package-", dir=output.parent) as temp:
        staging = Path(temp) / "images"
        staging.mkdir()
        images = {}
        sums = []
        for kind in ("system", "vendor"):
            name = f"{kind}.img"
            image = product / name
            raw_ext4(image)
            run(tree, "cp", "--sparse=always", "--reflink=auto", "--",
                str(image), str(staging / name))
            size = (staging / name).stat().st_size
            digest = file_sha(staging / name)
            images[kind] = {"sha256": digest, "size": size}
            sums.append(f"{digest}  {name}\n")
        (staging / "SHA256SUMS").write_text("".join(sums), encoding="ascii")
        (staging / "image-pair.json").write_bytes(json_bytes({
            "schema_version": 1, "architecture": "x86_64", "release": release,
            "source_lock_sha256": accepted, "images": images,
        }))
        (staging / "build-provenance.json").write_bytes(json_bytes(record))
        run(tree, sys.executable, str(VERIFIER), "--manifest", str(staging / "image-pair.json"),
            str(staging / "system.img"), str(staging / "vendor.img"))
        if output.exists():
            raise BuildError(f"Output directory already exists: {output}")
        staging.rename(output)


def build_images(args, tree, lock, output):
    accepted = args.accept_lock_sha256
    data, _, expected = read_lock(lock, accepted)
    if output.exists():
        raise BuildError(f"Output directory already exists: {output}")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", args.release):
        raise BuildError("Use a release ID of 1–64 letters, digits, dots, hyphens or underscores")
    for tool in (CUSTOMIZER, VERIFIER):
        if not tool.is_file():
            raise BuildError(f"Missing DroidPC build kit file: {tool}")
    envsetup = tree / "build/envsetup.sh"
    if (not envsetup.is_file()
            or envsetup.resolve() != (tree / "build/make/envsetup.sh").resolve()):
        raise BuildError("Unexpected build/envsetup.sh link in the source tree")
    if (tree / "out").is_symlink():
        raise BuildError("The build output directory must not be a symlink")
    if head(tree / ".repo/repo") != data["repo_commit"]:
        raise BuildError("Repo tool commit differs from the reviewed lock; use replay")
    stamp = tree / ".repo/droidpc-prepared.json"
    record = {"schema_version": 1, "source_lock_sha256": accepted,
              "customizer_sha256": file_sha(CUSTOMIZER), "target": TARGET}
    if args.resume:
        if not stamp.exists():
            raise BuildError("This source tree has not finished preparation")
        previous = json.loads(stamp.read_bytes())
        projects = manifest_projects(ET.fromstring(dump_manifest(tree)))
        record["prepared_source_sha256"] = worktree_fingerprint(tree, projects, clean=False)
        if record != previous:
            raise BuildError("Prepared sources or customizer changed; use a freshly replayed tree")
    else:
        if stamp.exists():
            raise BuildError("Sources already prepared. To compile again, use --resume")
        if (tree / "out").exists():
            raise BuildError("First build requires a source tree without prior build output")
        projects = check_synced(tree, expected, data)
        worktree_fingerprint(tree, projects, clean=True)
        shell(tree, "source build/envsetup.sh || exit; "
              "type apply-waydroid-patches >/dev/null || exit; apply-waydroid-patches")
        run(tree, sys.executable, str(CUSTOMIZER), "--android-root", str(tree))
        projects = manifest_projects(ET.fromstring(dump_manifest(tree)))
        record["prepared_source_sha256"] = worktree_fingerprint(tree, projects, clean=False)
        stamp.write_bytes(json_bytes(record))
    shell(tree, 'source build/envsetup.sh || exit; lunch "$1" || exit; make "-j$2" systemimage vendorimage',
          TARGET, str(args.jobs))
    product = tree / "out/target/product/waydroid_x86_64"
    for name in ("system.img", "vendor.img"):
        image = product / name
        if image.stat().st_mtime_ns < stamp.stat().st_mtime_ns:
            raise BuildError(f"Output predates verified source preparation: {image}")
    run(tree, sys.executable, str(CUSTOMIZER), "--verify-product-out", str(product))
    package(tree, product, output, args.release, accepted, {**record, "jobs": args.jobs})
    print(f"Created DroidPC development images in {output}")


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("capture", "sync upstream sources without executing their patch/build scripts"),
        ("replay", "sync a fresh tree from a reviewed source lock"),
        ("build", "apply reviewed sources/patches and compile a development image pair"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--tree", required=True, type=Path)
        command.add_argument("--lock", required=True, type=Path)
        command.add_argument("--jobs", type=positive_int, default=2 if name == "build" else 4)
        if name != "capture":
            command.add_argument("--accept-lock-sha256", required=True)
        if name in ("capture", "build"):
            command.add_argument("--resume", action="store_true",
                                 help="reuse the existing partially synced/prepared source tree")
        if name == "build":
            command.add_argument("--output", required=True, type=Path)
            command.add_argument("--release", required=True)
    args = parser.parse_args()
    try:
        if platform.system() != "Linux" or platform.machine() != "x86_64" or os.getuid() == 0:
            raise BuildError("Run without sudo on an x86-64 Linux build machine")
        for tool in ("git", "repo", "bash", "cp"):
            if not shutil.which(tool):
                raise BuildError(f"Required command not found: {tool}")
        tree, lock = (check_path(p.expanduser().resolve()) for p in (args.tree, args.lock))
        if args.command == "build":
            output = args.output.expanduser().resolve()
            check_separate(tree, lock, output, CUSTOMIZER.parents[2])
            build_images(args, tree, lock, output)
        else:
            check_separate(tree, lock, CUSTOMIZER.parents[2])
            if args.command == "capture":
                if not args.resume:
                    help_text = run(Path.cwd(), "repo", "help", "init", capture=True)
                    if not all(flag in help_text for flag in (b"--manifest-upstream-branch", b"--git-lfs")):
                        raise BuildError("This Repo launcher is too old; install current Repo from source.android.com")
                capture_sources(args, tree, lock)
            else:
                replay_sources(args, tree, lock)
    except (BuildError, OSError, ET.ParseError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"DroidPC build: {error}\n")


if __name__ == "__main__":
    main()
