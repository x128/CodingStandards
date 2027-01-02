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
for i in $(seq 120); do [ -e "emulator-$4" ] || exit 0; sleep 1; done
SH
cat >bin/adb <<'SH'
#!/bin/sh
case "$*" in
  devices)
    echo 'List of devices attached'
    for key in emulator-*; do [ ! -f "$key" ] || echo "$key device"; done ;;
  *wait-for-device)
    for i in 1 2 3 4 5; do [ ! -s "$2" ] || break; sleep 1; done
    if [ -e expire ]; then touch elapsed; fi ;;
  *boot_id) [ ! -f "offline-$2" ] || exit 1
    echo 00000000-0000-0000-0000-000000000001 ;;
  *getprop*) cat "$2" ;;
  *'emu kill') echo "$2" >>stopped; rm -f "$2" ;;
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
# An expired launcher must not shut anything down. The real holder
# regains control after the synthetic clock is removed and recovers
# the recorded launch, including its nonce, before taking another lease.
test ! -e stopped
rm expire elapsed
"$device" release android
test "$(cat stopped)" = emulator-5554
mv stopped recovered
"$device" take android --minutes 2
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
# Simulate a failed release in one registry and verify the other calls still run.
mkdir stub
cp "$(dirname "$device")"/{device.sh,common.sh} stub/
cat >stub/simulators.py <<'PY'
import os, sys
action = sys.argv[2]
if action == "manual-owner":
    print('{"session":"test-owner"}')
    sys.exit(0)
if action == "manual" and sys.argv[3] == "off":
    action = sys.argv[4]
with open("attempts", "a") as out:
    print(action, file=out)
sys.exit(int(os.environ.get("FAIL_AT") == action))
PY
printf 'E2E_LOCK=off\n' >.review/land.conf
key="$(printf '%s' "$(git rev-parse --show-toplevel)" | cksum | cut -d ' ' -f 1)"
for platform in android ios; do
  jq -n --arg root "$(git rev-parse --show-toplevel)" \
    '{root:$root,devices:["mine"],proof:{}}' >"holds/$platform.booted.$key"
done
echo '{}' >holds/simulators.json
for failed in release android ios none; do
  : >attempts
  rc=0
  FAIL_AT="$failed" stub/device.sh release ios android >result 2>&1 || rc=$?
  test "$(cat attempts)" = "$(printf 'release\nandroid\nios')" || {
    cat attempts result
    exit 1
  }
  if [ "$failed" = none ]; then
    test "$rc" = 0
  else
    test "$rc" = 1
    grep -F 'release incomplete' result
  fi
done
