#!/bin/sh
# Proof only: use an already-authorized local LineageOS ADB target.
set -eu

usage() {
    echo "Usage: sh $0 ADB_SERIAL settings|jelly" >&2
    echo "Use the exact serial of an existing local LineageOS guest." >&2
}

if [ "$#" -ne 2 ]; then
    usage
    exit 2
fi
case "$1" in
    ''|-*|*[!A-Za-z0-9_.:-]*)
        usage
        exit 2 ;;
esac
serial=$1
case "$2" in
    settings)
        app=com.android.settings
        name=droidpc-settings
        title='DroidPC proof: Settings' ;;
    jelly)
        app=org.lineageos.jelly
        name=droidpc-jelly
        title='DroidPC proof: Jelly' ;;
    *) usage; exit 2 ;;
esac
if [ -n "${ADB_SERVER_SOCKET:-}${ANDROID_ADB_SERVER_ADDRESS:-}" ]; then
    echo "Use the default local ADB server for this test." >&2
    exit 2
fi
ADB=${ADB:-adb}
SCRCPY=${SCRCPY:-scrcpy}
export ADB

for tool in "$ADB" "$SCRCPY"; do
    command -v "$tool" >/dev/null || {
        echo "Required executable not found: $tool" >&2
        exit 2
    }
done
help=$("$SCRCPY" --help) || exit 2
for option in --new-display --flex-display --start-app --vd-name \
    --no-clipboard-autosync --no-vd-system-decorations
do
    case "$help" in
        *"$option"*) ;;
        *)
            echo "Use a current scrcpy with $option (tested flags: v5.1)." >&2
            exit 2 ;;
    esac
done
if [ "$("$ADB" -s "$serial" get-state 2>/dev/null)" != device ]; then
    echo "The selected target is not an authorized, online ADB device." >&2
    exit 2
fi
lineage=$("$ADB" -s "$serial" shell getprop ro.lineage.version | tr -d '\r\n')
sdk=$("$ADB" -s "$serial" shell getprop ro.build.version.sdk | tr -d '\r\n')
case "$sdk" in
    ''|*[!0-9]*)
        echo "Could not identify the selected guest's Android API." >&2
        exit 2 ;;
esac
if [ -z "$lineage" ] || ! [ "$sdk" -ge 33 ]; then
    echo "Use a LineageOS guest based on Android 13 or newer." >&2
    exit 2
fi
packages=$("$ADB" -s "$serial" shell pm list packages "$app" | tr -d '\r')
if ! printf '%s\n' "$packages" | grep -Fqx "package:$app"; then
    echo "The selected image does not contain $app." >&2
    exit 2
fi

exec "$SCRCPY" --serial="$serial" --new-display=1024x768 \
    --flex-display --vd-name="$name" --window-title="$title" \
    --start-app="$app" --no-vd-system-decorations \
    --no-audio --no-clipboard-autosync
