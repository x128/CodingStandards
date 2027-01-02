#!/usr/bin/env bash
set -uo pipefail
LIB_DIR="$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)" || exit 1
WORK="$(mktemp -d)" || exit 1
trap 'rm -rf "$WORK"' EXIT
cd "$WORK" || exit 1
FAILURES=0

holds() {
  local name="$1"; shift
  if "$@"; then
    echo "ok    $name"
  else
    echo "FAIL  $name"
    FAILURES=$((FAILURES + 1))
  fi
}

batch_case() (
  set -eo pipefail
  . "$LIB_DIR/common.sh"
  mkdir -p "$WORK/batch/.review/runs"
  cd "$WORK/batch"
  TASK_ID=T-001
  refuse() { exit 7; }
  task_landed_at() { echo 0; }
  tracker_tasks() { echo "$open_tasks"; }
  open_tasks='["T-002"]'
  echo '{"id":"T-001","exit_criteria":[{"text":"start","verified_by":"startup.log:1"},
    {"text":"scan","deferred":{"id":"D1","reason":"reader offline","check":"scan card",
     "when":"reader attached","task":"T-002"}}]}' >task
  criteria_verified task
  criteria_summary task >summary
  jq '.left = [{"by":"human","task":"T-003","what":"start","why":"new scope"}]
      | .exit_criteria[0].verified_by = "manual"' task >moved
  criteria_summary moved >moved-summary
  items="$(merge_checks task T-001)"
  jq 'del(.exit_criteria[1].deferred.task)' task >missing
  if (criteria_verified missing); then exit 1; fi
  open_tasks='[]'
  if (criteria_verified task); then exit 1; fi
  open_tasks='["T-002"]'
  owe_after_merge T-001 fixture/1 1 main "$items"
  owe_after_merge T-001 fixture/1 1 main "$items"
  list=.review/runs/after-merge-T-001
  jq -e '.items | length == 1 and .[0].id == "D1"' "$list/owed.json" >/dev/null
  after_merge_unsettled | jq -se 'length == 1' >/dev/null
  echo '[{"id":"D1","verdict":"pass","evidence":"card read"}]' >"$list/results.json"
  after_merge_unsettled | jq -se 'length == 0' >/dev/null
  python3 -B - "$LIB_DIR" <<'BATCH'
import json, runpy, sys
from pathlib import Path
gate = runpy.run_path(str(Path(sys.argv[1]) / "as-asked.py"))
parts = [Path("task").read_text()]
done = {"thing": "start", "state": "done", "where": "startup.log:1"}
later = {"thing": "scan", "state": "deferred", "where": "reader offline"}
assert gate["outstanding"](parts, [done, later]) == ([], 1)
available = dict(later, state="missing", where="reader connected")
assert gate["outstanding"](parts, [done, available])[0] == [available]
try:
    gate["outstanding"](parts, [later])
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError("an omitted verification counted as done")
BATCH
  jq '.exit_criteria[0].verified_by="TBD"' task >unchecked
  if (criteria_verified unchecked); then exit 1; fi
)
batch_case
holds "external checks survive a batch and require evidence" test "$?" = 0
holds "a deferred criterion is counted separately" test "$(cat "$WORK/batch/summary")" = "Exit-Criteria: 1 verified, 1 to check after the merge"
holds "a transfer does not settle a deferral" test "$(cat "$WORK/batch/moved-summary")" = "Exit-Criteria: 0 verified, 1 transferred, 1 to check after the merge"

# A task may name a manual case before /qa identifies the person who can verify it.
manual_case() (
  set -eo pipefail
  . "$LIB_DIR/common.sh"
  cd "$WORK/manual-case"
  task_landed_at() { echo 10; }
  refuse() { exit 7; }
  TASK_ID=T-001
  mkdir -p .review/runs/a
  folder=.review/runs/a
  echo '{"id":"T-001","exit_criteria":[{"text":"scan","verified_by":" Manual : TC-004 "}]}' >task
  cp task original
  echo '{"task":"T-001","time":20,"failures":[],"counts":{"regression":1},
    "items":[{"id":"TC-004","verdict":"regression","reason":"reader","check":"scan a card"}]}' >"$folder/qa.json"
  code=0
  (criteria_verified task) || code=$?
  test "$code" = 7
  jq '.work="checked"' "$folder/qa.json" >next
  mv next "$folder/qa.json"
  criteria_verified task
  test "$(criteria_summary task)" = "Exit-Criteria: 0 verified, 1 left to regression testing"
  task_for_review task | jq -e '.exit_criteria[0].verified_by == "regression: TC-004"' >/dev/null
  cmp task original
  records='[{"time":20,"work":"old"},{"time":20,"work":"checked"}]'
  if qa_work_matches checked <<<"$records"; then exit 1; fi
  if jq 'reverse' <<<"$records" | qa_work_matches checked; then exit 1; fi
  jq '.[0].time=19' <<<"$records" | qa_work_matches checked
  jq '.items[0].id="TC-004: iOS"' "$folder/qa.json" >next
  mv next "$folder/qa.json"
  jq '.exit_criteria[0].verified_by="manual: TC-004: iOS"' task >qualified
  task_for_review qualified | jq -e '.exit_criteria[0].verified_by == "regression: TC-004: iOS"' >/dev/null
  jq '.items[0].id="TC-004 on a tablet"' "$folder/qa.json" >next
  mv next "$folder/qa.json"
  jq '.exit_criteria[0].verified_by="manual: TC-004 on a tablet"' task >qualified
  task_for_review qualified | jq -e '.exit_criteria[0].verified_by == "regression: TC-004 on a tablet"' >/dev/null
  jq '.exit_criteria[0].verified_by="TC-004"' task >bare
  criteria_verified bare
  test "$(criteria_summary bare)" = "Exit-Criteria: 0 verified, 1 left to regression testing"
  for ref in "manual: TC-005" "manual: TC-004, TC-005" \
             "TC-004 on a tablet, TC-005" "TC-005, TC-004 on a tablet"; do
    jq --arg ref "$ref" '.exit_criteria[0].verified_by=$ref' task >other
    code=0
    (criteria_verified other) || code=$?
    test "$code" = 7
  done
  jq '.items[0].id = "TC-004 (tablet)"' "$folder/qa.json" >next
  mv next "$folder/qa.json"
  jq '.exit_criteria += [{text:"return", verified_by:"manual: TC-004 (tablet)"}]' task >shared
  criteria_verified shared
  test "$(criteria_summary shared)" = "Exit-Criteria: 0 verified, 2 left to regression testing"
  test "$(regression_trailers "$(qa_regression_items T-001)")" = "Regression-Testing: TC-004 (tablet) — scan a card"
  before="$(qa_input | sha256_stdin)"
  mkdir .review/runs/review
  echo '{"task":"T-002"}' >.review/runs/review/meta.json
  echo '[{"by":"human","resolution":"accepted-as-is","finding_id":"TC-004"}]' \
    >.review/runs/review/escalations-answered.json
  test "$(qa_input | sha256_stdin)" = "$before"
  echo '{"task":"T-001"}' >.review/runs/review/meta.json
  test "$(qa_input | sha256_stdin)" != "$before"
  mv .review/runs/review/escalations-answered.json withdrawn-answer
  test "$(qa_input | sha256_stdin)" = "$before"
  echo '{"by":"human","answer":"accepted-as-is"}' >"$folder/open-answered.json"
  accepted="$(qa_input | sha256_stdin)"
  test "$accepted" != "$before"
  mv "$folder/open-answered.json" withdrawn
  test "$(qa_input | sha256_stdin)" = "$before"
  mkdir .review/runs/b
  jq '.task="T-002" | .time=21 | .items[0].verdict="pass" | .counts={pass:1}' \
    "$folder/qa.json" >.review/runs/b/qa.json
  test "$(qa_input | sha256_stdin)" = "$before"
  jq '.task="T-001" | .work="changed" | .items[0].id="TC-005"' .review/runs/b/qa.json >next
  mv next .review/runs/b/qa.json
  code=0
  (criteria_verified task) || code=$?
  test "$code" = 7
  jq '.exit_criteria[0].verified_by="regression: TC-004 (tablet)"' task >explicit
  code=0
  (criteria_verified explicit) || code=$?
  test "$code" = 7
  qa_regression_items T-001 | jq -e 'length == 1 and .[0].earlier' >/dev/null
  for claim in "TC-004 (scan succeeded in recording.mp4), TC-005" \
               "manual: TC-004: showed red for TC-004, TC-005" \
               "manual: TC-004 showed red for TC-004, TC-005, and TC-006 in the recording" \
               "manual: TC-004 passed, TC-005 passed" "manual: TC-004 on iOS passed" "manual: TC-004 (passed)" \
               "manual: TC-004 on iOS showed the home screen" "manual: TC-004 (home screen appeared)" \
               "manual: TC-004 (unknown device)"; do
    jq --arg claim "$claim" '.exit_criteria[0].verified_by=$claim' task >claim
    task_for_review claim | cmp - claim
  done
  jq '.task="T-001" | .items[0].id="TC-004"' .review/runs/b/qa.json >next
  mv next .review/runs/b/qa.json
  test "$(qa_input | sha256_stdin)" != "$before"
  jq '.items[0].id="TC-004 (tablet)"' .review/runs/b/qa.json >next
  mv next .review/runs/b/qa.json
  task_for_review task | jq -e --slurpfile original task '. == $original[0]' >/dev/null
  # Only two current platforms are ambiguous. A pass on old work has no vote.
  jq '.items[0].id="TC-004 on Android" | .work="old"' .review/runs/b/qa.json >next
  mv next .review/runs/b/qa.json
  jq '.time=22 | .work="new"' "$folder/qa.json" >next
  mv next "$folder/qa.json"
  criteria_verified task
  task_for_review task | jq -e '.exit_criteria[0].verified_by == "regression: TC-004 (tablet)"' >/dev/null
  jq '.items[0].id="TC-004 on Android" | .work="old" | .time=21' "$folder/qa.json" >.review/runs/b/qa.json
  criteria_verified task
  pending="$(qa_regression_items T-001)"
  jq -e 'length == 2 and (map(select(.earlier).id) == ["TC-004 on Android"])
    and (map(select(.earlier | not).id) == ["TC-004 (tablet)"])' <<<"$pending" >/dev/null
  regression_trailers "$pending" | grep -q 'TC-004 on Android .*still open from earlier work'
  jq '.work="new"' .review/runs/b/qa.json >next
  mv next .review/runs/b/qa.json
  code=0
  (criteria_verified task) || code=$?
  test "$code" = 7
)
mkdir "$WORK/manual-case"
manual_case
holds "only current QA can connect a manual case to a user check" test "$?" = 0

[ "$FAILURES" -eq 0 ] || exit 1
