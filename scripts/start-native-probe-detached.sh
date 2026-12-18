#!/bin/sh
set -eu

if [ "$(id -u)" != 0 ] || [ -z "${SUDO_USER:-}" ] ||
    [ "${DROIDPC_NATIVE_PROBE:-0}" != 1 ]; then
    echo "Start this only through Droidpc's detached native probe" >&2
    exit 1
fi
wrapper="$(pwd -P)/scripts/probe-android-init-selinux.sh"
if [ ! -x "$wrapper" ]; then
    echo "Run the native probe from the Droidpc repository root" >&2
    exit 1
fi
for helper in setsid systemd-cat; do
    command -v "$helper" >/dev/null || {
        echo "The detached probe requires $helper" >&2
        exit 1
    }
done

# systemd-run --scope keeps the sudo caller's execution context. setsid
# removes the terminal only for the worker, and systemd keeps its cgroup.
export DROIDPC_NATIVE_DETACHED=1
exec setsid --fork systemd-cat --identifier=droidpc-native-probe -- "$wrapper" \
    </dev/null >/dev/null 2>&1
