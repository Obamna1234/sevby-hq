#!/bin/bash
# Screenshots of every page on the emulator (test builds only; no keys involved).
# usage: screens.sh <package> <apk> <outdir>
set -u
pkg=$1; apk=$2; out=$3
mkdir -p "$out"
adb install -r "$apk" >/dev/null
adb shell pm grant "$pkg" android.permission.POST_NOTIFICATIONS 2>/dev/null || true

tap_id() {   # tap the view with resource id $1 (looked up in a fresh UI dump)
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb pull /sdcard/ui.xml /tmp/ui.xml >/dev/null 2>&1
  xy=$(python3 - "$1" <<'PY'
import re, sys
s = open('/tmp/ui.xml', encoding='utf-8').read()
want = sys.argv[1]
for m in re.finditer(r'<node [^>]*>', s):
    n = m.group(0)
    if f'resource-id="{want}"' in n:
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
        x1, y1, x2, y2 = map(int, b.groups())
        print((x1 + x2) // 2, (y1 + y2) // 2)
        break
PY
)
  [ -n "$xy" ] && adb shell input tap $xy
  sleep 2
}
shot() { sleep 2; adb exec-out screencap -p > "$out/$1.png"; echo "shot $1"; }

adb shell am start -n "$pkg/io.github.obamna1234.sevby.MainActivity" >/dev/null
sleep 8
# The emulator's own launcher sometimes shows "isn't responding" at boot: answer Wait so it doesn't cover SEVBY.
for i in 1 2 3; do tap_id android:id/aerr_wait; done
shot 0_language
tap_id android:id/button1
# A song list shared to SEVBY, like sharing from another app
adb shell am start -a android.intent.action.SEND -t text/plain -n "$pkg/io.github.obamna1234.sevby.MainActivity" \
  --es android.intent.extra.TEXT "'Kataklysm - The Black Sheep
Perturbator - Future Club
Lustre - Blossom, Part 1
PYLOT - Locke
Nightstop - Streetwalker'" >/dev/null
sleep 12
shot 1_home
adb shell input swipe 540 1500 540 700 300
shot 1b_home_list
tap_id "$pkg:id/nav_search"
adb shell input text "black%ssheep"
adb shell input keyevent 66
sleep 10
shot 2_search
tap_id "$pkg:id/kindAlbums"
sleep 8
shot 3_albums
tap_id "$pkg:id/nav_queue"
shot 4_queue
tap_id "$pkg:id/nav_saved"
shot 5_saved
tap_id "$pkg:id/nav_home"
tap_id "$pkg:id/settingsBtn"
shot 6_settings
adb shell input swipe 540 1800 540 500 400
shot 7_settings_more
adb shell input swipe 540 1800 540 300 400
sleep 1
shot 7b_settings_end
tap_id "$pkg:id/themeLight"
sleep 4
shot 8_light
adb shell input keyevent 4
sleep 2
shot 9_home_light
adb logcat -d -s AndroidRuntime:E > "$out/crash-log.txt" || true
ls -l "$out"
