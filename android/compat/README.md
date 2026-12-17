# Choose APKs for the first DroidPC image test

Screen a local APK on the host before trying to install it. This does not
require a running guest, Android SDK, network access, or sudo. The tool reads
ZIP directory metadata in a regular file, not its member contents. It does
not extract or run anything. Use Python 3.9+ from the repository root:

    python3 android/compat/apk_abi.py path/to/app.apk
    python3 android/compat/apk_abi.py --json path/to/app.apk

The default assumes an x86_64-only guest for conservative screening. Add
x86 only after checking the **running guest's** CPU ABI list
(Android property ro.product.cpu.abilist) and confirming 32-bit execution
on that build. The host CPU does not establish either.

    python3 android/compat/apk_abi.py --guest-abis x86_64,x86 path/to/app.apk

| Report | Exit | How to use it |
| --- | --- | --- |
| abi_candidate | 0 | At least one lib/<ABI>/lib*.so path matches. Try a trusted APK on the test guest. |
| no_standard_native_libraries | 0 | No standard library paths were found in this file. It might be a useful candidate, but this is not proof that it is architecture-independent. |
| no_matching_abi | 1 | Standard library paths were found, but none for the selected ABIs. Pick a compatible build for the first test. |
| Unreadable input or usage error | 2 | Check stderr. No JSON report is emitted for errors. |

This is a filename screen, not Android's package manager. A matching path
does not validate the executable's architecture, APK signature, SDK
requirements, native dependencies, bytecode, split completeness, or contents.
The ZIP check does not read local member headers or verify payload CRCs.
Central-directory reads are limited to 8 MiB. Input can still be invalid even
if it passes this screen. Use trusted test packages only, and do not use it
as a security or authenticity check.

For a split install, inspect each relevant APK separately. A base APK can
show no library paths while an ABI split contains ARM-only code. This tool
does not inspect .aab/.apks bundles, select the required splits, detect code
hidden in assets, or know what an app downloads after launch. ARM translation
is outside this x86 baseline; a build needs separate compatibility and
redistribution checks before adding it.

## First native-window acceptance pass

Choose three trusted test apps: a simple app, a text-entry app, and a graphics
app with a matching native ABI. Record the APK version, guest image digest,
host compositor, GPU and driver with every run.

| Check | Pass evidence |
| --- | --- |
| Install and launch | On the custom image, the app installs and opens its own desktop window. Record any guest package-manager or runtime error. |
| Two tasks | Two apps open together with capture disabled. Move, overlap, resize and close either one; the other keeps its state. |
| Focus and text | Switch focus while typing or holding an input. Only the focused app receives input; releases, compose/IME and text do not leak or stick. |
| Graphics | Confirm app rendering with the target GPU/driver. Record resize, orientation, and any fullscreen-only behavior. |
| Game input (later) | First prove the unmodified game runs and permits the controls. Then verify opt-in input mapping and cancellation on blur, disconnect, or stop. |

Android ABI paths: https://developer.android.com/ndk/guides/abis

Offline checks (uses synthetic ZIPs, not real APKs):

    python3 -B -m unittest discover -s android/compat -p 'test_*.py' -v
