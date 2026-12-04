#!/bin/bash
# Behaviour + random-input stress test on the emulator (test builds only; no keys involved).
# Writes <outdir>/stress-result.txt ("PASS" or "FAIL: ...") and stress-log.txt; never exits non-zero itself,
# so the screenshots still get published; a later workflow step fails the job on FAIL.
# usage: stress.sh <package> <outdir>
set -u
pkg=$1; out=$2
mkdir -p "$out"
act="$pkg/io.github.obamna1234.sevby.MainActivity"
log() { echo "[$(date +%T)] $*" | tee -a "$out/stress-log.txt"; }
alive() { adb shell pidof "$pkg" >/dev/null 2>&1; }
shot() { adb exec-out screencap -p > "$out/stress_$1.png" 2>/dev/null; }
start() { adb shell am start -n "$act" "$@" >/dev/null 2>&1; sleep "${WAIT:-4}"; }
share() {   # quoted for the phone's shell too, so the text arrives exactly as written
  q=$(python3 -c 'import shlex,sys; print(shlex.quote(sys.argv[1]))' "$1")
  adb shell "am start -a android.intent.action.SEND -t text/plain -n $act --es android.intent.extra.TEXT $q" >/dev/null 2>&1; sleep 4
}
tap() { adb shell input tap "$1" "$2"; sleep 0.4; }
w=$(adb shell wm size | grep -o '[0-9]*x[0-9]*' | tail -1); W=${w%x*}; H=${w#*x}

adb logcat -c
log "screen ${W}x${H}"
start
dismiss_system() {   # the emulator's own "isn't responding" pop-ups (not SEVBY's): answer Wait
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  xy=$(adb shell cat /sdcard/ui.xml 2>/dev/null | python3 -c "
import re,sys
s=sys.stdin.read()
m=re.search(r'resource-id=\"android:id/aerr_wait\"[^>]*bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"',s)
print((int(m[1])+int(m[3]))//2,(int(m[2])+int(m[4]))//2) if m else print('')")
  [ -n "$xy" ] && adb shell input tap $xy
}
dismiss_system

log "1. share: empty, emoji/RTL/control characters, a 3000-line list, a link, a hostile link"
share " "
share "$(printf '🎵 Ünïcödé – Ārtist - Tïtle 🎶\n‮evil.mp3\n../../etc/passwd - x\nA - B\nA - B\n%%s%%n - %%d\n<b>x</b> - "q"')"
big=$(python3 -c "print('\\n'.join(f'Artist {i} - Song {i}' for i in range(3000)))")
share "$big"
share "https://soundcloud.com/agentrev/sets/synthwave"
share "https://soundcloud.com@evil.example/a/sets/b"
share "javascript:alert(1)"
shot 1_after_shares

log "2. rotate the screen many times on every tab"
adb shell settings put system accelerometer_rotation 0
for tab in nav_home nav_search nav_queue nav_saved nav_home; do
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  xy=$(adb shell cat /sdcard/ui.xml 2>/dev/null | python3 -c "
import re,sys
s=sys.stdin.read()
m=re.search(r'resource-id=\"$pkg:id/$tab\"[^>]*bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"',s)
print((int(m[1])+int(m[3]))//2,(int(m[2])+int(m[4]))//2) if m else print('')")
  [ -n "$xy" ] && adb shell input tap $xy
  for r in 1 0 1 0 3 0; do adb shell settings put system user_rotation $r; sleep 0.8; done
done
shot 2_after_rotation

log "3. background / foreground, process killed by Android and restored, opened from Recents"
for i in 1 2 3; do adb shell input keyevent KEYCODE_HOME; sleep 1; start; done
adb shell input keyevent KEYCODE_HOME; sleep 1
adb shell am kill "$pkg"; sleep 1
start
adb shell input keyevent KEYCODE_APP_SWITCH; sleep 1; adb shell input keyevent KEYCODE_BACK; sleep 1
start
shot 3_after_restore

log "4. back-button spam, double taps on everything in the middle of the screen"
for i in $(seq 1 15); do adb shell input keyevent KEYCODE_BACK; done
start
for i in $(seq 1 30); do tap $((W/2)) $((H*i/32)); tap $((W/2)) $((H*i/32)); done
for i in $(seq 1 10); do adb shell input keyevent KEYCODE_BACK; done
start
shot 4_after_taps

log "5. dark mode / font size changes while open"
adb shell cmd uimode night yes; sleep 3
adb shell settings put system font_scale 1.3; sleep 3
shot 5_dark_bigfont
adb shell settings put system font_scale 1.0
adb shell cmd uimode night no; sleep 3

log "6. random input (monkey): 4000 events, taps/swipes/keys, inside SEVBY only"
adb shell settings put system user_rotation 0
start
adb shell monkey -p "$pkg" -s 4242 --throttle 60 --pct-syskeys 2 --pct-appswitch 2 --pct-anyevent 0 \
  --ignore-security-exceptions --monitor-native-crashes -v 4000 > "$out/monkey.txt" 2>&1
tail -5 "$out/monkey.txt" | tee -a "$out/stress-log.txt"
start
shot 6_after_monkey

log "7. results"
adb logcat -d -b crash > "$out/crash-buffer.txt" 2>/dev/null || true
adb logcat -d > "$out/logcat-full.txt" 2>/dev/null || true
problems=""
grep -q "FATAL EXCEPTION" "$out/crash-buffer.txt" "$out/logcat-full.txt" 2>/dev/null && problems+="crash; "
grep -qE "ANR in $pkg( |$)" "$out/logcat-full.txt" && problems+="app not responding; "
grep -qE "// (CRASH|NOT RESPONDING)" "$out/monkey.txt" && problems+="monkey saw a crash/ANR; "
grep -qE "Monkey aborted|monkey aborted" "$out/monkey.txt" && problems+="monkey aborted; "
alive || problems+="app not running at the end; "
grep -B2 -A25 "FATAL EXCEPTION" "$out/logcat-full.txt" | head -80 > "$out/crash-excerpt.txt" 2>/dev/null || true
if [ -z "$problems" ]; then echo PASS > "$out/stress-result.txt"; else echo "FAIL: $problems" > "$out/stress-result.txt"; fi
log "$(cat "$out/stress-result.txt")"
rm -f "$out/logcat-full.txt"   # only the crash excerpt is kept (the pictures branch is public)
true
