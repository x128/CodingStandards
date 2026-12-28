#!/usr/bin/env bash
# A failed release cannot hide a test failure in an inherited device run.
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
mkdir -p bin qa .review/runs
mkdir -m 700 holds
export DEVICE_LOCK_DIR="$PWD/holds" CODEX_SESSION_ID=test-runner PATH="$PWD/bin:$PATH"
export FAILURE="${1:-persistent}"
missing_record=no
if [ "$FAILURE" = cancel-recover ]; then
  missing_record=cancel-recover
  FAILURE=takeover
fi
if [[ "$FAILURE" == missing-record || "$FAILURE" == late-record || "$FAILURE" == deferred || "$FAILURE" == resumed-take || "$FAILURE" == cancel-resume ]]; then
  missing_record="$FAILURE"
  FAILURE=takeover
fi
export UDID=00000000-0000-0000-0000-000000000001
cat >bin/xcrun <<'SH'
#!/bin/sh
case "$2" in
  create) echo "$3" >"$DEVICE_LOCK_DIR/name"; echo "$UDID" ;;
  list)
    if [ -f "$DEVICE_LOCK_DIR/name" ]; then
      state=Shutdown
      if [ -e "$DEVICE_LOCK_DIR/up" ]; then state=Booted; fi
      jq -n --arg state "$state" --arg key "$UDID" --arg name "$(cat "$DEVICE_LOCK_DIR/name")" \
        '{devices:{"com.apple.CoreSimulator.SimRuntime.iOS-18":[{udid:$key,name:$name,deviceTypeIdentifier:"com.apple.CoreSimulator.SimDeviceType.test",state:$state,lastBootedAt:"2025-03-01T10:00:00Z",isAvailable:true}]}}'
      exit 0
    fi
    state=Shutdown
    if [ -e "$DEVICE_LOCK_DIR/up" ]; then state=Booted; fi
    stamp=2025-03-01T10:00:00Z
    if [ "$FAILURE" = replaced ] && [ -e "$DEVICE_LOCK_DIR/tried" ]; then stamp=2025-03-01T10:00:01Z; fi
    jq -n --arg stamp "$stamp" --arg key "$UDID" --arg state "$state" \
      '{devices:{ios:[{udid:$key,name:"Phone",deviceTypeIdentifier:"Model",state:$state,lastBootedAt:$stamp,isAvailable:true}]}}' ;;
  boot) echo "${SIMCTL_CHILD_REVIEW_BOOT_ID:?}" >"$DEVICE_LOCK_DIR/tag-$3" && touch "$DEVICE_LOCK_DIR/up" ;;
  getenv) test "$4" = REVIEW_BOOT_ID && cat "$DEVICE_LOCK_DIR/tag-$3" ;;
  shutdown)
    if [ "$FAILURE" = separate ]; then rm "$DEVICE_LOCK_DIR/up"; exit 0; fi
    if [ "$FAILURE" = takeover ] && [ -f "$DEVICE_LOCK_DIR/available" ]; then
      if [ -f "$DEVICE_LOCK_DIR/delay" ]; then
        touch "$DEVICE_LOCK_DIR/returning"
        for i in $(seq 1 100); do
          [ -f "$DEVICE_LOCK_DIR/delay" ] || break
          sleep 0.1
        done
      fi
      echo stopped >>"$DEVICE_LOCK_DIR/stopped"
      rm "$DEVICE_LOCK_DIR/up"
      exit 0
    fi
    if [ "$FAILURE" = transient ] && [ -f "$DEVICE_LOCK_DIR/tried" ]; then
      rm "$DEVICE_LOCK_DIR/up"
      exit 0
    fi
    echo attempt >>"$DEVICE_LOCK_DIR/calls"
    if [ "$FAILURE" = replaced ]; then
      for record in "$DEVICE_LOCK_DIR"/ios.booted.*; do
        jq --arg key "$UDID" '.proof[$key][3]="rebooted"' "$record" >"$record.tmp"
        mv "$record.tmp" "$record"
      done
    fi
    touch "$DEVICE_LOCK_DIR/tried"
    exit 1 ;;
  *) exit 2 ;;
esac
SH
chmod +x bin/xcrun
test "$(command -v xcrun)" = "$PWD/bin/xcrun"
git init -q
printf "%s\n" /holds/ /.review/runs/ >>.git/info/exclude
echo 'SDKROOT = iphoneos; com.apple.product-type.application' >app.pbxproj
printf 'E2E_LOCK=platform\nE2E_WAIT=2\nE2E_TRIES=1\n' >.review/land.conf
if [[ "$FAILURE" == before-* ]]; then
  cd "$(git rev-parse --show-toplevel)"
  "$lib/device.sh" take ios --minutes 3
  "$lib/device.sh" boot ios "$UDID"
  record=$(echo holds/ios.booted.*)
  mv "$record" holds/hidden
  case "$FAILURE" in
    before-empty) : >"$record" ;;
    before-damaged) echo '{' >"$record" ;;
    before-changed) jq '.proof |= map_values("different")' holds/hidden >"$record" ;;
    before-missing) ;;
  esac
  LIB_DIR="$lib" bash -ec '
    . "$LIB_DIR/common.sh"
    HOLD_PLACE="$DEVICE_LOCK_DIR"
    HOLD_PROCESS_START=$(process_started "$$")
    status=0
    hold_take ios fixture run 4 0 || status=$?
    echo "handoff status $status"
    test "$status" = 75
  '
  jq -e '.kind == "agent"' holds/ios.lock/holder
  test -f holds/up
  test ! -f holds/tried
  mv holds/hidden "$record"
  export FAILURE=separate
  "$lib/device.sh" off ios "$UDID"
  test ! -f holds/up
  LIB_DIR="$lib" bash -ec '
    . "$LIB_DIR/common.sh"
    HOLD_PLACE="$DEVICE_LOCK_DIR"
    HOLD_PROCESS_START=$(process_started "$$")
    hold_take ios fixture run 60 0
    hold_release ios
  '
  test ! -d holds/ios.lock
  exit 0
fi
if [ "$FAILURE" = takeover ]; then
  printf 'E2E_WAIT=45\n' >>.review/land.conf
fi
echo '- **TC-001 Open.** Open a page — e2e: `A.opens`' >qa/test-cases.md
cat >.review/e2e.sh <<'SH'
#!/bin/sh
echo '<testsuite><testcase classname="A" name="opens"><failure>broken</failure></testcase></testsuite>' >"$2/test.xml"
SH
chmod +x .review/e2e.sh
if [[ "$FAILURE" == targeted-* ]]; then
  mkdir androidApp
  echo '<category android:name="android.intent.category.LAUNCHER"/>' >androidApp/AndroidManifest.xml
  git add androidApp
  printf '%s\n' E2E_IOS_TARGETED=yes E2E_IOS_MODEL=test E2E_IOS_RUNTIME=ios >>.review/land.conf
  # The copied library is tracked here. Keep import caches outside the fixture.
  export PYTHONDONTWRITEBYTECODE=1
  cp -R "$lib" "$project/lib"
  lib="$project/lib"
  printf '%s\n' '#!/bin/sh' 'exit 1' >"$lib/device.sh"
  export ORIGINAL_PYTHON="$(command -v python3)"
  cat >bin/python3 <<'SH'
#!/bin/sh
case "$1:$3" in
  */simulators.py:release) echo retry >>"$DEVICE_LOCK_DIR/releases"; exit 1 ;;
esac
exec "$ORIGINAL_PYTHON" "$@"
SH
  chmod +x bin/python3
  if [ "$FAILURE" = targeted-green ]; then
    sed -i.bak 's/<failure>broken<.failure>//' .review/e2e.sh
    rm .review/e2e.sh.bak
  fi
  git add lib
fi
git add .review app.pbxproj qa bin
git -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm fixture
if [ "$FAILURE" = separate ]; then
  "$lib/device.sh" take ios --simulator com.apple.CoreSimulator.SimDeviceType.test com.apple.CoreSimulator.SimRuntime.iOS-18 --minutes 1
  prior="holds/ios.pending.$(printf '%s' "$(git rev-parse --show-toplevel)" | cksum | cut -d ' ' -f 1)"
  echo '{"session":"earlier"}' >"$prior"
  "$lib/device.sh" release ios
  jq -e '.session == "earlier"' "$prior"
  jq -e 'all(.[]; .owner == null)' holds/simulators.json
  exit 0
fi
if [ "$FAILURE" = takeover ]; then
  # The real watcher must follow a failed release even when an unrelated
  # session takes the platform before the device becomes reachable.
  cd "$(git rev-parse --show-toplevel)"
  "$lib/device.sh" take ios --minutes 1
  "$lib/device.sh" boot ios "$UDID"
  LIB_DIR="$lib" bash -ec '
    . "$LIB_DIR/common.sh"
    HOLD_PLACE="$DEVICE_LOCK_DIR"
    HOLD_PROCESS_START=$(process_started "$$")
    hold_take ios fixture run 120 0
    hold_release ios && exit 1
    test -f holds/tried
  '
  if [ "$missing_record" = cancel-recover ]; then
    CODEX_SESSION_ID=other "$lib/device.sh" status >holds/status
    cat holds/status
    touch holds/available
    "$lib/device.sh" take ios --minutes 1 &
    waiter=$!
    for ((i=0; i<100; i++)); do
      compgen -G 'holds/ios.waiting.*' >/dev/null && break
      sleep 0.1
    done
    compgen -G 'holds/ios.waiting.*' >/dev/null
    "$lib/device.sh" release ios
    status=0
    wait "$waiter" || status=$?
    test "$status" = 143
    test ! -f holds/up
    test ! -d holds/ios.lock
    test "$(wc -l <holds/stopped)" -eq 1
    grep -q 'cleanup pending' holds/status
    exit 0
  fi
  if [ "$missing_record" != no ]; then
    record=$(echo holds/ios.booted.*)
    mv "$record" holds/temporarily-hidden
  fi
  # Start expiry only after the driver has refused cleanup and the test has
  # set up its inventory. A busy host must not skip the failed release.
  jq -e '.kind == "run" and .inherited != null' holds/ios.lock/holder >/dev/null
  jq '.until = (now | floor) - 1' holds/ios.lock/holder >holds/expired
  mv holds/expired holds/ios.lock/holder
  CODEX_SESSION_ID=successor "$lib/device.sh" take ios --minutes 5
  test -f holds/up
  test -f holds/ios.pending.*
  if [ "$missing_record" = missing-record ]; then mv holds/temporarily-hidden "$record"; fi
  for ((i=0; i<65; i++)); do
    jq -e 'now > .shutdown_until' holds/ios.pending.* >/dev/null && break
    sleep 1
  done
  jq -e 'now > .shutdown_until' holds/ios.pending.* >/dev/null
  if [ "$missing_record" = late-record ]; then
    sleep 3
    test -f holds/up
    mv holds/temporarily-hidden "$record"
  fi
  if [[ "$missing_record" == deferred || "$missing_record" == resumed-take || "$missing_record" == cancel-resume ]]; then
    for ((i=0; i<90; i++)); do
      jq -e '.deferred_watch != null' holds/ios.pending.* >/dev/null && break
      sleep 1
    done
    jq -e '.deferred_watch != null and now > .shutdown_until' holds/ios.pending.* >/dev/null
    mv holds/temporarily-hidden "$record"
  fi
  touch holds/available
  sleep 3
  test -f holds/up
  CODEX_SESSION_ID=successor "$lib/device.sh" release ios
  if [[ "$missing_record" == deferred || "$missing_record" == resumed-take || "$missing_record" == cancel-resume ]]; then
    if CODEX_SESSION_ID=stranger "$lib/device.sh" release ios; then exit 1; fi
    test -f holds/up
    if [ "$missing_record" = cancel-resume ]; then
      touch holds/delay
      "$lib/device.sh" take ios --minutes 08 &
      waiter=$!
      for ((i=0; i<100; i++)); do
        [ ! -f holds/returning ] || break
        sleep 0.1
      done
      test -f holds/returning
      "$lib/device.sh" release ios
      rm holds/delay
      status=0
      wait "$waiter" || status=$?
      test "$status" = 143
    elif [ "$missing_record" = resumed-take ]; then
      if "$lib/device.sh" take ios --minutes 00; then exit 1; fi
      if "$lib/device.sh" take ios --simulator bad bad --minutes 0; then exit 1; fi
      test -f holds/up
      test -f holds/ios.pending.*
      "$lib/device.sh" take ios --minutes 1
      test ! -f holds/up
    fi
    if [ "$missing_record" != cancel-resume ]; then "$lib/device.sh" release ios; fi
  fi
  for ((i=0; i<45; i++)); do
    [ -f holds/up ] || [ -d holds/ios.lock.taking ] || break
    sleep 1
  done
  test ! -f holds/up
  test "$(wc -l <holds/stopped)" -eq 1
  test -z "$(find holds -name 'ios.lock*' -o -name 'ios.pending.*' -o -name 'ios.booted.*')"
  exit 0
fi
if [[ "$FAILURE" == targeted-* ]]; then
  expected=2 status=red
  if [ "$FAILURE" = targeted-green ]; then expected=75 status=environment; fi
  code=0
  E2E_AGAIN=true "$lib/e2e-gate.sh" run .review/runs/one T-001 || code=$?
  test "$code" = "$expected"
  test "$(wc -l <"$DEVICE_LOCK_DIR/releases")" -eq 2
  jq -e --arg status "$status" '
    .status == $status and .results.android != null and
    (if $status == "red" then .results.android.failed == ["A.opens"] else true end) and
    any(.environment[]; contains("targeted simulator unavailable")) and
    any(.environment[]; contains("release pending"))' .review/runs/one/e2e.json
  exit
fi
"$lib/device.sh" take ios --minutes 2
"$lib/device.sh" boot ios "$UDID"
code=0
E2E_AGAIN=true "$lib/e2e-gate.sh" run .review/runs/one T-001 || code=$?
test "$code" = 2
jq -e '.status == "red" and .results.ios.failed == ["A.opens"]' .review/runs/one/e2e.json
if [ "$FAILURE" = transient ]; then
  test ! -f "$DEVICE_LOCK_DIR/up"
  test ! -d "$DEVICE_LOCK_DIR/ios.lock"
  jq -e '.environment == []' .review/runs/one/e2e.json
else
  test -f "$DEVICE_LOCK_DIR/up"
  jq -e 'any(.environment[]; contains("release pending"))' .review/runs/one/e2e.json
fi

if [ "$FAILURE" = replaced ]; then
  test "$(wc -l <"$DEVICE_LOCK_DIR/calls")" -eq 1
fi
