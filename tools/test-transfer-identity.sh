#!/usr/bin/env bash
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
git init -q
. "$lib/common.sh"
refuse() { echo "$2";exit "$1"; }
mkdir -p .review/runs/{failed,now} qa
echo '{}' >.review/runs/now/meta.json
printf '### T-001: Active\n### T-002: Repair iOS clipping\n' >TASK_TRACKER.md
write_cases(){
 printf '%s\n' "- **TC-001 Preview.** $1 — e2e: \`Preview.title\`$2" '- **TC-002 Exit.** Close preview on Android. — e2e: `Preview.dismiss`' >qa/test-cases.md
}
write_cases 'Title fits on iOS.' ''
case_digests >.review/runs/failed/cases.json
echo '{"task":"T-001","time":1,"failures":[{"case":"TC-001"},{"case":"TC-002"}]}' >.review/runs/failed/qa.json
echo '{"task":"T-001","time":2,"qa_failures":["TC-001","TC-002"],"results":{"android":{"failed":["Preview.dismiss[1]"]},"ios":{"failed":["Preview.title"]}}}' >.review/runs/failed/e2e.json
trial(){
 local rc=0
 write_cases "$1" ' — task: T-002'
 jq -n --arg row "$2" '{task:"T-001",time:3,status:"pass",results:{android:{passed:[$row]},ios:{passed:["Preview.title"]}}}' >.review/runs/now/e2e.json
 (qa_failures_proven .review/runs/now T-001) >result 2>&1 || rc=$?
 if [ "$rc" != "$3" ] || { [ "$rc" = 7 ] && ! grep -Fq "$4" result; }; then
   cat result
   exit 1
 fi
 echo "ok $1 $2 $3"
}
trial 'Title fits on iOS.' 'Preview.dismiss[0]' 7 TC-002
trial 'Title fits on iOS.' 'Preview.dismiss[1]' 0
trial 'Export finishes on Android.' 'Preview.dismiss[1]' 7 'words changed since /qa failed it: TC-001'
# Restoring the original wording after an intervening pass is a valid transfer.
mkdir .review/runs/between
write_cases 'Export finishes on Android.' ''
jq -n --argjson cases "$(case_digests)" '{task:"T-001",time:2.5,cases:$cases,qa_failures:["TC-001"],status:"pass",results:{ios:{passed:["Preview.title"]}}}' >.review/runs/between/e2e.json
trial 'Title fits on iOS.' 'Preview.dismiss[1]' 0
mkdir .review/runs/legacy
echo '{"task":"T-001","time":2.9,"failures":[{"case":"TC-001"}]}' >.review/runs/legacy/qa.json
trial 'Title fits on iOS.' 'Preview.dismiss[1]' 0
mv .review/runs/legacy legacy
mv .review/runs/between intervening
# A later QA failure must not mask earlier evidence in either location.
mkdir .review/runs/new
echo '{"task":"T-001","time":2.5,"failures":[{"case":"TC-001"}]}' >.review/runs/new/qa.json
write_cases 'Export finishes on Android.' ''
case_digests >.review/runs/new/cases.json
trial 'Export finishes on Android.' 'Preview.dismiss[1]' 7 'TC-001 (as recorded in failed)'
mv .review/runs/failed/cases.json saved
jq --slurpfile cases saved '.cases = $cases[0]' .review/runs/failed/e2e.json >tmp
mv tmp .review/runs/failed/e2e.json
trial 'Export finishes on Android.' 'Preview.dismiss[1]' 7 'TC-001 (as recorded in failed)'
mv .review/runs/new newer
trial 'Export finishes on Android.' 'Preview.dismiss[1]' 7 'words changed since /qa failed it: TC-001'
trial 'Title fits on iOS.' 'Preview.dismiss[1]' 0
# The current test name belonged to another case when the changed wording was recorded.
mkdir .review/runs/middle
write_cases 'Export finishes on Android.' ''
sed 's/Preview.dismiss/Preview.renamed/' qa/test-cases.md >updated
mv updated qa/test-cases.md
middle_cases="$(case_digests)"
middle_marks="$(case_marks | marks_json)"
write_cases 'Title fits on iOS.' ' — task: T-002'
sed 's/Preview.title/Preview.renamed/' qa/test-cases.md >updated
mv updated qa/test-cases.md
middle_trial() {
  local rc=0
  jq -n --argjson cases "$middle_cases" --argjson marks "$middle_marks" --argjson results "$1" \
    '{task:"T-001",time:2.5,cases:$cases,marks:$marks,qa_failures:["TC-001"],results:$results}' \
    >.review/runs/middle/e2e.json
  (qa_failures_proven .review/runs/now T-001) >result 2>&1 || rc=$?
  echo "middle $1 exit $rc"
  cat result
  test "$rc" = "$2"
  [ "$rc" = 0 ] || grep -Fq 'TC-001 (as recorded in middle)' result
}
middle_trial '{"ios":{"passed":["Preview.title"]}}' 0
middle_trial '{"ios":{"failed":["Preview.renamed"]}}' 0
middle_trial '{"ios":{"failed":["pkg.Preview.title[2]"]}}' 7
mv .review/runs/middle middle
# A change of automation alone must not change the scenario.
sed 's/Preview.title/Preview.renamed/' qa/test-cases.md >updated
mv updated qa/test-cases.md
(qa_failures_proven .review/runs/now T-001) || exit 1
echo "ok renamed automation"
sed 's/Title fits on iOS./Export finishes on Android./' qa/test-cases.md >updated
mv updated qa/test-cases.md
rc=0
(qa_failures_proven .review/runs/now T-001) >result 2>&1 || rc=$?
test "$rc" = 7
grep -Fq 'words changed since /qa failed it: TC-001' result
echo "ok replaced scenario and automation"
# A newer failing run under the new test name cannot replace the original evidence.
mkdir .review/runs/replaced
jq -n --argjson cases "$(case_digests)" '{task:"T-001",time:2.5,cases:$cases,
  qa_failures:["TC-001"],results:{ios:{failed:["Preview.renamed"]}}}' >.review/runs/replaced/e2e.json
rc=0
(qa_failures_proven .review/runs/now T-001) >result 2>&1 || rc=$?
test "$rc" = 7
grep -Fq 'words changed since /qa failed it: TC-001' result
echo "ok later failure cannot replace original"
mv saved .review/runs/failed/cases.json
write_cases 'Title fits on iOS.' ' — task: T-002'
sed 's/TC-001/TC-003/' qa/test-cases.md >updated
mv updated qa/test-cases.md
(qa_failures_proven .review/runs/now T-001) || exit 1
echo "ok renumbered scenario"
