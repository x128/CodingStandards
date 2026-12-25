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

# The stub writes no XML, so it reads as "ran no test" and never passes.
echo "TODO: end-to-end tests of $PLATFORM" >&2
exit 1

# Examples (delete the stub above and keep what fits):
#
# Kotlin / KMP (modules composeApp and androidApp, iosApp/{App}.xcodeproj with a
# UI test target {App}UITests). Verify both report paths on the installed AGP
# and Xcode.
#
#   case "$PLATFORM" in
#     android)
#       # A booted device is reused; otherwise one boots, for at most 240 s. With two
#       # devices attached, the tests run on both.
#       attached() { adb devices | awk 'NR > 1 && $2 == "device" { n++ } END { exit !n }'; }
#       if ! attached; then
#         emulator -avd "$E2E_AVD" -no-window -no-audio -no-boot-anim >/dev/null 2>&1 &
#         for _ in $(seq 120); do
#           [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ] && break
#           sleep 2
#         done
#       fi
#       attached || exit 75
#       rm -rf androidApp/build/outputs/androidTest-results
#       # E2E_TESTS as com.app.SomeTest#opens,com.app.SomeTest#closes
#       chosen="$(while IFS= read -r id; do
#           class="${id%.*}"
#           file="$(grep -rlE "class ${class##*.}([^A-Za-z0-9_]|$)" androidApp/src/androidTest \
#             | head -n 1)"
#           [ -z "$id" ] || [ -z "$file" ] \
#             || echo "$(sed -n 's/^package //p' "$file").${class##*.}#${id##*.}"
#         done <<<"${E2E_TESTS:-}" | paste -sd, -)"
#       [ -n "$chosen" ] || [ -z "${E2E_TESTS:-}" ] || exit 0
#       ./gradlew --console=plain :androidApp:connectedAndroidTest \
#         ${chosen:+"-Pandroid.testInstrumentationRunnerArguments.class=$chosen"}
#       status=$?
#       attached || exit 75   # it went away under the tests
#       find androidApp/build/outputs/androidTest-results/connected -name '*.xml' \
#         -exec cp {} "$REPORTS" \;
#       exit "$status" ;;
#     ios)
#       # For XCTest text output only. Other runners need their own progress events.
#       # For a short call use device_time.py ID xcrun simctl ... or ... ID adb -s ID ...
#       # On 124 preserve diagnostics, check the held device and retry only after recovery.
#       # A missing destination gives 75 (device unavailable). DEVICE_COMMAND_TIMEOUT limits one
#       # device call (120 s). DEVICE_IDLE_TIMEOUT limits setup, gaps and teardown (240 s each).
#       # DEVICE_CASE_TIMEOUT limits an unmatched test start (1800 s). Use positive seconds above the
#       # slowest successful operation, gap and test under load. Keep builds separate, with no suite cap.
#       # Existing projects port the iOS example in templates/review/project/e2e.sh into .review/e2e.sh.

#       # Pass the reserved ID. Under an exclusive platform hold, use this project's
#       # dedicated simulator. Never fall back to another project's running device.
#       timer=CodingStandards/templates/review/lib/device_time.py
#       udid="$(python3 "$timer" ios xcrun simctl list devices booted -j | jq -er --arg id "${E2E_IOS_UDID:-}" \
#         --arg name "{App} Tests" '[.devices[][] | select(if $id == "" then .name == $name
#           else .udid == $id end) | .udid] | select(length == 1) | .[]')" || exit 75
#       chosen=()   # E2E_TESTS as -only-testing:{App}UITests/SomeUITests/test_opens
#       while IFS= read -r id; do
#         [ -z "$id" ] || ! grep -rqF "func ${id##*.}(" iosApp/{App}UITests \
#           || chosen+=("-only-testing:{App}UITests/${id%.*}/${id##*.}")
#       done <<<"${E2E_TESTS:-}"
#       [ "${#chosen[@]}" -gt 0 ] || [ -z "${E2E_TESTS:-}" ] || exit 0
#       derived=()
#       [ -z "${REVIEW_OUTPUTS:-}" ] || derived=(-derivedDataPath "$REVIEW_OUTPUTS/DerivedData")
#       app=(${derived[@]+"${derived[@]}"} -project iosApp/{App}.xcodeproj -scheme {App}
#            -destination "id=$udid")
#       xcodebuild build-for-testing "${app[@]}" || exit $?
#       # Budget each gap separately. Set DEVICE_CASE_TIMEOUT above the slowest case.
#       python3 "$timer" "$udid" xcodebuild test-without-building "${app[@]}" \
#         -parallel-testing-enabled NO -resultBundlePath "$REPORTS/r.xcresult" \
#         ${chosen[@]+"${chosen[@]}"}
#       status=$?
#       [ "$status" -ne 124 ] || exit 124
#       python3 "$timer" "$udid" xcrun simctl list devices booted | grep -qF "$udid" || exit 75   # it went away
#       xcrun xcresulttool get test-results tests --path "$REPORTS/r.xcresult" | jq -r '
#         def cases($suite): if .nodeType == "Test Case" then {suite: $suite, name, result}
#           else ((if .nodeType == "Test Suite" then .name else $suite end) as $s
#                 | .children[]? | cases($s)) end;
#         "<testsuite hostname=\"ios\">",
#         ([.testNodes[] | cases("")][]
#          | "<testcase classname=\"\(.suite)\" name=\"\(.name)\">"
#            + (if .result == "Failed" then "<failure/>"
#               elif .result == "Skipped" then "<skipped/>" else "" end)
#            + "</testcase>"),
#         "</testsuite>"' >"$REPORTS/r.xml"
#       exit "$status" ;;
#   esac
#
# Other stacks — one platform, app:
#   pytest tests/e2e --junitxml="$REPORTS/r.xml"
#   gotestsum --junitfile "$REPORTS/r.xml" -- ./e2e/...
#   PLAYWRIGHT_JUNIT_OUTPUT_NAME="$REPORTS/r.xml" npx playwright test --reporter=junit
