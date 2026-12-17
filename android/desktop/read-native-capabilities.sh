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
    if ! printf '%s\n' "$output" | grep -m 24 -E "$pattern" \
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

printf '\n--- Capture observations (guest only) ---\n'
for name in droidpc-screen droidpc-input; do
    if value=$(getprop "init.svc.$name" 2>/dev/null); then
        printf 'init.svc.%s=%s\n' "$name" "${value:-[unset]}"
    else
        printf 'init.svc.%s=[unavailable]\n' "$name"
    fi
done
for path in /tmp/droidpc-stream-screen.sh /tmp/droidpc-read-input.sh \
    /tmp/droidpc-disable-ime.sh /data/droidpc-screen.pipe /data/droidpc-input.pipe
do
    if [ -e "$path" ] || [ -L "$path" ]; then
        printf '%s [observed]\n' "$path"
    else
        printf '%s [not observed]\n' "$path"
    fi
done
for process in screenrecord screencap; do
    status=0
    matching=$(pidof "$process" 2>&1) || status=$?
    case "$matching" in
        ''|*[!0-9\ ]*) numeric_match=no ;;
        *) numeric_match=yes ;;
    esac
    if [ "$status" -eq 0 ] && [ "$numeric_match" = yes ]; then
        printf '%s process [observed]\n' "$process"
    elif [ "$status" -eq 1 ] && [ -z "$matching" ]; then
        printf '%s process [not observed in this snapshot]\n' "$process"
    else
        printf '%s process [probe unavailable: exit %s]\n' "$process" "$status"
    fi
done

report=/tmp/droidpc-run/droidpc-final-state
if [ -f "$report" ] && [ ! -L "$report" ] && [ ! -L /tmp/droidpc-run ] &&
    head -c 2097152 "$report" 2>/dev/null |
    grep -qx SCREEN_CAPTURE_SKIPPED_NATIVE_PROBE; then
    echo 'native capture-skip marker: observed'
else
    echo 'native capture-skip marker: not observed (check readiness)'
fi
echo 'Host viewer state and continuous capture absence are not verified here.'

printf '\n--- Settings/Jelly guest tasks (not host windows) ---\n'
apps='com\.android\.settings|org\.lineageos\.jelly'
errors="DUMP TIMEOUT|Permission Denial|Can't find service"
show_matching "(Task|ActivityRecord)\\{[^}]*[ :=]($apps)([ /}]|$)|$errors" \
    dumpsys -t 5 activity activities

printf '\n--- Settings/Jelly Android 13 leaf-task bounds ---\n'
# Android 13 ActivityManagerShellCommand.runStackList() shows RootTaskInfo.
# The child row uses getTaskBounds(childTaskId), distinct from display geometry.
{
    status=0
    cmd activity stack list 2>&1 || status=$?
    printf '\nDROIDPC_STACK_QUERY_EXIT=%s\n' "$status"
} | awk '
    BEGIN { status = -1; limit = 16 }
    /^DROIDPC_STACK_QUERY_EXIT=[0-9]+$/ {
        sub(/^DROIDPC_STACK_QUERY_EXIT=/, "")
        status = $0 + 0
        next
    }
    /[Pp]ermission [Dd]eni(al|ed)|SecurityException|[Aa]ccess denied|DUMP TIMEOUT/ {
        denied = 1
        next
    }
    $1 == "RootTask" {
        display = ""
        if ($2 ~ /^id=[0-9]+$/ && $4 ~ /^displayId=[0-9]+$/ &&
            length($4) <= 20) {
            display = $4
            roots++
        }
        next
    }
    display != "" && $1 ~ /^taskId=[0-9]+:$/ && length($1) <= 18 {
        package = $2
        sub(/\/.*/, "", package)
        if (package != "com.android.settings" && package != "org.lineageos.jelly")
            next
        if ($3 !~ /^bounds=\[-?[0-9]+,-?[0-9]+\]\[-?[0-9]+,-?[0-9]+\]$/ ||
            length($3) > 63 || $4 !~ /^userId=[0-9]+$/ || length($4) > 17) {
            malformed++
            next
        }
        matches++
        if (matches <= limit) {
            id = $1
            sub(/:$/, "", id)
            printf "package=%s %s %s %s %s\n", package, id, $3, $4, display
        }
    }
    END {
        if (status != 0 || denied)
            printf "[task bounds probe unavailable (exit %d); rows may be partial]\n", status
        else if (!roots)
            print "[no recognized Android 13 root-task rows; bounds unverified]"
        else if (!matches && !malformed)
            print "[no Settings/Jelly leaf-task rows observed]"
        if (malformed)
            print "[some Settings/Jelly rows lacked usable bounds or user IDs]"
        if (matches > limit)
            print "[task bounds output limited to 16 rows]"
    }'
