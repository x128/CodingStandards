#!/usr/bin/env bash
# A project harness can swallow a command's exit status or leave a passing report.
set -euo pipefail
export LIB_DIR=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
mkdir project bin
export CALLS="$tmp/calls" E2E_REPEAT_PAUSE=0 DEVICE_LOCK_DIR="$tmp/locks"
export PATH="$tmp/bin:$PATH"
for name in xcrun adb xcodebuild; do
  printf '#!/bin/sh\nexit 99\n' >"bin/$name"
  chmod +x "bin/$name"
done
cd project
git init -q
mkdir .review
echo 'SDKROOT = iphoneos; productType = "com.apple.product-type.application";' >Demo.pbxproj
echo 'android.intent.category.LAUNCHER' >AndroidManifest.xml
printf 'E2E_LOCK=off\nMIN_FREE_GB=1\n' >.review/land.conf
echo '.review/runs/' >.gitignore
cat >.review/e2e.sh <<'DRIVER'
#!/bin/bash
echo "$1" >>"$CALLS"
if [ "${TRANSIENT:-}" = yes ]; then
  [ "$(grep -cx "$1" "$CALLS")" -gt 1 ] || exit 75
  printf '<testsuite><testcase classname="%s" name="opens"/></testsuite>\n' "$1" >"$2/test.xml"
  exit 0
fi
if [ "$1" = ios ]; then
  python3 "$LIB_DIR/device_time.py" A xcrun simctl bootstatus B
  # The parent must not give this report credit.
  echo '<testsuite><testcase classname="Example" name="opens"/></testsuite>' >"$2/test.xml"
else
  export REVIEW_COMMAND_GATE=999:old
  python3 "$LIB_DIR/device_time.py" emulator-5554 adb -s emulator-5554 get-state
fi
DRIVER
chmod +x .review/e2e.sh
git add .
git -c user.name=Tester -c user.email=test@example.org commit -qm base
run=.review/runs/test
code=0
"$LIB_DIR/e2e-gate.sh" run "$run" T-1 || code=$?
cat "$CALLS"
jq -c '[.status,.reasons,.results.ios.passed]' "$run/e2e.json"
test "$code" = 75
test "$(sort "$CALLS")" = $'android\nios'
jq -e '.status == "environment" and .results.ios.passed == []
       and .results.ios.exit == 75 and .results.android.exit == 75
       and any(.reasons[]; contains("A: command does not address"))
       and any(.reasons[]; contains("emulator-5554: cannot verify"))' "$run/e2e.json"

# A transient tool outage without a reservation failure still gets its normal retry.
: >"$CALLS"
TRANSIENT=yes "$LIB_DIR/e2e-gate.sh" run "$run" T-1
test "$(sort "$CALLS")" = $'android\nandroid\nios\nios'
jq -e '.status == "pass" and .results.ios.passed == ["ios.opens"]
       and .results.android.passed == ["android.opens"]' "$run/e2e.json"
