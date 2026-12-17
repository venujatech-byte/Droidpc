# DroidPC Android source lock

This is the development build for x86-64, based on LineageOS 20.0 / Android 13 and the Waydroid container device tree. It is not a reconstruction of a specific Waydroid OTA ZIP and is not a signed public release.

Use an isolated, unprivileged Linux checkout and a recent Google Repo launcher. The older Ubuntu 22.04 packaged launcher does not understand every required bootstrap option. See [build host setup](../../docs/DROIDPC_IMAGE_BUILD.md) for dependencies and the 16 GB memory caveat. Keep the source tree, lock directory, artifact output and DroidPC checkout in separate paths.

## Capture and review

```bash
python3 android/build/build.py capture \
  --tree "$HOME/droidpc-los20" --lock "$HOME/droidpc-los20-lock" --jobs 4
```

Capture resolves the Lineage manifest and Waydroid vendor tree to commits, reads Waydroid’s SDK 33 XML fragments at that vendor commit, and lets Repo sync the remaining upstream sources. It does not invoke Waydroid shell scripts or compile Android. If the full sync is interrupted, repeat the same command with `--resume` to reuse its recorded bootstrap inputs and downloaded objects. If capture stopped before writing its state, use a fresh empty source directory.

Save both `source-lock.json` and `manifest.xml`. The XML from `repo manifest -r` records every synced project commit and its source, with absolute remote URLs for replay. The JSON also records the manifest, Waydroid vendor and Repo tool identities. Keep the printed SHA-256 of the JSON. Before proceeding, review these files, the fetched `vendor/extra/waydroid-patches` directory and this build kit. Do not accept a hash provided by an untrusted lock publisher without independently verifying its source. A checksum is not a signature.

## Build

```bash
LOCK_SHA="<reviewed SHA-256 from capture>"
python3 android/build/build.py build \
  --tree "$HOME/droidpc-los20" --lock "$HOME/droidpc-los20-lock" \
  --accept-lock-sha256 "$LOCK_SHA" --output "$HOME/droidpc-images/dev1" \
  --release dev1 --jobs 2
```

The first build requires a clean synced tree. It checks project commits and worktree status, applies the reviewed Waydroid patch set, runs DroidPC customization and records the resulting source state. It then builds the VANILLA system and Mesa-enabled vendor images for the original compatible x86-64 target. Any source drift, conflict, or failed identity/payload verification stops the process.

If compilation is interrupted **after preparation** (for example, memory exhaustion), repeat the build with `--resume`, optionally with `--jobs 1`. The wrapper checks the prepared source and customization hashes before rebuilding. If preparation itself fails or sources changed, inspect the failure and replay the lock in a fresh tree. The wrapper does not erase or hard-reset an existing checkout.

The new output directory contains raw `system.img` and `vendor.img`, `SHA256SUMS`, `image-pair.json`, and `build-provenance.json`. The verifier checks the pair before it is published to that local directory. A checksum and the development smoke checks do not establish runtime compatibility, signing, licensing clearance or public-release readiness.

## Replay the locked source

```bash
python3 android/build/build.py replay \
  --tree "$HOME/droidpc-los20-replay" --lock "$HOME/droidpc-los20-lock" \
  --accept-lock-sha256 "$LOCK_SHA" --jobs 4
```

Replay uses the same locked project revisions, not current branch heads. A remote that no longer serves a historical Git or LFS object can still prevent replay; source locks do not mirror objects. Keep the working checkout or a source mirror if you need long-term rebuilds. These source pins do not promise byte-for-byte identical binaries because host tooling, build times, and signing also contribute to the output.

Offline recipe tests: `python3 -B -m unittest discover -s android/build -p 'test_build.py'`.
