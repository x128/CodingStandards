#!/usr/bin/env bash
# Run the landing decision against temporary project records, without a device.
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
git init -q
. "$lib/common.sh"
refuse() { echo "$2"; exit "$1"; }
mkdir -p .review/runs/{failed,now} qa
echo '{"task":"T-001","time":1,"failures":[{"case":"TC-001"}]}' >.review/runs/failed/qa.json
echo '{}' >.review/runs/now/meta.json
printf '### T-001: Active\n### T-002: Other\n### T-003: Old\n**Status** Done\n' >TASK_TRACKER.md
echo 'class Suite { @Ignore("T-002: TC-001") fun open() {} }' >Suite.kt

trial() {
  local name=$1 expected=$2 before=$3 current=$4 transfer=$5 reply=$6 status=0
  printf '%s\n' "- **TC-001 Open.** Open a page. — e2e: \`Suite.open\` ${transfer:+— task: $transfer}" \
    >qa/test-cases.md
  printf '{"task":"T-001","time":2,"qa_failures":["TC-001"],"results":%s}' "$before" \
    >.review/runs/failed/e2e.json
  printf '{"task":"T-001","time":3,"results":%s}' "$current" >.review/runs/now/e2e.json
  if [ -n "$reply" ]; then
    printf '[{"finding_id":"TC-001","resolution":"%s","by":"human"}]' "$reply" \
      >.review/runs/now/escalations-answered.json
  else
    rm -f .review/runs/now/escalations-answered.json
  fi
  (qa_failures_proven .review/runs/now T-001) >result 2>&1 || status=$?
  if [ "$status" != "$expected" ] ||
     { [ "$status" = 7 ] && ! grep -Fq 'seen red, then green: TC-001' result; }; then
    echo "FAIL  $name expected $expected, got $status"
    cat result
    exit 1
  fi
  echo "ok    $name"
}
red='{"android":{"failed":["Suite.open"]}}'
both='{"android":{"failed":["Suite.open"]},"ios":{"failed":["Suite.open"]}}'
mixed='{"android":{"skipped":["Suite.open"]},"ios":{"passed":["Suite.open"]}}'
trial "approval alone" 7 "$red" "$red" "" accepted-as-is
trial "deferral alone" 7 "$red" "$red" "" deferred
trial "skipped on the failing platform" 7 "$red" "$mixed" "" ""
trial "absent on the failing platform" 7 "$red" '{"ios":{"passed":["Suite.open"]}}' "" ""
trial "only one platform fixed" 7 "$both" "$mixed" "" ""
trial "both platforms fixed" 0 "$both" \
  '{"android":{"passed":["Suite.open"]},"ios":{"passed":["Suite.open"]}}' "" ""
trial "different parameter" 7 '{"app":{"failed":["Suite.open[0]"]}}' \
  '{"app":{"skipped":["Suite.open[0]"],"passed":["Suite.open[1]"]}}' "" ""
trial "same parameter" 0 '{"app":{"failed":["Suite.open[0]"]}}' \
  '{"app":{"passed":["Suite.open[0]"]}}' "" ""
trial "explicit transfer" 0 "$red" "$mixed" T-002 ""
trial "closed transfer" 7 "$red" "$mixed" T-003 ""
trial "unknown transfer" 7 "$red" "$mixed" T-999 ""
trial "self transfer" 7 "$red" "$mixed" T-001 ""
# A test may have belonged to a different case at the time it failed.
echo '- **TC-001 Open.** Open a page. — e2e: `Suite.open`' >qa/test-cases.md
echo '{"task":"T-001","time":3,"results":{"ios":{"passed":["Suite.open"]}}}' >.review/runs/now/e2e.json
marked_trial() {
  local rc=0
  jq -n --argjson marks "$1" --argjson failed "$2" \
    '{task:"T-001",time:2,qa_failures:["TC-001"],marks:$marks,results:{ios:{failed:$failed}}}' \
    >.review/runs/failed/e2e.json
  (qa_failures_proven .review/runs/now T-001) >result 2>&1 || rc=$?
  if [ "$rc" != "$3" ]; then cat result; echo "FAIL $4 got $rc"; exit 1; fi
  echo "ok    $4"
}
marked_trial '[{"case":"TC-002","test":"Suite.open"}]' '["Suite.open"]' 7 "foreign failure"
marked_trial '[]' '["Suite.open"]' 7 "no recorded match"
marked_trial '[{"case":"TC-001","test":"Suite.open"}]' '["Suite.open"]' 0 "same case"
marked_trial 'null' '["Suite.open"]' 0 "legacy run"
# The current case now lists both tests, but only one failure belonged to it.
echo '- **TC-001 Open.** Open a page. — e2e: `Suite.open`, `Suite.close`' >qa/test-cases.md
test "$(case_tests TC-001 | wc -l)" -eq 2
marked_trial '[{"case":"TC-001","test":"Suite.open"},{"case":"TC-002","test":"Suite.close"}]' \
  '["Suite.open","Suite.close"]' 0 "separate failures"
case_digests >.review/runs/failed/cases.json
sed 's/TC-001/TC-003/' qa/test-cases.md >updated
mv updated qa/test-cases.md
marked_trial '[{"case":"TC-001","test":"Suite.open"}]' '["Suite.open"]' 0 "renumbered case"
