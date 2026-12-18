#!/bin/sh
set -eu

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

if [ "$(id -u)" != 0 ] || [ -z "${SUDO_USER:-}" ]; then
    fail "Run through sudo from the repository root"
fi

if [ "${DROIDPC_NATIVE_DETACHED:-0}" = 1 ] &&
    command -v selinuxenabled >/dev/null 2>&1 && selinuxenabled; then
    context=$(id -Z) || fail "Could not read the detached probe's SELinux context"
    case "$context" in
        *:unconfined_r:unconfined_t:*) ;;
        *) fail "Detached probe cannot use this SELinux context ($context); try the supported foreground development shell." ;;
    esac
fi

directory_owner_mode() {
    [ -d "$1" ] && [ ! -L "$1" ] && stat -c '%u:%a' -- "$1"
}

run_base=/run
base_info=$(directory_owner_mode "$run_base") ||
    fail "Droidpc needs a real, root-owned $run_base directory"
base_mode=${base_info#*:}
case "$base_mode" in
    ''|*[!0-7]*) fail "Could not read permissions on $run_base" ;;
esac
if [ "${base_info%%:*}" != 0 ] || [ "$((0$base_mode & 022))" -ne 0 ]; then
    fail "Droidpc needs $run_base owned by root and not writable by others"
fi

lease_dir=$run_base/droidpc-probe
mkdir -m 700 -- "$lease_dir" 2>/dev/null || :
if [ "$(directory_owner_mode "$lease_dir")" != 0:700 ]; then
    fail "Droidpc needs $lease_dir to be a real root-owned directory (0700)"
fi

# Lock the directory inode, not a file in the checkout or a user path.
# Do not unlink or replace it on teardown: waiters may hold an open descriptor.
exec 9<"$lease_dir"
if flock -n -E 75 9; then
    :
else
    status=$?
    if [ "$status" -eq 75 ]; then
        echo "A Droidpc development launch already owns the host lease" >&2
    else
        echo "Could not acquire the Droidpc host lease" >&2
    fi
    exit "$status"
fi

root=$(pwd -P)
module=droidpc_probe
priority=400
tmp=
installed=0
probe_pid=
signal_status=0

cleanup_error() {
    error_status=$1
    shift
    printf '%s\n' "$*" >&2
    [ "$status" -ne 0 ] || status=$error_status
}

owned_module() (
    # Extract the same priority and compare the original high-level package.
    # If someone already changed it, do not remove what is now at that slot.
    trap '' HUP INT TERM
    cd "$tmp/installed" || exit 1
    semodule -X "$priority" --hll -E "$module" &&
        cmp -s -- "$module.pp" "$tmp/$module.pp"
)

cleanup() {
    status=$?
    trap - EXIT
    if [ "$installed" -eq 1 ]; then
        if owned_module; then
            (trap '' HUP INT TERM; semodule -X "$priority" -r "$module") ||
                cleanup_error "$?" \
                    "Could not remove the Droidpc temporary SELinux policy"
        else
            cleanup_error "$?" \
                "Cannot confirm policy ownership; leaving $module in place"
        fi
    fi
    if [ -n "$tmp" ]; then
        rm -rf -- "$tmp" || cleanup_error "$?" \
            "Could not remove the Droidpc temporary policy directory: $tmp"
    fi
    [ "$signal_status" -eq 0 ] || status=$signal_status
    exit "$status"
}
trap cleanup EXIT

request_stop() {
    [ "$signal_status" -ne 0 ] || signal_status=$1
    if [ -n "$probe_pid" ]; then
        kill -TERM "$probe_pid" 2>/dev/null || :
    fi
}
trap 'request_stop 129' HUP
trap 'request_stop 130' INT
trap 'request_stop 143' TERM

stop_if_requested() {
    [ "$signal_status" -eq 0 ] || exit "$signal_status"
}

# Check all priorities, including disabled instances. Never overwrite one.
inventory=$(LC_ALL=C semodule --list-modules=full) ||
    fail "Could not list existing SELinux policy modules"
presence=$(printf '%s\n' "$inventory" |
    awk -v name="$module" '$2 == name { print $1 }') ||
    fail "Could not check for an existing Droidpc SELinux policy"
if [ -n "$presence" ]; then
    fail "A $module SELinux policy already exists; refusing to replace it"
fi
stop_if_requested

tmp=$(mktemp -d "$lease_dir/policy.XXXXXX")
mkdir -m 700 -- "$tmp/installed"
checkmodule -M -m -o "$tmp/$module.mod" "$root/scripts/droidpc-probe.te"
stop_if_requested
semodule_package -o "$tmp/$module.pp" -m "$tmp/$module.mod"
stop_if_requested
# A scope stop signals the whole cgroup, including this policy transaction.
# If it commits, let the wrapper record ownership before honoring the stop.
(trap '' HUP INT TERM; semodule -X "$priority" -i "$tmp/$module.pp")
installed=1
stop_if_requested

# Keep the lease in this wrapper. The guest and viewer must not inherit it.
# Save stdin because a non-interactive shell redirects asynchronous stdin.
exec 8<&0
DROIDPC_PROBE_SELINUX_DOMAIN=1 DROIDPC_PROBE_BPF_MEMLOCK=1 \
    "$root/scripts/probe-android-init.sh" <&8 8<&- 9<&- &
probe_pid=$!
exec 8<&-
if [ "$signal_status" -ne 0 ]; then
    kill -TERM "$probe_pid" 2>/dev/null || :
fi
probe_status=0
wait "$probe_pid" || probe_status=$?
if [ "$signal_status" -ne 0 ]; then
    # A trapped signal may interrupt wait without stopping the probe yet.
    # Finish waiting for the probe's own cleanup before removing the policy.
    trap '' HUP INT TERM
    wait "$probe_pid" 2>/dev/null || :
fi
probe_pid=
exit "$probe_status"
