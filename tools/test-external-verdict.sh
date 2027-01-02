#!/usr/bin/env bash
# Render the real description and validate the saved approval against changed inputs.
set -eo pipefail
LIB_DIR="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
. "$LIB_DIR/common.sh"
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT
cd "$SCRATCH"
git init -q
(
  REVIEW_INPUT=. ASKED_PASSED=approval
  checks_snapshot() { echo snapshot; }
  sed -n '/^# An unavailable prerequisite/,/^fi$/p' "$LIB_DIR/publish.sh" >expiry.sh
  touch approval snapshot.checked
  echo '{"exit_criteria":[{"text":"Scan","verified_by":"scan.log"}]}' >task
  . ./expiry.sh
  test -f approval && test -f snapshot.checked || exit 1
  echo '{"exit_criteria":[{"text":"Scan","deferred":{"reason":"offline"}}]}' >task
  . ./expiry.sh
  test ! -e approval && test ! -e snapshot.checked || exit 1
)
(
  REVIEW_DIR=. TASK_FILE=task.json
  sed -n '/^LANDING=/,/^PR_URL=/p' "$LIB_DIR/task-run.sh" >first-step.sh
  for level in on pr merge; do
    echo "LANDING=$level" >land.conf
    echo '{"id":"T-001","exit_criteria":[{"text":"Scan card"}]}' >task.json
    . ./first-step.sh 2>warning
    grep -Fq 'Scan card' warning
  done
)
(
  task_for_review() { cat "$1"; }
  task_landed_at() { echo 0; }
  refuse() { echo "$2" >&2; exit 7; }
  qa_records_of() {
    jq -nc --arg work "$work" --arg verdict "$verdict" '[{run:"qa",time:1,work:$work,
      items:[{id:"build",verdict:$verdict,reason:"needs main",check:"build main"}]}]'
  }
  for verdict in after_merge regression; do
    label='after the merge'
    if [ "$verdict" = regression ]; then label=regression; fi
    jq -n --arg ref "$label: build" '{id:"T-001",exit_criteria:[{text:"Build",verified_by:$ref}]}' >ref
    work=current
    criteria_verified ref current
    work=old
    if (criteria_verified ref current) 2>error; then exit 1; fi
    grep -q 'names no item' error
  done
)
sed -n '/^write_body() {$/,/^}$/p' "$LIB_DIR/pr-post.sh" >render.sh
. ./render.sh
review_runs_on() { :; }
qa_records_of() { echo '[]'; }
task_landed_at() { echo 0; }
stage_times() { :; }
times_table() { :; }
qa_questions() { echo '[]'; }
qa_after_merge_items() { echo '[]'; }
qa_regression_items() { echo '[]'; }
tracker_tasks() { echo '["T-002"]'; }
squash_trailers() { echo "Task-Id: T-001"; }
turn_words() { :; }
qa_input() { echo "$evidence"; }
TASK_ID=T-001 TASK_FILE=task PR_URL=https://example.test/pull/1
HEAD_COMMIT=abc OPEN='{"headRefOid":"abc"}' evidence=first
echo '{"id":"T-001","exit_criteria":[{"text":"scan","deferred":{"id":"D1",
 "reason":"reader offline","check":"scan card","when":"reader attached","task":"T-002"}}]}' >task
assert_body() {
  write_body >body
  grep -Fq "$1" body
  test "$(grep -c 'Independent review accepted deferral' body)" = "$2"
}
assert_body "reader offline" 0
# Exercise the direct merge path before any standalone check has written a receipt.
(
  sed -n '/^checks_snapshot() {$/,/^}$/p; /^save_checks() {$/,/^}$/p;
    /^save_checks ||/,/^fi$/p' "$LIB_DIR/publish.sh" >direct.sh
  LIB_DIR="$SCRATCH"
  cat >pr-post.sh <<'POST'
#!/usr/bin/env bash
test "$1" = body && test "$3" = task || exit 1
printf '%s %s %s\n' "$CHECKED_KEY" "$CHECKED_DIGEST" "$CHECKED_QA" >posted
POST
  chmod +x pr-post.sh
  review_still_current() { echo current >reviewed; }
  HEAD_COMMIT=direct OPEN='{"headRefOid":"direct"}'
  MODE=merge PR_HEAD="$HEAD_COMMIT" PR_NUMBER=1 BASE=main
  ASKED_TASK="$(sha256_stdin <task)"
  QA_AT_REVIEW="$(qa_input | sha256_stdin)"
  AFTER_MERGE="$(merge_checks task T-001)"
  . ./direct.sh
  read -r CHECKED_KEY CHECKED_DIGEST CHECKED_QA <posted
  test -s reviewed
  assert_body 'Merge-Checks:' 1
  grep -Fq "Merge-Checks: $CHECKED_KEY $CHECKED_DIGEST" <<<"$MERGE_BODY"
)
mkdir -p .review/runs/merge-checks
file=".review/runs/merge-checks/$(printf '%s\n' "$PR_URL" "$HEAD_COMMIT" | sha256_stdin).json"
jq -n --arg url "$PR_URL" --arg hash "$(sha256_stdin <task)" \
  --argjson items "$(merge_checks task T-001)" \
  '{url:$url,head:"abc",task:"T-001",task_digest:$hash,items:$items}' >"$file"
echo "$(sha256_stdin <"$file") $(qa_input | sha256_stdin)" >"$file.checked"
assert_body "Merge-Checks:" 1
grep -Fq 'Independent review accepted deferral of D1 because reader offline.' body
grep -Fq 'Still due in T-002 when reader attached — scan card.' body
cat >joint.json <<'JSON'
{"tasks":{"T-001":{"checked":true,"head":"abc","tested":"abc","links":["#12"]}},
"failures":[{"task":"T-001","head":"abc","test":"badge","critical":false,"reason":"supplied",
"fix":"correct badge","followup":"#12"}],"followups":{"#12":{"open":true,"acceptance":["badge"]}}}
JSON
python3 "$LIB_DIR/batch_decisions.py" decide .git/joint-results joint.json >decision
jq -e '.decisions["T-001"].action=="review"' decision
assert_body 'Still due in T-002 when reader attached' 1
grep -Fxq -- '- Follow-up: #12 badge' body
read -r digest qa <"$file.checked"
mv "$file.checked" saved
CHECKED_KEY="$(basename "$file" .json)" CHECKED_DIGEST="$digest" CHECKED_QA="$qa" assert_body "Merge-Checks:" 1
mv saved "$file.checked"
OPEN='{"headRefOid":"def"}' assert_body "reader offline" 0
evidence=changed assert_body "reader offline" 0
echo ' ' >>task
assert_body "reader offline" 0
echo '{"id":"T-001","exit_criteria":[]}' >task
assert_body "None." 0
