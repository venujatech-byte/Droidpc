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
    waydroid.active_apps waydroid.open_windows persist.waydroid.suspend \
    ro.hardware.gralloc init.svc.vendor.hwcomposer-2-1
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

printf '\n--- Wayland input endpoints (guest only) ---\n'
# Inspect metadata only: never open a FIFO or consume another app's events.
native_input_path() (
    path=$1
    kind=$2
    expected=$3
    alternate=${4:-$expected}
    if [ -L "$path" ]; then
        printf '%s [unexpected symlink]\n' "$path"
        exit 1
    fi
    if ! info=$(LC_ALL=C stat -c '%a:%u:%g' "$path" 2>&1); then
        case "$info" in
            *'No such file or directory'*) reason=missing ;;
            *'Permission denied'*|*'Operation not permitted'*) reason=inaccessible ;;
            *) reason='metadata unavailable' ;;
        esac
        printf '%s [%s]\n' "$path" "$reason"
        exit 1
    fi
    case "$kind" in
        directory) [ -d "$path" ] ;;
        FIFO) [ -p "$path" ] ;;
    esac || {
        printf '%s [wrong type, expected %s]\n' "$path" "$kind"
        exit 1
    }
    if [ "$info" != "$expected" ] && [ "$info" != "$alternate" ]; then
        if [ "$expected" != "$alternate" ]; then
            expected="$expected or $alternate"
        fi
        printf '%s [%s; unexpected mode:uid:gid=%s, expected %s]\n' \
            "$path" "$kind" "$info" "$expected"
        exit 1
    fi
    printf '%s [%s; mode:uid:gid=%s]\n' "$path" "$kind" "$info"
)

native_input_dir=/dev/input
# HWC attempts to chown each FIFO to system:system. An unprivileged
# non-system host UID cannot change the owner, but inherits group system.
native_input_uid=$(getprop waydroid.host.uid 2>/dev/null) || native_input_uid=
case "$native_input_uid" in
    ''|0|*[!0-9]*) native_input_uid=1000 ;;
esac
desktop_input_fifos=0
if native_input_path "$native_input_dir" directory 2770:0:1000; then
    for type in pointer keyboard touch tablet; do
        if native_input_path "$native_input_dir/wl_${type}_events" FIFO \
            660:1000:1000 "660:$native_input_uid:1000"; then
            case "$type" in
                pointer|keyboard) desktop_input_fifos=$((desktop_input_fifos + 1)) ;;
            esac
        fi
    done
else
    echo 'Wayland FIFO checks skipped: guest input directory is not as expected.'
fi
echo 'Touch and tablet FIFOs depend on compositor/device support.'

printf '\n--- Android EventHub Wayland registrations ---\n'
input_dump_status=0
input_dump=$(dumpsys -t 5 input 2>&1) || input_dump_status=$?
registered=
if [ "$input_dump_status" -ne 0 ] || printf '%s\n' "$input_dump" |
    grep -Eq "^[[:space:]]*(Permission Denial|Can't find service|DUMP TIMEOUT)"
then
    printf 'EventHub registration unavailable (dumpsys exit %s).\n' "$input_dump_status"
else
    # Exact EventHub endpoint rows only: never print InputDispatcher queues.
    registered=$(printf '%s\n' "$input_dump" | awk '
        /^[[:space:]]*Event Hub State:[[:space:]]*$/ { hub = 1; next }
        /^[^[:space:]]/ { hub = 0 }
        hub && $1 == "Path:" && NF == 2 &&
            $2 ~ /^\/dev\/input\/wl_(pointer|keyboard|touch|tablet)_events$/ {
            type = $2
            sub(/^\/dev\/input\/wl_/, "", type)
            sub(/_events$/, "", type)
            if (!seen[type]++) print type
        }
    ')
    if [ -n "$registered" ]; then
        printf '%s\n' "$registered" | while IFS= read -r type; do
            printf 'EventHub registered: %s\n' "$type"
        done
    else
        echo 'No matching Wayland EventHub registrations observed.'
    fi
fi
if [ "$desktop_input_fifos" -eq 2 ] &&
    printf '%s\n' "$registered" | grep -qx pointer &&
    printf '%s\n' "$registered" | grep -qx keyboard
then
    echo 'DROIDPC_NATIVE_INPUT_PREREQUISITES=observed'
else
    echo 'DROIDPC_NATIVE_INPUT_PREREQUISITES=not-observed'
fi
echo 'These are transport clues; focus and event delivery are not verified.'

printf '\n--- Recent Wayland input transport errors ---\n'
show_matching 'Failed to (open pipe to|write event for) InputFlinger:|could not open /dev/input/wl_(pointer|keyboard|touch|tablet)_events' \
    logcat -d -t 200 -v brief -s hwcomposer EventHub '*:S'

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
