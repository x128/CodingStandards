#!/usr/bin/env bash
#
# .review/e2e.sh — the end-to-end tests: the app driven the way its user drives
# it, one platform per call.
#
# THIS FILE BELONGS TO YOUR PROJECT, NOT TO THE SUBMODULE.
# Copied once from CodingStandards/templates/review/project/ into your repo's
# .review/ and filled in. It is reviewed and lands with the task that changes it;
# land.sh, or at LANDING=pr and merge publish.sh, refuses a run whose harness changed after it ran.
#
# Usage:   .review/e2e.sh <platform> <report-dir>
#          platform: android, ios or app — what e2e-gate.sh finds in the tree
# Writes:  JUnit XML of every end-to-end test of that platform into report-dir,
#          which is empty when it starts — this run's results, nowhere else
# Reads:   E2E_TESTS, when it is set: the tests to run, one id a line as the reports name
#          them (class.name), and no other; a test that has never run is named as its case
#          of qa/test-cases.md names it, perhaps without the package. Every
#          platform is asked for such a test: it adds the package, leaves out what is none of
#          its own, and with nothing left writes no report and exits 0. A change is tested on
#          its area by this; with no E2E_TESTS the whole set runs. Where no runner can do it,
#          a line of this file that starts with "# E2E_TESTS cannot: " says why
# Exit:    the exit code of the test command; 75 when the device or a tool the tests
#          need is not there — nothing is known of the code then, e2e-gate.sh tries the
#          platform once more, and the next run of autotests.sh repeats only the tests
#
# autotests.sh runs it through CodingStandards/templates/review/lib/e2e-gate.sh
# after the gates. That script counts the tests in the XML and never trusts the
# exit code alone — a test command with nothing to run exits 0. A platform
# passes only when a test ran on it, none failed, and every test a case of
# qa/test-cases.md names (e2e: `<test>`) passed on each platform that runs it.
# It must leave the working tree as it found it. A script it calls from
# .review/ is named .review/e2e-<name>.sh. A change to either is reviewed and
# lands with the task that makes it.

set -uo pipefail

PLATFORM="$1"
REPORTS="$2"
mkdir -p "$REPORTS"

# Kotlin / KMP with androidApp debug APKs and iosApp/<name>.xcodeproj.
# Set the values for the platforms this project runs. Check paths, scheme and runner.
android_runner=''  # com.app.test/androidx.test.runner.AndroidJUnitRunner
ios_app=''         # Lab for Lab.xcodeproj, scheme Lab and LabUITests
case "$PLATFORM" in
  android) configured="${android_runner:-}" ;;
  ios) configured="${ios_app:-}" ;;
  *) configured='' ;;
esac
if [ -z "$configured" ]; then
  echo "Missing project test settings for $PLATFORM" >&2
  exit 1
fi

# Use raw AndroidJUnitRunner or XCTest text output. Other runners need their own progress events.
# For a short call use device_time.py ID xcrun simctl ... or ... ID adb -s ID ...
# On 124 preserve diagnostics, check the held device and retry only after recovery.
# A missing destination gives 75 (device unavailable). DEVICE_COMMAND_TIMEOUT limits one
# device call (120 s). DEVICE_IDLE_TIMEOUT limits setup, gaps and teardown (240 s each).
# DEVICE_BOOT_TIMEOUT covers Android discovery and boot together (240 whole seconds).
# DEVICE_CASE_TIMEOUT limits an unmatched test start (1800 s). Use positive seconds above the
# slowest successful operation, gap and test under load. Keep builds separate, with no suite cap.
# Existing projects port the platform example in templates/review/project/e2e.sh into .review/e2e.sh.

case "$PLATFORM" in
  android)
    # E2E_TESTS as com.app.SomeTest#opens,com.app.SomeTest#closes
    chosen="$(while IFS= read -r id; do
        class="${id%.*}"
        file="$(grep -rlE "class ${class##*.}([^A-Za-z0-9_]|$)" androidApp/src/androidTest \
          | head -n 1)"
        [ -z "$id" ] || [ -z "$file" ] \
          || echo "$(sed -n 's/^package //p' "$file").${class##*.}#${id##*.}"
      done <<<"${E2E_TESTS:-}" | paste -sd, -)"
    [ -n "$chosen" ] || [ -z "${E2E_TESTS:-}" ] || exit 0
    # adb joins its arguments into a remote shell command.
    if [ -n "$chosen" ]; then
      chosen="$(python3 -c 'import shlex,sys; print(shlex.quote(sys.argv[1]))' "$chosen")" || exit 1
    fi
    # Adapt these paths and runner to your debug variant (single APK, AndroidJUnitRunner).
    ./gradlew --console=plain :androidApp:assembleDebug :androidApp:assembleDebugAndroidTest || exit $?
    apk=androidApp/build/outputs/apk
    runner="$android_runner"
    timer=CodingStandards/templates/review/lib/device_time.py
    # E2E_AVD lists the project's dedicated test AVDs, one name per line.
    # With E2E_LOCK=off give each copy its own names. For hardware target its reserved serial.
    [ -n "${E2E_AVD:-}" ] || exit 75
    on_device() { python3 "$timer" "$serial" adb -s "$serial" "$@" </dev/null; }
    unavailable() { [ "$1" -ne 124 ] || exit 124; exit 75; }
    avd_name() { on_device emu avd name | tr -d '\r' | sed -n '1p'; }
    locate() {
      local ids serial name found=""
      ids="$(python3 "$timer" "$avd" adb devices |
        awk '$1 ~ /^emulator-[0-9]+$/ && $2 == "device" {print $1}')" || unavailable "$?"
      for serial in $ids; do
        name="$(avd_name)" || unavailable "$?"
        [ "$name" = "$avd" ] || continue
        [ -z "$found" ] || exit 75
        found="$serial"
      done
      echo "$found"
    }
    boot_limit="${DEVICE_BOOT_TIMEOUT:-240}"
    [[ "$boot_limit" =~ ^[1-9][0-9]{0,8}$ ]] || {
      echo "DEVICE_BOOT_TIMEOUT must be positive whole seconds" >&2
      exit 1
    }
    boot_deadline() {
      if [ "$SECONDS" -ge "$end" ]; then
        echo "$avd: $1 timed out after ${boot_limit}s" >&2
        exit 124
      fi
    }
    status=0
    index=0
    while IFS= read -r avd; do
      [ -n "$avd" ] || exit 75
      end=$((SECONDS + boot_limit))
      serial="$(locate)" || exit $?
      boot_deadline "emulator discovery"
      if [ -z "$serial" ]; then
        emulator -avd "$avd" -no-window -no-audio -no-boot-anim </dev/null >/dev/null 2>&1 &
        until [ -n "$serial" ]; do
          sleep 2
          boot_deadline "emulator discovery"
          serial="$(locate)" || exit $?
          boot_deadline "emulator discovery"
        done
      fi
      while :; do
        boot_deadline "Android boot"
        ready="$(on_device shell getprop sys.boot_completed | tr -d '\r')" || unavailable "$?"
        boot_deadline "Android boot"
        [ "$ready" != 1 ] || break
        sleep 2
      done
      name="$(avd_name)" || unavailable "$?"
      [ "$name" = "$avd" ] || exit 75
      index=$((index + 1))
      on_device install -t -r "$apk/debug/androidApp-debug.apk" || exit $?
      on_device install -t -r "$apk/androidTest/debug/androidApp-debug-androidTest.apk" || exit $?
      python3 "$timer" "$serial" --junit "$REPORTS/$index.xml" adb -s "$serial" \
        shell am instrument -w -r ${chosen:+-e class "$chosen"} "$runner" </dev/null || status=$?
      [ "$status" -ne 124 ] || exit 124
      state="$(on_device get-state)" || unavailable "$?"
      [ "$state" = device ] || exit 75
      name="$(avd_name)" || unavailable "$?"
      [ "$name" = "$avd" ] || exit 75
    done <<<"$E2E_AVD"
    exit "$status" ;;
  ios)
    # Pass the reserved ID. Under an exclusive platform hold, use this project's
    # dedicated simulator. Never fall back to another project's running device.
    timer=CodingStandards/templates/review/lib/device_time.py
    target="${E2E_IOS_UDID:-$ios_app Tests}"
    udid="$(python3 "$timer" "$target" xcrun simctl list devices booted -j | jq -er --arg id "${E2E_IOS_UDID:-}" \
      --arg name "${ios_app} Tests" '[.devices[][] | select(if $id == "" then .name == $name
        else .udid == $id end) | .udid] | select(length == 1) | .[]')" || exit 75
    chosen=()   # E2E_TESTS as -only-testing:${ios_app}UITests/SomeUITests/test_opens
    while IFS= read -r id; do
      [ -z "$id" ] || ! grep -rqF "func ${id##*.}(" "iosApp/${ios_app}UITests" \
        || chosen+=("-only-testing:${ios_app}UITests/${id%.*}/${id##*.}")
    done <<<"${E2E_TESTS:-}"
    [ "${#chosen[@]}" -gt 0 ] || [ -z "${E2E_TESTS:-}" ] || exit 0
    derived=()
    [ -z "${REVIEW_OUTPUTS:-}" ] || derived=(-derivedDataPath "$REVIEW_OUTPUTS/DerivedData")
    app=(${derived[@]+"${derived[@]}"} -project "iosApp/${ios_app}.xcodeproj" -scheme "$ios_app"
         -destination "id=$udid")
    xcodebuild build-for-testing "${app[@]}" || exit $?
    # Budget each gap separately. Set DEVICE_CASE_TIMEOUT above the slowest case.
    python3 "$timer" "$udid" xcodebuild test-without-building "${app[@]}" \
      -parallel-testing-enabled NO -resultBundlePath "$REPORTS/r.xcresult" \
      ${chosen[@]+"${chosen[@]}"}
    status=$?
    [ "$status" -ne 124 ] || exit 124
    if [ "$status" -eq 75 ] && [ -s "${E2E_LAUNCH_FAILURE:-}" ]; then exit 75; fi
    python3 "$timer" "$udid" xcrun simctl list devices booted | grep -qF "$udid" || exit 75   # it went away
    xcrun xcresulttool get test-results tests --path "$REPORTS/r.xcresult" | jq -r '
      def cases($suite): if .nodeType == "Test Case" then {suite: $suite, name, result}
        else ((if .nodeType == "Test Suite" then .name else $suite end) as $s
              | .children[]? | cases($s)) end;
      "<testsuite hostname=\"ios\">",
      ([.testNodes[] | cases("")][]
       | "<testcase classname=\"\(.suite)\" name=\"\(.name)\">"
         + (if .result == "Failed" then "<failure/>"
            elif .result == "Skipped" then "<skipped/>" else "" end)
         + "</testcase>"),
      "</testsuite>"' >"$REPORTS/r.xml"
    exit "$status" ;;
  *) echo "Unsupported platform: $PLATFORM" >&2; exit 1 ;;
esac

# Other stacks — one platform, app:
#   pytest tests/e2e --junitxml="$REPORTS/r.xml"
#   gotestsum --junitfile "$REPORTS/r.xml" -- ./e2e/...
#   PLAYWRIGHT_JUNIT_OUTPUT_NAME="$REPORTS/r.xml" npx playwright test --reporter=junit
