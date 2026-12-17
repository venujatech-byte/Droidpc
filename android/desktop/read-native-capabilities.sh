#!/system/bin/sh
# Run inside the existing Android guest. These probes don't change its state.

if ! sdk=$(getprop ro.build.version.sdk 2>/dev/null) || [ -z "$sdk" ]; then
    echo 'Run this inside an already running Android guest.' >&2
    exit 2
fi

printf 'Android SDK: %s\n' "$sdk"
printf 'Capability clues only; this does not test native windows.\n'

# Report failed commands separately from successful probes with no matches.
show_matching() {
    pattern=$1
    shift
    status=0
    output=$("$@" 2>&1) || status=$?
    if [ "$status" -ne 0 ]; then
        printf '[%s: probe failed (exit %s); matches may be partial]\n' \
            "$1" "$status"
    fi
    if ! printf '%s\n' "$output" | grep -E "$pattern" \
        && [ "$status" -eq 0 ]; then
        printf '[%s: no matching output]\n' "$1"
    fi
}

printf '\n--- Guest properties ---\n'
for property in sys.boot_completed persist.waydroid.multi_windows \
    waydroid.active_apps ro.hardware.gralloc init.svc.vendor.hwcomposer-2-1
do
    if value=$(getprop "$property"); then
        printf '%s=%s\n' "$property" "${value:-[unset]}"
    else
        printf '%s=[unavailable]\n' "$property"
    fi
done

printf '\n--- Android feature declarations ---\n'
features='hardware\.type\.pc|software\.freeform_window_management'
show_matching "^feature:android\.($features)$" pm list features

printf '\n--- Guest Binder services ---\n'
show_matching '[[:space:]](activity_task|waydroidplatform):' service list
show_matching 'vendor\.waydroid\.(task|window)@|graphics\.composer@' \
    lshal list --types=binderized -i -S

printf '\n--- Wayland input endpoints (paths and modes) ---\n'
for type in pointer keyboard touch tablet; do
    endpoint=/dev/input/wl_${type}_events
    if ! ls -ld "$endpoint" 2>/dev/null; then
        printf '%s [missing or inaccessible]\n' "$endpoint"
    fi
done

printf '\n--- Settings/Jelly guest tasks (not host windows) ---\n'
apps='com\.android\.settings|org\.lineageos\.jelly'
errors="DUMP TIMEOUT|Permission Denial|Can't find service"
show_matching "(Task|ActivityRecord)\\{[^}]*[ :=]($apps)([ /}]|$)|$errors" \
    dumpsys -t 5 activity activities
