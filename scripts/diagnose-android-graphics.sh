#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo 'Run: sudo ./scripts/diagnose-android-graphics.sh' >&2
    exit 1
fi

if [ "$#" -gt 1 ]; then
    echo 'Expected at most one diagnostic mode' >&2
    exit 2
fi
mode=${1:-graphics}
case "$mode" in
    graphics|--devices|--storage|--verify|--verify-preview|--verify-video|\
    --camera-access|--camera-errors|--camera-crash|--graphics-config|\
    --cgroup|--native) ;;
    *) echo "Unknown diagnostic mode: $mode" >&2; exit 2 ;;
esac
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
devices=0
[ "${1:-}" != --devices ] || devices=1
proc_root=/proc
found=
native_start=

native_guest_start() {
    marker=$1/root/tmp/droidpc-read-final-state.sh
    [ -f "$marker" ] && [ ! -L "$marker" ] || return 1
    # Do not join a non-root imitation of the development Android init.
    uid_pattern='^Uid:[[:space:]]+0[[:space:]]+0[[:space:]]+0[[:space:]]+0'
    if ! grep -Eq "$uid_pattern"'[[:space:]]*$' "$1/status" 2>/dev/null; then
        return 1
    fi
    line=$(cat "$1/stat" 2>/dev/null) || return 1
    # Strip PID and the parenthesized comm, which can contain spaces or ')'.
    fields=${line##*) }
    [ "$fields" != "$line" ] || return 1
    start=$(printf '%s\n' "$fields" | awk '{ print $20 }')
    case "$start" in
        ''|*[!0-9]*) return 1 ;;
    esac
    printf '%s\n' "$start"
}

for entry in "$proc_root"/[0-9]*/cmdline; do
    [ -r "$entry" ] || continue
    command=$(tr '\000' ' ' < "$entry" 2>/dev/null) || continue
    case "$command" in
        '/system/bin/init second_stage '*) ;;
        *) continue ;;
    esac
    process=${entry%/cmdline}
    # Identify our guest, without entering another Android runtime.
    [ -f "$process/root/tmp/droidpc-read-final-state.sh" ] || continue
    if [ "$mode" = --native ]; then
        candidate_start=$(native_guest_start "$process") || continue
        native_start=$candidate_start
    fi
    if [ -n "$found" ]; then
        echo 'Multiple Droidpc guests are running; close older sessions first.' >&2
        exit 1
    fi
    found=${process##*/}
done
if [ -z "$found" ]; then
    echo 'No running Droidpc guest found. Keep the session running and retry.' >&2
    exit 1
fi

printf 'DROIDPC_GUEST_HOST_PID=%s\n' "$found"
if [ "$mode" = --cgroup ]; then
    set -- nsenter --target "$found" --mount --pid --net --cgroup --root --wdns=/ --
else
    set -- nsenter --target "$found" --mount --pid --net --root --wdns=/ --
fi
if command -v selinuxenabled >/dev/null 2>&1 && selinuxenabled; then
    set -- runcon -t droidpc_probe_t -- "$@"
fi

if [ "$mode" = --native ]; then
    collector="$root/android/desktop/read-native-capabilities.sh"
    if [ ! -r "$collector" ]; then
        echo 'The repository native capability collector is unavailable' >&2
        exit 1
    fi
    if [ "$(native_guest_start "$proc_root/$found")" != "$native_start" ]; then
        echo 'Droidpc guest identity changed before diagnostics' >&2
        exit 1
    fi
    printf 'DROIDPC_GUEST_START_TICKS=%s\n' "$native_start"
    result=0
    timeout --signal=TERM --kill-after=2s 30s "$@" \
        /system/bin/sh -s < "$collector" || result=$?
    if [ "$(native_guest_start "$proc_root/$found")" != "$native_start" ]; then
        echo 'Droidpc guest identity changed; discard this diagnostic snapshot' >&2
        exit 1
    fi
    echo 'DROIDPC_GUEST_IDENTITY_RECHECK=matched'
    if [ "$result" -ne 0 ]; then
        echo "Native guest diagnostic failed or timed out (exit $result)" >&2
    fi
    exit "$result"
fi

if [ "$mode" = --cgroup ]; then
    echo '--- Host init cgroup ---'
    cat "/proc/$found/cgroup"
    host_cgroup=$(awk -F: '$1 == "0" { print $3; exit }' "/proc/$found/cgroup")
    if [ -n "$host_cgroup" ] && [ -d "/sys/fs/cgroup$host_cgroup" ]; then
        for file in cgroup.controllers cgroup.subtree_control cgroup.procs; do
            printf '%s=' "$file"
            cat "/sys/fs/cgroup$host_cgroup/$file" 2>/dev/null || true
        done
    fi
    echo '--- Guest cgroup view ---'
    timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
        echo "init=$(cat /proc/1/cgroup)"
        echo "mount=$(grep /sys/fs/cgroup /proc/1/mountinfo)"
        for group in /sys/fs/cgroup /sys/fs/cgroup/android-init; do
            [ -d "$group" ] || continue
            echo "GROUP=$group"
            for file in cgroup.controllers cgroup.subtree_control cgroup.procs; do
                printf "%s=" "$file"
                cat "$group/$file" 2>/dev/null || true
            done
        done
    '
    exit 0
fi

if [ "$mode" = --graphics-config ]; then
    timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
        echo "--- Loaded properties ---"
        getprop ro.hardware.gralloc
        getprop gralloc.gbm.device
        getprop gralloc.gbm.legacy
        echo "--- Generated build properties ---"
        grep -E "^(ro.hardware.(egl|gralloc)|gralloc.gbm.(device|legacy))=" /system/build.prop
        echo "--- Allocator services ---"
        getprop init.svc.vendor.gralloc-2-0
        getprop init.svc.vendor.graphics.allocator-4-0
    '
    exit 0
fi

if [ "$mode" = --camera-crash ]; then
    timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
        logcat -d -b crash -v threadtime | tail -160
        logcat -d -b events -v threadtime -s am_crash:I am_anr:I "*:S" | tail -15
    '
    exit 0
fi

if [ "$mode" = --camera-errors ]; then
    timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
        for pid in $(pidof android.hardware.camera.provider@2.7-external-service); do
            echo "--- Unfiltered camera provider log: $pid ---"
            logcat -d -b all -v threadtime --pid="$pid" | tail -100
        done
        for pid in $(pidof org.lineageos.aperture); do
            echo "--- Camera app log: $pid ---"
            logcat -d -b all -v threadtime --pid="$pid" | tail -80
        done
        echo "--- Latest app responsiveness failure ---"
        logcat -d -b events -v threadtime -s am_anr:I "*:S" | tail -8
        logcat -d -b all -v threadtime | grep -Ei "minigbm|Failed to lock|ExtCam|CamPrvdr|HandleImporter|[Mm]apper|[Gg]ralloc|Camera3-|CameraService|CameraProviderManager|v4l2|ashmem|FMQ|mmap|dma.?buf|dma.?heap|CCodec|Codec2|MediaRecorder|ACodec|OMX" | tail -120
    '
    exit 0
fi

if [ "$mode" = --camera-access ]; then
    timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
        ls -lnZ /dev/video* /dev/media* 2>/dev/null
        for pid in $(pidof android.hardware.camera.provider@2.7-external-service); do
            echo "CAMERA_PROVIDER_PID=$pid"
            grep -E "^(Name|Uid|Gid|Groups|CapEff|CapBnd):" /proc/$pid/status
            cat /proc/$pid/attr/current
        done
        echo "--- Camera device mount flags ---"
        grep -E " /dev/(video[0-9]+|media[0-9]+) " /proc/self/mountinfo
        id
        for node in /dev/video*; do
            if (exec 3<>"$node"); then echo "ROOT_OPEN_OK=$node"; fi
        done
    '
    exit 0
fi

if [ "$mode" = --verify ] || [ "$mode" = --verify-preview ] || [ "$mode" = --verify-video ]; then
    video=false
    preview=false
    marker=CAMERA_FRAME_OK
    if [ "$mode" = --verify-video ]; then video=true; marker=CAMERA_VIDEO_OK; fi
    if [ "$mode" = --verify-preview ]; then preview=true; marker=CAMERA_PREVIEW_OK; fi
    if [ ! -f "$root/target/droidpc-device-check.apk" ] || [ "$root/scripts/android/devicecheck/DeviceCheck.java" -nt "$root/target/droidpc-device-check.apk" ] || [ "$root/scripts/android/devicecheck/AndroidManifest.xml" -nt "$root/target/droidpc-device-check.apk" ]; then
        if [ -z "${SUDO_USER:-}" ]; then
            echo 'Build the device check as your desktop user: ./scripts/build-android-device-check.sh' >&2
            exit 1
        fi
        runuser -u "$SUDO_USER" -- "$root/scripts/build-android-device-check.sh"
    fi
    token=droidpc-check-$$-$(date +%s)
    report=$(mktemp /tmp/droidpc-device-check.XXXXXX)
    trap 'rm -f -- "$report"' EXIT
    timeout --signal=TERM --kill-after=2s 45s "$@" /system/bin/sh -c '
        [ "$(getprop sys.boot_completed)" = 1 ] || { echo "Android has not finished booting"; exit 1; }
        echo "GRALLOC_BACKEND=$(getprop ro.hardware.gralloc)"
        mkdir -p /data/local/tmp
        cat > /data/local/tmp/droidpc-device-check.apk
        pm install -r -g /data/local/tmp/droidpc-device-check.apk || exit 1
        rm -f /data/local/tmp/droidpc-device-check.apk
        am force-stop com.droidpc.devicecheck
        am force-stop org.lineageos.aperture
        am start -W -n com.droidpc.devicecheck/.DeviceCheck --es run "$1" --ez preview "$2" --ez video "$4" || exit 1
        count=0
        while [ "$count" -lt 28 ]; do
            logcat -d -v brief -s DroidpcDeviceCheck:I "*:S" | grep -F "$1" > /data/droidpc-device-check.log
            grep -q CHECK_COMPLETE /data/droidpc-device-check.log && break
            sleep 1
            count=$((count + 1))
        done
        cat /data/droidpc-device-check.log
        am force-stop com.droidpc.devicecheck
        grep -q CHECK_COMPLETE /data/droidpc-device-check.log && grep -q HTTPS_OK /data/droidpc-device-check.log && grep -q "$3" /data/droidpc-device-check.log
    ' sh "$token" "$preview" "$marker" "$video" < "$root/target/droidpc-device-check.apk" > "$report" 2>&1 && result=0 || result=$?
    cat "$report"
    if [ "$result" -ne 0 ]; then
        echo 'Device verification failed; collecting camera initialization errors.'
        timeout --kill-after=2s 5s "$@" /system/bin/sh -c '
            logcat -d -v threadtime -s "CamPrvdr@2.4-external:V" "CamPrvdr@2.7-external:V" "ExtCamDev@3.4:V" "ExtCamDev@3.5:V" "ExtCamDevSsn@3.4:V" "ExtCamDevSsn@3.5:V" "Camera3-Device:V" "CameraService:V" "CameraProviderManager:V" "*:S" | tail -80
            dumpsys media.camera | sed -n "1,55p"
            logcat -d -b crash -v threadtime | tail -85
        ' || true
    fi
    exit "$result"
fi

if [ "$mode" = --storage ]; then
    timeout --kill-after=2s 15s "$@" /system/bin/sh -c '
        echo "--- Storage properties ---"
        getprop | grep -Ei "vold|storage|fuse|media"
        echo "--- Storage services ---"
        for service in vold media_provider media.extractor; do echo "$service=$(getprop init.svc.$service)"; done
        echo "--- FUSE device ---"
        ls -lnZ /dev/fuse 2>&1
        grep " /dev/fuse " /proc/self/mountinfo || true
        echo "--- Storage mounts ---"
        grep -E "(/data |/storage|/mnt/user|/mnt/runtime|/mnt/pass_through|fuse)" /proc/1/mountinfo
        echo "--- Directories ---"
        ls -ldn /data /data/media /data/media/0 /storage /storage/emulated /storage/emulated/0 /mnt/user /mnt/runtime
        echo "--- Volume service ---"
        dumpsys mount
        echo "--- Storage errors ---"
        logcat -d -b all -v threadtime | grep -Ei "vold|FUSE|FuseDaemon|ExternalStorage|StorageManager|MediaProvider|permission denied|failed to mount|mount.*failed|fuse.*(error|fail)|emulated.*(error|fail)|prepare.*emulated|create.*fuse" | tail -100
    ' 2>&1 || true
    exit 0
fi

if [ "$devices" = 1 ]; then
    printf '\n--- Camera provider and network service state ---\n'
    timeout --signal=TERM --kill-after=2s 20s "$@" \
        /system/bin/sh -c '
            for service in netd vendor.camera-provider-2-7-ext cameraserver; do
                echo "$service=$(getprop init.svc.$service)"
            done
            ls -ln /dev/video* /dev/media* 2>/dev/null
            ip -brief address
            ip route
            echo "boot_completed=$(getprop sys.boot_completed)"
            ls -ld /sys/class/net /proc/sys/net /sys/fs/bpf
            service list | sed -n "1,12p"
            ping -c 1 -W 2 1.1.1.1
            ping -c 1 -W 2 example.com
            dumpsys connectivity | sed -n "/Active default network:/p; /Current Networks:/,+12p"
            wm size
            wm density
            dumpsys ethernet
        ' 2>&1 | head -100 || true
    printf '\n--- Camera and network errors ---\n'
    timeout --kill-after=2s 5s "$@" /system/bin/sh -c '
        logcat -d -b all -v threadtime |
            grep -Ei "CamPrvdr|ExtCam|CameraProviderManager|v4l2|camera.*(denied|fail|error|device|external)|external.*camera|libnetd_updatable_init|BpfHandler|XfrmController|EthernetTracker|IpClient|DhcpClient" |
            tail -70
    ' || true
    exit 0
fi
printf '\n--- Boot state ---\n'
timeout --kill-after=2s 10s "$@" /system/bin/sh -c '
    report=/tmp/droidpc-run/droidpc-final-state
    if [ -f "$report" ] && [ ! -L "$report" ]; then
        head -c 2097152 "$report"
    else
        echo "Current-run boot report unavailable"
    fi
    echo "--- Graphics startup messages (repeated service lookups excluded) ---"
    logcat -d -b all -v threadtime |
        grep -Ei " (SurfaceFlinger|hwcomposer|EGL-MAIN|MESA-LOADER|RenderEngine|HWC2|HWComposer)[[:space:]]*:|Fatal signal|Abort message" |
        tail -80
    echo "--- Init graphics messages ---"
    if [ -f /dev/kmsg ] && [ ! -L /dev/kmsg ]; then
        head -c 2097152 /dev/kmsg |
            grep -Ei "surfaceflinger|hwcomposer|graphics.composer|droidpc-screen" |
            tail -40
    fi
' || true
for name in surfaceflinger android.hardware.graphics.composer@2.1-service; do
    printf '\n--- Native stacks: %s ---\n' "$name"
    timeout --signal=TERM --kill-after=2s 15s nsenter --target "$found" --mount --pid --root --wdns=/ -- \
        /system/bin/sh -c '
            pid=$(pidof "$1")
            if [ -z "$pid" ]; then echo "Process not running: $1"; exit 1; fi
            exec /system/bin/debuggerd -b "$pid"
        ' sh "$name" 2>&1 | head -180 || true
done
