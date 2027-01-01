#!/usr/bin/env bash
# Run the landing decision against temporary project records, without a device.
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT

trial() (
  cd "$(mktemp -d "$project/case.XXXXXXXX")"
  git init -q
  . "$lib/common.sh"
  refuse() { echo "$2"; exit "$1"; }
  mkdir -p .review/runs/{failed,now} qa
  printf '{"task":"T-001","time":%s,"failures":[{"case":"TC-001"}]}\n' "${8-1}" >.review/runs/failed/qa.json
  echo '{}' >.review/runs/now/meta.json
  printf '### T-001: Active\n### T-002: Other\n### T-003: Old\n**Status** Done\n' >TASK_TRACKER.md
  echo 'class Suite { @Ignore("T-002: TC-001") fun open() {} }' >Suite.kt
  local name=$1 expected=$2 before=$3 current=$4 transfer=$5 reply=$6 status=0
  printf '%s\n' "- **TC-001 Open.** Open a page. — e2e: \`Suite.open\` ${transfer:+— task: $transfer}" \
    >qa/test-cases.md
  printf '{"task":"T-001","time":2,"qa_failures":["TC-001"],"results":%s}' "$before" \
    >.review/runs/failed/e2e.json
  printf '{"task":"T-001","time":%s,"results":%s}' "${7-3}" "$current" >.review/runs/now/e2e.json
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
)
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

pass='{"android":{"passed":["Suite.open"]}}'
trial "stale pass" 7 "$red" "$pass" "" "" 1
trial "simultaneous outcome" 7 "$red" "$pass" "" "" 2
trial "unknown time" 7 "$red" "$pass" "" "" null
trial "copied stale pass" 7 "$red" "$pass" "" "" '4,"kept":{"time":1}'
trial "copied recent pass" 0 "$red" "$pass" "" "" '5,"kept":{"time":3}'
trial "failure reopened after pass" 7 "$red" "$pass" "" "" 3 4
trial "repaired again" 0 "$red" "$pass" "" "" 5 4
trial "undated QA failure" 7 "$red" "$pass" "" "" 5 null

manual_trial() (
  local name="$1" expected="$2" failed="$3" checked="$4" status=0
  cd "$(mktemp -d "$project/manual.XXXXXXXX")"
  git init -q
  . "$lib/common.sh"
  refuse() { echo "$2"; exit "$1"; }
  mkdir -p .review/runs/{failed,now} qa
  echo '### T-001: Active' >TASK_TRACKER.md
  echo '- **TC-001 Open.** Open a page. — manual: inspect on the phone' >qa/test-cases.md
  echo '{}' >.review/runs/now/meta.json
  printf '{"task":"T-001","time":%s,"work":"old","failures":[{"case":"TC-001"}]}' "$failed" \
    >.review/runs/failed/qa.json
  printf '{"task":"T-001","time":%s,"work":"new","failures":[]}' "$checked" >.review/runs/now/qa.json
  (qa_failures_proven .review/runs/now T-001) >result 2>&1 || status=$?
  if [ "$status" != "$expected" ] ||
     { [ "$status" = 7 ] && ! grep -Fq 'later /qa on other work: TC-001' result; }; then
    echo "FAIL  $name expected $expected, got $status"
    cat result
    exit 1
  fi
  echo "ok    $name"
)
manual_trial "later manual check" 0 1 2
manual_trial "undated manual failure" 7 null 2
manual_trial "undated manual check" 7 1 null
manual_trial "manual check with text timestamp" 7 1 '"2"'
manual_trial "simultaneous manual evidence" 7 2 2

(
  cd "$(mktemp -d "$project/case.XXXXXXXX")"
  git init -q
  . "$lib/common.sh"
  refuse() { echo "$2"; exit "$1"; }
  mkdir -p .review/runs/{failed,now} qa
  printf '{"task":"T-001","time":%s,"failures":[{"case":"TC-001"}]}\n' 1 >.review/runs/failed/qa.json
  echo '{}' >.review/runs/now/meta.json
  printf '### T-001: Active\n### T-002: Other\n### T-003: Old\n**Status** Done\n' >TASK_TRACKER.md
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
  marked_trial '[{"case":"TC-002","test":"Suite.open"}]' '["Suite.open"]' 0 "ordinary proof uses current test"
  marked_trial '[]' '["Suite.open"]' 0 "empty historical map uses current annotation"
  marked_trial '[{"case":"TC-001","test":"Suite.open"}]' '["Suite.open"]' 0 "same case"
  marked_trial '[{"case":"TC-002","test":"Suite.other"}]' '["Suite.open"]' 0 "unrelated annotation"
  marked_trial 'null' '["Suite.open"]' 0 "legacy run"
  # Ordinary proof must still cover every failing test on the current case.
  echo '- **TC-001 Open.** Open a page. — e2e: `Suite.open`, `Suite.close`' >qa/test-cases.md
  test "$(case_tests TC-001 | wc -l)" -eq 2
  marked_trial '[{"case":"TC-001","test":"Suite.open"},{"case":"TC-002","test":"Suite.close"}]' \
    '["Suite.open","Suite.close"]' 7 "ordinary proof still requires both tests"
  case_digests >.review/runs/failed/cases.json
  sed 's/TC-001/TC-003/' qa/test-cases.md >updated
  mv updated qa/test-cases.md
  marked_trial '[{"case":"TC-001","test":"Suite.open"}]' '["Suite.open"]' 0 "renumbered case"
)
