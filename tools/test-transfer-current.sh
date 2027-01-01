#!/usr/bin/env bash
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
git init -q
. "$lib/common.sh"
refuse() { echo "$2";exit "$1"; }
mkdir -p .review/runs/{failed,now,auto} qa
echo '{"task":"T-001","time":1,"failures":[{"case":"TC-001"}]}' >.review/runs/failed/qa.json
echo '{}' >.review/runs/auto/meta.json
echo '{"autotests":"auto"}' >.review/runs/now/meta.json
printf '### T-001: Active\n### T-002: Repair iOS clipping\n' >TASK_TRACKER.md
cat >.review/e2e.sh <<'HARNESS'
#!/bin/sh
echo '<testsuite><testcase classname="Preview" name="title"/></testsuite>' >"$2/test.xml"
HARNESS
chmod +x .review/e2e.sh
scenario() {
  printf '%s\n' "- **TC-001 Preview.** $1 — e2e: \`Preview.title\` — task: T-002" >qa/test-cases.md
}
scenario 'Title fits on iOS.'
"$lib/e2e-gate.sh" run .review/runs/auto T-001
jq -e --argjson words "$(case_digests)" '.status == "pass" and .qa_failures == ["TC-001"] and .cases == $words' .review/runs/auto/e2e.json
cp "$(run_e2e_record .review/runs/auto)" .review/runs/now/e2e.json
(qa_failures_proven .review/runs/now T-001) || exit 1
scenario 'Export finishes on Android.'
marks_checked_by_run .review/runs/now
for run in now auto; do
  [ "$run" = now ] || mv .review/runs/now review
  rc=0
  (qa_failures_proven ".review/runs/$run" T-001) >result 2>&1 || rc=$?
  echo "$run exit $rc"
  cat result
  test "$rc" = 7
  grep -Fq 'words changed since /qa failed it: TC-001' result
done
