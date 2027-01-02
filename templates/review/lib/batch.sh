#!/usr/bin/env bash
# batch.sh regression: one full run on the merged base, shared by its worktrees.
# batch.sh red|green <review-dir> <finding-id> <failure-text> [--also path]... <test-command> [arguments...]: reproduce and
# retest the accepted findings with the same focused test, before landing the fix.
set -euo pipefail
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
. "$LIB_DIR/common.sh"
names_next_step

# batch.sh decide <joint-report.json> routes work only. Every PR keeps its own checks.
if [ "${1:-}" = decide ]; then
  if [ "${2:-}" = --help ]; then
    cat <<'GUIDE'
For joint checks run `batch.sh decide <joint-report.json>`. Keep every observed failure.
Supply `tasks` by ID with head, tested commit, checked flag, dependencies (`depends`) and PR
links (`links`, task IDs). Supply `failures` with task, head, test, critical, reason, fix and
followup. For unknown ownership list possible tasks in `candidates`. Supply `followups` by ID
with open flag and acceptance test IDs. Use the result to route work to individual PRs.
For a partial rerun list only tests actually checked again in each task’s `rechecked` array.
Use full commit IDs. The decision follows each task across worktrees. After a repair or changed
evidence rerun the decision for affected tasks. For each shared failure record the test ID as
`- Acceptance: <test>` in the open follow-up. Publication checks it and the PR reference.
Review still requires current evidence for that task. Record the
agreed severity and reason. Return only the task with a critical failure for repair. For a
confirmed noncritical failure with a known fix, open a small follow-up before merging. Include
the failing test in its acceptance criteria and link the issue from the PR. Related fixes may
share one issue. Use the tracker task ID or #number for a GitHub issue in this repository.
Verify the open issue and links again at merge. Never report a failure as green.
Keep missing checks, stale evidence, unresolved decisions or dependencies pending only where
affected. Recheck affected work after removing a task. Merge independent verified work promptly.
For a completed end-to-end run in a PR project with a file tracker, record each transferred
failure in the run's `e2e-transfers.json` array. Use the run's `task`, `fingerprint`, `platform`
and failed `test`, the confirmed `"critical": false`, its `reason`, known `fix` and open task ID
in `followup`. Record `- Acceptance: <platform> <test>` there. The PR lists those transfers.
GUIDE
    exit 0
  fi
  exec python3 "$LIB_DIR/batch_decisions.py" decide \
    "$(git rev-parse --git-common-dir)/joint-results" "${2:?provide the joint report}"
fi

config=.review/land.conf
head=$(git rev-parse HEAD)
die() { halt 1 "$1" loop "$2"; }

case "${1:-}" in
  copy|tidy) exec python3 -B "$LIB_DIR/copies.py" "$(device_lock_dir "$config")" "$@" ;;
esac
if [ "${1:-}" = regression ]; then
  run=".review/runs/batch-$head"
  shared="$(git rev-parse --git-common-dir)/batch-$head"
  if [ "$#" = 1 ]; then
    # Hold the lock across exec. Closing the process also releases it after interruption.
    python3 -c 'import fcntl, os, sys
lock = open(sys.argv[1], "a")
fcntl.flock(lock, fcntl.LOCK_EX)
os.set_inheritable(lock.fileno(), True)
os.execv(sys.argv[2], sys.argv[2:])' "$shared.lock" "$LIB_DIR/batch.sh" regression "$head"
    exit 0
  fi
  remote=$(resolve_remote "$config")
  base=$(resolve_base_branch "$config" "$remote")
  git fetch -q "$remote" "refs/heads/$base"
  [ "$head" = "$2" ] && [ "$head" = "$(git rev-parse FETCH_HEAD)" ] &&
    [ -z "$(git status --porcelain)" ] ||
    die "Regression needs a clean copy of the merged base" "use a clean worktree at $remote/$base"
  mkdir -p "$run"
  if [ -s "$shared" ]; then
    previous=$(cat "$shared")
    if [ -s "$previous/e2e.json" ] && jq -e --arg head "$head" \
         --slurpfile result "$previous/e2e.json" '.head == $head and .status == $result[0].status
           and (.status == "pass" or .status == "red") and $result[0].chosen != true' \
         "$previous/regression.json" >/dev/null 2>&1; then
      echo "Regression already ran on $head. Resume QA from $previous"
      jq -e '.status == "pass"' "$previous/regression.json" >/dev/null ||
        halt 2 "Regression failed on $head" loop "file each failure as new work and resume batch QA"
      exit 0
    fi
  fi
  code=0
  E2E_AGAIN=true "$LIB_DIR/e2e-gate.sh" run "$run" || {
    code=$?
    [ "$code" = 2 ] || exit "$code"
    echo "Record each regression as a new task before continuing."
  }
  jq -e --argjson code "$code" '
    .status == (if $code == 0 then "pass" else "red" end) and .chosen != true' "$run/e2e.json" >/dev/null
  [ "$head" = "$(git rev-parse HEAD)" ] && [ -z "$(git status --porcelain)" ] ||
    die "Work changed during regression" "check the changed base"
  jq --arg head "$head" '{head:$head,status}' "$run/e2e.json" >"$run/regression.json"
  echo "$PWD/$run" >"$shared.tmp"
  mv "$shared.tmp" "$shared"
  echo "Regression on $head: $run/e2e.json. Run /qa --full once on this base."
  [ "$code" = 0 ] || halt 2 "Regression failed on $head" loop "file each failure as new work and run batch QA"
  exit 0
fi

[ "$#" -ge 5 ] || die "Expected phase, review, finding, failure text and test" "name the focused test"
phase=$1
run=$2
id=$3
expected=$4
shift 4
findings=$(batch_findings "$run")
[[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] && [ -n "$expected" ] &&
  jq -e --arg id "$id" 'any(.[]; .finding_id == $id)' <<<"$findings" >/dev/null ||
  die "No such finding or missing failure text" "use an accepted finding and its expected diagnostic"
mkdir -p "$run/repairs"
prefix="$run/repairs/$id"
before=""
meta=$run/meta.json
task=$(jq -er .task_file "$meta")
batch_review "$run" "$task" || die "Not a batch review" "check the task and its review"
[ "$(jq -r .head "$meta")" = "$head" ] || die "Review head moved" "check the additional changes"
tree=$(work_tree_id)
reviewed=$(jq -er .work_tree "$meta")
args=$(printf '%s\0' "$expected" "$@" | sha256_stdin)
red=$prefix-red.json
also='[]'
while [ "${1:-}" = --also ]; do
  [ "$#" -ge 3 ] && [ -n "$2" ] || die "Missing repair file or test" "name each extra path before the command"
  also=$(jq -c --arg path "$2" '. + [$path]' <<<"$also")
  shift 2
done
test_path() {
  case "$1" in
    tests/*|test/*|*/tests/*|*/test/*|*/src/*Test/*|*Tests/*|test_*.*|*/test_*.*|*_test.*|*.test.*|*.spec.*|*Test.kt|*Tests.swift) return 0 ;;
    *) return 1 ;;
  esac
}
case "$phase" in
  red)
    : >"$prefix-green.json"
    : >"$prefix-red.json"
    # Only the test can change before reproduction. The test stays fixed afterwards.
    task_files_between "$reviewed" "$tree" | while IFS= read -r -d '' path; do
      test_path "$path" || die "Changed before reproduction: $path" "run the test on the reviewed code"
    done
    ;;
  green)
    : >"$prefix-green.json"
    jq -e --arg args "$args" --arg head "$head" '.args == $args and .head == $head' "$red" >/dev/null ||
      die "No matching failure" "reproduce with the same command"
    before=$(jq -er .tree "$red")
    # Declare supporting files before reproduction. Publication checks task scope
    # and independently checks the entire repair diff against the findings.
    files=$(jq -sc --argjson findings "$findings" --arg head "$head" '
      [$findings[].finding.file, (.[] | select(.head==$head) | .also[]?)] | unique' "$run"/repairs/*-red.json)
    [ "$before" != "$tree" ] || die "No repair" "fix the reproduced defect"
    task_files_between "$before" "$tree" | while IFS= read -r -d '' path; do
      # A finding on a test is reproduced by a separate check of that test.
      if test_path "$path" && ! jq -e --arg path "$path" 'any(.[]; .finding.file==$path)' \
          <<<"$findings" >/dev/null; then
        git cat-file -e "$before:$path" 2>/dev/null || continue
        die "Test changed: $path" "reproduce with the final test"
      fi
      jq -e --arg path "$path" 'index($path) != null' <<<"$files" >/dev/null ||
        die "Undeclared repair file: $path" "name supporting files with --also before reproduction"
    done
    ;;
  *) die "Unknown phase" "use red before the fix and green after it" ;;
esac
status=0
"$@" >"$prefix-$phase.log" 2>&1 || status=$?
cat "$prefix-$phase.log"
[ "$tree" = "$(work_tree_id)" ] && [ "$head" = "$(git rev-parse HEAD)" ] ||
  die "The test changed the work" "isolate its output and retry"
if [ "$phase" = red ]; then
  [ "$status" -gt 0 ] && [ "$status" -lt 126 ] &&
    grep -Fq -- "$expected" "$prefix-red.log" || die "Defect not reproduced" "check the failing test"
else
  [ "$status" = 0 ] || die "Repair failed" "fix the failing test case"
fi
jq -n --arg head "$head" --arg args "$args" --arg tree "$tree" --arg fingerprint "$(tree_fingerprint)" \
  --argjson also "$also" --arg id "$id" --arg before "$before" --argjson status "$status" \
  '{id:$id,also:$also,before:$before,head:$head,args:$args,tree:$tree,fingerprint:$fingerprint,status:$status}' \
  >"$prefix-$phase.json.tmp"
mv "$prefix-$phase.json.tmp" "$prefix-$phase.json"
