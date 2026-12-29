#!/usr/bin/env bash
# Update test on an Android emulator: install each older release, then install the new build OVER it.
# Fails if Android refuses the update (e.g. "INSTALL_FAILED_UPDATE_INCOMPATIBLE" after a signing change).
#
# usage: update-test.sh <package> <apk name prefix> <new x86_64 apk> <old release tag or old .apk file>...
#   e.g. update-test.sh io.github.obamna1234.sevby SEVBY out/SEVBY-1.1.0-x86_64.apk /tmp/SEVBY-1.0.4-x86_64.apk v1.0.7
set -euo pipefail
pkg=$1; prefix=$2; new=$3; shift 3
[ -s "$new" ] || { echo "::error::update test: $new not found"; exit 1; }
tested=0
for tag in "$@"; do
  if [ -f "$tag" ]; then          # an old APK built by the workflow (e.g. v1.0.4 rebuilt from its tag)
    cp "$tag" "$RUNNER_TEMP/old.apk"; tag=$(basename "$tag")
  else
    ver=${tag#android-v}; ver=${ver#v}
    url="https://github.com/${GITHUB_REPOSITORY}/releases/download/${tag}/${prefix}-${ver}-x86_64.apk"
    if ! curl -sSfL -o "$RUNNER_TEMP/old.apk" "$url"; then
      echo "::warning::update test: no x86_64 APK in release $tag - skipped"; continue
    fi
  fi
  adb uninstall "$pkg" >/dev/null 2>&1 || true
  echo "== install $tag"
  adb install "$RUNNER_TEMP/old.apk" | tee "$RUNNER_TEMP/r1"
  grep -q Success "$RUNNER_TEMP/r1" || { echo "::error::could not install $tag on the emulator"; exit 1; }
  echo "== update $tag -> $(basename "$new")"
  adb install -r "$new" | tee "$RUNNER_TEMP/r2"
  grep -q Success "$RUNNER_TEMP/r2" \
    || { echo "::error::Android REFUSED to update from $tag to the new build - users would be stuck. Do not release."; exit 1; }
  adb shell dumpsys package "$pkg" | grep -m1 versionName
  tested=$((tested + 1))
done
[ "$tested" -gt 0 ] || { echo "::error::update test: no older release could be tested"; exit 1; }
echo "Update test passed for $tested older release(s)."
