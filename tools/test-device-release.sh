#!/usr/bin/env bash
# Drive the public interface in a disposable checkout. All device programs are doubles.
set -eo pipefail
device="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)/device.sh"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
git init -q
mkdir -p .review bin
mkdir -m 700 holds
export DEVICE_LOCK_DIR="$PWD/holds" CODEX_SESSION_ID=test-owner
export PATH="$PWD/bin:$PATH"
printf 'E2E_LOCK=platform\nE2E_WAIT=2\n' >.review/land.conf
cat >bin/emulator <<'SH'
#!/bin/sh
echo "${6#qemu.review=}" >"emulator-$4"
for i in $(seq 30); do [ -e "emulator-$4" ] || exit 0; sleep 1; done
SH
cat >bin/adb <<'SH'
#!/bin/sh
case "$*" in
  devices) echo 'List of devices attached' ;;
  *wait-for-device)
    for i in 1 2 3 4 5; do [ ! -s "$2" ] || break; sleep 1; done
    if [ -e expire ]; then touch elapsed; fi ;;
  *boot_id) [ ! -f "offline-$2" ] || exit 1
    echo 00000000-0000-0000-0000-000000000001 ;;
  *getprop*) cat "$2" ;;
  *'emu kill') echo "$2" >>stopped ;;
  *) exit 1 ;;
esac
SH
# Advance only this launch's clock, after adb has observed the device.
cat >bin/sitecustomize.py <<'PY'
import os
import time
original = time.time
time.time = lambda: original() + (300 if os.path.exists("elapsed") else 0)
PY
chmod +x bin/adb bin/emulator
for tool in adb emulator; do test "$(command -v "$tool")" = "$PWD/bin/$tool"; done
"$device" take android --minutes 2
touch expire
if PYTHONPATH="$PWD/bin" "$device" boot android Test 5554 >late 2>&1; then exit 1; fi
grep -F 'lease ended' late
rm expire elapsed
"$device" boot android Test 5556
"$device" boot android Test 5558
if CODEX_SESSION_ID=other "$device" off android >foreign 2>&1; then exit 1; fi
test ! -e stopped
touch offline-emulator-5556
if "$device" release android >partial 2>&1; then exit 1; fi
grep -F 'retry cleanup for emulator-5556' partial
test "$(cat stopped)" = emulator-5558
rm offline-emulator-5556
"$device" release android
test "$(cat stopped)" = "$(printf 'emulator-5558\nemulator-5556')"
