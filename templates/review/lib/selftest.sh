#!/bin/bash -p
#
# selftest.sh — runs autotests.sh, review.sh, land.sh and publish.sh end to end on throwaway
# repositories, with the reviewer, the maintainer and gh replaced by fixed
# answers and the end-to-end harness by a fake one, and checks the exit code and
# the line each case must print. The validation of agent output in review.sh is
# exactly the code no real run exercises until a model answers with findings —
# and it once refused every non-empty answer for two months unnoticed. Run it
# after any change to a script of the loop, the schemas or the decision rules of
# prompts/maintainer.md.
#
# The repositories it builds, and the bare ones that stand in for a remote, live
# in a temporary folder and are deleted at the end; the project's own repository
# is only read.
#
# Each group runs on a private copy. Completed groups with identical inputs are shared
# across worktrees. A second call in the same checkout leaves the first running.
#
# Usage: CodingStandards/templates/review/lib/selftest.sh
# Exit:  0 — every case behaved; 1 — at least one did not (each is printed)

# Ignore shell startup files in the launcher and in the copy it starts.
unset BASH_ENV ENV TAR_OPTIONS CDPATH
# This offline copy belongs to the launcher's checkout, even when called from a Git hook.
for variable in "${!GIT_@}"; do unset "$variable"; done
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_NO_REPLACE_OBJECTS=1
set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1

# The lock is one file a user and a copy of the standards, in /tmp whatever TMPDIR is: the
# number of the run that goes on and the time that process started, as ps tells it, so that a
# number another process got since is never taken for the run. The run made from the copy is
# known by its own number in SELFTEST_RUN, which exec keeps; a SELFTEST_COPY that comes from
# anywhere else is not believed, and nothing of it is removed.
STANDARDS="$(cd "$LIB_DIR/../../.." && pwd -P)" || exit 1
started_at() { ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ //; s/ $//'; }
if [ "${SELFTEST_RUN:-}" != "$$" ] || [ "${SELFTEST_COPY:-}" != "$STANDARDS" ] \
   || [ -z "${SELFTEST_LOCK:-}" ]; then
  SELFTEST_LOCK="/tmp/standards-selftest.$(id -u).$(printf '%s' "$STANDARDS" | cksum \
    | cut -d ' ' -f 1).pid"
  going="$(head -n 1 "$SELFTEST_LOCK" 2>/dev/null)"
  going_since="$(sed -n 2p "$SELFTEST_LOCK" 2>/dev/null)"
  case "$going" in
    '' | *[!0-9]*) ;;
    *)
      if [ -n "$going_since" ] && [ "$(started_at "$going")" = "$going_since" ]; then
        echo "── self-test already running ($going). Follow it to completion."
        exit 1
      fi ;;
  esac
  printf '%s\n%s\n' "$$" "$(started_at "$$")" >"$SELFTEST_LOCK" || {
    echo "setup failed: $SELFTEST_LOCK cannot be written"
    exit 1
  }
  SELFTEST_COPY="$(cd "$(mktemp -d)" && pwd -P)" \
    || { echo "setup failed: no temporary folder"; exit 1; }
  if ! ( cd "$STANDARDS" || exit 1
    if git rev-parse --show-toplevel >/dev/null 2>&1; then
      # Only the project's ignore rules define the untracked inputs of this copy.
      git ls-files -co --exclude-per-directory=.gitignore -z
    else
      find . \( -type f -o -type l \) -not -path './.git/*' -print0
    fi | python3 -B tools/selftest_context.py --copy "$SELFTEST_COPY" ) ||
     [ ! -f "$SELFTEST_COPY/templates/review/lib/selftest.sh" ]; then
    rm -rf "$SELFTEST_COPY"
    echo "setup failed: no copy of $STANDARDS to test"
    exit 1
  fi
  SELFTEST_RUN="$$"
  # Where a whole pass over these scripts is kept, for tools/merge.sh.
  SELFTEST_PASS=""
  if common="$(cd "$STANDARDS" && cd "$(git rev-parse --git-common-dir 2>/dev/null)" && pwd)"; then
    key="$("$SELFTEST_COPY/tools/scripts-key.sh" "$SELFTEST_COPY")" && [ -n "$key" ] || {
      rm -rf "$SELFTEST_COPY"
      echo "setup failed: cannot identify the self-test inputs" >&2
      exit 1
    }
    SELFTEST_PASS="$common/selftest/$key"
  fi
  export SELFTEST_COPY SELFTEST_LOCK SELFTEST_RUN SELFTEST_PASS
  exec bash "$SELFTEST_COPY/templates/review/lib/selftest.sh" "$@"
fi
unlock_selftest() {
  [ "$(head -n 1 "$SELFTEST_LOCK" 2>/dev/null)" != "$$" ] || rm -f "$SELFTEST_LOCK"
}
# The real path, with no link in it: the scripts print real paths, and the cases compare them as
# strings. On macOS mktemp gives /var/folders/…, a link to /private/var/folders/….
WORK="$(cd "$(mktemp -d)" && pwd -P)" || { echo "setup failed: no temporary folder"; exit 1; }
trap 'rm -rf "$WORK" "$SELFTEST_COPY"; unlock_selftest' EXIT
python3 -B "$STANDARDS/tools/preflight.py" "$STANDARDS" || exit 1
python3 - "$STANDARDS/.agents/skills/qa/SKILL.md" <<'PYTHON' || exit 1
import re, sys
pattern = re.search(r'matcher: "([^"]+)"', open(sys.argv[1]).read()).group(1)
for name in ("Workflow", "Agent", "Task", "mcp__Claude_Code_iOS_Simulator__control"):
    if not re.search(pattern, name):
        sys.exit(f"QA gate missed {name}")
for name in ("TaskList", "TaskGet", "TaskStop", "TaskUpdate", "ListAgents"):
    if re.search(pattern, name):
        sys.exit(f"QA gate blocks {name}")
PYTHON
python3 -B "$LIB_DIR/selftest_groups.py" "$WORK" &
worker=$!
stop_groups() {
  trap - HUP INT TERM
  kill -TERM "$worker" 2>/dev/null
  wait "$worker" 2>/dev/null
  exit 1
}
trap stop_groups HUP INT TERM
wait "$worker" || exit 1
trap - HUP INT TERM
echo "all cases behaved"
exit 0

# suite: fixtures
FAILURES=0

# review.sh runs nothing on a disk with less than MIN_FREE_GB free, and measures it
# with df. Here df reports a disk of 1 TB free, so that no case depends on the room
# left on the machine that runs this; the case of a low disk asks for more than that.
mkdir -p "$WORK/df-bin" || { echo "setup failed: df-bin"; exit 1; }
printf '#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "fake 2147483648 1073741824 1073741824 50%% /"
' \
  >"$WORK/df-bin/df" && chmod +x "$WORK/df-bin/df" || { echo "setup failed: df"; exit 1; }
# On a low disk review.sh measures with du what the loop left under .review/runs. Here du
# reports DU_KB kilobytes, and none unless a case sets it.
printf '#!/bin/sh
printf "%%s\\t%%s\\n" "${DU_KB:-0}" .review/runs
' \
  >"$WORK/df-bin/du" && chmod +x "$WORK/df-bin/du" || { echo "setup failed: du"; exit 1; }
export PATH="$WORK/df-bin:$PATH"
export E2E_REPEAT_PAUSE=0
# What as-asked.py is told by its model before a merge: all that was asked is done. A case that
# needs another answer writes it into ASKED_ANSWER.
export ASKED_ANSWER="$WORK/asked.json"
# The stand-in accounts for the task's current criteria as well as its prose request.
cat >"$WORK/asked.sh" <<'EOF'
jq -Rs --slurpfile reply "$ASKED_ANSWER" '
  if contains("Withheld for inventory.") then
    {other: (if contains("verbatim excerpts") then [] else ["the order"] end)}
  elif contains("Evaluate only these requests.") then
    (split("Requests: ") | last | fromjson) as $items
    | {asked: [$items | to_entries[] |
        if .value == "the order" then .key as $id | $reply[0].asked[0] | .thing = $id
        else {thing: .key, state: "done", where: "src/answer.kt:1"} end]}
  elif contains("Criteria: ") then
    (split("Criteria: ") | last | fromjson | keys) as $ids
    | $reply[0] | .asked += [$ids[] | {thing: ., state: "done", where: "src/answer.kt:1"}]
    | .inventory = [.asked[].thing]
  else $reply[0] end'
EOF
export OVERFIT_CMD='sh "$(dirname "$ASKED_ANSWER")/asked.sh"'
asked_is() {
  jq -n --arg state "$1" '{asked: [{thing: "the order", state: $state, where: "a.sh:1"}]}' \
    >"$ASKED_ANSWER"
}
asked_is done
# The runs of the end-to-end tests meet in DEVICE_LOCK_DIR to hold a platform (e2e-gate.sh):
# here a folder of this test, so that nothing is written outside it.
export DEVICE_LOCK_DIR="$WORK/devices"

fail_setup() { echo "setup failed: $1"; exit 1; }

# One pass of the loop over the work, as /next makes it: the autotests and, where they are
# green, the review. It ends with the code of the step that ended it, and its log holds both.
# --threshold is the review's alone; what passes a stop, and --again, is for the autotests, which
# meet the stop first. LOOP_LIB is the folder of other scripts than these.
cat >"$WORK/pass.sh" <<'EOF'
#!/usr/bin/env bash
tests=() review=()
while [ $# -gt 0 ]; do
  case "$1" in
    --threshold) review+=("$1" "$2"); shift ;;
    --because) tests+=("$1"); [ $# -lt 2 ] || { tests+=("$2"); shift; } ;;
    --past-limit | --again) tests+=("$1") ;;
    --task-file | --base) tests+=("$1" "$2"); review+=("$1" "$2"); shift ;;
    *) tests+=("$1"); review+=("$1") ;;
  esac
  shift
done
# A pass that is stopped stops the step that runs, as a session does.
"$LOOP_LIB/autotests.sh" ${tests[@]+"${tests[@]}"} &
step=$!
trap 'kill -TERM "$step"; wait "$step"; exit 143' TERM
wait "$step" || exit
trap - TERM
exec "$LOOP_LIB/review.sh" ${review[@]+"${review[@]}"}
EOF
chmod +x "$WORK/pass.sh" && export LOOP_LIB="$LIB_DIR" || fail_setup "pass.sh"

repository="$WORK/project"
mkdir -p "$repository/.review" "$repository/src" "$repository/qa" || fail_setup "folders"
cd "$repository" || fail_setup "cd"
git init -q -b main || fail_setup "git init"
git config user.email selftest@example.com && git config user.name selftest \
  || fail_setup "git config"
printf 'fun answer() = 41\n' >src/answer.kt
# The cases and the end-to-end harness start committed with the code. The fake
# harness leaves one JUnit report per platform in which the tests of both cases pass,
# unless a case sets another report (E2E_XML, or E2E_XML_<platform> for one platform,
# or E2E_REPORT, a file to copy), where it goes inside the report folder (E2E_NAME), a
# second place it is copied to (E2E_ALSO), another exit code (E2E_EXIT), the one
# platform it runs on (E2E_ONLY) or a file it appends to (E2E_TOUCH). E2E_ENV_TIMES names a
# file that holds a number: while it is above zero the harness takes one off and exits 75,
# as a harness does whose device is not there. E2E_SLEEP is how many seconds the harness
# takes before it writes its report, E2E_HANG how many after, and E2E_STAMPS a file it
# appends `<platform> start <pid>` to when it begins and `<platform> end <pid>` when it ends.
# By default shows42 passes; with E2E_FIXED_BY it fails where src/answer.kt lacks that text,
# and with E2E_TEST_FILE it does not run where that file is not there.
# Each published project
# below commits the same harness. The gate tries a platform once more after an exit 75 with
# no pause here.
cat >qa/test-cases.md <<'EOF'
# Test cases

## Answer

- **TC-001 Answer.** Open the app: it shows 42. — e2e: `AnswerE2E.shows42`
- **TC-002 Start.** Start the app: it opens with no error. — e2e:
  `AnswerE2E.starts`
EOF
cat >.review/e2e.sh <<'EOF'
#!/usr/bin/env bash
# E2E_TESTS cannot: the cases here are of the whole set
report="$2/${E2E_NAME:-r.xml}"
mkdir -p "$(dirname "$report")"
[ -z "${E2E_TOUCH:-}" ] || printf 'touched\n' >>"$E2E_TOUCH"
[ -z "${E2E_STAMPS:-}" ] || echo "$1 start $$" >>"$E2E_STAMPS"
if [ -n "${E2E_WAIT_LOG:-}" ]; then
  until grep -Fq '── android: waiting — held by .review/runs/' "$E2E_WAIT_LOG" 2>/dev/null; do
    [ "$SECONDS" -lt 60 ] || exit 1
    sleep 0.1
  done
fi
[ -z "${E2E_SLEEP:-}" ] || sleep "$E2E_SLEEP"
if [ -n "${E2E_ENV_TIMES:-}" ] && [ "$(cat "$E2E_ENV_TIMES")" -gt 0 ]; then
  echo "$(($(cat "$E2E_ENV_TIMES") - 1))" >"$E2E_ENV_TIMES"
  exit 75
fi
platform_xml="E2E_XML_$1"
if [ -n "${E2E_REPORT:-}" ]; then
  cp "$E2E_REPORT" "$report"
elif [ "$1" = "${E2E_ONLY:-$1}" ]; then
  shows42='<testcase classname="AnswerE2E" name="shows42"/>'
  if [ -n "${E2E_TEST_FILE:-}" ] && [ ! -f "$E2E_TEST_FILE" ]; then
    shows42=""
  elif [ -n "${E2E_FIXED_BY:-}" ] && ! grep -qF "$E2E_FIXED_BY" src/answer.kt; then
    shows42='<testcase classname="AnswerE2E" name="shows42"><failure message="41"/></testcase>'
  fi
  passing="<testsuite hostname=\"$1\">$shows42<testcase classname=\"AnswerE2E\" "\
"name=\"starts\"/></testsuite>"
  printf '%s' "${!platform_xml:-${E2E_XML:-$passing}}" >"$report"
fi
if [ -n "${E2E_ALSO:-}" ] && [ -f "$report" ]; then
  mkdir -p "$(dirname "$2/$E2E_ALSO")" && cp "$report" "$2/$E2E_ALSO"
fi
[ -z "${E2E_HANG:-}" ] || sleep "$E2E_HANG"
[ -z "${E2E_STAMPS:-}" ] || echo "$1 end $$" >>"$E2E_STAMPS"
exit "${E2E_EXIT:-0}"
EOF
chmod +x .review/e2e.sh
cp .review/e2e.sh "$WORK/e2e.green"
git add src/answer.kt qa/test-cases.md .review/e2e.sh && git commit -q -m start \
  || fail_setup "first commit"
printf 'fun answer() = 42\n' >src/answer.kt

cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
mkdir -p "$(dirname "$1")"
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
EOF
chmod +x .review/gates.sh
printf '# Review Policy\n' >.review/review-policy.md
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
cat >.review/task.json <<'EOF'
{"id": "T-001", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"],
 "exit_criteria": [{"text": "answer() returns 42", "verified_by": "manual: read src/answer.kt"}]}
EOF
# /qa's records of the tasks that land, in folders that sort before every
# timestamped run, so that land() still takes the newest run.
for task_id in T-001 T-004; do
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"task": "%s", "failures": []}' "$task_id" >".review/runs/0-qa-$task_id/qa.json"
done

finding() {
  printf '{"findings":[{"id":"F-001","file":"src/answer.kt","line":1,'\
'"code_quote":"fun answer() = 42","category":%s,"severity":"major","confidence":"confirmed",'\
'"evidence":"answer() returns 42 where 41 is expected"}]}' "$1"
}

verdict() {
  printf '{"verdicts":[{"finding_id":"F-001","verdict":%s,"severity":"major","decision_rule":"%s",'\
'"reason":"the finding names a real change of behaviour"}]}' "$1" "$2"
}

check() {
  local name="$1" expected_exit="$2" expected_line="$3" actual_exit="$4" log="$5"
  if [ "$actual_exit" -eq "$expected_exit" ] && grep -qF -- "$expected_line" "$log"; then
    echo "ok    $name (exit $actual_exit)"
  else
    echo "FAIL  $name: expected exit $expected_exit and «${expected_line}», "\
"got exit $actual_exit — log follows"
    sed 's/^/      /' "$log"
    FAILURES=$((FAILURES + 1))
  fi
}

# says <name> <line> [<log>] and never_says <name> <line> [<log>]: what the log of the
# case before holds, and what it must not hold.
says() {
  if grep -qF -- "$2" "${3:-$WORK/post.log}"; then
    echo "ok    $1"
  else
    echo "FAIL  $1: no «$2» — log follows"
    sed 's/^/      /' "${3:-$WORK/post.log}"
    FAILURES=$((FAILURES + 1))
  fi
}
never_says() {
  if grep -qF -- "$2" "${3:-$WORK/post.log}"; then
    echo "FAIL  $1: «$2» is there — log follows"
    sed 's/^/      /' "${3:-$WORK/post.log}"
    FAILURES=$((FAILURES + 1))
  else
    echo "ok    $1"
  fi
}

# The newest review run, by the time each records — the names of two runs made in one
# second do not sort by time — and what its meta.json holds: run_records <name> <jq filter>.
newest_run() {
  jq -n -r '[inputs | {time: (.time // 0), run: (input_filename | sub("/meta.json$"; ""))}]
    | sort_by(.time) | last | .run' .review/runs/*/meta.json
}
# How many runs of a review there are: the autotests are none.
reviews_made() { grep -L '"kind": "autotests"' .review/runs/*/meta.json 2>/dev/null | grep -c .; }
# run_made <listed>: the newest run whose folder is not among <listed>, an ls of .review/runs: of a
# pass, its review, or the autotests where they ended it.
run_made() {
  local name
  comm -13 <(printf '%s\n' "$1") <(ls .review/runs) | while IFS= read -r name; do
      [ ! -f ".review/runs/$name/meta.json" ] || jq -c --arg run ".review/runs/$name" \
        '{time: (.time // 0), run: $run}' ".review/runs/$name/meta.json"
    done | jq -sr 'sort_by(.time) | last | .run // empty'
}
run_records() {
  local run
  run="$(newest_run)"
  if jq -e "$2" "$run/meta.json" >/dev/null 2>&1; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$2» does not hold in $run/meta.json — it follows"
    sed 's/^/      /' "$run/meta.json"
    FAILURES=$((FAILURES + 1))
  fi
}

holds() {
  local name="$1"; shift
  if "$@"; then
    echo "ok    $name"
  else
    echo "FAIL  $name"
    FAILURES=$((FAILURES + 1))
  fi
}

review() {
  local name="$1" expected_exit="$2" expected_line="$3" reviewer_answer="$4" maintainer_answer="$5"
  printf '%s' "$reviewer_answer" >"$WORK/reviewer.json"
  printf '%s' "$maintainer_answer" >"$WORK/maintainer.json"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/task.json >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
}

land() {
  local name="$1" expected_exit="$2" expected_line="$3" landing="$4"
  printf 'THRESHOLD=major\nLANDING=%s\n' "$landing" >.review/land.conf
  "$LIB_DIR/land.sh" --task-file .review/task.json --run "$(newest_run)" \
    >"$WORK/land.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/land.log"
}

# The hook of /qa: `check` reads the newest e2e.json and runs nothing.
e2e_check() {
  local name="$1" expected_exit="$2" expected_line="$3" actual_exit
  "$LIB_DIR/e2e-gate.sh" check >"$WORK/check.log" 2>&1
  actual_exit=$?
  echo "check exited $actual_exit" >>"$WORK/check.log"
  check "$name" "$expected_exit" "$expected_line" "$actual_exit" "$WORK/check.log"
}

xml() {
  local testcase
  printf '<testsuite>'
  for testcase in "$@"; do
    case "$testcase" in
      *=failed)
        printf '<testcase classname="AnswerE2E" name="%s"><failure message="41"/></testcase>' \
          "${testcase%=*}" ;;
      *=skipped)
        printf '<testcase classname="AnswerE2E" name="%s"><skipped/></testcase>' \
          "${testcase%=*}" ;;
      *)         printf '<testcase classname="AnswerE2E" name="%s"/>' "$testcase" ;;
    esac
  done
  printf '</testsuite>'
}
record_holds() {
  if [ "$(jq -r "$3" "$2" 2>/dev/null)" = true ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$3» does not hold in $2 — it follows"
    sed 's/^/      /' "$2" 2>/dev/null
    FAILURES=$((FAILURES + 1))
  fi
}
not() { ! "$@"; }
jq_true() { jq -e "$@" >/dev/null; }
not_asked_again="— /qa saw it, and pr-post.sh qa, right after that /qa, is where it is asked, "\
"once: it is not asked again here"
cp .review/gates.sh "$WORK/gates.green" || fail_setup "green gates"

# suite: review
printf '{"id": "T-004", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": [{"text": "answer() returns 42", "verified_by": "manual: read src/answer.kt"}]}' \
  >.review/T-004.json
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
printf '{"findings":[]}' >"$WORK/reviewer.json"
printf '{"verdicts":[]}' >"$WORK/maintainer.json"
e2e_review() {
  local name="$1" expected_exit="$2" expected_line="$3" task_file="$4" runs_listed
  runs_listed="$(ls .review/runs)"
  REVIEWER_CMD="touch $WORK/reviewer-ran; cat $WORK/reviewer.json #" \
    MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file "$task_file" --again >"$WORK/run.log" 2>&1
  review_exit=$?
  check "$name" "$expected_exit" "$expected_line" "$review_exit" "$WORK/run.log"
  last_run="$(run_made "$runs_listed")"
}
e2e_land() {
  local name="$1" expected_exit="$2" expected_line="$3" task_file="$4" run="$5"
  "$LIB_DIR/land.sh" --task-file "$task_file" --run "$run" >"$WORK/land.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/land.log"
}

printf '{"id": "T-006", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-006.json
# reviewer_ran <name> [not]: whether the reviewer of the last e2e_review ran.
reviewer_ran() {
  if { [ -e "$WORK/reviewer-ran" ] && [ "${2:-}" != not ]; } || \
     { [ ! -e "$WORK/reviewer-ran" ] && [ "${2:-}" = not ]; }; then
    echo "ok    $1"
  else
    echo "FAIL  $1: the reviewer $([ -e "$WORK/reviewer-ran" ] && echo ran || echo "did not run")"
    sed 's/^/      /' "$WORK/run.log"
    FAILURES=$((FAILURES + 1))
  fi
  rm -f "$WORK/reviewer-ran"
}
e2e_repeat() {
  local name="$1" expected_exit="$2" expected_line="$3" task_file="$4" runs_listed
  shift 4
  runs_listed="$(ls .review/runs)"
  REVIEWER_CMD="touch $WORK/reviewer-ran; cat $WORK/reviewer.json #" \
    MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file "$task_file" "$@" >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
  new_runs="$(comm -13 <(printf '%s\n' "$runs_listed") <(ls .review/runs) | grep -c .)"
}
runs_made() {
  if [ "$new_runs" -eq "$2" ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: the run made $new_runs run folder(s), not $2"
    FAILURES=$((FAILURES + 1))
  fi
}
new_task() {
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$1" >".review/$1.json"
  mkdir -p ".review/runs/0-qa-$1"
  printf '{"task": "%s", "time": 1, "failures": %s}' "$1" "${2:-[]}" >".review/runs/0-qa-$1/qa.json"
}
qa_record() {
  mkdir -p ".review/runs/0-qa-$1-$2"
  jq -n --arg task "$1" --argjson record "$3" '$record + {task: $task, time: now}' \
    >".review/runs/0-qa-$1-$2/qa.json"
}
two_passes='{"id": "TC-001", "verdict": "pass"}, {"id": "the build", "verdict": "pass"}'
qa_says() {
  local name="$1" expected_exit="$2" expected_line="$3" qa_dir="$4"
  "$LIB_DIR/pr-post.sh" qa "$qa_dir" >"$WORK/post.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/post.log"
}

cp qa/test-cases.md "$WORK/test-cases.md" || fail_setup "test cases"
# The stop reads the runs. Both scripts read the runs of the task before they make a new one,
# count the reviews among them, and stop where a finding or an end repeats. Each task
# here is its own. `round` makes one pass, the autotests and the review: with `new` the work
# changes first; the reviewer accepts one finding at a line of src/pickup.kt, or none with `-`;
# ROUND_FILE names another file and ROUND_QUOTE another quote than the line. `on_the_way` is a run
# a case needs before it, which must end as given.
round_project() {
  git checkout -q -b feature || fail_setup "feature branch"
  cp .review/gates.sh "$WORK/gates.before-rounds"
  cp .review/land.conf "$WORK/land.conf.before-rounds"
  for line in $(seq 80); do printf 'val l%s = %s\n' "$line" "$line"; done >src/pickup.kt
  limit_is 100
}
limit_is() { printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=%s\n' "$1" >.review/land.conf; }
round_run() {
  local task_id="$1" work="$2" at="$3"; shift 3
  [ -f ".review/$task_id.json" ] || printf '{"id": "%s", "title": "Pickup", '\
'"category": "bugfix", "scope": ["src/*"], "exit_criteria": []}' "$task_id" >".review/$task_id.json"
  [ "$work" = same ] || printf '// a fix\n' >>src/fix.kt
  if [ "$at" = - ]; then
    printf '{"findings":[]}' >"$WORK/reviewer.json"
    printf '{"verdicts":[]}' >"$WORK/maintainer.json"
  else
    printf '{"findings":[{"id":"F-001","file":"%s","line":%s,'\
'"code_quote":"%s","category":"bug","severity":"major","confidence":"confirmed",'\
'"evidence":"the pickup is taken twice"}]}' "${ROUND_FILE:-src/pickup.kt}" "$at" \
      "${ROUND_QUOTE:-val l$at = $at}" >"$WORK/reviewer.json"
    printf '%s' "$(verdict '"accept"' no-rule-fired)" >"$WORK/maintainer.json"
  fi
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file ".review/$task_id.json" "$@" >"$WORK/run.log" 2>&1
}
round() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  round_run "$@"
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
}
on_the_way() {
  local expected_exit="$1" actual_exit; shift
  round_run "$@"
  actual_exit=$?
  [ "$actual_exit" -eq "$expected_exit" ] && return 0
  echo "FAIL  a run on the way ($*): expected exit $expected_exit, got $actual_exit — log follows"
  sed 's/^/      /' "$WORK/run.log"
  FAILURES=$((FAILURES + 1))
}
red_gates() {
  printf '#!/usr/bin/env bash\necho %s >"$1"\nexit 1\n' \
    "'{\"test\":{\"status\":\"fail\",\"blocking\":true,\"command\":\"false\",\"output\":\"$1\"}}'" \
    >.review/gates.sh
}
green_gates() { cp "$WORK/gates.before-rounds" .review/gates.sh; }

# The newest run of the autotests, where what passed a stop is recorded:
# tests_record <name> <jq filter>.
tests_record() {
  local run
  run="$(. "$LIB_DIR/common.sh"; autotests_run_of "$(jq -r '.task' "$(newest_run)/meta.json")")"
  record_holds "$1" "$run/meta.json" "$2"
}

# part: triage
e2e_check "with no end-to-end run recorded /qa is held back" 2 "no end-to-end run is recorded"
e2e_check "holding /qa back, the hook says it is the /qa skill's" 2 \
  "This is the hook of the /qa skill"
mkdir -p "$WORK/no-repository"
(cd "$WORK/no-repository" && GIT_CEILING_DIRECTORIES="$WORK" "$LIB_DIR/e2e-gate.sh" check) \
  >"$WORK/check.log" 2>&1
check_exit=$?
echo "check exited $check_exit" >>"$WORK/check.log"
check "outside a git repository /qa is held back, not let through" 2 \
  "is not inside a git repository" "$check_exit" "$WORK/check.log"
review "no findings is clean" 0 "CLEAN — autotests green, no verified findings." \
  '{"findings":[]}' '{"verdicts":[]}'
# A run records how it ended: its end, its exit code and the stage it had reached.
run_records "a clean run records its end" '.end == "clean" and .exit == 0'
e2e_check "after a passing end-to-end run /qa may go on" 0 "check exited 0"
review "an accepted finding goes to the executor" 3 "accepted (>= major): 1" \
  "$(finding '"bug"')" "$(verdict '"accept"' no-rule-fired)"
holds "and the words it is handed over with are printed, with where the findings and answers are" \
  grep -qF "Much of it may be wrong" "$WORK/run.log"
holds "the findings handed over are the accepted ones of that run" \
  test -s "$(sed -n 's/.*word for word, with \(.*approved\.json\):$/\1/p' "$WORK/run.log")"
# stop.sh ends the run that this copy started, by the record the run made of itself, with the
# processes that descend from it. The record of another copy, and one whose number another
# process has now or whose process is gone, end nothing.
stop() {
  "$LIB_DIR/stop.sh" >"$WORK/stop.log" 2>&1
  check "$1" "$2" "$3" $? "$WORK/stop.log"
}
stop "with no run going on stop.sh stops nothing" 0 \
  "── no run of the autotests or the review that this copy started goes on"
printf '{"id": "T-150", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-150.json
# Stop the actual test reviewer. Preparation under load can take longer than a minute.
cat >"$WORK/wait-reviewer" <<'REVIEWER'
echo "$$" >"$1"
exec sleep 300
REVIEWER
REVIEWER_CMD="bash '$WORK/wait-reviewer' '$WORK/reviewer.pid' #" \
  MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-150.json >"$WORK/run.log" 2>&1 &
pass_pid=$!
start=$SECONDS
until [ -s "$WORK/reviewer.pid" ]; do
  if ! kill -0 "$pass_pid" 2>/dev/null || [ "$((SECONDS-start))" -ge 300 ]; then
    cat "$WORK/run.log"
    kill -TERM "$pass_pid" 2>/dev/null
    fail_setup "the review that stop.sh ends did not start"
  fi
  sleep 1
done
read -r reviewer_pid <"$WORK/reviewer.pid" && kill -0 "$reviewer_pid" 2>/dev/null ||
  fail_setup "the test reviewer exited before stop.sh"
stopped_run="$(newest_run)"
CODEX_THREAD_ID="${CODEX_THREAD_ID:-}-peer" "$LIB_DIR/stop.sh" >"$WORK/peer.log" 2>&1
check "stop leaves a concurrent review to its own session" 0 "different or unknown owner" $? "$WORK/peer.log"
holds "the other review is still running" kill -0 "$reviewer_pid"
sleep 300 &
other_pid=$!
sleep 300 &
reused_pid=$!
(. "$LIB_DIR/common.sh"
 mkdir -p .review/runs/of-another .review/runs/reused .review/runs/gone
 jq -n --argjson pid "$other_pid" --arg started "$(process_started "$other_pid")" \
   '{pid: $pid, pid_started: $started, root: "/elsewhere/project"}' \
   >.review/runs/of-another/running.json
 jq -n --argjson pid "$reused_pid" --arg root "$repository" \
   '{pid: $pid, pid_started: "Mon Jan  1 00:00:00 2001", root: $root}' \
   >.review/runs/reused/running.json
 jq -n --arg root "$repository" '{pid: 99999999, pid_started: "Mon Jan  1 00:00:00 2001",
   root: $root}' >.review/runs/gone/running.json) || fail_setup "the records stop.sh must pass"
stop "stop.sh ends the review that this copy started" 0 "── stopped $stopped_run: process $pass_pid"
says "and what follows is the loop's" "   The loop goes on: go on: a run of the autotests or the" \
  "$WORK/stop.log"
wait "$pass_pid"
holds "the run is ended, and the agent it had started with it" eval \
  '! kill -0 "$pass_pid" 2>/dev/null && ! kill -0 "$reviewer_pid" 2>/dev/null'
record_ended() { [ "$(jq -r '.exit' "$stopped_run/meta.json")" = 143 ]; }
holds "it went out by its own way: its end is recorded, as stopped" record_ended
says "and its next step said" "   The loop goes on: " "$WORK/run.log"
holds "its record of a run that goes on is taken away" test ! -e "$stopped_run/running.json"
holds "the process in the record of another copy goes on, and the record stays" eval \
  'kill -0 "$other_pid" && [ -f .review/runs/of-another/running.json ]'
holds "a number that another process has now is not that run: the process goes on" \
  kill -0 "$reused_pid"
holds "the records of this copy that name no run any more are taken away" eval \
  '[ ! -e .review/runs/reused/running.json ] && [ ! -e .review/runs/gone/running.json ]'
never_says "and only the one run was stopped" "of-another" "$WORK/stop.log"
kill "$other_pid" "$reused_pid" 2>/dev/null
wait "$other_pid" "$reused_pid" 2>/dev/null
rm -rf .review/runs/of-another .review/runs/reused .review/runs/gone .review/T-150.json
stop "and then nothing is left to stop" 0 \
  "── no run of the autotests or the review that this copy started goes on"
# A process that a check started in the background is ended the same way, once the check
# recorded it: by its number and when it started, never by a name.
sleep 300 &
recorder_pid=$!
sleep 300 &
unrecorded_pid=$!
"$LIB_DIR/stop.sh" --started "$recorder_pid" >"$WORK/stop.log" 2>&1
check "stop.sh --started records a process a check of this copy started" 0 \
  "── process $recorder_pid is recorded as started by this copy" $? "$WORK/stop.log"
"$LIB_DIR/stop.sh" --started 99999999 >"$WORK/stop.log" 2>&1
check "a process that is not there is not recorded" 1 "STOP — no process 99999999 goes on" $? \
  "$WORK/stop.log"
CODEX_THREAD_ID="${CODEX_THREAD_ID:-}-peer" "$LIB_DIR/stop.sh" >"$WORK/peer.log" 2>&1
holds "a second session cannot end the first session's process" kill -0 "$recorder_pid"
holds "the first session keeps its record" test -s ".review/runs/started-$recorder_pid/running.json"
stop "stop.sh ends the process that was recorded" 0 \
  "── stopped .review/runs/started-$recorder_pid: process $recorder_pid"
wait "$recorder_pid" 2>/dev/null
holds "it is ended, and one that nobody recorded goes on" eval \
  '! kill -0 "$recorder_pid" 2>/dev/null && kill -0 "$unrecorded_pid"'
holds "and its record is gone with its folder" test ! -e ".review/runs/started-$recorder_pid"
kill "$unrecorded_pid" 2>/dev/null
wait "$unrecorded_pid" 2>/dev/null
review "an escalated finding waits for an answer" 4 "escalated         : 1" \
  "$(finding '"bug"')" "$(verdict '"escalate"' needs-judgment)"
review "a category outside the schema fails closed" 1 "reviewer output does not match" \
  "$(finding '"opinion"')" "$(verdict '"accept"' no-rule-fired)"
run_records "a run that an agent's answer ended records the stage" \
  '.end == "error" and .stage == "reviewer"'
review "a category given as a list fails closed" 1 "reviewer output does not match" \
  "$(finding '["bug"]')" "$(verdict '"accept"' no-rule-fired)"
review "a verdict outside the schema fails closed" 1 "maintainer output is malformed" \
  "$(finding '"bug"')" "$(verdict '"maybe"' no-rule-fired)"
review "a verdict given as a list fails closed" 1 "maintainer output is malformed" \
  "$(finding '"bug"')" "$(verdict '["escalate"]' needs-judgment)"
review "a rejected finding leaves the run clean" 0 "rejected          : 1" \
  "$(finding '"bug"')" "$(verdict '"reject"' contradicts-green-gate)"

land "landing off on main prints the commit with a note" 0 "Note: current branch is main" off
land "landing on on main refuses by condition 8" 3 "condition 8" on
cp .review/task.json "$WORK/task.json"
printf '{"id": "T-001", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' \
  >.review/task.json
land "a task with no exit criteria lands" 0 "Exit-Criteria: 0 verified" off
cp "$WORK/task.json" .review/task.json

counted() {
  local name="$1" expected_exit="$2" expected_line="$3" task_id="$4"; shift 4
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' \
    "$task_id" >".review/$task_id.json"
  printf '{"findings":[]}' >"$WORK/reviewer.json"
  printf '{"verdicts":[]}' >"$WORK/maintainer.json"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file ".review/$task_id.json" "$@" >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
}

printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=2\n' >.review/land.conf
counted "the first run of a task runs" 0 "CLEAN" T-002
counted "a run up to the limit runs" 0 "CLEAN" T-002
runs_before="$(ls .review/runs | wc -l)"
counted "a task at its limit of reviews stops and says what it read" 6 \
  "LIMIT OF REVIEWS — T-002 has had 2 reviews since the count started, 4 runs in all" T-002
if [ "$(ls .review/runs | wc -l)" -eq "$runs_before" ]; then
  echo "ok    a run past the limit leaves no run behind"
else
  echo "FAIL  a run past the limit left a run directory behind"
  FAILURES=$((FAILURES + 1))
fi
counted "the runs of another task are not counted" 0 "CLEAN" T-003
counted "--past-limit below the limit is refused" 1 \
  "only for a task at its limit" T-003 --past-limit
counted "--past-limit runs once more" 0 "CLEAN" T-002 --past-limit
counted "--past-limit left in the command fails on the next run" 1 \
  "only for a task at its limit" T-002 --past-limit
counted "after --past-limit the count starts again from zero" 0 "CLEAN" T-002
counted "the count after --past-limit reaches the limit again" 6 \
  "has had 2 reviews since the count started, 8 runs in all" T-002
for task_without_id in '{"title": "no id"}' '{"id": "", "title": "empty id"}'; do
  printf '%s' "$task_without_id" >.review/no-id.json
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/no-id.json >"$WORK/run.log" 2>&1
  check "a task file $task_without_id fails closed" 1 "has no .id" $? "$WORK/run.log"
done
for limit in none 0 05; do
  printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=%s\n' "$limit" >.review/land.conf
  counted "a limit of '$limit' fails closed" 1 "must be a whole number from 1" T-002
done

printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nMIN_FREE_GB=99999\n' >.review/land.conf
# Exercise a project without session outputs. Never inspect the caller’s logs.
CLAUDE_CODE_SESSION_ID= review "a disk with too little free space runs nothing" 1 "DISK LOW" \
  '{"findings":[]}' '{"verdicts":[]}'
# Fake df reports 1024 GB free. The shortage alone cannot establish who owns the files.
CLAUDE_CODE_SESSION_ID= DU_KB=524288 \
  review "a small runs directory leaves other outputs to investigate" 1 \
  ".review/runs occupies 512 MB across all tasks, including active work" \
  '{"findings":[]}' '{"verdicts":[]}'
CLAUDE_CODE_SESSION_ID= DU_KB=103782809600 \
  review "a large runs directory does not establish how much can be removed" 1 \
  "Check recordings, frames, copies and builds of landed tasks" '{"findings":[]}' '{"verdicts":[]}'
CLAUDE_CODE_SESSION_ID= DU_KB=103782809600 \
  review "a shortage unresolved by safe cleanup leaves independent work available" 1 \
  "If safe cleanup cannot free 98975 GB, continue independent work" \
  '{"findings":[]}' '{"verdicts":[]}'
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
mkdir -p "$WORK/bin"
cat >"$WORK/bin/claude" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CLAUDE_ARGS"
cat >/dev/null
case "$*" in
  *Bash*) cat "$CLAUDE_REVIEW" ;;
  *) cat "$CLAUDE_VERDICTS" ;;
esac
EOF
chmod +x "$WORK/bin/claude"
printf '%s' "$(finding '"bug"')" >"$WORK/reviewer.json"
printf '%s' "$(verdict '"reject"' contradicts-green-gate)" >"$WORK/maintainer.json"
printf '{"id": "T-005", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-005.json
through_claude() {
  local name="$1" expected_exit="$2" expected_line="$3"
  : >"$WORK/claude-args"
  PATH="$WORK/bin:$PATH" CLAUDE_ARGS="$WORK/claude-args" CLAUDE_REVIEW="$WORK/reviewer.json" \
    CLAUDE_VERDICTS="$WORK/maintainer.json" \
    "$WORK/pass.sh" --task-file .review/T-005.json >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
}
opus="$(jq -er .opus "$LIB_DIR/claude-models.json")"
sonnet="$(jq -er .sonnet "$LIB_DIR/claude-models.json")"
through_claude "with no agents.conf every role runs on opus" 0 \
  "models: reviewer $opus, maintainer $opus"
check "a role with no line starts claude with --model opus" 0 \
  "-p --model $opus --tools Read --allowedTools Read --output" 0 "$WORK/claude-args"
mkdir -p .claude && printf 'MAINTAINER=inherit\n' >.claude/agents.conf
through_claude "inherit is refused for a role review.sh starts" 1 "with no session to inherit from"
printf 'REVIEWER=opus \t high   # reviews the change\nMAINTAINER=sonnet\n' >.claude/agents.conf
through_claude "the model of each role is printed before the run" 0 \
  "models: reviewer $opus high, maintainer $sonnet"
check "the reviewer starts with the model and effort of its role" 0 \
  "-p --model $opus --effort high --tools Read,Grep,Glob,Bash --allowedTools Read,Grep,Glob,Bash" \
  0 "$WORK/claude-args"
check "the run records the command of each role" 0 \
  '"reviewer": "claude -p --model '"$opus"' --effort high' \
  0 "$(newest_run)/meta.json"
counted "a command set by hand is named instead of the model" 0 \
  "models: reviewer REVIEWER_CMD, maintainer MAINTAINER_CMD" T-005
printf 'REVIEWER=opus fast\n' >.claude/agents.conf
runs_before="$(reviews_made)"
counted "an effort outside the list fails closed" 1 "has effort 'fast'" T-005
if [ "$(reviews_made)" -eq "$runs_before" ]; then
  echo "ok    a role that cannot run leaves no run of a review behind"
else
  echo "FAIL  a role that cannot run left a run directory behind"
  FAILURES=$((FAILURES + 1))
fi
rm .claude/agents.conf
runs_listed="$(ls .review/runs)"
printf '%s' "$(finding '"bug"')" >"$WORK/reviewer.json"
printf '%s' "$(verdict '"reject"' contradicts-green-gate)" >"$WORK/maintainer.json"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-004.json >"$WORK/run.log" 2>&1
run_of_t004="$(run_made "$runs_listed")"
cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
echo '{"test":{"status":"fail","blocking":true,"command":"false",'\
'"output":"could not boot the test simulator"}}' >"$1"
exit 1
EOF
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "red gates at landing refuse by condition 3" 3 \
  "gates are red at landing time" $? "$WORK/land.log"
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "landing the same run may be retried once after red gates" 3 \
  "gates are red at landing time" $? "$WORK/land.log"
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "red gates at landing twice send the work back to review.sh" 3 \
  "failed at or after its gates twice" $? "$WORK/land.log"
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "a landing that failed twice goes back to review.sh: the loop goes on" 3 \
  "   The loop goes on: run autotests.sh --again, then review.sh: another landing of this run "\
"would repeat uncounted" \
  $? "$WORK/land.log"
if grep -qF "the user" "$WORK/land.log"; then
  echo "FAIL  a landing that failed twice names the user — log follows"
  sed 's/^/      /' "$WORK/land.log"
  FAILURES=$((FAILURES + 1))
else
  echo "ok    and names no user"
fi
printf '{"id": "T-050", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-050.json
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-050.json >"$WORK/run.log" 2>&1
check "red gates end a run before its review" 2 "GATES RED — the work goes back" $? "$WORK/run.log"
run_records "a run with red gates records where it ended" \
  '.end == "gates-red" and .exit == 2 and .stage == "gates"'

cp "$WORK/gates.green" .review/gates.sh
runs_listed="$(ls .review/runs)"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-004.json >"$WORK/run.log" 2>&1
run_of_t004="$(run_made "$runs_listed")"
printf '#!/usr/bin/env bash\nexit 143\n' >.review/gates.sh
for attempt in first second; do
  "$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
  check "gates killed at landing refuse the $attempt time" 3 "did not run" $? "$WORK/land.log"
done
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "gates killed at landing twice send the work back to review.sh" 3 \
  "failed at or after its gates twice" $? "$WORK/land.log"

cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""},'\
'"lint":{"status":"fail","blocking":false,"command":"false","output":"style"}}' >"$1"
EOF
runs_listed="$(ls .review/runs)"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-004.json >"$WORK/run.log" 2>&1
run_of_t004="$(run_made "$runs_listed")"
for attempt in first second third; do
  "$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
  check "a failing gate that does not block never stops a $attempt landing" 0 \
    "Note: current branch is main" $? "$WORK/land.log"
done
cp "$WORK/gates.green" .review/gates.sh

# Interrupt this test's landing from its own gate. Check the count at entry and
# after interruption, regardless of how long the preparation took.
cat >.review/gates.sh <<'GATE'
#!/usr/bin/env bash
[ "$PPID" = "$TEST_LANDING_PID" ] || exit 1
cat "$TEST_COUNTER" >"$TEST_GATE_MARKER"
kill -TERM "$PPID"
GATE
start=$SECONDS
TEST_GATE_MARKER="$WORK/gates.started" TEST_COUNTER="$run_of_t004/landing-reds" \
  bash -c 'export TEST_LANDING_PID=$$; exec "$@"' _ "$LIB_DIR/land.sh" \
    --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1 &
landing=$!
while kill -0 "$landing" 2>/dev/null; do
  if [ "$((SECONDS-start))" -ge 300 ]; then
    pkill -TERM -P "$landing" 2>/dev/null
    kill -KILL "$landing" 2>/dev/null
    wait "$landing" 2>/dev/null
    cat "$WORK/land.log"
    fail_setup "test landing did not finish"
  fi
  sleep 1
done
landing_exit=0
wait "$landing" 2>/dev/null || landing_exit=$?
if [ "$landing_exit" = 143 ] && [ "$(cat "$WORK/gates.started" 2>/dev/null)" = 1 ] \
   && [ "$(cat "$run_of_t004/landing-reds")" = 1 ]; then
  echo "ok    a landing killed while the gates run is counted"
else
  echo "FAIL  expected one attempt before and after interruption at the gate (exit $landing_exit)"
  sed 's/^/      /' "$WORK/land.log"
  FAILURES=$((FAILURES + 1))
fi
printf '0\n' >"$run_of_t004/landing-reds"
cp "$WORK/gates.green" .review/gates.sh

git checkout -q -b feature || fail_setup "feature branch"
printf '#!/usr/bin/env bash\nexit 1\n' >.git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
printf 'THRESHOLD=major\nLANDING=on\nASK_AFTER_RUNS=100\n' >.review/land.conf
for attempt in first second; do
  "$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
  check "a commit that fails after green gates fails the $attempt time" 1 \
    "commit failed" $? "$WORK/land.log"
done
"$LIB_DIR/land.sh" --task-file .review/T-004.json --run "$run_of_t004" >"$WORK/land.log" 2>&1
check "a commit that failed twice sends the work back to review.sh" 3 \
  "failed at or after its gates twice" $? "$WORK/land.log"
rm .git/hooks/pre-commit

# part: harness
git checkout -q -b feature || fail_setup "feature branch"
# The end-to-end tests. They run before the review, and there is none unless they pass. Each
# review here has no findings, so a pass of the loop ends CLEAN unless the end-to-end tests did
# not pass; the last run it made is $last_run. Each runs everything, though the work is the same:
# --again (otherwise only the tests that have not passed are repeated, e2e_repeat below).
rm -f "$WORK/reviewer-ran"
mv .review/e2e.sh "$WORK/e2e.sh"
e2e_review "no end-to-end harness stops the review" 1 \
  "NO E2E HARNESS — copy CodingStandards/templates/review/project/e2e.sh" .review/T-006.json
reviewer_ran "there is no review without a harness" not
e2e_check "after a run with no harness /qa is held back" 2 "found no working harness"
mv "$WORK/e2e.sh" .review/e2e.sh
E2E_XML='<testsuite tests="0"/>' \
  e2e_review "a harness that runs no test is said to have run none" 1 \
  "app: the e2e run ran no test" .review/T-006.json
says "its run says that no end-to-end test ran" "NO END-TO-END TEST RAN — the harness is there "\
"and ran none:" "$WORK/run.log"
never_says "and calls it no missing harness" "NO E2E HARNESS" "$WORK/run.log"
reviewer_ran "there is no review where no test ran" not
e2e_check "after a run that ran no test /qa is held back and told why" 2 "E2E DID NOT RUN"
E2E_ONLY=none E2E_EXIT=143 \
  e2e_review "a harness killed before any test is said to have run none" 1 \
  "app: the e2e run ran no test (exit 143)" .review/T-006.json
rm -f "$WORK/reviewer-ran"
cp qa/test-cases.md "$WORK/test-cases.md"
printf '# Test cases\n\n- **TC-001 Answer.** Open the app: it shows 42. — manual\n' \
  >qa/test-cases.md
e2e_review "tests that no case names are no harness" 1 \
  "app: no case of qa/test-cases.md names an e2e test that ran" .review/T-006.json
cp "$WORK/test-cases.md" qa/test-cases.md
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a named test that is skipped is red" 7 "named but did not pass: AnswerE2E.shows42" \
  .review/T-006.json
rm -f "$WORK/reviewer-ran"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "a failing end-to-end test is red" 7 "app: failed: AnswerE2E.shows42" \
  .review/T-006.json
reviewer_ran "red end-to-end tests send the work back with no review" not
run_records "a red run is a run of the autotests and counts no review" \
  '.kind == "autotests" and .count == null and .end == "e2e-red" and .exit == 7'
says "its last line says that there is no review" "NOT GREEN — end-to-end tests red. There is "\
"no review until they are green." "$WORK/run.log"
# A harness says with exit 75 that its device or a tool was not there: the environment,
# not the code. The gate tries the platform once more; then the work waits, with no review.
E2E_ONLY=none E2E_EXIT=75 \
  e2e_review "a harness that says the device was not there is believed" 75 \
  "E2E COULD NOT RUN — the environment, not the code" .review/T-006.json
environment_run="$last_run"
says "it names the platform and the exit code twice" "app: .review/e2e.sh says the device or a "\
"tool was not there (exit 75), twice" "$WORK/run.log"
reviewer_ran "with no device there is no review" not
never_says "it is not called red" "E2E RED" "$WORK/run.log"
never_says "and not a missing harness" "NO E2E HARNESS" "$WORK/run.log"
if jq -e '.status == "environment" and .results.app.outcome == "environment"' \
     "$environment_run/e2e.json" >/dev/null 2>&1; then
  echo "ok    its record says the environment"
else
  echo "FAIL  its record says the environment: $environment_run/e2e.json follows"
  sed 's/^/      /' "$environment_run/e2e.json"
  FAILURES=$((FAILURES + 1))
fi
run_records "it records its end as the environment, and counts no review" \
  '.end == "environment" and .exit == 75 and .count == null'
e2e_land "such a run does not land" 3 "this is not a completed review run" .review/T-006.json \
  "$environment_run"
e2e_check "after it /qa is held back and told to run the tests again" 2 "E2E DID NOT RUN"
E2E_EXIT=75 E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "a device lost under the tests is the environment's, whatever the report holds" 75 \
  "E2E COULD NOT RUN" .review/T-006.json
if jq -e '.status == "environment"' "$last_run/e2e.json" >/dev/null 2>&1; then
  echo "ok    its record says the environment, not red"
else
  echo "FAIL  its record says the environment, not red: $last_run/e2e.json follows"
  sed 's/^/      /' "$last_run/e2e.json"
  FAILURES=$((FAILURES + 1))
fi
rm -f "$WORK/reviewer-ran"
echo 1 >"$WORK/env-times"
: >"$WORK/e2e-calls"
E2E_ENV_TIMES="$WORK/env-times" E2E_TOUCH="$WORK/e2e-calls" \
  e2e_review "the gate tries the platform once more by itself" 0 "── e2e: pass" \
  .review/T-006.json
if [ "$(grep -c . "$WORK/e2e-calls")" -eq 2 ]; then
  echo "ok    the harness ran twice"
else
  echo "FAIL  the harness ran twice: it ran $(grep -c . "$WORK/e2e-calls") time(s)"
  FAILURES=$((FAILURES + 1))
fi
says "and the run is clean" "CLEAN — autotests green, no verified findings." "$WORK/run.log"
rm -f "$WORK/reviewer-ran"

# The autotests on work whose checks are green and whose end-to-end tests have not passed repeat
# only the tests, in the run there is. Each run of e2e_review above is a whole one all the same
# (--again), since each gives the gate another report on the same work.
# e2e_repeat <name> <exit> <line> <task-file> [flags] makes a pass as the loop does;
# $new_runs is how many run folders it made. record_holds <name> <file> <jq filter>.
for task_id in T-100 T-101; do
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$task_id" >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"task": "%s", "failures": []}' "$task_id" >".review/runs/0-qa-$task_id/qa.json"
done
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "the tests of new work could not run" 75 "E2E COULD NOT RUN" \
  .review/T-100.json
reviewer_ran "there is no review of it" not
repeated="$(newest_run)"
: >"$WORK/e2e-calls"
E2E_TOUCH="$WORK/e2e-calls" \
  e2e_repeat "the next run on the same work repeats only the tests" 0 \
  "── the checks of this work are green ($(basename "$repeated")): only its end-to-end tests run "\
"again" .review/T-100.json
reviewer_ran "they pass, and the review is made"
runs_made "the repeat makes no run folder, and the review its own" 1
says "the tests ran once" "── e2e: pass" "$WORK/run.log"
says "it says that the work may be reviewed" "GREEN — the work may be reviewed: review.sh." \
  "$WORK/run.log"
record_holds "the run of the autotests takes the new end" "$repeated/meta.json" \
  '.end == "passed" and .exit == 0 and .count == null'
reviewed="$(newest_run)"
record_holds "the review stands on that run, and is the first that counts" "$reviewed/meta.json" \
  ".kind == \"review\" and .autotests == \"$(basename "$repeated")\" and .count == 1"
record_holds "the repeat leaves the run's own record of its tests as it was" \
  "$repeated/e2e.json" '.status == "environment"'
record_holds "and records its own beside it" "$repeated/e2e-again/1/e2e.json" '.status == "pass"'
record_holds "the review keeps the newest of them" "$reviewed/e2e.json" '.status == "pass"'
if ! grep -F "\"$(basename "$repeated")\"" .review/decisions/flaky.jsonl >/dev/null 2>&1; then
  echo "ok    tests that could not run and then passed are no flaky tests"
else
  echo "FAIL  tests that could not run and then passed are no flaky tests: the list follows"
  sed 's/^/      /' .review/decisions/flaky.jsonl
  FAILURES=$((FAILURES + 1))
fi
rm -f .review/decisions/flaky.jsonl
e2e_check "after the repeat /qa reads what the tests came to last" 0 "check exited 0"
e2e_land "and the run then lands" 0 "For the user to commit" .review/T-100.json "$reviewed"
e2e_repeat "work whose tests passed is reviewed again, and its pass is kept" 0 "── e2e: kept" \
  .review/T-100.json
reviewer_ran "so its reviewer ran"
cp src/answer.kt "$WORK/answer.kt.passed"
printf '// other work\n' >>src/answer.kt
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "the tests of other work run" 7 "E2E RED" .review/T-100.json
reviewer_ran "and red, they hold its review back" not
red_run="$(newest_run)"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "red tests on the same work are repeated the same way" 7 \
  "the checks of this work are green" .review/T-100.json
reviewer_ran "the repeat of red tests makes no review" not
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "a third red try on the same work runs" 7 "E2E RED" .review/T-100.json
: >"$WORK/e2e-calls"
E2E_TOUCH="$WORK/e2e-calls" E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "a fourth red try on the same work is stopped" 6 "STOPPED — the end-to-end tests "\
"of T-100 were red in 3 tries in a row on the same work ($(basename "$red_run")); nothing ran." \
  .review/T-100.json
says "it names what failed" "   app: failed: AnswerE2E.shows42" "$WORK/run.log"
says "a retry of red tests is the loop's, and does not mend them" \
  "   The loop goes on: a retry does not mend it" "$WORK/run.log"
never_says "and is no question" "For the user" "$WORK/run.log"
if [ ! -s "$WORK/e2e-calls" ]; then
  echo "ok    at that stop no test ran"
else
  echo "FAIL  at that stop no test ran: the harness ran"
  FAILURES=$((FAILURES + 1))
fi
e2e_repeat "--past-limit there needs the loop's reason" 1 "needs --because" .review/T-100.json \
  --past-limit
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "its reason lets it try once more" 7 "the checks of this work are green" \
  .review/T-100.json --past-limit --because "the device was busy with another run"
record_holds "the reason is kept with the repeat" "$red_run/e2e-again/3/past-limit.json" \
  '.because == "the device was busy with another run"'
record_holds "and not in the run's meta.json" "$red_run/meta.json" \
  '.past_limit == false and .stop == null and .because == null'
for attempt in second third; do
  E2E_XML="$(xml shows42=failed starts)" \
    e2e_repeat "a red try after the loop's reason runs ($attempt)" 7 "E2E RED" .review/T-100.json
done
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "red tries on the same work after the loop's reason stop again" 6 \
  "NOT CONVERGING — the end-to-end tests of T-100 were red in 3 tries in a row on the same work "\
"($(basename "$red_run")) after the loop's reason passed this stop; nothing ran." \
  .review/T-100.json
says "it says the reason that did not hold" \
  "   the loop's reason then, which did not hold: the device was busy with another run" \
  "$WORK/run.log"
says "and that a fresh agent looks for another way" \
  "to an agent that made none of the fixes" "$WORK/run.log"
never_says "which is no question" "For the user" "$WORK/run.log"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "another way found is tried" 7 \
  "the checks of this work are green" .review/T-100.json --past-limit --because "the clock is faked"
record_holds "the repeat records the new reason" \
  "$red_run/e2e-again/6/past-limit.json" '.whose == "stuck" and .because == "the clock is faked"'
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "--again runs all the autotests again" 75 "E2E COULD NOT RUN" .review/T-100.json \
  --again
runs_made "and the run made a folder of its own" 1
absent_run="$(newest_run)"
for attempt in second third; do
  E2E_ONLY=none E2E_EXIT=75 \
    e2e_repeat "a try with no device on the same work runs ($attempt)" 75 \
    "the checks of this work are green" .review/T-100.json
done
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "a device that stays away stops the repeat" 6 "STOPPED — the end-to-end tests of "\
"T-100 could not run in 3 tries in a row on the same work ($(basename "$absent_run")); nothing "\
"ran." .review/T-100.json
says "and names no user: the loop restores it" "   The loop goes on: restore it" "$WORK/run.log"
never_says "a device that stays away is no question" "For the user" "$WORK/run.log"
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "what the loop restored lets it try once more" 75 "the checks of this work are green" \
  .review/T-100.json --past-limit --because "the emulator is booted again"
for attempt in second third; do
  E2E_ONLY=none E2E_EXIT=75 \
    e2e_repeat "a try with no device after the loop's reason runs ($attempt)" 75 \
    "the checks of this work are green" .review/T-100.json
done
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "the loop diagnoses the missing device after a failed recovery" 6 \
  "could not run in 3 tries in a row on the same work ($(basename "$absent_run")) after the "\
"loop's reason passed this stop; nothing ran." .review/T-100.json
says "check the external dependency first" "   The loop goes on: identify what is missing" "$WORK/run.log"
E2E_XML='<testsuite tests="0"/>' \
  e2e_repeat "a harness that ran no test" 1 "NO END-TO-END TEST RAN" .review/T-100.json --again
no_test_run="$(newest_run)"
for attempt in second third; do
  E2E_XML='<testsuite tests="0"/>' \
    e2e_repeat "a repeat that runs no test runs ($attempt)" 1 "the checks of this work are green" \
    .review/T-100.json
done
E2E_XML='<testsuite tests="0"/>' \
  e2e_repeat "repeats that run no test on the same work are bounded the same way" 6 \
  "could not run in 3 tries in a row on the same work ($(basename "$no_test_run"))" \
  .review/T-100.json
says "it names what stopped them" "   app: the e2e run ran no test (exit 0)" "$WORK/run.log"
cp src/answer.kt "$WORK/answer.kt"
printf '// once more\n' >>src/answer.kt
e2e_repeat "changed work is reviewed again" 0 "CLEAN — autotests green" .review/T-100.json
reviewer_ran "the reviewer ran on the changed work"
runs_made "its autotests and its review have a folder each" 2
cp "$WORK/answer.kt.passed" src/answer.kt
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=1\n' >.review/land.conf
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "a task whose tests could not run" 75 "E2E COULD NOT RUN" \
  .review/T-101.json
e2e_repeat "a task at its limit of runs can still repeat its tests" 0 \
  "the checks of this work are green" .review/T-101.json
never_says "the limit does not stop the repeat" "LIMIT OF" "$WORK/run.log"
for tries in 0 three; do
  printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_TRIES=%s\n' "$tries" \
    >.review/land.conf
  e2e_repeat "an E2E_TRIES of '$tries' fails closed" 1 \
    "E2E_TRIES in .review/land.conf must be a whole number from 1" .review/T-101.json
done
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
# The gate before the review. No model is called until the autotests are green on the very work,
# the review runs no check and no test, and a landing repeats nothing: the stand-ins of the three
# write down each call. gated_step <name> <exit> <line> <script> [flags] runs one script of the loop on
# $gated, the task here, and calls_are <name> <checks> <tests> <models> says how often each of the
# three was called since the calls before.
gated=T-130
for task_id in T-130 T-131; do
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$task_id" >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"task": "%s", "failures": []}' "$task_id" >".review/runs/0-qa-$task_id/qa.json"
done
cp src/answer.kt "$WORK/answer.kt" && cp .review/gates.sh "$WORK/gates.plain" || fail_setup "gates"
printf '#!/usr/bin/env bash\necho called >>"%s"\nexec bash "%s" "$@"\n' "$WORK/checks-called" \
  "$WORK/gates.plain" >.review/gates.sh
no_calls() { : >"$WORK/checks-called"; : >"$WORK/tests-called"; : >"$WORK/models-called"; }
no_calls
gated_step() {
  local name="$1" expected_exit="$2" expected_line="$3" script="$4"
  shift 4
  E2E_TOUCH="$WORK/tests-called" \
    REVIEWER_CMD="echo called >>$WORK/models-called; cat $WORK/reviewer.json #" \
    MAINTAINER_CMD="echo called >>$WORK/models-called; cat $WORK/maintainer.json #" \
    "$LIB_DIR/$script" --task-file ".review/$gated.json" "$@" >"$WORK/step.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/step.log"
}
calls_are() {
  local called
  called="$(grep -c . "$WORK/checks-called") $(grep -c . "$WORK/tests-called") "\
"$(grep -c . "$WORK/models-called")"
  if [ "$called" = "$2 $3 $4" ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: the checks, the tests and the models were called $called times, not $2 $3 $4"
    FAILURES=$((FAILURES + 1))
  fi
  no_calls
}
refused="REVIEW REFUSED — the autotests are not green on this work: "
printf '// of the gate\n' >>src/answer.kt
runs_before="$(ls .review/runs)"
gated_step "with no record of the autotests there is no review" 1 \
  "${refused}they have not run yet" \
  review.sh
says "it names the one command to run" \
  "autotests.sh --task-file .review/T-130.json; once it is green, review.sh again" "$WORK/step.log"
calls_are "and calls no check, no test and no model" 0 0 0
if [ "$(ls .review/runs)" = "$runs_before" ]; then
  echo "ok    nor does it leave a run"
else
  echo "FAIL  a review that was refused left a run"
  FAILURES=$((FAILURES + 1))
fi
E2E_XML="$(xml shows42=failed starts)" \
  gated_step "red end-to-end tests send the work back" 7 \
    "app: failed: AnswerE2E.shows42" autotests.sh
calls_are "with no review" 1 1 0
gated_step "red tests are no record to review on" 1 "${refused}end-to-end tests red" review.sh
calls_are "and no model reads their work" 0 0 0
printf '// the fix\n' >>src/answer.kt
E2E_ONLY=none E2E_EXIT=75 \
  gated_step "with no device the autotests have not passed" 75 "E2E COULD NOT RUN" autotests.sh
no_calls
gated_step "and the work waits for the device" 1 \
  "${refused}the end-to-end tests could not run" review.sh
calls_are "with no review meanwhile" 0 0 0
record_holds "and none is counted" "$(newest_run)/meta.json" \
  '.kind == "autotests" and .count == null'
gated_step "once the device is back the tests alone run again" 0 \
  "GREEN — the work may be reviewed" \
  autotests.sh
calls_are "and no check" 0 1 0
green_run="$(newest_run)"
gated=T-131
gated_step "green autotests of another task are none of this one" 1 \
  "${refused}they have not run yet" \
  review.sh
gated=T-130
gated_step "green autotests let the review start" 0 \
  "CLEAN — autotests green, no verified findings." \
  review.sh
calls_are "and the review runs neither the checks nor the tests" 0 0 1
gated_review="$(newest_run)"
record_holds "it is the first review of the task" "$gated_review/meta.json" \
  ".count == 1 and .autotests == \"$(basename "$green_run")\""
if cmp -s "$gated_review/gates.json" "$green_run/gates.json" \
   && [ "$(jq -r '.status' "$gated_review/e2e.json")" = pass ]; then
  echo "ok    and it keeps what the checks and the tests came to"
else
  echo "FAIL  the review does not keep the records of its autotests"
  FAILURES=$((FAILURES + 1))
fi
gated_step "the landing of that work takes the record of the checks" 0 "── gates: green already" \
  land.sh --run "$gated_review"
calls_are "and repeats neither the checks nor the tests" 0 0 0
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_PATHS="src/*"\n' >.review/land.conf
gated_step "under other E2E_PATHS the record does not count" 1 "${refused}E2E_PATHS of" review.sh
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
cp .review/gates.sh "$WORK/gates.counted" && printf '# another check\n' >>.review/gates.sh
gated_step "nor with another gates.sh" 1 "${refused}.review/gates.sh has changed" review.sh
no_calls
gated_step "which a landing runs itself" 0 "For the user to commit" land.sh --run "$gated_review"
calls_are "and no test again" 1 0 0
cp "$WORK/gates.counted" .review/gates.sh
printf '# another harness\n' >>.review/e2e.sh
gated_step "nor with another harness" 1 "${refused}the work has changed since they ran" review.sh
cp "$WORK/e2e.green" .review/e2e.sh
printf '// a fix of a finding\n' >>src/answer.kt
gated_step "after a fix the record of before does not count" 1 \
  "${refused}the work has changed since they ran" review.sh
no_calls
gated_step "nor does the review of before land the work" 3 \
  "the tree changed after this review ran" \
  land.sh --run "$gated_review"
calls_are "and nothing runs" 0 0 0
gated_step "the autotests run on the fix" 0 "GREEN" autotests.sh
calls_are "each once" 1 1 0
gated_step "and the review after them" 0 "CLEAN" review.sh
calls_are "with no check and no test" 0 0 1
git commit -q --allow-empty -m "other work" || fail_setup "a commit after the autotests"
gated_step "a commit made since then starts the change elsewhere" 1 \
  "${refused}they ran on a change that starts at another commit" review.sh
gated_step "a final pass from where they started goes on" 0 "CLEAN" review.sh --base HEAD~1
git reset -q --soft HEAD~1 || fail_setup "the commit after the autotests taken back"
cp "$WORK/gates.plain" .review/gates.sh
cp "$WORK/answer.kt" src/answer.kt
# part: rerun
git checkout -q -b feature || fail_setup "feature branch"
# The landing's condition on a /qa failure reads every try. Its green side is the newest try
# of the run that is landed; its red side is every try of every other run of the task, the
# run's own and each repeat's, each with its own time and its own words of the cases. A try
# of the autotests that run stands on is never the red side: red and then green on the same
# work proves no fix.
for task_id in T-103 T-104 T-105 T-106 T-107 T-119; do
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$task_id" >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"time": 1, "task": "%s", "failures": [{"case": "TC-001"}]}' "$task_id" \
    >".review/runs/0-qa-$task_id/qa.json"
done
cp src/answer.kt "$WORK/answer.kt"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "the test of a /qa failure is red before its fix" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-103.json
printf '// the fix\n' >>src/answer.kt
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "the run of the fix whose own try could not run" 75 "E2E COULD NOT RUN" \
  .review/T-103.json
e2e_repeat "and whose repeat passes" 0 "only its end-to-end tests run again" .review/T-103.json
e2e_land "a fix whose own try could not run and whose repeat passed lands" 0 \
  "For the user to commit" .review/T-103.json "$(newest_run)"
cp "$WORK/answer.kt" src/answer.kt
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "a run whose own try could not run" 75 "E2E COULD NOT RUN" .review/T-104.json
same_run="$(newest_run)"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "the test of a /qa failure is red in its repeat" 7 \
  "the checks of this work are green" .review/T-104.json
e2e_repeat "and green in the next repeat on the same work" 0 \
  "only its end-to-end tests run again" .review/T-104.json
same_review="$(newest_run)"
says "the repeat names the test that failed and then passed on the same work" \
  "   app: AnswerE2E.shows42 — 1 in all" "$WORK/run.log"
says "and says where it is kept" "── flaky: failed, then passed on the same work — written into "\
".review/decisions/flaky.jsonl:" "$WORK/run.log"
flaky_list() {
  local list=.review/decisions/flaky.jsonl
  if [ "$(jq -R 'fromjson?' "$list" 2>/dev/null | jq -sc "$2")" = true ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$2» does not hold in the list — it follows"
    sed 's/^/      /' .review/decisions/flaky.jsonl 2>/dev/null
    FAILURES=$((FAILURES + 1))
  fi
}
flaky_list "the list of flaky tests has it once, with its task and its run" \
  "length == 1 and .[0].task == \"T-104\" and .[0].run == \"$(basename "$same_run")\"
   and .[0].platform == \"app\" and .[0].test == \"AnswerE2E.shows42\"
   and (.[0].time | type) == \"string\""
( . "$LIB_DIR/common.sh"
  flaky_noted "$same_run" T-104 .review/decisions/flaky.jsonl ) >"$WORK/flaky.out" 2>&1
flaky_list "the same run writes a test once" 'length == 1'
if [ ! -s "$WORK/flaky.out" ]; then
  echo "ok    and names nothing it wrote before"
else
  echo "FAIL  and names nothing it wrote before: it said"
  sed 's/^/      /' "$WORK/flaky.out"
  FAILURES=$((FAILURES + 1))
fi
printf 'not json' >>.review/decisions/flaky.jsonl
mkdir -p "$WORK/other-run/e2e-again/1"
printf '{"results": {"app": {"failed": ["AnswerE2E.shows42", "AnswerE2E.starts"], '\
'"passed": []}}}' >"$WORK/other-run/e2e.json"
printf '{"results": {"app": {"passed": ["AnswerE2E.shows42"], "failed": ["AnswerE2E.starts"]}, '\
'"ios": "none"}}' >"$WORK/other-run/e2e-again/1/e2e.json"
mkdir -p "$WORK/other-run/e2e-again/2" "$WORK/third-run/e2e-again/1"
printf '{"results": {"app": {"failed": ["AnswerE2E.shows42"], "passed": [], '\
'"skipped": ["AnswerE2E.starts"]}}}' >"$WORK/other-run/e2e-again/2/e2e.json"
printf '{"results": {"app": {"passed": ["AnswerE2E.shows42"], "failed": []}}}' \
  >"$WORK/third-run/e2e.json"
printf '{"results": {"app": {"failed": ["AnswerE2E.shows42"], "passed": []}}}' \
  >"$WORK/third-run/e2e-again/1/e2e.json"
( . "$LIB_DIR/common.sh"
  flaky_noted "$WORK/other-run" "" .review/decisions/flaky.jsonl ) >"$WORK/flaky.out" 2>&1
says "a test red, green and red again in another run is counted once more" \
  '"times":2' "$WORK/flaky.out"
flaky_list "a test that stayed red is no flaky test, and a run without a task has none" \
  '[.[] | objects] | length == 2 and .[1].task == null and .[1].test == "AnswerE2E.shows42"'
( . "$LIB_DIR/common.sh"
  flaky_noted "$WORK/third-run" T-104 .review/decisions/flaky.jsonl ) >"$WORK/flaky.out" 2>&1
flaky_list "a test that passed and then failed is none" '[.[] | objects] | length == 2'
if [ ! -s "$WORK/flaky.out" ] && [ -z "$(ls .review/decisions | grep -v '^flaky.jsonl$')" ]; then
  echo "ok    and nothing is said of it, nor left beside the list"
else
  echo "FAIL  and nothing is said of it, nor left beside the list: said, then the folder"
  sed 's/^/      /' "$WORK/flaky.out"; ls .review/decisions | sed 's/^/      /'
  FAILURES=$((FAILURES + 1))
fi
head -1 .review/decisions/flaky.jsonl >"$WORK/flaky.jsonl" \
  && cat "$WORK/flaky.jsonl" >.review/decisions/flaky.jsonl
# What an earlier run of the same work adds to the list, and the list beside a red test.
mkdir -p "$WORK/works/first" "$WORK/works/second/chosen"
try_is() { # <file> <time> <status> <failed> <passed>: a record of T-1 on the work w
  mkdir -p "$(dirname "$WORK/works/$1")"
  jq -n --argjson time "$2" --arg status "$3" --argjson failed "$4" --argjson passed "$5" \
    '{task: "T-1", fingerprint: "w", time: $time, status: $status,
      reasons: [$failed[] | "app: failed: \(.)"],
      results: {app: {failed: $failed, passed: $passed}}}' >"$WORK/works/$1"
}
try_is first/e2e.json 100 red '["AnswerE2E.opens"]' '[]'
try_is second/chosen/e2e.json 200 pass '[]' '["AnswerE2E.opens"]'
try_is second/e2e.json 201 waiting '[]' '[]'
flaky_of() { ( . "$LIB_DIR/common.sh"; run_flaky_tests "$WORK/works/$1" ) >"$WORK/flaky.out" 2>&1; }
flaky_of second
says "a test red in one run and green in the next on the same work is flaky" \
  '{"platform":"app","test":"AnswerE2E.opens"}' "$WORK/flaky.out"
flaky_of first
never_says "and the run it failed in finds nothing in the later one" "opens" "$WORK/flaky.out"
try_is third/e2e.json 300 pass '[]' '["AnswerE2E.opens"]'
flaky_of third
never_says "nor does a later pass count the same failure again" "opens" "$WORK/flaky.out"
try_is third/e2e-again/1/e2e.json 301 red '["AnswerE2E.opens"]' '[]'
printf '{"platform": "app", "test": "AnswerE2E.opens", "time": "then", "run": "prior"}\n' >"$WORK/works/list"
mkdir -p "$WORK/linked/qa"
printf '### T-222: Repair the test\n' >"$WORK/linked/TASK_TRACKER.md"
again_on() { ( . "$LIB_DIR/common.sh"; cd "$WORK/linked" &&
  red_beside_list "$WORK/works/$1" "$WORK/works/list" ) >"$WORK/flaky.out" 2>&1; }
again_on first
check "an observation alone cannot authorize a retry" 1 "no verified open task" $? "$WORK/flaky.out"
echo '- **TC-555 Open.** Check — e2e: `AnswerE2E.opens` — task: T-222' >"$WORK/linked/qa/test-cases.md"
again_on first
check "a listed test red for the first time on the work is run again" 0 \
  "flaky: app: AnswerE2E.opens" $? "$WORK/flaky.out"
says "the open follow-up is named" "open: T-222" "$WORK/flaky.out"
printf '**Status** Done\n' >>"$WORK/linked/TASK_TRACKER.md"
again_on first
check "a closed follow-up cannot authorize a retry" 1 "no verified open task" $? "$WORK/flaky.out"
printf '### T-222: Repair the test\n' >"$WORK/linked/TASK_TRACKER.md"
again_on third
check "red once more on the same work it is not" 1 "flaky: app: AnswerE2E.opens" $? \
  "$WORK/flaky.out"
try_is zeroth/chosen/e2e.json 50 red '["OtherE2E.starts"]' '[]'
try_is zeroth/e2e.json 51 waiting '[]' '[]'
again_on first
check "tests chosen to run first that let the rest run were not red" 0 \
  "flaky: app: AnswerE2E.opens" $? "$WORK/flaky.out"
rm -r "$WORK/works/zeroth"
jq '.reasons += ["app: named but did not run: AnswerE2E.closes"]' "$WORK/works/first/e2e.json" \
  >"$WORK/e2e.other" && cp "$WORK/e2e.other" "$WORK/works/first/e2e.json"
again_on first
check "nor where something else is red beside it" 1 "flaky: app: AnswerE2E.opens" $? \
  "$WORK/flaky.out"
sed 's/"w"/"w2"/' "$WORK/works/second/e2e.json" >"$WORK/e2e.other" \
  && cp "$WORK/e2e.other" "$WORK/works/second/e2e.json"
flaky_of second
never_says "nor is it flaky on other work" "opens" "$WORK/flaky.out"
printf '// more\n' >>src/answer.kt
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "a flaky test is red again on other work" 7 "app: failed: AnswerE2E.shows42" \
  .review/T-119.json
says "its history stands beside it" \
  "   flaky: app: AnswerE2E.shows42 failed and then passed on the same work 1 time(s), last " \
  "$WORK/run.log"
says "the unassigned failure needs an open task" "no verified open task" "$WORK/run.log"
never_says "an observation alone cannot send it back" "before anything is changed" "$WORK/run.log"
printf '// of no task\n' >>src/answer.kt
E2E_XML="$(xml shows42=failed starts)" REVIEWER_CMD="cat $WORK/reviewer.json #" \
  MAINTAINER_CMD="cat $WORK/maintainer.json #" "$WORK/pass.sh" >"$WORK/run.log" 2>&1
check "a flaky test is red in a run of no task" 7 "app: failed: AnswerE2E.shows42" $? \
  "$WORK/run.log"
never_says "whose reds nobody counts: it is not sent to run again" "before anything is changed" \
  "$WORK/run.log"
printf '// and more\n' >>src/answer.kt
E2E_XML="$(xml shows42=failed starts=failed)" \
  e2e_repeat "a red test beside it that is on no list" 7 "AnswerE2E.starts" .review/T-119.json
never_says "sends the work back" "before anything is changed" "$WORK/run.log"
cp "$WORK/answer.kt" src/answer.kt
e2e_land "red, then green in tries on the work that is landed is not proven" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001" \
  .review/T-104.json "$same_review"
printf '// the fix\n' >>src/answer.kt
e2e_repeat "the fix is reviewed, and its test passes" 0 "CLEAN — autotests green" \
  .review/T-104.json
e2e_land "a failure seen red only in a repeat of an earlier run, then green, lands" 0 \
  "For the user to commit" .review/T-104.json "$(newest_run)"
cp "$WORK/answer.kt" src/answer.kt
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "a run of a case that is then reworded could not run" 75 "E2E COULD NOT RUN" \
  .review/T-105.json
red_run="$(newest_run)"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "its test is red in the repeat" 7 "the checks of this work are green" \
  .review/T-105.json
sed 's/it shows 42\./it shows a number./' "$WORK/test-cases.md" >qa/test-cases.md
printf '// the fix\n' >>src/answer.kt
e2e_repeat "with the case reworded the fix is reviewed, and its test passes" 0 \
  "CLEAN — autotests green" .review/T-105.json
e2e_land "a case reworded between a red repeat and the green run proves nothing" 3 \
  "whose words changed since /qa failed it: TC-001 (as recorded in $(basename "$red_run")/"\
"e2e-again/1)" .review/T-105.json "$(newest_run)"
cp "$WORK/test-cases.md" qa/test-cases.md
cp "$WORK/answer.kt" src/answer.kt
E2E_ONLY=none E2E_EXIT=75 \
  e2e_repeat "a run of another task with the same /qa failure could not run" 75 \
  "E2E COULD NOT RUN" .review/T-106.json
E2E_XML="$(xml shows42=failed starts)" \
  e2e_repeat "and its test is red in the repeat" 7 "the checks of this work are green" \
  .review/T-106.json
printf '// the fix\n' >>src/answer.kt
e2e_repeat "the fix in a task of its own passes" 0 "CLEAN — autotests green" .review/T-107.json
e2e_land "a red repeat of another task proves nothing" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001" \
  .review/T-107.json "$(newest_run)"
cp "$WORK/answer.kt" src/answer.kt
rm -f "$WORK/reviewer-ran"
# A fix and its test in one change: the test is never red in a run of the task. e2e-gate.sh
# before runs the tests of now on the version /qa failed — the head of its qa.json, when its
# work is that commit, with the named test files of now — and its red there is the red side;
# nothing of the tree changes. The harness here runs shows42 only where src/answer_e2e.kt is,
# and fails it where src/answer.kt lacks the fix.
before_run() {
  local name="$1" expected_exit="$2" expected_line="$3" task_id="$4"
  shift 4
  "$LIB_DIR/e2e-gate.sh" before ".review/runs/before-$task_id" "$task_id" "$@" \
    >"$WORK/before.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/before.log"
}
head_work="$( . "$LIB_DIR/common.sh"; commit_fingerprint HEAD )"
for task_id in T-108 T-109 T-110 T-111 T-112; do
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$task_id" >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"time": 1, "task": "%s", "head": "%s", "work": "%s", "failures": [{"case": "TC-001"}]}' \
    "$task_id" "$(git rev-parse HEAD)" "$head_work" >".review/runs/0-qa-$task_id/qa.json"
done
printf '{"time": 1, "task": "T-110", "failures": [{"case": "TC-001"}]}' >.review/runs/0-qa-T-110/qa.json
printf '{"time": 1, "task": "T-111", "head": "%s", "work": "other", "failures": [{"case": "TC-001"}]}' \
  "$(git rev-parse HEAD)" >.review/runs/0-qa-T-111/qa.json
cp src/answer.kt "$WORK/answer.kt"
printf '// the fix\n' >>src/answer.kt
printf 'the test of TC-001\n' >src/answer_e2e.kt
status_before="$(git status --porcelain; git rev-parse HEAD; git stash list)"
E2E_FIXED_BY='// the fix' E2E_TEST_FILE=src/answer_e2e.kt \
  before_run "the test of now fails on the version /qa failed" 0 \
  "── e2e before the fix: red on $(git rev-parse HEAD)" T-108 src/answer_e2e.kt
if [ "$(git status --porcelain; git rev-parse HEAD; git stash list)" = "$status_before" ]; then
  echo "ok    and the tree, the index and the history are as they were"
else
  echo "FAIL  the run before the fix changed the tree, the index or the history"
  FAILURES=$((FAILURES + 1))
fi
if [ ! -e .review/runs/before-T-108/e2e.json ] && [ -f .review/runs/before-T-108/e2e-before.json ]
then
  echo "ok    and its record is no run of the tests of the work"
else
  echo "FAIL  the run before the fix left an e2e.json, or no e2e-before.json"
  FAILURES=$((FAILURES + 1))
fi
E2E_FIXED_BY='// the fix' E2E_TEST_FILE=src/answer_e2e.kt \
  e2e_review "the fix and its test are reviewed together" 0 "CLEAN — autotests green" \
  .review/T-108.json
e2e_land "a failure seen red on the version /qa failed lands with no other run" 0 \
  "For the user to commit" .review/T-108.json "$last_run"
E2E_TEST_FILE=src/answer_e2e.kt \
  before_run "a test that passes on the version /qa failed does not catch the defect" 2 \
  "BEFORE THE FIX NOT RED — no marked test of TC-001 failed on" T-109 src/answer_e2e.kt
E2E_TEST_FILE=src/answer_e2e.kt \
  e2e_review "its fix is reviewed" 0 "CLEAN — autotests green" .review/T-109.json
e2e_land "and the failure stays unproven" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001" \
  .review/T-109.json "$last_run"
E2E_FIXED_BY='// the fix' \
  before_run "the fix put back as a test file proves nothing" 2 "BEFORE THE FIX NOT RED" \
  T-108 src/answer.kt
E2E_XML='<testsuite tests="0"/>' \
  before_run "a run before the fix that ran no test" 1 "NO END-TO-END TEST RAN" \
  T-108 src/answer_e2e.kt
if [ ! -e .review/runs/before-T-108/e2e-before.json ]; then
  echo "ok    and it leaves no record, not even the one before it"
else
  echo "FAIL  a run before the fix that ran no test left a record"
  FAILURES=$((FAILURES + 1))
fi
before_run "a /qa record that names no commit has no version to run" 1 \
  "names a commit as the version /qa checked" T-110 src/answer_e2e.kt
before_run "work /qa checked beside uncommitted changes cannot be run again" 1 \
  "/qa checked work that was not committed beside" T-111 src/answer_e2e.kt
before_run "a test file is named from the project root" 1 "named from the project root" \
  T-108 "$PWD/src/answer_e2e.kt"
# A failure with no red side: the test of the case passes on the version /qa failed too —
# the test itself was wrong, runs on no platform of the review, or sees nothing of the
# defect. A later /qa that passes the case on other work proves the fix, and the user is
# not asked; a /qa of the same work, one that lists items and none of the case, and one
# that did not pass an item of it prove nothing.
E2E_TEST_FILE=src/answer_e2e.kt \
  e2e_review "a fix whose test was never red is reviewed" 0 "CLEAN — autotests green" \
  .review/T-112.json
never_red="a /qa failure without an end-to-end test seen red, then green: TC-001"
e2e_land "with no later /qa it is not proven" 3 "$never_red" .review/T-112.json "$last_run"
later_qa() {
  mkdir -p .review/runs/1-qa-T-112 && jq -n --arg work "$1" --argjson more "$2" \
    '{task: "T-112", time: now, work: $work, failures: []} + $more' \
    >.review/runs/1-qa-T-112/qa.json || fail_setup "a later /qa of T-112"
}
work_now="$(jq -r '.tree_fingerprint' "$last_run/meta.json")"
passes_it='{"counts": {"pass": 1}, "items": [{"id": "TC-001", "verdict": "pass"}]}'
later_qa "$head_work" "$passes_it"
e2e_land "a later /qa of the same work proves nothing" 3 "$never_red" \
  .review/T-112.json "$last_run"
later_qa "$work_now" '{"counts": {"pass": 1}, "items": [{"id": "Build", "verdict": "pass"}]}'
e2e_land "nor one that lists its items, and none of the case" 3 "$never_red" \
  .review/T-112.json "$last_run"
later_qa "$work_now" '{"counts": {"unproven": 1},
  "items": [{"id": "TC-001 on ios", "verdict": "unproven", "reason": "no device"}]}'
e2e_land "nor one that did not pass an item of it" 3 "$never_red" .review/T-112.json "$last_run"
later_qa "$work_now" "$passes_it"
e2e_land "a later /qa on other work that passes the case proves the fix" 0 \
  "For the user to commit" .review/T-112.json "$last_run"
never_says "and the user is not asked" "For the user, " "$WORK/land.log"
says_later="$(jq -c '. + {time: (now + 2), failures: [{case: "TC-001"}]}' \
  .review/runs/0-qa-T-112/qa.json)" && mkdir -p .review/runs/2-qa-T-112 \
  && printf '%s' "$says_later" >.review/runs/2-qa-T-112/qa.json \
  || fail_setup "a newer /qa of T-112 that fails the case again"
e2e_land "failed again by a newer /qa, it is not proven" 3 "$never_red" \
  .review/T-112.json "$last_run"
rm -rf .review/runs/2-qa-T-112
later_qa "$work_now" '{}'
e2e_land "a record of before /qa listed items counts beside a failing one of that kind" 0 \
  "For the user to commit" .review/T-112.json "$last_run"
jq '. + {counts: {fail: 1}, items: [{id: "TC-001", verdict: "fail", reason: "41"}]}' \
  .review/runs/0-qa-T-112/qa.json >"$WORK/qa.json" && cp "$WORK/qa.json" \
  .review/runs/0-qa-T-112/qa.json || fail_setup "a failing /qa of T-112 with its items"
e2e_land "but not beside a failing record that lists its items" 3 "$never_red" \
  .review/T-112.json "$last_run"
jq '.items = [{id: "TC-001 on ios", verdict: "fail", reason: "41"}]' \
  .review/runs/0-qa-T-112/qa.json >"$WORK/qa.json" && cp "$WORK/qa.json" \
  .review/runs/0-qa-T-112/qa.json || fail_setup "a failing /qa of T-112 on one platform"
later_qa "$work_now" \
  '{"counts": {"pass": 1}, "items": [{"id": "TC-001 on android", "verdict": "pass"}]}'
e2e_land "a pass on another platform is refused, and the item that is missing is named" 3 \
  "item TC-001 on ios failed in 0-qa-T-112 and is not among the items of 1-qa-T-112" \
  .review/T-112.json "$last_run"
later_qa "$work_now" \
  '{"counts": {"pass": 1}, "items": [{"id": "TC-001 on ios", "verdict": "pass"}]}'
printf '{"TC-001": "0000"}' >.review/runs/0-qa-T-112/cases.json
e2e_land "a case reworded since /qa failed it is not proven by a later /qa" 3 \
  "whose words changed since /qa failed it: TC-001 (as recorded in 0-qa-T-112)" \
  .review/T-112.json "$last_run"
then_900="$(jq -c '.failures = [{case: "TC-900"}]
  | .items = [{id: "TC-900 on ios", verdict: "fail", reason: "41"}]' \
  .review/runs/0-qa-T-112/qa.json)" && printf '%s' "$then_900" >.review/runs/0-qa-T-112/qa.json \
  && ( . "$LIB_DIR/common.sh"; case_digests TC-900 ) | jq -c '{"TC-900": ."TC-001"}' \
    >.review/runs/0-qa-T-112/cases.json || fail_setup "a /qa failure of a case renumbered since"
later_qa "$work_now" \
  '{"counts": {"pass": 1}, "items": [{"id": "TC-001 on android", "verdict": "pass"}]}'
e2e_land "a case given another number since /qa failed it keeps the items it failed" 3 \
  "item TC-001 on ios failed in 0-qa-T-112 and is not among the items of 1-qa-T-112" \
  .review/T-112.json "$last_run"
later_qa "$work_now" \
  '{"counts": {"pass": 1}, "items": [{"id": "TC-001 on ios", "verdict": "pass"}]}'
e2e_land "a case given another number since /qa failed it is proven under the new one" 0 \
  "For the user to commit" .review/T-112.json "$last_run"
printf '{"TC-900": "0000"}' >.review/runs/0-qa-T-112/cases.json
e2e_land "with the words of no case of now it stays under its number, not proven" 3 \
  "TC-900" .review/T-112.json "$last_run"
# The numbers alone, on a project of two cases: where the failure of a case goes.
renumbered() {
  local name="$1" failures="$2" kept="$3" expected="$4"
  rm -rf "$WORK/renumber" && mkdir -p "$WORK/renumber/qa" "$WORK/renumber/.review/runs/0-qa" \
    || fail_setup "a project of two cases"
  ( cd "$WORK/renumber" || exit 1
    printf -- '- **TC-001 One.** The first thing shows.\n- **TC-002 Two.** The second shows.\n' \
      >qa/test-cases.md
    . "$LIB_DIR/common.sh"
    jq -n --argjson failures "$failures" '{task: "T-1", time: 1, failures: $failures}' \
      >.review/runs/0-qa/qa.json
    { case_digests; case_digests TC-009; case_digests TC-001; } \
      | jq -sc '{now: .[0], as_009: .[1], as_001: .[2]}' | jq -c "$kept" \
      >.review/runs/0-qa/cases.json
    qa_records_of T-1 | jq -c '.[0] | [[.failures[].case], .renumbered]' ) \
    >"$WORK/renumber.log" 2>&1
  check "$name" 0 "$expected" $? "$WORK/renumber.log"
}
renumbered "a failure goes to the one case that has its words now" \
  '[{"case": "TC-009"}]' '{"TC-009": .as_009."TC-002"}' '[["TC-002"],{"TC-009":"TC-002"}]'
renumbered "from a number another case has now too" \
  '[{"case": "TC-001"}]' '{"TC-001": .as_001."TC-002"}' '[["TC-002"],{"TC-001":"TC-002"}]'
renumbered "never onto a case the record fails as well: two failures stay two" \
  '[{"case": "TC-009"}, {"case": "TC-001"}]' '{"TC-009": .as_009."TC-001", "TC-001": "0000"}' \
  '[["TC-009","TC-001"],null]'
renumbered "onto a case failed with the same words it does go: the two are one case" \
  '[{"case": "TC-009"}, {"case": "TC-002"}]' '{"TC-009": .as_009."TC-002", "TC-002": .now."TC-002"}' \
  '[["TC-002"],{"TC-009":"TC-002"}]'
renumbered "a case with its words under its number stays" \
  '[{"case": "TC-001"}]' '{"TC-001": .now."TC-001"}' '[["TC-001"],null]'
renumbered "and so does every case of a cases.json that is no object" \
  '[{"case": "TC-009"}]' '[.now."TC-002"]' '[["TC-009"],null]'
# The same by the file itself: /qa keeps the words of TC-001, a merge gives the number to
# another case, and the case becomes TC-003 with its words as they were.
( cd "$WORK/renumber" || exit 1
  . "$LIB_DIR/common.sh"
  printf -- '- **TC-001 One.** The first thing shows.\n' >qa/test-cases.md
  rm .review/runs/0-qa/cases.json
  printf '{"task": "T-1", "time": 1, "failures": [{"case": "TC-001"}]}' >.review/runs/0-qa/qa.json
  qa_keeps_words .review/runs/0-qa
  printf -- '- **TC-001 Two.** The second shows.\n- **TC-003 One.** The first thing shows.\n' \
    >qa/test-cases.md
  qa_records_of T-1 | jq -c '.[0] | [[.failures[].case], .renumbered]' ) >"$WORK/renumber.log" 2>&1
check "a case renumbered in the file takes its failure along" 0 '[["TC-003"],{"TC-001":"TC-003"}]' \
  $? "$WORK/renumber.log"
( cd "$WORK/renumber" && . "$LIB_DIR/common.sh" && echo 'not json' >.review/runs/0-qa/cases.json \
    && qa_records_of T-1 | jq -c '.[0].failures' ) >"$WORK/renumber.log" 2>&1
check "kept words that cannot be read leave the record as it is" 0 '[{"case":"TC-001"}]' \
  $? "$WORK/renumber.log"
rm -rf .review/runs/1-qa-T-112 .review/runs/0-qa-T-112/cases.json
rm -rf .review/runs/before-T-1[01][0-9] src/answer_e2e.kt
cp "$WORK/answer.kt" src/answer.kt
rm -f "$WORK/reviewer-ran"

# A defect this task did not bring and does not fix now goes to the task of the tracker that
# takes it: its case names that task (— task: T-nnn), and the failure is proven with no test
# and no answer of the user. The task must be in the tracker and must not be this one; the
# mark is no part of the words of the case.
for task_id in T-112 T-113 T-114; do
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' "$task_id" >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"time": 1, "task": "%s", "failures": [{"case": "TC-001"}]}' "$task_id" \
    >".review/runs/0-qa-$task_id/qa.json"
done
printf '# Task tracker\n\n### T-090: Tabs\n\n### T-113: Answer 42\n' >TASK_TRACKER.md
words_unmarked="$( . "$LIB_DIR/common.sh"; case_digests )"
moved_to() {
  sed "s/it shows 42\\./it shows 42. — task: $1/" "$WORK/test-cases.md" >qa/test-cases.md
}
moved_to T-090
if [ "$( . "$LIB_DIR/common.sh"; case_digests )" = "$words_unmarked" ]; then
  echo "ok    the task a case names is no part of its words"
else
  echo "FAIL  naming the task of a case changed its words"
  FAILURES=$((FAILURES + 1))
fi
e2e_review "a failure moved to a task of the tracker: the work is reviewed" 0 \
  "CLEAN — autotests green" .review/T-112.json
e2e_land "a failure whose case names a task of the tracker lands" 0 "For the user to commit" \
  .review/T-112.json "$last_run"
moved_to T-113
e2e_review "a failure moved to its own task: the work is reviewed" 0 "CLEAN — autotests green" \
  .review/T-113.json
e2e_land "a failure whose case names the task itself is not moved" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001" \
  .review/T-113.json "$last_run"
moved_to T-091
e2e_review "a failure moved to a task the tracker lacks: the work is reviewed" 0 \
  "CLEAN — autotests green" .review/T-114.json
e2e_land "a failure whose case names no task of the tracker is not moved" 3 \
  "goes to the task of the tracker that takes it" .review/T-114.json "$last_run"
printf '# Task tracker\n\n### T-090: Tabs\n- **Status**: ✅ done\n' >TASK_TRACKER.md
moved_to T-090
e2e_land "a failure moved to a task that is done is not moved" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001" \
  .review/T-114.json "$last_run"
printf '# Task tracker\n\n### T-090: Tabs\n- **Status**: 💡 to-do\n' >TASK_TRACKER.md
e2e_land "and one that is to do takes it" 0 "For the user to commit" .review/T-114.json "$last_run"
sed 's/it shows 42\. — e2e: `AnswerE2E.shows42`/it shows 42. — task: T-090/' "$WORK/test-cases.md" \
  >qa/test-cases.md
e2e_review "a failure moved with its test taken off: the work is reviewed" 0 \
  "CLEAN — autotests green" .review/T-114.json
e2e_land "the test of a failing case is not taken off by naming a task" 3 \
  "lost its end-to-end test after /qa failed it: TC-001" .review/T-114.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md
rm -f TASK_TRACKER.md "$WORK/reviewer-ran"

# part: devices
# The test driver invokes the same session through different parent processes.
export CODEX_SESSION_ID=selftest-owner
git checkout -q -b feature || fail_setup "feature branch"
# The hold on a platform. One run of the end-to-end tests uses android or ios at a time, in
# every copy of every project on the machine: e2e-gate.sh holds the platform with a folder in
# DEVICE_LOCK_DIR ($WORK/devices here) while it runs the harness, waits while another holds
# it, and gives it back. A second copy of the project, a clone with the files of .review/
# that are not committed, shares the platform with the first. hold_by_another <seconds from
# now> <pid> makes a hold by hand, as a run of another copy, elsewhere, would: it holds until
# then, and its run is the process <pid>. held_start <copy> <log> [flags] makes a pass
# there in the background, as e2e_review does, and $held_pid is its process; held_review
# waits for it. stamped <line> waits until the harness has stamped the line, arrives <file>
# until the file is there.
printf '{"id": "T-102", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-102.json
holds="$DEVICE_LOCK_DIR"
(
  . "$LIB_DIR/common.sh"
  HOLD_PLACE="$WORK/renewal"
  lock="$HOLD_PLACE/android.lock"
  mkdir -p "$lock"
  fixture() {
    jq -n --argjson until "$1" --argjson pid "$2" --arg started "$(process_started "$$")" \
      '{kind:"run",pid:$pid,pid_started:$started,until:$until,inherited:{pid:2}}' >"$lock/holder"
  }
  fixture 1 "$$"
  cp "$lock/holder" "$lock/old"
  if hold_renew android 60;then echo FAIL renewed-expired;exit 1;fi
  cmp "$lock/old" "$lock/holder" || exit 1
  fixture "$(($(date +%s)+20))" "$$"
  hold_renew android 120 || exit 1
  jq -e '.until > now+80 and .inherited.pid==2' "$lock/holder" || exit 1
  old=$(hold_holder "$lock")
  fixture "$(($(date +%s)+10))" 1
  cp "$lock/holder" "$lock/new"
  if hold_renew android 120 || hold_extend "$lock" 120 "$old";then exit 1;fi
  cmp "$lock/holder" "$lock/new" || exit 1
) || fail_setup "renew only the live gate, never its expired or replaced lease"
copy="$WORK/copy"
git clone -q "$repository" "$copy" || fail_setup "the second copy"
cp .review/gates.sh .review/review-policy.md .review/land.conf .review/T-102.json \
  "$copy/.review/" && cp src/answer.kt "$copy/src/answer.kt" || fail_setup "the second copy"
on_android() {
  mkdir -p "$1/app/src/main" && printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
    >"$1/app/src/main/AndroidManifest.xml" || fail_setup "an Android app in $1"
}
on_android "$repository"
on_android "$copy"
hold_by_another() {
  local started
  started="$(. "$LIB_DIR/common.sh" && process_started "$2")"
  mkdir -p "$holds/android.lock" && \
    jq -n --argjson until "$(( $(date +%s) + $1 ))" --argjson pid "$2" --arg started "$started" \
      '{pid: $pid, pid_started: $started, root: "/elsewhere/project",
        who: ".review/runs/elsewhere", kind: "run", since: ($until - 600), until: $until}' \
      >"$holds/android.lock/holder" \
    || fail_setup "a hold of another copy"
}
# Hold until the test ends the process. A busy host can take minutes between checks.
start_holder() {
  python3 -c 'import os, time
parent = os.getppid()
while parent > 1 and os.getppid() == parent:
    time.sleep(2)' &
  holder_pid=$!
  hold_by_another 600 "$holder_pid"
}
held_start() {
  local copy="$1" log="$2"
  shift 2
  [ -n "${E2E_WAIT_LOG:-}" ] || : >"$log"
  (cd "$copy" && REVIEWER_CMD="touch $WORK/reviewer-ran; cat $WORK/reviewer.json #" \
    MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    exec "$WORK/pass.sh" --task-file .review/T-102.json "$@") >>"$log" 2>&1 &
  held_pid=$!
}
held_review() {
  held_start "$@"
  wait "$held_pid"
}
stamped() {
  local tenths=0
  until grep -q "$1" "$WORK/stamps" 2>/dev/null; do
    tenths=$((tenths + 1))
    [ "$tenths" -lt 600 ] || return 1
    sleep 0.1
  done
}
arrives() {
  local tenths=0
  until [ -e "$1" ]; do
    tenths=$((tenths + 1))
    [ "$tenths" -lt 600 ] || return 1
    sleep 0.1
  done
}
: >"$WORK/stamps"
# Start both copies together. Whichever gets the device waits for the other to
# report contention in their shared log. Neither has to start a whole project first.
contention="$WORK/contention.log"
: >"$contention"
E2E_WAIT_LOG="$contention" E2E_STAMPS="$WORK/stamps" held_start "$repository" "$contention" --again
first_pid="$held_pid"
E2E_WAIT_LOG="$contention" E2E_STAMPS="$WORK/stamps" held_review "$copy" "$contention" --again
second_exit=$?
wait "$first_pid"
first_exit=$?
overlap="$(awk '$2 == "start" { if (open != "") { print "overlap"; exit } open = $3 }
  $2 == "end" && $3 == open { open = "" }' "$WORK/stamps")"
if [ "$first_exit" -eq 0 ] && [ "$second_exit" -eq 0 ] && [ -z "$overlap" ] \
   && [ "$(grep -c ' start ' "$WORK/stamps")" -eq 2 ]; then
  echo "ok    two runs of the tests on one platform never overlap"
else
  echo "FAIL  two runs of the tests on one platform never overlap: exit $first_exit and"\
" $second_exit; the stamps, then the log, follow"
  sed 's/^/      /' "$WORK/stamps" "$contention"
  FAILURES=$((FAILURES + 1))
fi
says "the second says what it waits for" "── android: waiting — held by .review/runs/" \
  "$contention"
if [ ! -e "$holds/android.lock" ]; then
  echo "ok    and the platform is given back after both"
else
  echo "FAIL  and the platform is given back after both: $holds/android.lock is there"
  FAILURES=$((FAILURES + 1))
fi
rm -f "$WORK/reviewer-ran"
start_holder
printf 'E2E_WAIT=1\nE2E_TRIES=1\n' >>.review/land.conf
held_review "$repository" "$WORK/run.log" --again
check "a platform still busy after E2E_WAIT is the environment's" 75 \
  "android: busy — held by .review/runs/elsewhere of /elsewhere/project since " $? \
  "$WORK/run.log"
reviewer_ran "and there is no review meanwhile" not
record_holds "the time it waited is recorded, and that its tests gave no result" \
  "$(newest_run)/stages.jsonl" \
  'select(.stage == "e2e") | .waited >= 1 and .outcome == "none" and .until >= .since + 1'
says "and running it again later is the loop's" \
  "   The loop goes on: run autotests.sh again later: it repeats only these tests" "$WORK/run.log"
e2e_repeat "a wait for a busy platform is no try with a device that was not there" 75 \
  "── the checks of this work are green" .review/T-102.json
hold_by_another -5 "$holder_pid"
# Some clients deny ps. Losing the start time does not mean losing the process.
expired_without_ps() (
  . "$LIB_DIR/common.sh" || exit 2
  ps() { return 126; }
  hold_ran_out "$holds/android.lock" "$(hold_holder "$holds/android.lock")"
)
expired_without_ps
holds "an unreadable live process keeps its platform" test "$?" -eq 1
e2e_repeat "a run whose hold ran out while it still lives keeps the platform" 75 \
  "android: busy — held by .review/runs/elsewhere of /elsewhere/project" .review/T-102.json
kill "$holder_pid" 2>/dev/null
wait "$holder_pid" 2>/dev/null
holds "a dead process releases its platform even without ps" expired_without_ps
e2e_repeat "a hold that ran out is taken over" 0 "── android: the hold of .review/runs/elsewhere "\
"of /elsewhere/project ran out — taking over" .review/T-102.json
says "and the repeat it let through ran the tests" "only its end-to-end tests run again" \
  "$WORK/run.log"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
mkdir -p "$holds/android.lock" && touch -t 202001010000 "$holds/android.lock" \
  || fail_setup "a hold with no record"
held_review "$repository" "$WORK/run.log" --again
check "a hold that never said who holds it is taken over after a minute" 0 \
  "names no holder and is over a minute old — taking over" $? "$WORK/run.log"
rm -f "$WORK/reviewer-ran"
: >"$WORK/stamps"
# Test platform ownership at the gate. The review path is exercised above.
gate_start() {
  local project="$1" log="$2"
  (cd "$project" && mkdir -p .review/runs/device &&
    E2E_AGAIN=true exec "$LIB_DIR/e2e-gate.sh" run .review/runs/device T-102) >"$log" 2>&1 &
  held_pid=$!
}
gate_wait() {
  gate_start "$@"
  wait "$held_pid"
}
HOLD_LEASE=3 HOLD_RENEW=1 E2E_SLEEP=300 E2E_STAMPS="$WORK/stamps" \
  gate_start "$repository" "$WORK/first.log"
first_pid="$held_pid"
stamped "android start" || fail_setup "the tests of the run to be killed did not start"
arrives "$holds/android.lock/group" || fail_setup "the run to be killed recorded no group"
harness_pid="$(awk '$2 == "start" { print $3; exit }' "$WORK/stamps")"
gate_pid="$(jq -r '.pid' "$holds/android.lock/holder" 2>/dev/null)"
case "$gate_pid" in ''|*[!0-9]*) gate_pid="" ;; esac
[ -z "$gate_pid" ] || kill -9 "$gate_pid"
HOLD_LEASE=3 HOLD_RENEW=1 gate_wait "$copy" "$WORK/second.log"
check "a gate killed while its tests run gives the platform back" 0 \
  "ran out — taking over" $? "$WORK/second.log"
says "and whoever takes it over stops the tests it left running" \
  "; stopped what it left running: " "$WORK/second.log"
# The harness, whose gate is gone, is no child of this test: once stopped it may stay a
# zombie until the system reaps it.
runs_still() {
  case "$(ps -o stat= -p "$1" 2>/dev/null)" in
    '' | *Z*) return 1 ;;
  esac
}
sleep 1
if runs_still "$harness_pid"; then
  echo "FAIL  the first harness is gone: process $harness_pid still runs"
  kill "$harness_pid" 2>/dev/null
  FAILURES=$((FAILURES + 1))
else
  echo "ok    the first harness is gone"
fi
wait "$first_pid" 2>/dev/null
# The harness starts only once its process group is recorded with the hold. Here jq, on the
# one call that records it, writes $WORK/recording and takes two seconds, or fails (JQ_GROUP).
mkdir -p "$WORK/group-jq" && printf '#!/bin/sh
case "$*" in *group_started:*) : >"%s"
  [ -z "$JQ_GROUP" ] || exit "$JQ_GROUP"; sleep 2 ;; esac
exec "%s" "$@"
' \
  "$WORK/recording" "$(command -v jq)" >"$WORK/group-jq/jq" && chmod +x "$WORK/group-jq/jq" \
  || fail_setup "a jq that records the group slowly"
rm -f "$WORK/reviewer-ran" "$WORK/recording"
: >"$WORK/stamps"
JQ_GROUP="" PATH="$WORK/group-jq:$PATH" HOLD_LEASE=3 HOLD_RENEW=1 E2E_SLEEP=30 \
  E2E_STAMPS="$WORK/stamps" gate_start "$repository" "$WORK/first.log"
first_pid="$held_pid"
arrives "$WORK/recording" || fail_setup "the run to be killed did not record its group"
gate_pid="$(jq -r '.pid' "$holds/android.lock/holder" 2>/dev/null)"
case "$gate_pid" in ''|*[!0-9]*) gate_pid="" ;; esac
[ -z "$gate_pid" ] || kill -9 "$gate_pid"
HOLD_LEASE=3 HOLD_RENEW=1 E2E_STAMPS="$WORK/stamps" gate_wait "$copy" "$WORK/second.log"
check "a gate killed while it records the group of its harness gives the platform back" 0 \
  "ran out — taking over" $? "$WORK/second.log"
sleep 1
left=""
for pid in $(awk '$2 == "start" { print $3 }' "$WORK/stamps"); do
  runs_still "$pid" && { left="$left $pid"; kill -- "-$pid" 2>/dev/null || kill "$pid"; }
done
if [ -z "$left" ] && [ "$(grep -c ' start ' "$WORK/stamps")" -eq 1 ]; then
  echo "ok    and leaves no harness: its own never started"
else
  echo "FAIL  and leaves no harness: its own never started: still running:${left:- none} — the"\
" stamps follow"
  sed 's/^/      /' "$WORK/stamps"
  FAILURES=$((FAILURES + 1))
fi
wait "$first_pid" 2>/dev/null
rm -f "$WORK/reviewer-ran"
: >"$WORK/stamps"
JQ_GROUP=5 PATH="$WORK/group-jq:$PATH" E2E_STAMPS="$WORK/stamps" \
  gate_wait "$repository" "$WORK/run.log"
check "a harness whose group cannot be recorded with the hold is not started" 75 \
  "android: the hold cannot be made at $holds/android.lock" $? "$WORK/run.log"
if [ ! -s "$WORK/stamps" ] && [ ! -e "$holds/android.lock" ]; then
  echo "ok    no test of it ran, and the platform is given back"
else
  echo "FAIL  no test of it ran, and the platform is given back: the hold is"\
" $([ -e "$holds/android.lock" ] && echo "still there" || echo gone) — the stamps follow"
  sed 's/^/      /' "$WORK/stamps"
  FAILURES=$((FAILURES + 1))
fi
# Two runs that wait for the same hold that ran out: one takes it over, the other goes on
# waiting. Here the second reads the hold first, and slowly: its jq, on the read of until,
# writes $WORK/reading and waits until the tests of the first have begun.
mkdir -p "$WORK/until-jq" && printf '#!/bin/sh
case "$*" in *".until | floor"*) : >"%s"
  tenths=0
  until grep -q " start " "%s" 2>/dev/null || [ "$tenths" -ge 600 ]; do
    sleep 0.1; tenths=$((tenths + 1))
  done ;;
esac
exec "%s" "$@"
' "$WORK/reading" "$WORK/stamps" "$(command -v jq)" \
  >"$WORK/until-jq/jq" && chmod +x "$WORK/until-jq/jq" || fail_setup "a jq that reads slowly"
sleep 0 &
gone_pid=$!
wait "$gone_pid"
hold_by_another -5 "$gone_pid"
rm -f "$WORK/reviewer-ran" "$WORK/reading"
: >"$WORK/stamps"
PATH="$WORK/until-jq:$PATH" E2E_WAIT_LOG="$WORK/second.log" E2E_STAMPS="$WORK/stamps" \
  gate_start "$copy" "$WORK/second.log"
second_pid="$held_pid"
arrives "$WORK/reading" || fail_setup "the slow run did not read the hold"
E2E_WAIT_LOG="$WORK/second.log" E2E_STAMPS="$WORK/stamps" gate_wait "$repository" "$WORK/first.log"
first_exit=$?
wait "$second_pid"
second_exit=$?
overlap="$(awk '$2 == "start" { if (open != "") { print "overlap"; exit } open = $3 }
  $2 == "end" && $3 == open { open = "" }' "$WORK/stamps")"
if [ "$first_exit" -eq 0 ] && [ "$second_exit" -eq 0 ] && [ -z "$overlap" ] \
   && [ "$(grep -c ' start ' "$WORK/stamps")" -eq 2 ]; then
  echo "ok    of two runs that wait for one hold that ran out, one takes it over and the other waits"
else
  echo "FAIL  of two runs that wait for one hold that ran out, one takes it over and the other"\
" waits: exit $first_exit and $second_exit; the stamps, then the two logs, follow"
  sed 's/^/      /' "$WORK/stamps" "$WORK/first.log" "$WORK/second.log"
  FAILURES=$((FAILURES + 1))
fi
says "the first takes it over" "ran out — taking over" "$WORK/first.log"
says "the other waits for the first, and names it" "── android: waiting — held by .review/runs/" \
  "$WORK/second.log"
says "the first by its project" " of $repository since " "$WORK/second.log"
# A taker that was killed while it took a hold over leaves <lock>.taking: once it is over a
# minute old, the next taker removes it.
rm -f "$WORK/reviewer-ran"
printf 'E2E_WAIT=5\n' >>.review/land.conf
hold_by_another -5 "$gone_pid"
mkdir -p "$holds/android.lock.taking" && touch -t 202001010000 "$holds/android.lock.taking" \
  || fail_setup "what a killed taker left"
held_review "$repository" "$WORK/run.log" --again
check "what a taker that was killed left does not keep the hold from being taken over" 0 \
  "ran out — taking over" $? "$WORK/run.log"
if [ ! -e "$holds/android.lock.taking" ] && [ ! -e "$holds/android.lock" ]; then
  echo "ok    and nothing of the take-over is left"
else
  echo "FAIL  and nothing of the take-over is left: $(ls "$holds" | tr '\n' ' ')"
  FAILURES=$((FAILURES + 1))
fi
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
rm -f "$WORK/reviewer-ran"
: >"$WORK/stamps"
E2E_SLEEP=30 E2E_STAMPS="$WORK/stamps" held_start "$repository" "$WORK/run.log" --again
stamped "android start" || fail_setup "the tests of the run to be stopped did not start"
harness_pid="$(awk '$2 == "start" { print $3; exit }' "$WORK/stamps")"
[ -d "$holds/android.lock" ] && held_while_running=yes || held_while_running=no
kill -TERM "$held_pid"
stopped_at="$(date +%s)"
wait "$held_pid"
stopped_in=$(( $(date +%s) - stopped_at ))
if [ "$held_while_running" = yes ] && [ ! -e "$holds/android.lock" ] && [ "$stopped_in" -lt 10 ]
then
  echo "ok    a run that is stopped releases at once"
  record_holds "and the time of the tests it stopped is recorded" "$(newest_run)/stages.jsonl" \
    'select(.stage == "e2e") | .outcome == "none"'
else
  echo "FAIL  a run that is stopped releases at once: held while it ran: $held_while_running;"\
" ended $stopped_in s after the stop; the hold is"\
" $([ -e "$holds/android.lock" ] && echo "still there" || echo gone) — the log follows"
  sed 's/^/      /' "$WORK/run.log"
  FAILURES=$((FAILURES + 1))
fi
if runs_still "$harness_pid"; then
  echo "FAIL  and stops its tests: process $harness_pid still runs"
  kill "$harness_pid" 2>/dev/null
  FAILURES=$((FAILURES + 1))
else
  echo "ok    and stops its tests"
fi
# stop.sh ends the run by the record the run made of itself: the same way out, the platform
# given back, its tests stopped.
: >"$WORK/stamps"
E2E_SLEEP=30 E2E_STAMPS="$WORK/stamps" held_start "$repository" "$WORK/run.log" --again
stamped "android start" || fail_setup "the tests of the run stop.sh ends did not start"
harness_pid="$(awk '$2 == "start" { print $3; exit }' "$WORK/stamps")"
"$LIB_DIR/stop.sh" >"$WORK/stop.log" 2>&1
check "stop.sh ends a run of the autotests while its tests go on" 0 "── stopped .review/runs/" $? \
  "$WORK/stop.log"
wait "$held_pid"
holds "the platform is given back" test ! -e "$holds/android.lock"
holds "its tests are stopped" eval '! runs_still "$harness_pid"'
record_holds "and the run recorded its end, as stopped" "$(newest_run)/meta.json" '.exit == 143'
says "with its next step" "   The loop goes on: " "$WORK/run.log"
rm -f "$WORK/reviewer-ran"
: >"$WORK/a-file"
DEVICE_LOCK_DIR="$WORK/a-file/devices" held_review "$repository" "$WORK/run.log" --again
check "a place where no hold can be made is said, never passed over" 75 \
  "android: the hold cannot be made at $WORK/a-file/devices/android.lock" $? "$WORK/run.log"
says "where the runs meet is the user's to say" "   For the user, only they can: let the runs meet" \
  "$WORK/run.log"
reviewer_ran "and there is no review" not
printf 'E2E_LOCK=off\n' >>.review/land.conf
DEVICE_LOCK_DIR="$WORK/a-file/devices" held_review "$repository" "$WORK/run.log" --again
check "E2E_LOCK=off runs without a hold" 0 "── e2e: pass on android" $? "$WORK/run.log"
# A harness that ends by itself within E2E_TIMEOUT is read by what it left, held or not.
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_TIMEOUT=30\n' >.review/land.conf
held_review "$repository" "$WORK/run.log" --again
check "a harness that ends within E2E_TIMEOUT passes" 0 "── e2e: pass on android" $? \
  "$WORK/run.log"
never_says "and its platform is not one whose hold cannot be made" "the hold cannot be made" \
  "$WORK/run.log"
E2E_XML="$(xml shows42=failed starts)" held_review "$repository" "$WORK/run.log" --again
check "one whose test failed within E2E_TIMEOUT is red, the test named" 7 \
  "android: failed: AnswerE2E.shows42" $? "$WORK/run.log"
printf 'E2E_LOCK=off\n' >>.review/land.conf
held_review "$repository" "$WORK/run.log" --again
check "and with E2E_LOCK=off one that ends within E2E_TIMEOUT passes" 0 \
  "── e2e: pass on android" $? "$WORK/run.log"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_TIMEOUT=2\n' >.review/land.conf
: >"$WORK/stamps"
E2E_STAMPS="$WORK/stamps" E2E_SLEEP=60 held_start "$repository" "$WORK/run.log" --again
stamped "android start" || fail_setup "the tests of the run to time out did not start"
started_at="$(date +%s)"
wait "$held_pid"
check "a harness that does not end is stopped" 75 \
  "android: .review/e2e.sh did not end in 2 s (E2E_TIMEOUT) and was stopped" $? "$WORK/run.log"
if [ $(( $(date +%s) - started_at )) -lt 20 ] && [ ! -e "$holds/android.lock" ]; then
  echo "ok    the run then ends, and gives the platform back"
else
  echo "FAIL  the run then ends, and gives the platform back: it took"\
" $(( $(date +%s) - started_at )) s; the hold is"\
" $([ -e "$holds/android.lock" ] && echo "still there" || echo gone)"
  FAILURES=$((FAILURES + 1))
fi
# What a platform that E2E_TIMEOUT stopped comes to is read from what its harness left.
says "one that left nothing could not finish its tests: the environment" \
  "E2E COULD NOT RUN — the environment, not the code:" "$WORK/run.log"
never_says "and is no missing harness" "NO E2E HARNESS" "$WORK/run.log"
never_says "nor a harness that ran no test" "NO END-TO-END TEST RAN" "$WORK/run.log"
E2E_HANG=60 held_review "$repository" "$WORK/run.log" --again
check "one stopped after its tests passed could not finish them either" 75 \
  "android: .review/e2e.sh did not end in 2 s (E2E_TIMEOUT) and was stopped" $? "$WORK/run.log"
record_holds "and never passes" "$(newest_run)/e2e.json" \
  '.status == "environment" and .results.android.outcome == "environment"'
never_says "and is no missing harness either" "NO E2E HARNESS" "$WORK/run.log"
E2E_HANG=60 E2E_XML="$(xml shows42=failed starts)" held_review "$repository" "$WORK/run.log" \
  --again
check "one stopped after a test failed is red, the test named" 7 \
  "android: failed: AnswerE2E.shows42" $? "$WORK/run.log"
says "and the stop said" \
  "android: .review/e2e.sh did not end in 2 s (E2E_TIMEOUT) and was stopped" "$WORK/run.log"
never_says "and it is no missing harness" "NO E2E HARNESS" "$WORK/run.log"
never_says "nor one that ran no test" "NO END-TO-END TEST RAN" "$WORK/run.log"
# Where the hold cannot be made, the user's line is the last line of the run, and a try that
# could not hold its platforms for that cause is no try: the stops of the repeats are not
# reached by it. A try that could not run for another cause counts as before.
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_TRIES=1\n' >.review/land.conf
: >"$WORK/a-file"
unmade_last() {
  if tail -n 1 "$WORK/run.log" | grep -qF "   For the user, only they can: let the runs meet "\
"somewhere they can write: DEVICE_LOCK_DIR in .review/land.conf"; then
    echo "ok    $1"
  else
    echo "FAIL  $1: the last line is «$(tail -n 1 "$WORK/run.log")» — log follows"
    sed 's/^/      /' "$WORK/run.log"
    FAILURES=$((FAILURES + 1))
  fi
}
DEVICE_LOCK_DIR="$WORK/a-file/devices" held_review "$repository" "$WORK/run.log" --again
check "a run whose platform could not be held ends with the environment" 75 \
  "android: the hold cannot be made at $WORK/a-file/devices/android.lock" $? "$WORK/run.log"
unmade_last "and its last line is the user's, with the place to set"
for again in second third; do
  DEVICE_LOCK_DIR="$WORK/a-file/devices" held_review "$repository" "$WORK/run.log"
  check "the $again run on the same work repeats the tests and says the same" 75 \
    "android: the hold cannot be made at $WORK/a-file/devices/android.lock" $? "$WORK/run.log"
  unmade_last "its last line is the user's again"
done
says "such tries are no tries: no stop of the repeats is reached" \
  "only its end-to-end tests run again" "$WORK/run.log"
echo 2 >"$WORK/env-times"
E2E_ENV_TIMES="$WORK/env-times" held_review "$repository" "$WORK/run.log"
check "a try with a device that was not there still counts" 75 \
  "E2E COULD NOT RUN — the environment, not the code:" $? "$WORK/run.log"
held_review "$repository" "$WORK/run.log"
check "and at E2E_TRIES the next run is stopped" 6 "could not run in 1 tries in a row" $? \
  "$WORK/run.log"
for setting in E2E_WAIT=soon E2E_TIMEOUT=-1 E2E_LOCK=yes; do
  printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n%s\n' "$setting" >.review/land.conf
  held_review "$repository" "$WORK/run.log" --again
  check "an $setting fails closed" 1 "${setting%%=*} in .review/land.conf must be " $? \
    "$WORK/run.log"
done
# A check that drives a device by hand — /qa, the executor — takes the same hold with
# device.sh, as a check of its copy of the project, for some minutes: it runs out by itself,
# and the check takes the platform again to keep it. device <copy> <log> <arguments> runs
# device.sh in a copy; the stand-ins adb and xcrun append what they are asked to
# $WORK/device.log. held_until <platform> prints until when the platform is held.
mkdir -p "$WORK/device-bin" || fail_setup "device-bin"
for tool in adb xcrun; do
  printf '#!/bin/sh\necho "%s $*" >>"$DEVICE_LOG"\n' "$tool" >"$WORK/device-bin/$tool" \
    && chmod +x "$WORK/device-bin/$tool" || fail_setup "a stand-in $tool"
done
cat >>"$WORK/device-bin/adb" <<'STUB'
case "$*" in
  devices) printf 'List of devices attached\nemulator-5554\tdevice\n' ;;
  *emulator-5564*getprop*) echo foreign ;;
  *getprop*) cat "$DEVICE_LOG.$2" ;;
  *wait-for-device) for i in 1 2 3 4 5; do [ ! -s "$DEVICE_LOG.$2" ] || break; sleep 1; done ;;
  *boot_id) echo 00000000-0000-0000-0000-000000000001 ;;
esac
STUB
cat >"$WORK/device-bin/emulator" <<'STUB'
#!/bin/sh
echo "${6#qemu.review=}" >"$DEVICE_LOG.emulator-$4"
exec sleep 60
STUB
chmod +x "$WORK/device-bin/emulator"
cat >>"$WORK/device-bin/xcrun" <<'STUB'
if [ "${STALL_INVENTORY:-}" = yes ] && [ "$2" = list ]; then exec sleep 3; fi
case "$2" in
  boot) echo "$SIMCTL_CHILD_REVIEW_BOOT_ID" >"$DEVICE_LOG.tag-$3" ;;
  getenv) cat "$DEVICE_LOG.tag-$3" 2>/dev/null || :; exit 0 ;;
esac
if [ "${DEVICE_LOCK_DIR##*/}" = leases ]; then
  db="$DEVICE_LOCK_DIR/devices"
  case "$2" in
    list)
      if [ -f "$DEVICE_LOCK_DIR/switch" ]; then
        mv "$DEVICE_LOCK_DIR/switch" "$DEVICE_LOCK_DIR/project/.git" || exit 1
      fi
      jq '{devices:{"com.apple.CoreSimulator.SimRuntime.iOS-18-0":.}}' "$db" ;;
    create)
      if [ -f "$DEVICE_LOCK_DIR/cancel" ]; then
        mv "$DEVICE_LOCK_DIR"/ios.waiting.* "$DEVICE_LOCK_DIR/cancelled" || exit 1
      fi
      id="00000000-0000-0000-0000-00000000000$(jq length "$db")"
      jq --arg id "$id" --arg name "$3" --arg model "$4" '. + [{udid:$id,name:$name,
        deviceTypeIdentifier:$model,state:"Shutdown",lastBootedAt:"fixture",isAvailable:true}]' "$db" >"$db.new" &&
        mv "$db.new" "$db" && echo "$id" ;;
    boot|shutdown)
      state=Booted
      if [ "$2" = shutdown ]; then
        [ ! -e "$DEVICE_LOCK_DIR/busy" ] || exit 1
        state=Shutdown
      fi
      jq --arg id "$3" --arg state "$state" '(.[]|select(.udid==$id).state)=$state' "$db" \
        >"$db.new" && mv "$db.new" "$db" ;;
    *) exit 1 ;;
  esac
  exit $?
fi
if [ "$*" = "simctl list devices -j" ]; then
  if [ "${DEVICE_LOCK_DIR##*/}" = pressure ]; then
    echo '{"devices":{"com.apple.CoreSimulator.SimRuntime.iOS-18-0":[{"udid":"outside","state":"Booted","isAvailable":true}]}}'
    exit 0
  fi
  state=Shutdown
  [ ! -e "$DEVICE_LOG.booted" ] || state=Booted
  jq -n --arg state "$state" --arg first "$(cat "$DEVICE_LOG.created" 2>/dev/null || :)" \
    --arg second "$(cat "$DEVICE_LOG.second" 2>/dev/null || :)" \
    '{devices:{ios:([range(3)|{udid:("00000000-0000-0000-0000-00000000000"+tostring),isAvailable:true,
    lastBootedAt:"fixture",state:(if .==0 then $state else "Booted" end)}] +
    [[$first,$second]|to_entries[]|select(.value!="")|
      {udid:("00000000-0000-0000-0000-00000000000"+((.key+3)|tostring)),isAvailable:true,
       name:.value,deviceTypeIdentifier:"phone",state:"Shutdown"}])}}'
elif [ "$2" = create ]; then
  if [ -f "$DEVICE_LOG.created" ]; then
    echo "$3" >"$DEVICE_LOG.second"
    echo 00000000-0000-0000-0000-000000000004
  else
    echo "$3" >"$DEVICE_LOG.created"
    echo 00000000-0000-0000-0000-000000000003
  fi
elif [ "$2" = delete ]; then
  [ ! -f "$DEVICE_LOG.fail-delete" ] || exit 1
  case "$3" in
    *003) rm -f "$DEVICE_LOG.created" ;;
    *004) rm -f "$DEVICE_LOG.second" ;;
    *) exit 1 ;;
  esac
elif [ "$2" = boot ]; then
  touch "$DEVICE_LOG.booted"
elif [ "$2" = shutdown ]; then
  rm -f "$DEVICE_LOG.booted"
fi
STUB
: >"$WORK/device.log"
device() {
  local copy="$1" log="$2"
  shift 2
  (cd "$copy" && DEVICE_LOG="$WORK/device.log" PATH="$WORK/device-bin:$PATH" \
    exec "$LIB_DIR/device.sh" "$@") >"$log" 2>&1
}
# A simulator can keep producing test results without launching the application.
cat >"$WORK/device-bin/xcodebuild" <<'STUB'
#!/usr/bin/env python3
import os, sys, time

if os.environ["STREAM"].startswith("events-"):
    import json

    assert sys.argv.count("-resultStreamPath") == 1
    path = sys.argv[sys.argv.index("-resultStreamPath") + 1]
    mode = os.environ["STREAM"][7:]

    def value(text):
        return {"_value": str(text)}

    def event(name, **fields):
        info = dict(actionIndex=value(0), resultIndex=value(1))
        return json.dumps(dict(name=value(name), structuredPayload=dict(resultInfo=info, **fields)))

    def end(key, status="Failure", count=1):
        case = dict(identifier=value(key), testStatus=value(status), failureSummariesCount=value(count))
        return event("testFinished", test=case)

    def issue(key, launch=True):
        message = "Failed to launch application" if launch else "XCTAssert failed"
        if mode == "assertion":
            message += ": XCTAssertNotNil failed"
        details = dict(testCaseName=value(key), message=value(message))
        return event("issueEmitted", severity=value("testFailure"), issue=details)

    with open(path, "w") as stream:
        if mode == "tail":
            stream.write("{}\n" * 360000)
        names = "AAA" if mode == "retry" else "ABC"
        results = [end(key) for key in names]
        issues = [issue(key) for key in reversed(names)]
        if mode == "gap":
            results.insert(2, end("D", "Success", 0))
        if mode == "lost":
            results.insert(0, end("Z"))
        if mode == "mixed":
            results[1] = end("B", count=2)
            issues.append(issue("B", False))
        if mode == "retry":
            issues[1] = issue("A", False)
        stream.write("\n".join(issues + results if mode == "early" else results + issues))
    for key in names:
        print(f"error: Demo.{key} : Failed to launch application")
        print(f"Test Case 'Demo.{key}' failed (0.03 seconds).")
    raise SystemExit(65)

if os.environ["STREAM"] == "duplicate":
    print("Test Case 'Demo.active' started.", flush=True)
    copy = os.dup(1)
    os.close(1)
    time.sleep(2)
    os.write(copy, b"Test Case 'Demo.active' failed (2 seconds).\n")
    sys.exit(65)
if os.environ["STREAM"] == "child":
    print("Test Case 'Demo.active' started.", flush=True)
    pid = os.fork()
    if not pid:
        time.sleep(2.5)
        print("Test Case 'Demo.active' failed (2.5 seconds).", flush=True)
        os._exit(0)
    os.close(1)
    os.waitpid(pid, 0)
    sys.exit(65)
if os.environ["STREAM"] == "split-duration":
    for n in range(3):
        print(f"Test Case 't{n}' started.")
        print(f"error: t{n} : Failed to launch application")
        print(f"Test Case 't{n}' failed (0.", end="", flush=True)
        time.sleep(.1)
        print("03 seconds).", end="\n" if n < 2 else "", flush=True)
    time.sleep(4)
    sys.exit(65)
if os.environ["STREAM"] == "noisy":
    print("Test Case 'Demo.active' started.")
    print("Test Case 'Demo.active' passed (0.25 seconds).", end="", flush=True)
    for _ in range(60):
        os.write(2, b"still running")
        time.sleep(.05)
    sys.exit(65)
if os.environ["STREAM"] == "decorated":
    print("Test Case 'Demo.active' started.")
    print("Test Case 'Demo.active' passed (0.25 seconds). [retry 1].", end="", flush=True)
    time.sleep(3.5)
    sys.exit(65)
if os.environ["STREAM"] == "lost":
    print("Test Case 'Demo.active' started.", flush=True)
    os.close(1)
    # A probe delayed by a second idle interval would accept this late exit.
    time.sleep(1.7)
    sys.exit(65)
if os.environ["STREAM"] in ("stale", "burst-stale"):
    for i in range(3):
        print(f"error: -[Demo test{i}] : Failed to launch application", file=sys.stderr, flush=True)
    if os.environ["STREAM"] == "stale":
        time.sleep(.5)
    for i in range(3):
        print(f"Test Case '-[Demo test{i}]' started.")
        print(f"Test Case '-[Demo test{i}]' failed (0.03 seconds).")
    print("suite finished")
    sys.exit(65)
for i, kind in enumerate(os.environ["STREAM"]):
    name = f"-[Demo test{i}]"
    if kind == "O":
        name = f"Demo.test user's settings {i}"
    if kind in ("1", "2"):
        device = "A" if kind == "1" else "B"
        print(f"Test Case '{name}' started.")
        print(f"error: {name} : Failed to launch application")
        print(f"Test Case '{name}' failed on '{device}' (0.03 seconds).", flush=True)
        continue
    if kind == "G":
        print(f"Test Case '{name}' started.")
        print(f"[device B] error: {name} : Failed to launch application")
        print(f"Test Case '{name}' failed on 'A' (0.03 seconds).", flush=True)
        continue
    if kind == "H":
        print(f"Test Case '{name}' passed (0.03 seconds). [retry 1]", flush=True)
        continue
    if kind in ("P", "F"):
        state = "passed" if kind == "P" else "failed"
        print(f"Test Case '{name}' {state} (0.03 seconds).", flush=True)
        continue
    print(f"[1/2] 12:34:56 Test Case '{name}' started.", flush=True)
    reason = "Application 'example.demo' does not have a process ID"
    if kind in ("J", "K", "Z"):
        if kind == "Z":
            reason += ". XCTAssertEqual failed: expected mocked status"
        source = ("Demo Tests/Test.swift", "Profile Checks/Account.m", "Source/Tests UI/Auth.swift")[i % 3]
        print(f"{source}:18: error: {name} : {reason}")
        outcome = "failed to match expected screenshot" if kind == "K" else "failed (0.03 seconds)."
        print(f"[worker 3] Test Case '{name}' {outcome}", end="" if i == 2 else "\n", flush=True)
        if i == 2:
            sys.exit(65)
        continue
    if kind == "A":
        reason = "XCTAssertTrue failed - " + reason
    if kind == "T":
        reason = "Exceeded execution time allowance"
    if kind == "B":
        reason = "Timed out waiting for application to launch a background task"
    if kind == "X":
        reason = "Failed to launch app extension"
    if kind == "L":
        reason = "Failed to launch application 'example.demo'"
    if kind == "E":
        print(f"Demo.swift:1: error: {name} : {reason}", file=sys.stderr, flush=True)
        print(f"Test Case '{name}' failed (0.03 seconds).", flush=True)
        continue
    if kind == "C":
        reason = "Could not launch application 'org.test.demo'"
    if kind == "Y":
        reason = "Timed out waiting for application 'org.test.demo' to launch"
    if kind in ("D", "I"):
        worker = i % 2 if kind == "I" else 0
        print(f"[worker {worker}] error: {name} : {reason}")
        result = worker if kind == "I" else 1
        print(f"[worker {result}] Test Case '{name}' failed (0.03 seconds).", flush=True)
        continue
    if kind == "V":
        print(f"[worker 3] 12:34:56 error: {name} : Failed to launch application org.test.demo")
        print(f"[worker 3] [1/2] 12:34:56 Test Case '{name}' failed (0.03 seconds).", flush=True)
        continue
    if kind == "U":
        reason = "Unable to launch application 'example.demo'"
        print(f"[worker 3] /tmp/Test Suite/Demo.swift:20:4: error: {name} : {reason}")
        print(f"[worker 3] Test Case '{name}' failed (0.03 seconds).", flush=True)
        continue
    if kind == "Q":
        print(f"[previous run] Demo.swift:12: error: {name} : {reason}")
        print(f"previous run Demo/Test.swift:18: error: {name} : {reason}")
        print(f"copied from Demo/Test.swift:18: error: {name} : {reason}")
        print(f"Demo archived Demo/Test.swift:18: error: {name} : {reason}")
        print(f"historical failure from Demo/Test.swift:1: error: {name} : {reason}")
        print(f"previous run Demo.swift:12: error: {name} : {reason}")
        print(f"archived Demo.swift:12: error: {name} : {reason}")
        print(f"failed on line:42: error: {name} : {reason}")
        print(f"archived /tmp/Test.swift:10: error: {name} : {reason}")
        print(f"[previous run] error: {name} : {reason}")
        print(f"warning: previous run: error: {name} : {reason}")
        print(f"Test Case '{name}' failed (0.03 seconds).", flush=True)
        continue
    for _ in range(2):
        print(f"Demo.swift:1: error: {name} : {reason}", flush=True)
    if kind == "R":
        print("warning: previous run: Test Case 'old' passed (0.01 seconds).")
    if kind == "W":
        print(f"warning: previous run: Test Case '{name}' failed (0.01 seconds).")
        print(f"Test Case '{name}' passed (0.03 seconds).", flush=True)
        continue
    if kind == "M":
        print(f"Import From Files/Demo.swift:2: error: {name} : XCTAssert failed - Test Case '{name}' failed")
    print(f"Test Case '{name}' failed (0.03 seconds).", flush=True)
    time.sleep(.03)
print("suite finished")
raise SystemExit(65)
STUB
chmod +x "$WORK/device-bin/xcodebuild"
# The synthetic stream exercises log parsing outside a managed device reservation.
mkdir -p "$WORK/stream-fixture/.review" || fail_setup "standalone stream fixture"
printf 'E2E_LOCK=off\n' >"$WORK/stream-fixture/.review/land.conf"
test_stream() (
  local sequence="$1" declared="${STREAM_DEVICE:-DEMO}"
  shift
  if [[ " $* " != *" -destination "* ]]; then
    set -- -destination "id=$declared" "$@"
  fi
  cd "$WORK/stream-fixture" || exit 1
  export DEVICE_LOCK_DIR="$WORK/stream-fixture/holds"
  STREAM="$sequence" PATH="$WORK/device-bin:$PATH" E2E_LAUNCH_FAILURE="$WORK/launch-$sequence" \
    python3 "$LIB_DIR/device_time.py" "$declared" xcodebuild test-without-building "$@" >"$WORK/stream" 2>&1
)
DEVICE_IDLE_TIMEOUT=2 DEVICE_CASE_TIMEOUT=3 test_stream split-duration
check "a decimal point cannot terminate a split result" 75 "DEMO: device unavailable" $? "$WORK/stream"
DEVICE_IDLE_TIMEOUT=1 DEVICE_CASE_TIMEOUT=6 test_stream noisy
check "stderr cannot hide the last complete result" 124 "between tests" $? "$WORK/stream"
DEVICE_IDLE_TIMEOUT=2 DEVICE_CASE_TIMEOUT=6 test_stream decorated
check "decorated final output starts the idle timeout" 124 "between tests" $? "$WORK/stream"
DEVICE_IDLE_TIMEOUT=1 DEVICE_CASE_TIMEOUT=5 test_stream lost
check "lost stdout retains its shorter timeout with stderr open" 124 "lost test output" $? "$WORK/stream"
DEVICE_IDLE_TIMEOUT=1 DEVICE_CASE_TIMEOUT=5 test_stream duplicate
check "a duplicate writer keeps the case timeout" 65 "Demo.active' failed" $? "$WORK/stream"
DEVICE_IDLE_TIMEOUT=1 DEVICE_CASE_TIMEOUT=5 test_stream child
check "a child still owns test output after its parent closes stdout" 65 "Demo.active' failed" $? "$WORK/stream"
mkdir -p "$WORK/previous run Demo" || fail_setup "quoted source path"
(cd "$WORK" && test_stream JJJ)
check "a final worker result needs no newline" 75 "DEMO: device unavailable" $? "$WORK/stream"
for stream in KKK ZZZ QQQ; do
  (cd "$WORK" && test_stream "$stream")
  check "ordinary text cannot confirm a launch failure ($stream)" 65 "Demo test2" $? "$WORK/stream"
done
STREAM_DEVICE=ACTUAL test_stream EEE -destination id=ACTUAL
check "the declared destination labels an interruption" 75 "ACTUAL: device unavailable" $? "$WORK/stream"
STREAM_DEVICE="iOS candidates: A, B" test_stream EEE -destination id=A -destination id=B
check "multiple destinations do not identify a single device" 75 "iOS candidates: A, B:" $? "$WORK/stream"
test_stream 121
check "a reservation does not combine devices" 65 "suite finished" $? "$WORK/stream"
test_stream 1222
check "the failing device overrides the reservation" 75 "B: device unavailable" $? "$WORK/stream"
says "the interruption identifies the same device" "B: device unavailable" "$WORK/launch-1222"
test_stream NLNN
check "three failed launches stop the runner" 75 "DEMO: device unavailable" $? "$WORK/stream"
says "the caller receives the device and cause" "app launch failures" "$WORK/launch-NLNN"
never_says "a fourth test is not counted" "test3" "$WORK/launch-NLNN"
test_stream EEE
check "rapid stderr errors follow their starts" 75 "DEMO: device unavailable" $? "$WORK/stream"
# Arrange a complete write and exit between a quiet select and the subsequent poll.
(
cd "$WORK/stream-fixture" || exit 1
export DEVICE_LOCK_DIR="$WORK/stream-fixture/holds"
STREAM=EEE PATH="$WORK/device-bin:$PATH" python3 -B - "$LIB_DIR" >"$WORK/exit-gap" 2>&1 <<'GAP'
import selectors, subprocess, sys
sys.path.insert(0, sys.argv[1])
import device_time

class Runner(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        global process
        super().__init__(*args, **kwargs)
        process = self

class Quiet(selectors.DefaultSelector):
    waited = False
    def select(self, timeout=None):
        if not self.waited:
            self.waited = True
            process.wait(timeout=10)
            return []
        return super().select(timeout)

subprocess.Popen = Runner
selectors.DefaultSelector = Quiet
sys.exit(device_time.run("DEMO", ["xcodebuild", "test-without-building", "-destination", "id=DEMO"]))
GAP
)
check "drain the last launch errors after a quiet select" 75 "DEMO: device unavailable" $? "$WORK/exit-gap"
test_stream ROC
check "quoted results cannot mask launch failures" 75 "DEMO: device unavailable" $? "$WORK/stream"
test_stream UVY
check "worker launch diagnostics count once per test" 75 "DEMO: device unavailable" $? "$WORK/stream"
test_stream III
check "changing workers on a held device does not restart the count" 75 "DEMO: device unavailable" $? "$WORK/stream"
test_stream ANNN
check "keep earlier test failures on device interruption" 75 "DEMO: device unavailable" $? "$WORK/stream"
says "earlier assertion remains a failed check" '"outcome": "failed", "launch": false' "$WORK/launch-ANNN"
for stream in stale burst-stale DDD AAA NNANN NNTNN NNMNN XXX BBB WWW NNPN NFNN NNHN GGG; do
  test_stream "$stream"
  check "ordinary failures interrupt the streak ($stream)" 65 "suite finished" $? "$WORK/stream"
done
serial=(-parallel-testing-enabled NO -resultBundlePath "$WORK/results.xcresult")
for mode in early lost tail; do
  STREAM_DEVICE=ACTUAL test_stream "events-$mode" "${serial[@]}" -destination id=ACTUAL
  check "serial launch failures use completed XCTest results ($mode)" 75 "ACTUAL: device unavailable" $? "$WORK/stream"
done
for mode in gap mixed retry assertion; do
  : >"$WORK/events"
  test_stream "events-$mode" "${serial[@]}" -resultStreamPath "$WORK/events"
  check "printed errors cannot override XCTest outcomes ($mode)" 65 "Demo.A" $? "$WORK/stream"
done
# A failed assertion before an interruption survives without granting partial coverage.
(
  set -e
  git clone -q "$repository" "$WORK/launch-gate"
  cp .review/T-102.json "$WORK/launch-gate/.review/"
  cd "$WORK/launch-gate"
  printf 'E2E_LOCK=platform\nE2E_WAIT=0\n' >.review/land.conf
  printf 'SDKROOT = iphoneos;\nproductType = "com.apple.product-type.application";\n' >Demo.pbxproj
  printf '#!/bin/bash\nexec xcodebuild test -destination "id=$TEST_DEVICE"\n' >.review/e2e.sh
  chmod +x .review/e2e.sh
  export PATH="$WORK/device-bin:$PATH" STREAM=ANNN CODEX_SESSION_ID=launch-fixture
  export DEVICE_LOCK_DIR="$WORK/launch/leases" DEVICE_LOG="$WORK/launch/device.log"
  export TEST_DEVICE=00000000-0000-0000-0000-000000000042
  mkdir -p "$DEVICE_LOCK_DIR"
  jq -n --arg id "$TEST_DEVICE" '[{udid:$id,name:"Demo",deviceTypeIdentifier:"phone",
    state:"Shutdown",lastBootedAt:"fixture",isAvailable:true}]' >"$DEVICE_LOCK_DIR/devices"
  "$LIB_DIR/device.sh" take ios --minutes 5
  "$LIB_DIR/device.sh" boot ios "$TEST_DEVICE"
  run=.review/runs/launch
  "$LIB_DIR/e2e-gate.sh" run "$run" T-102 || code=$?
  [ "${code:-0}" = 75 ] || exit 1
  jq -e --arg device "$TEST_DEVICE" '.status == "environment" and .results.ios.exit == 75
         and .results.ios.passed == [] and (.results.ios.interrupted | length) == 4
         and .results.ios.interrupted[0] == {test:"-[Demo test0]",outcome:"failed",launch:false}
         and ([.results.ios.interrupted[] | select(.launch)] | length) == 3
         and (.reasons[0] | contains($device))' "$run/e2e.json"
  jq -e '.[0].state == "Shutdown"' "$DEVICE_LOCK_DIR/devices"
  [ ! -e "$DEVICE_LOCK_DIR/ios.lock" ]
) >"$WORK/launch-gate.log" 2>&1
check "interruption preserves earlier failures in the gate report" 0 \
  "Failed before interruption: -[Demo test0]" $? "$WORK/launch-gate.log"
# A project can consume both output streams and omit the destination from its own log.
(
  set -e
  mkdir "$WORK/legacy-bin"
  cat >"$WORK/legacy-bin/xcodebuild" <<'STUB'
#!/bin/bash
echo "$1"
echo "diagnostic" >&2
exit 65
STUB
  chmod +x "$WORK/legacy-bin/xcodebuild"
  export PATH="$LIB_DIR/ios-bin:$WORK/legacy-bin:$PATH"
  export E2E_LAUNCH_FAILURE="$WORK/legacy.launch-failure"
  : >"$WORK/legacy.log"
  captured="$(xcodebuild test -destination id=SIM42 PRIVATE=value 2>&1)" || code=$?
  [ "$code" = 65 ] && [ "$captured" = $'test\ndiagnostic' ] || exit 1
  xcodebuild test-without-building -destination 'platform=iOS Simulator,name=Demo Phone' \
    >/dev/null 2>&1 || [ $? = 65 ]
  xcodebuild test -destination id=A -destination id=B >/dev/null 2>&1 || [ $? = 65 ]
  [ "$(cat "$WORK/legacy.log")" = $'E2E iOS destination: SIM42\nE2E iOS destination: Demo Phone\nE2E iOS destination: iOS candidates: A, B' ] || exit 1
  export E2E_LAUNCH_FAILURE="$WORK/absent/ios.launch-failure"
  xcodebuild test -destination id=SIM42 >/dev/null 2>&1 || [ $? = 65 ]
  ln -sf /usr/bin/yes "$WORK/legacy-bin/xcodebuild"
  set +e
  xcodebuild probe 2>"$WORK/pipe.log" | head -n 1 >/dev/null
  [ "${PIPESTATUS[0]}" = 141 ] && [ ! -s "$WORK/pipe.log" ] || exit 1
  echo preserved
) >"$WORK/legacy-check.log" 2>&1
check "hidden destinations preserve status and both output streams" 0 "preserved" $? "$WORK/legacy-check.log"
# A worker number is not a device, and a single label cannot identify an entire streak.
(
  base="$WORK/multi"
  for mode in observed all partial worker named mixed missing conflict disagree anonymous rotating sparse interleaved foreign reset combined swapped unrelated single banner repeated switching flipped last banners unbound unnamed_results; do
    rm -f "$base.launch-failure"
    {
      if [ "$mode" = banner ] || [ "$mode" = repeated ]; then
        echo "Testing started on 'First Phone'"
      elif [ "$mode" = observed ]; then
        echo "E2E iOS destination: iOS candidates: A, B"
        echo "Testing started on 'B'"
      elif [ "$mode" = single ]; then
        echo "E2E iOS destination: B"
      elif [ "$mode" = banners ] || [ "$mode" = unnamed_results ]; then
        echo "Testing started on 'A'"
        echo "Testing started on 'B'"
      elif [ "$mode" != anonymous ] && [ "$mode" != unbound ]; then
        echo "E2E iOS destination: iOS candidates: A, B"
        echo "Testing started on 'B'"
        echo "Testing started on 'A'"
      fi
      steps="1 2 3"
      if [ "$mode" = interleaved ] || [ "$mode" = repeated ] || [ "$mode" = switching ]; then steps="1 2 3 4 5"; fi
      for n in $steps; do
        suffix=""
        prefix="[device B] "
        case "$mode" in
          anonymous|unnamed_results|observed) prefix="" ;;
          banners) prefix=""; suffix=" on 'A'" ;;
          flipped)
            suffix=" on 'A'"
            if [ "$n" = 2 ]; then prefix="[device A] "; suffix=" on 'B'"; fi ;;
          unbound|conflict|disagree|sparse)
            if [ "$mode" = sparse ] && [ "$n" = 2 ]; then prefix=""; fi
            suffix=" on 'A'"
            if [ "$mode" = disagree ] && [ "$n" = 3 ]; then suffix=" on 'B'"; fi ;;
          combined|swapped|unrelated|banner)
            who=A
            if [ "$n" = 2 ] && [ "$mode" != unrelated ]; then who=B; fi
            prefix="[device $who] [worker 1] "
            if [ "$mode" = swapped ]; then prefix="[worker 1] [device $who] "; fi ;;
          foreign) prefix="[device C] " ;;
          reset)
            if [ "$n" = 2 ]; then
              echo "[device b] Test Case 'other' failed (0.03 seconds)."
            fi ;;
          interleaved|repeated|switching)
            prefix="[worker $n] "
            suffix=" on 'A'"
            if [ $((n%2)) = 0 ]; then suffix=" on 'B'"; fi ;;
          rotating)
            prefix="[worker $n] "
            suffix=" on 'Demo Phone'" ;;
          named|mixed|missing)
            prefix=""
            suffix=" on 'Demo Phone'"
            if [ "$mode" = mixed ] && [ "$n" = 2 ]; then suffix=" on 'Other Phone'"; fi
            if [ "$mode" = missing ] && [ "$n" = 2 ]; then suffix=""; fi ;;
        esac
        if [ "$mode" = worker ]; then prefix="[worker B] "; fi
        if { [ "$mode" = partial ] || [ "$mode" = single ]; } && [ "$n" = 2 ]; then prefix=""; fi
        echo "${prefix}Test Case '-[Example t$n]' started."
        if [ "$mode" = switching ]; then echo "Testing started${suffix}"; fi
        report="$prefix"
        if [ "$mode" = unrelated ]; then report="[device B] [worker 1] "; fi
        echo "${report}error: -[Example t$n] : Failed to launch application"
        printf '%s' "${prefix}Test Case '-[Example t$n]' failed${suffix} (0.03 seconds)."
        if [ "$mode" != last ] || [ "$n" != 3 ]; then echo; fi
      done
    } >"$base.log"
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
    case "$mode" in
      unbound|conflict|flipped|mixed|missing|partial|sparse|disagree|reset|combined|swapped|unrelated|banner)
        [ ! -f "$base.launch-failure" ] || exit 1
        continue ;;
    esac
    expected="iOS candidates: A, B"
    if [ "$mode" = banners ]; then expected=A; fi
    if [ "$mode" = observed ]; then expected=B; fi
    if [ "$mode" = interleaved ] || [ "$mode" = repeated ] || [ "$mode" = switching ]; then
      expected=A
      grep -q 'Example t5' "$base.launch-failure" || exit 1
    fi
    if [ "$mode" = last ] || [ "$mode" = all ] || [ "$mode" = single ]; then expected=B; fi
    if [ "$mode" = foreign ]; then expected=C; fi
    if [ "$mode" = named ] || [ "$mode" = rotating ]; then expected="Demo Phone"; fi
    if [ "$mode" = anonymous ]; then expected="iOS (unknown device, configure E2E_IOS_TARGETED)"; fi
    grep -q "^$expected: device unavailable" "$base.launch-failure" || exit 1
  done
  for sequence in 121 1222; do
    rm -f "$base.launch-failure"
    STREAM="$sequence" "$WORK/device-bin/xcodebuild" >"$base.log" 2>&1 || [ $? -eq 65 ] || exit 1
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" A 0 || exit 1
    if [ "$sequence" = 121 ]; then
      [ ! -f "$base.launch-failure" ] || exit 1
    else
      grep -q '^B: device unavailable' "$base.launch-failure" || exit 1
    fi
  done
  for mode in launcher sdk duplicate reset_destination; do
    rm -f "$base.launch-failure"
    {
      case "$mode" in
        launcher) echo "xcrun xcodebuild test -destination id=SIM42" ;;
        sdk) echo "/usr/bin/xcrun --sdk iphonesimulator xcodebuild test -destination id=SIM42" ;;
        duplicate) echo "xcodebuild test -destination id=SIM42 -destination id=SIM42" ;;
        reset_destination)
          echo "xcodebuild test -destination id=SIM42"
          echo "xcodebuild test" ;;
      esac
      STREAM=EEE "$WORK/device-bin/xcodebuild" || [ $? -eq 65 ] || exit 1
    } >"$base.log" 2>&1
    reserved=OTHER
    if [ "$mode" = reset_destination ]; then reserved=""; fi
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "$reserved" 0 || exit 1
    if [ "$mode" = reset_destination ]; then
      grep -q 'unknown device' "$base.launch-failure" || exit 1
    else
      grep -q '^SIM42: device unavailable' "$base.launch-failure" || exit 1
    fi
  done
  for mode in unnamed explicit decorated; do
    rm -f "$base.launch-failure"
    {
      echo "xcodebuild test -destination id=A"
      for n in 1 2 3; do
        if [ "$mode" = unnamed ] && [ "$n" = 3 ]; then
          echo "xcodebuild test -destination 'platform=iOS Simulator'"
        elif [ "$mode" = decorated ] && [ "$n" = 3 ]; then
          echo "12:04:05.001 [worker 1] xcrun --sdk iphonesimulator xcodebuild test -destination id=C"
        fi
        echo "[device B] Test Case 't$n' started."
        echo "[device B] error: t$n : Failed to launch application"
        echo "[device B] Test Case 't$n' failed on 'Unknown' (0.03 seconds)."
      done
    } >"$base.log"
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
    if [ "$mode" != explicit ]; then
      [ ! -f "$base.launch-failure" ] || exit 1
    else
      grep -q '^B: device unavailable' "$base.launch-failure" || exit 1
    fi
  done
  for last in A B; do
    rm -f "$base.launch-failure"
    {
      for n in 1 2 3; do
        echo "Test Case 't$n' started on 'A'."
        echo "error: t$n : Failed to launch application"
        echo "Test Case 't$n' failed on '$last' (0.03 seconds)."
      done
    } >"$base.log"
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" SIM42 0 || exit 1
    if [ "$last" = A ]; then
      grep -q '^A: device unavailable' "$base.launch-failure" || exit 1
    else
      [ ! -f "$base.launch-failure" ] || exit 1
    fi
  done
  # A reservation cannot narrow an unlabelled interruption to a different device.
  for result in passed failed skipped; do
    rm -f "$base.launch-failure"
    {
      for n in 1 2 3; do
        if [ "$n" = 3 ]; then echo "Test Case 'other' $result (0.03 seconds)."; fi
        echo "[device Phone] Test Case 't$n' started."
        echo "[device Phone] error: t$n : Failed to launch application"
        echo "[device Phone] Test Case 't$n' failed (0.03 seconds)."
      done
    } >"$base.log"
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" SIM42 0 || exit 1
    [ ! -f "$base.launch-failure" ] || exit 1
  done
  # Even one requested destination can produce results from multiple workers.
  for requested in "" Phone; do
    rm -f "$base.launch-failure"
    {
      echo "xcodebuild test -destination name=Phone"
      for worker in A B A; do
        echo "12:04:05.001 [worker 1] Testing started on '$worker'"
        STREAM=E "$WORK/device-bin/xcodebuild"
      done
    } >"$base.log" 2>&1
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "$requested" 0 || exit 1
    [ ! -f "$base.launch-failure" ] || exit 1
    STREAM=EE "$WORK/device-bin/xcodebuild" >>"$base.log" 2>&1
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "$requested" 0 || exit 1
    grep -q 'A, B: device unavailable' "$base.launch-failure" || exit 1
  done
  # An anonymous result cannot carry a previous device's diagnosis across a start.
  for prefix in "" "[worker 1] "; do
    rm -f "$base.launch-failure"
    {
      echo "Testing started on 'First Phone'"
      echo "${prefix}Test Case 'old' started."
      echo "${prefix}error: old : Failed to launch application"
      echo "Testing started on 'Second Phone'"
      echo "${prefix}Test Case 'old' failed (0.03 seconds)."
      STREAM=EE "$WORK/device-bin/xcodebuild"
    } >"$base.log" 2>&1
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
    [ ! -f "$base.launch-failure" ] || exit 1
  done
  for sequence in ABA BBB mismatch inferred; do
    rm -f "$base.launch-failure"
    {
      echo "[worker 1] Testing started on 'A'"
      [ "$sequence" = inferred ] || echo "[worker 2] Testing started on 'B'"
      for n in 0 1 2; do
        worker=1
        if [ "${sequence:$n:1}" = B ] || [ "$sequence" = inferred ]; then worker=2; fi
        echo "[worker $worker] Test Case 't$n' started."
        echo "[worker $worker] error: t$n : Failed to launch application"
        echo "[worker 3] Testing started on 'other$n'"
        suffix=""
        if [ "$sequence" = mismatch ] || [ "$sequence" = inferred ]; then suffix=" on 'B'"; fi
        echo "[worker $worker] Test Case 't$n' failed$suffix (0.03 seconds)."
      done
    } >"$base.log"
    python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
    if [ "$sequence" != BBB ] && [ "$sequence" != inferred ]; then
      [ ! -f "$base.launch-failure" ] || exit 1
    else
      grep -q '^B: device unavailable' "$base.launch-failure" || exit 1
    fi
  done
  # A different worker's changing destination must not mask or inherit these failures.
  rm -f "$base.launch-failure"
  {
    echo 'E2E iOS destination: iOS candidates: A, B'
    for n in 1 2 3; do
      echo "[worker 1] Testing started on 'other$n'"
      echo "[worker 2] Test Case 't$n' started."
      echo "[worker 2] error: t$n : Failed to launch application"
      echo "[worker 2] Test Case 't$n' failed (0.03 seconds)."
    done
  } >"$base.log"
  python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
  grep -q '^iOS candidates: A, B: device unavailable' "$base.launch-failure" || exit 1
  python3 -B - "$LIB_DIR" <<'PYTHON' || exit 1
import sys
sys.path.insert(0,sys.argv[1])
from device_time import LaunchFailures

for folder, expected in (("Account Report UI", 3), ("Import From Files", 3), ("Archived Documents", 3),
                         ("See previous failure in Demo", 0), ("snapshot of Demo", 0),
                         ("Review this failure Demo", 0),
                         ("Copied verbatim from Demo", 0), ("Showing last week's report Demo", 0),
                         ("Sources/Folder with spaces", 3), ("copied from Demo", 0)):
    run = LaunchFailures()
    for i in range(3):
        run.observe(b"Test Case 't' started.")
        run.observe(f"{folder}/Test.swift:1: error: t : Failed to launch application".encode())
        run.observe(b"Test Case 't' failed (0.03 seconds).")
    if run.streak != expected:
        raise SystemExit(f"{folder}: expected {expected}, got {run.streak}")

launch = b"Demo/Test.swift:1: error: t : Failed to launch application"
quote = b"archived " + launch
spaced = launch.replace(b"Demo/Test.swift", b"Login Tests.swift")
assertion = b"error: t : XCTAssertTrue failed"
for diagnostics, expected in (((spaced,), 3), ((quote,), 0), ((quote, launch), 3), ((launch, quote), 3),
                              ((launch, assertion), 0), ((assertion, launch), 0)):
    run = LaunchFailures()
    for _ in range(3):
        run.observe(b"Test Case 't' started.")
        for line in diagnostics:
            run.observe(line)
        run.observe(b"Test Case 't' failed (0.03 seconds).")
    if run.streak != expected:
        raise SystemExit(f"{diagnostics}: expected {expected}, got {run.streak}")

for sequence in ("ABA", "ABABA", "AA!AA", "AB!ABA", "AAA", "ABC", "AABB", "AABBA", "AABB!AA"):
    run = LaunchFailures()
    previous = None
    for banner in sequence:
        if banner == "!":
            run.observe(b"Test Case 'other' passed (0.03 seconds).")
            previous = None
            continue
        if banner != previous:
            run.observe(f"Testing started on '{banner}'".encode())
        previous = banner
        run.observe(b"Test Case 't' started.")
        run.observe(launch)
        run.observe(b"Test Case 't' failed (0.03 seconds).")
    if (run.streak >= 3) != (sequence in ("AAA", "ABABA", "AABBA")):
        raise SystemExit(f"unexpected streak for {sequence}: {run.streak}")
    if run.streak >= 3:
        expected = "iOS candidates: A, B" if sequence == "AABBA" else "A"
        if run.affected_device() != expected:
            raise SystemExit("reported the wrong destination")
        if sequence == "AABBA" and "starts indicate A (results unlabelled)" not in run.reason():
            raise SystemExit("lost the device indicated by the starts")
PYTHON
  # Leave a complete third result at a read boundary, with a suffix still to read.
  rm -f "$base.launch-failure"
  python3 - "$base.log" <<'PYTHON'
import sys
from pathlib import Path
log = b"".join((f"Test Case 't{i}' started.\nerror: t{i} : Failed to launch application\n"
                f"Test Case 't{i}' failed (0.03 seconds).\n").encode() for i in range(3))
Path(sys.argv[1]).write_bytes(b"x" * (65536 - len(log)) + b"\n" + log[:-1] + b" [retry 1].\n")
PYTHON
  python3 -B "$LIB_DIR/watch_ios.py" 0 "$base" "" 0 || exit 1
  [ ! -f "$base.launch-failure" ] || exit 1
  echo "checked all, partial and worker labels"
) >"$WORK/multi-check.log" 2>&1
check "only consistent device labels resolve the failing destination" 0 "checked all, partial and worker labels" $? "$WORK/multi-check.log"
# An installed harness can call xcodebuild directly, then block reading the result bundle.
(
  base="$WORK/direct"
  : >"$base.go"
  : >"$base.log"
  set -m
  (
    set +m
    (trap '' TERM; sleep 6; echo survived >"$base.stray") &
    echo "E2E iOS destination: iOS candidates: A, B"
    STREAM=EE "$WORK/device-bin/xcodebuild"
    echo "E2E iOS destination: iOS candidates: A, B"
    STREAM=E "$WORK/device-bin/xcodebuild"
    echo "Testing started on 'First Phone'"
    STREAM=EE "$WORK/device-bin/xcodebuild"
    echo '/usr/bin/xcodebuild test -destination "platform=iOS Simulator,name=Demo Phone"'
    echo 'note: xcodebuild diagnostics'
    STREAM=E "$WORK/device-bin/xcodebuild"
    sleep .4
    echo continued
    echo "Testing started on 'Resolved Phone'"
    STREAM=EE "$WORK/device-bin/xcodebuild"
    echo "Test Case 'tail' started."
    echo "error: tail : Failed to launch application"
    printf "%s" "Test Case 'tail' failed (0.03 seconds)."
    sleep 12
    echo expired
  ) >"$base.log" 2>&1 &
  pid=$!
  set +m
  python3 -B "$LIB_DIR/watch_ios.py" "$pid" "$base" "" 5 || exit 1
  wait "$pid" 2>/dev/null || :
  grep -q continued "$base.log" && ! kill -0 -- "-$pid" 2>/dev/null &&
    ! grep -q expired "$base.log" && grep -q "requested Demo Phone, started on Resolved Phone: device unavailable" "$base.launch-failure"
) >"$WORK/direct-check" 2>&1
check "a legacy runner stops before result extraction stalls" 0 "" $? "$WORK/direct-check"
# Timed calls cannot replace the ownership checks in device.sh.
check_timed_refusal() {
  local expected="$1" id="$2"
  shift 2
  DEVICE_LOG="$WORK/device.log" PATH="$WORK/device-bin:$PATH" \
    python3 "$LIB_DIR/device_time.py" "$id" "$@" >"$WORK/direct.log" 2>&1
  check "timed $1 refuses direct control ($expected)" 1 "$expected" "$?" "$WORK/direct.log"
}
check_timed_refusal "device.sh off ios DEVICE" D xcrun simctl shutdown all
check_timed_refusal "device.sh created ios DEVICE" D xcrun simctl delete D
check_timed_refusal "device.sh off android android DEVICE" emulator-5554 adb -s emulator-5554 emu kill
check_timed_refusal "one emulator command" emulator-5554 adb -s emulator-5554 emu $'avd name\nkill'
holds "no direct shutdown or deletion reached a device" test ! -s "$WORK/device.log"
# A simulator started outside the registry takes a slot without becoming ours.
printf 'LANDING=off\nE2E_WAIT=0\n' >.review/land.conf
# A missing process identity is not a request for the owner to change the lock directory.
mkdir "$WORK/no-ps" && printf '#!/bin/sh\nexit 126\n' >"$WORK/no-ps/ps" &&
  chmod +x "$WORK/no-ps/ps" || fail_setup "unavailable process inspection"
for request in manual targeted gate; do
  log="$WORK/no-ps/$request.log"
  (
    unset CODEX_SESSION_ID CODEX_THREAD_ID CLAUDE_CODE_SESSION_ID
    export PATH="$WORK/no-ps:$PATH" DEVICE_LOCK_DIR="$WORK/no-ps/holds"
    case "$request" in
      manual) device "$repository" "$log" take android ;;
      targeted) device "$repository" "$log" take ios --simulator model runtime ;;
      gate) gate_wait "$repository" "$log" ;;
    esac
  )
  check "$request reports missing process identity" 75 "process start time" "$?" "$log"
  says "$request leaves retry with the loop" "The loop goes on" "$log"
  never_says "$request needs no owner edit" "For the user" "$log"
done
(
  . "$LIB_DIR/common.sh"
  HOLD_PLACE="$WORK/intermittent"
  ticket="$HOLD_PLACE/android.run-waiting.$$"
  identity=$(python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" request-id) || exit 1
  ps() { echo known; }
  ios_ticket "$ticket" false "$identity" || exit 1
  ps() { return 126; }
  hold_take android test run 60 0 "$ticket" || exit 1
  jq -e '.pid_started=="known"' "$HOLD_PLACE/android.lock/holder" || exit 1
  if holder_is_mine "{\"pid\":$$,\"pid_started\":\"\"}"; then exit 1; fi
  if hold_renew android 120; then exit 1; fi
  ps() { echo replacement; }
  if hold_renew android 120; then exit 1; fi
  ps() { echo known; }
  hold_renew android 120 || exit 1
  ps() { return 126; }
  hold_release android
)
holds "only a verified gate renews and its owner can release after losing ps" test "$?" -eq 0
DEVICE_LOCK_DIR="$WORK/pressure" REVIEW_IOS_SLOTS=1 device "$repository" "$WORK/pressure.log" \
  take ios --simulator com.apple.CoreSimulator.SimDeviceType.iPhone-16 \
  com.apple.CoreSimulator.SimRuntime.iOS-18-0
check "a full host leaves the simulator request waiting" 75 "busy" $? "$WORK/pressure.log"
holds "external devices are only listed" test "$(cat "$WORK/device.log")" = "xcrun simctl list devices -j"
STALL_INVENTORY=yes DEVICE_COMMAND_TIMEOUT=0.5 DEVICE_LOCK_DIR="$WORK/pressure" \
  device "$repository" "$WORK/stalled.log" take ios --simulator \
    com.apple.CoreSimulator.SimDeviceType.iPhone-16 com.apple.CoreSimulator.SimRuntime.iOS-18-0
check "a stalled device command observes the configured limit" 1 "timed out" $? "$WORK/stalled.log"
holds "inventory timeout leaves no platform hold" test ! -e "$WORK/pressure/ios.lock"
DEVICE_COMMAND_TIMEOUT=0.5 holds "recovery and release report command timeouts without losing ownership" \
  python3 -B - "$WORK/pressure" "$LIB_DIR" <<'PY'
import sys
from unittest.mock import patch

sys.path.insert(0, sys.argv[2])
from simulators import stopped_launches
import subprocess
import contextlib, io, json, os, tempfile
import simulators as sim
from pathlib import Path

with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, CODEX_SESSION_ID="demo"):
    os.environ.pop("REVIEW_RUN_LEASE", None)
    sim.home = Path(work)
    sim.gate = sim.home / "ios.lock"
    sim.registry = sim.home / "simulators.json"
    sim.gate.mkdir()
    sim.save(sim.gate / "holder", dict(kind="simulators", token="demo"))
    sim.save(sim.registry, {"target": dict(gate_token="demo", owner=sim.root, since=1,
                                          until=2, session=sim.manual_session(), checkout="copy")})
    output = io.StringIO()
    with patch.object(sim, "checkout_identity", return_value="copy"), contextlib.redirect_stderr(output):
        with patch.object(sim, "inventory", side_effect=subprocess.TimeoutExpired(["xcrun","simctl","list"], 0.5)):
            assert sim.step("release", []) == 1
    assert "target: simctl list timed out after 0.5s" in output.getvalue()
    record = json.loads(sim.registry.read_text())["target"]
    assert record["owner"] == sim.root and record["retry"] > 0

for platform, operation in (("android", "adb devices"), ("ios", "simctl list devices")):
    with patch("subprocess.check_output", side_effect=subprocess.TimeoutExpired("list", 0.5)):
        try:
            stopped_launches(platform, ["first", "second"])
        except subprocess.TimeoutExpired as error:
            assert error.timeout == 0.5 and operation in error.cmd
            assert "first" in error.cmd and "second" in error.cmd
        else:
            raise AssertionError("a timed out discovery cannot prove that a device stopped")

with patch("subprocess.check_output", return_value="List of devices attached\\n") as adb:
    assert stopped_launches("android", ["emulator-5554"])
    adb.assert_called_once_with(["adb", "devices"], text=True, timeout=0.5)
PY
# Two copies share a host. A failed shutdown keeps the lease until the watcher retries.
leases="$WORK/leases"
mkdir -m 700 "$leases" && echo '[]' >"$leases/devices" || fail_setup "simulator inventory"
leased() {
  DEVICE_LOCK_DIR="$leases" REVIEW_IOS_SLOTS=2 device "$@"
}
take_simulator() {
  leased "$1" "$leases/take" take ios --simulator com.apple.CoreSimulator.SimDeviceType.iPhone-16 \
    com.apple.CoreSimulator.SimRuntime.iOS-18-0 --minutes "$2"
}
# Replace a disposable checkout during discovery. Its old request cannot start a device.
(
  leases="$WORK/replaced/leases"
  mkdir -p "$leases" && chmod 700 "$leases" && echo '[]' >"$leases/devices" &&
    git init -q --separate-git-dir="$leases/first" "$leases/project" &&
    git init -q --separate-git-dir="$leases/second" "$leases/other" &&
    cp "$leases/other/.git" "$leases/switch" && mkdir "$leases/project/.review" &&
    cp .review/land.conf "$leases/project/.review/" || exit 1
  take_simulator "$leases/project" 5
  [ "$?" -eq 143 ] && [ ! -f "$leases/switch" ] &&
    [ ! -d "$leases/ios.lock" ] && [ "$(cat "$leases/devices")" = '[]' ]
)
holds "a replaced checkout cannot create or take a simulator" test "$?" -eq 0
# Cancel inside the fake create, after admission but before boot, without racing a timer.
: >"$leases/cancel"
take_simulator "$repository" 5
holds "the cancelled request stops" test "$?" -eq 143
holds "the cancellation ran during creation" test -f "$leases/cancelled"
holds "the cancelled request leaves no platform hold" test ! -d "$leases/ios.lock"
holds "the cancelled device stays off" jq -e 'length==1 and .[0].state=="Shutdown"' "$leases/devices"
rm -f "$leases/cancel"
holds "the first copy takes a simulator" take_simulator "$repository" 5
holds "the next request reuses the cancelled creation" test \
  "$(grep -c 'simctl create' "$WORK/device.log")" = 1
cp "$copy/.review/land.conf" "$leases/saved" && cp .review/land.conf "$copy/.review/land.conf" ||
  fail_setup "no wait for the second lease"
holds "the second copy takes another without waiting for release" take_simulator "$copy" 5
mv "$leases/saved" "$copy/.review/land.conf" || fail_setup "restore the second copy"
holds "both simulators are running" jq -e 'length==2 and all(.state=="Booted")' "$leases/devices"
own="$(jq -r '.[0].udid' "$leases/devices")"
other="$(jq -r '.[1].udid' "$leases/devices")"
attachment() {
  printf '{"tool_input":{"action":"%s","device":"%s"}}\n' "$1" "$2" |
    DEVICE_LOCK_DIR="${3:-$leases}" device "$repository" "$WORK/attach.log" check-attach
}
STALL_INVENTORY=yes DEVICE_COMMAND_TIMEOUT=0.5 attachment attach "$own"
check "a stalled lease check blocks attachment and identifies the simulator" 2 \
  "$own: simctl list devices" $? "$WORK/attach.log"
says "attachment reports the command timeout" "timed out after 0.5" "$WORK/attach.log"
never_says "a timeout does not disprove ownership" "No lease" "$WORK/attach.log"
holds "interactive work keeps its leased device" attachment attach "$own"
holds "inspection needs no new attachment" attachment inspect "$other"
for target in "$other" missing; do
  attachment attach "$target"
  check "route $target attachment to local tests" 2 "XCUITest" $? "$WORK/attach.log"
done
# Snapshot the gap between a test exiting and the watcher releasing its device.
ended="$WORK/ended/leases"
mkdir -p "$ended/ios.lock" && cp "$leases/ios.lock/holder" "$ended/ios.lock/" &&
  cp "$leases/devices" "$ended/" &&
  jq --arg id "$own" '.[$id].run="ios.run.ended"' "$leases/simulators.json" >"$ended/simulators.json" ||
  fail_setup "snapshot of ended test"
touch "$ended/ios.run.ended"
(leases="$ended"; export REVIEW_RUN_LEASE=ios.run.ended; take_simulator "$repository" 5 9>&-)
holds "an ended test cannot take again" test "$?" -eq 143
holds "refusal precedes cleanup" cmp "$leases/devices" "$ended/devices"
DEVICE_LOCK_DIR="$ended" REVIEW_RUN_LEASE=ios.run.ended device "$repository" "$ended/off" off ios "$own"
holds "an ended test cannot use an unlocked marker" test "$?" -ne 0
REVIEW_RUN_LEASE=ios.run.ended python3 "$LIB_DIR/simulators.py" "$ended" release
holds "an ended test cannot explicitly release the lease" test "$?" -ne 0
(
  marker=ios.run.ended
  exec 9<"$ended/$marker"
  python3 -c 'import fcntl, hashlib, os
fcntl.flock(9, fcntl.LOCK_EX)
os.lseek(9, 123, os.SEEK_SET)
print(hashlib.sha256(b"123").hexdigest())' >"$ended/identity" || exit 1
  jq --arg id "$own" --arg digest "$(cat "$ended/identity")" '.[$id].descriptor=$digest' \
    "$ended/simulators.json" >"$ended/new" && mv "$ended/new" "$ended/simulators.json" || exit 1
  export REVIEW_RUN_LEASE="$marker" DEVICE_LOCK_DIR="$ended"
  device "$repository" "$ended/valid" booted ios ios "$own" || exit 1
  if device "$repository" "$ended/reopened" off ios "$own" 9<"$ended/$marker"; then exit 1; fi
  if device "$repository" "$ended/no-fd" off ios "$own" 9>&-; then exit 1; fi
  exec 9>&-
  exec 9<>"$ended/$marker"
  python3 -c 'import fcntl; fcntl.flock(9,fcntl.LOCK_EX)' || exit 1
  if device "$repository" "$ended/relocked" off ios "$own"; then exit 1; fi
  python3 -c 'import os; os.lseek(9, 456, os.SEEK_SET)' || exit 1
  if device "$repository" "$ended/foreign" release ios; then exit 1; fi
  if device "$repository" "$ended/changed" off ios "$own"; then exit 1; fi
  cmp "$leases/devices" "$ended/devices"
) || fail_setup "only the gate inherits the locked marker"
holds "the watcher alone owns cleanup" cmp "$leases/devices" "$ended/devices"
jq --arg id "$own" '.[$id].until=1' "$leases/simulators.json" >"$ended/simulators.json"
attachment attach "$own" "$ended"
check "route expired attachment to local tests" 2 "XCUITest" $? "$WORK/attach.log"
# Hold the watcher's lock to separate expiry cleanup from the requesting agent.
(
  exec 9>"$ended/watcher"
  python3 -c 'import fcntl; fcntl.flock(9,fcntl.LOCK_EX)' || exit 1
  leases="$ended"
  take_simulator "$copy" 10 && cmp "$leases/devices" "$WORK/leases/devices"
) || fail_setup "renewal must leave another checkout's expired simulator to its watcher"
# Snapshot the lease and replace its platform gate without changing the boot.
cp "$leases/simulators.json" "$ended/simulators.json"
jq '.token="replacement"' "$leases/ios.lock/holder" >"$ended/ios.lock/holder"
DEVICE_LOCK_DIR="$ended" device "$repository" "$ended/off" off ios "$own"
holds "a replacement gate cannot stop an earlier launch" test "$?" -ne 0
holds "the earlier launch is left untouched" cmp "$leases/devices" "$ended/devices"
attachment attach "$own" "$ended"
check "a new gate cannot claim a prior attachment" 2 "XCUITest" $? "$WORK/attach.log"
(leases="$ended"; take_simulator "$repository" 5)
holds "a replacement gate cannot renew an earlier lease at capacity" test "$?" -eq 75
holds "replacement leaves both running devices alone" cmp "$leases/devices" "$ended/devices"
leased "$repository" "$leases/off" booted ios ios "$other"
holds "the other lease cannot be claimed" test "$?" -ne 0
leased "$repository" "$leases/off" off ios "$other"
holds "the other lease cannot be stopped" test "$?" -ne 0
# A different launch can reuse the same UDID while the lease is still valid.
jq '.[0].lastBootedAt="replacement"' "$leases/devices" >"$leases/restarted" &&
  mv "$leases/devices" "$leases/original" && mv "$leases/restarted" "$leases/devices" ||
  fail_setup "replace simulator launch"
for action in booted off; do
  leased "$repository" "$leases/$action" "$action" ios ios "$own"
  check "$action rejects a different boot of the same simulator" 1 "simulator launch not verified" "$?" "$leases/$action"
done
holds "the replacement stays running" jq -e '.[0].state=="Booted"' "$leases/devices"
mv "$leases/original" "$leases/devices" || fail_setup "restore simulator launch"
CODEX_SESSION_ID=other take_simulator "$repository" 45
holds "a second session cannot extend this copy's lease" test "$?" -eq 75
CODEX_SESSION_ID=other leased "$repository" "$leases/off" off ios "$own"
holds "a second session cannot stop this copy's simulator" test "$?" -eq 1
CODEX_SESSION_ID=other leased "$repository" "$leases/release" release ios
holds "a second session cannot release this copy's simulator" test "$?" -eq 1
holds "the owner can stop its leased simulator" leased "$repository" "$leases/off" off ios "$own"
holds "only that device stopped" jq -e 'map(.state)==["Shutdown","Booted"]' "$leases/devices"
CODEX_SESSION_ID=other take_simulator "$repository" 5
holds "a second session cannot restart it" test "$?" -eq 75
holds "renewal restarts the same simulator" take_simulator "$repository" 5
holds "both are running again" jq -e 'map(.state)==["Booted","Booted"]' "$leases/devices"
holds "the first copy can renew at capacity" take_simulator "$repository" 15
holds "a shorter renewal succeeds" take_simulator "$repository" 5
holds "only its own lease grew" jq -e --arg owner "$repository" 'length==2 and
  any(.owner==$owner and .until > now+360) and any(.owner!=$owner and .until < now+360)' "$leases/simulators.json"
holds "the first copy releases its own simulator" leased "$repository" "$leases/release" release ios
holds "the second simulator is still running" jq -e 'map(.state)==["Shutdown","Booted"]' "$leases/devices"
: >"$leases/busy"
leased "$copy" "$leases/release" release ios
holds "a failed shutdown is reported" test "$?" -eq 1
holds "the failed shutdown stays with its owner" jq -e --arg owner "$copy" \
  'any(.owner==$owner and .error)' "$leases/simulators.json"
rm -f "$leases/busy"
for ((tick=0; tick<60; tick++)); do
  [ -d "$leases/ios.lock" ] || break
  sleep 1
done
holds "the watcher retries shutdown" jq -e 'all(.state=="Shutdown")' "$leases/devices"
holds "the watcher returns the platform" test ! -d "$leases/ios.lock"
: >"$WORK/device.log"
# An interactive attachment is checked alongside its live lease above.
held_until() { jq -r '.until' "$holds/$1.lock/holder" 2>/dev/null; }
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
rm -f "$WORK/reviewer-ran"
: >"$WORK/stamps"
: >"$WORK/device-take.log"
: >"$WORK/run.log"
E2E_WAIT_LOG="$WORK/device-take.log" E2E_STAMPS="$WORK/stamps" gate_start "$repository" "$WORK/run.log"
stamped "android start" || fail_setup "the tests of the run a check waits for did not start"
device "$repository" "$WORK/device-take.log" take android
take_exit=$?
grep -q "android end" "$WORK/stamps" && after_the_run=yes || after_the_run=no
wait "$held_pid"
if [ "$take_exit" -eq 0 ] && [ "$after_the_run" = yes ] && [ -d "$holds/android.lock" ]; then
  echo "ok    device.sh take waits while a run holds the platform"
else
  echo "FAIL  device.sh take waits while a run holds the platform: exit $take_exit; after the"\
" run's tests: $after_the_run — the stamps, then its log, follow"
  sed 's/^/      /' "$WORK/stamps" "$WORK/device-take.log"
  FAILURES=$((FAILURES + 1))
fi
says "and says whom it waits for" "── android: waiting — held by .review/runs/" \
  "$WORK/device-take.log"
held_review "$repository" "$WORK/run.log" --again
check "a run takes over the hold of its own copy's check" 0 \
  "is this copy's own — taking over" $? "$WORK/run.log"
device "$copy" "$WORK/device-take.log" take android
check "device.sh take holds a free platform at once" 0 \
  "── android: held for this copy of the project until " $? "$WORK/device-take.log"
printf 'E2E_WAIT=1\n' >>.review/land.conf
held_review "$repository" "$WORK/run.log" --again
check "while a check of another copy holds the platform a run waits" 75 \
  "android: busy — held by a check by hand of " $? "$WORK/run.log"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_WAIT=60\n' >.review/land.conf
waits_in() {
  local deadline=$((SECONDS + 300))
  until grep -Fq "android: waiting — held by ${3:-.review/runs/elsewhere of /elsewhere/project} since " "$1" 2>/dev/null; do
    kill -0 "$2" 2>/dev/null && [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 0.1
  done
}
: >"$WORK/run.log"
gate_start "$repository" "$WORK/run.log"
observed=no
waits_in "$WORK/run.log" "$held_pid" "a check by hand of $copy" && observed=yes
device "$copy" "$WORK/device-release.log" release android
release_exit=$?
wait "$held_pid"
check "its release lets the run go" 0 "── e2e: pass on android" $? "$WORK/run.log"
holds "the contender saw the manual holder before release" test "$observed" = yes
check "device.sh release gives the platform back" 0 "── android: given back" "$release_exit" \
  "$WORK/device-release.log"
# As on macOS, the directory used to issue commands can alias its physical path.
ln -s "$holds" "$WORK/lock-alias" || fail_setup "lock alias"
export DEVICE_LOCK_DIR="$WORK/lock-alias"
device "$repository" "$WORK/device-take.log" take ios android
check "device.sh take holds several platforms" 0 "── ios: held for this copy" $? \
  "$WORK/device-take.log"
mkdir "$holds/android.lock.taking" || fail_setup "simulate a launch in progress"
device "$repository" "$WORK/release-busy.log" release android
holds "release during launch is refused" test "$?" -ne 0
holds "the launch retains the hold" test -s "$holds/android.lock/holder"
rmdir "$holds/android.lock.taking" || fail_setup "finish the simulated launch"
# A device is switched off only where this copy recorded that it booted it (device.sh booted):
# one that another task or another copy booted, or that every task shares, is left as it is.
device "$repository" "$WORK/device-booted.log" booted android android emulator-5554
holds "an existing emulator cannot be claimed" test "$?" -ne 0
device "$repository" "$WORK/device-booted.log" boot android Test 5554
holds "a running port stays untouched" test "$?" -ne 0
device "$repository" "$WORK/device-booted.log" boot android Test 5564
holds "a competing emulator on the port is refused" test "$?" -ne 0
device "$repository" "$WORK/device-booted.log" boot android Test 5558
device "$repository" "$WORK/device-booted.log" booted android android emulator-5558
check "device.sh booted records a device this copy booted" 0 \
  "── android: emulator-5558 is recorded as booted by this copy" $? "$WORK/device-booted.log"
for action in booted off; do
  CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" "$action" android android emulator-5558
  holds "a second session cannot use $action on this platform hold" test "$?" -ne 0
done
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" release android
holds "a second session cannot release this platform" test "$?" -ne 0
holds "the first session still has its device" test -s "$WORK/device.log.emulator-5558"
cp "$WORK/device.log.emulator-5558" "$WORK/first-tag"
echo 00000000000000000000000000000000 >"$WORK/device.log.emulator-5558"
device "$repository" "$WORK/device-off.log" off android android emulator-5558
check "retire only the old launch on a changed tag" 0 "removed stale record, left replacement untouched" $? "$WORK/device-off.log"
never_says "no kill on a replacement" "adb -s emulator-5558 emu kill" "$WORK/device.log"
mv "$WORK/first-tag" "$WORK/device.log.emulator-5558"
device "$repository" "$WORK/device-off.log" off android android emulator-5558
check "the old tag cannot restore ownership" 1 "not a device this copy recorded" $? "$WORK/device-off.log"
never_says "no kill after retirement" "adb -s emulator-5558 emu kill" "$WORK/device.log"
device "$repository" "$WORK/device-booted.log" boot android Test 5566
device "$repository" "$WORK/device-booted.log" boot android Test 5556
device "$repository" "$WORK/device-booted.log" boot android Test 5562
device "$repository" "$WORK/device-booted.log" booted ios ios 00000000-0000-0000-0000-000000000001
holds "a running simulator cannot be claimed" test "$?" -ne 0
device "$repository" "$WORK/device-booted.log" boot ios 00000000-0000-0000-0000-000000000000
device "$copy" "$WORK/device-booted.log" booted android android emulator-5570
holds "another checkout cannot claim without its own lease" test "$?" -ne 0
jq -n --arg root "$copy" '{root:$root,devices:["emulator-5570"]}' >"$holds/android.booted.foreign"
device "$repository" "$WORK/device-booted.log" boot android Test 5570
holds "an existing record prevents a new launch" test "$?" -ne 0
device "$repository" "$WORK/device-off.log" off android android emulator-5566
check "device.sh off switches a device off while this copy holds its platform" 0 \
  "── android: switched off emulator-5566" $? "$WORK/device-off.log"
says "with adb" "adb -s emulator-5566 emu kill" "$WORK/device.log"
device "$repository" "$WORK/device-off.log" off ios ios ""
check "an empty simulator ID cannot select every device" 1 "needs one simulator UDID" $? "$WORK/device-off.log"
device "$repository" "$WORK/device-off.log" off ios 00000000-0000-0000-0000-000000000000
check "and a simulator" 0 "── ios: switched off 00000000-0000-0000-0000-000000000000" $? "$WORK/device-off.log"
says "with simctl" "xcrun simctl shutdown 00000000-0000-0000-0000-000000000000" "$WORK/device.log"
cp "$WORK/device.log" "$WORK/device.log.before"
for foreign in emulator-5554 emulator-5570 emulator-5558 emulator-5566; do
  device "$repository" "$WORK/device-off.log" off android android "$foreign"
  check "off refuses $foreign, which this copy did not record or has switched off" 1 \
    "android: $foreign is not a device this copy recorded as booted" $? "$WORK/device-off.log"
done
says "it is left as it is, and the loop goes on" \
  "   The loop goes on: go on: it is not this run's device and is left as it is" \
  "$WORK/device-off.log"
holds "and nothing is switched off" cmp -s "$WORK/device.log" "$WORK/device.log.before"
device "$repository" "$WORK/device-off.log" off android
check "off with no device switches off what this copy booted" 0 \
  "── android: switched off emulator-5556" $? "$WORK/device-off.log"
says "each of them" "── android: switched off emulator-5562" "$WORK/device-off.log"
never_says "and never the device another copy booted" "emulator-5570" "$WORK/device.log"
never_says "nor one nobody recorded" "emulator-5554" "$WORK/device.log"
holds "the record of the other copy stays" grep -qsF emulator-5570 "$holds"/android.booted.*
device "$repository" "$WORK/device-off.log" off android
check "and once more there is nothing of this copy to switch off" 0 \
  "── android: this copy recorded no device as booted: nothing is switched off" $? \
  "$WORK/device-off.log"
rm -f "$holds"/android.booted.* "$WORK/device.log.before"
device "$repository" "$WORK/device-created.log" created ios all
check "a group selector never names one simulator" 1 "unknown simulator" $? "$WORK/device-created.log"
device "$repository" "$WORK/device-created.log" created ios 00000000-0000-0000-0000-000000000002
holds "an existing simulator cannot be registered for deletion" test "$?" -ne 0
device "$repository" "$WORK/device-created.log" create ios phone ios
check "a new temporary simulator has a verified ID" 0 "00000000-0000-0000-0000-000000000003" $? "$WORK/device-created.log"
device "$repository" "$WORK/device-created.log" created ios 00000000-0000-0000-0000-000000000003
check "created verifies creation by this copy" 0 "is recorded as created" $? "$WORK/device-created.log"
device "$copy" "$WORK/device-delete.log" delete ios
check "delete refuses where this copy does not hold the platform" 1 \
  "nothing is deleted" $? "$WORK/device-delete.log"
touch "$WORK/device.log.fail-delete"
device "$repository" "$WORK/device-delete.log" delete ios
holds "a failed deletion is reported" test "$?" -ne 0
rm -f "$WORK/device.log.fail-delete"
device "$repository" "$WORK/device-delete.log" delete ios
check "device.sh delete deletes the simulators this copy created" 0 "── ios: deleted 00000000-0000-0000-0000-000000000003" \
  $? "$WORK/device-delete.log"
says "with simctl" "xcrun simctl delete 00000000-0000-0000-0000-000000000003" "$WORK/device.log"
never_says "and never the simulator another copy created" "xcrun simctl delete 00000000-0000-0000-0000-000000000002" "$WORK/device.log"
device "$repository" "$WORK/device-delete.log" delete ios
check "and once more there is nothing of this copy to delete" 0 \
  "── ios: this copy recorded no simulator as created: nothing is deleted" $? \
  "$WORK/device-delete.log"
rm -f "$holds"/ios.created.*
export DEVICE_LOCK_DIR="$holds"
held_before="$(held_until android)"
device "$repository" "$WORK/device-take.log" take android --minutes 90
held_after="$(held_until android)"
if [ $(( ${held_after:-0} - ${held_before:-0} )) -ge 3000 ]; then
  echo "ok    taken again, the hold is made longer"
else
  echo "FAIL  taken again, the hold is made longer: until $held_before, then $held_after — the"\
" log follows"
  sed 's/^/      /' "$WORK/device-take.log"
  FAILURES=$((FAILURES + 1))
fi
device "$repository" "$WORK/status.log" status
check "device.sh status says who holds each platform, and until when" 0 \
  "android: held by a check by hand of " $? "$WORK/status.log"
says "and of every platform held" "ios: held by a check by hand of " "$WORK/status.log"
device "$repository" "$WORK/device-release.log" release android ios
release_exit=$?
if [ "$release_exit" -eq 0 ] && [ ! -e "$holds/android.lock" ] && [ ! -e "$holds/ios.lock" ]
then
  echo "ok    device.sh release gives every platform it names back"
else
  echo "FAIL  device.sh release gives every platform it names back: exit $release_exit — the"\
" log follows"
  sed 's/^/      /' "$WORK/device-release.log"
  FAILURES=$((FAILURES + 1))
fi
start_holder
cp "$WORK/device.log" "$WORK/device.log.before"
device "$repository" "$WORK/device-off.log" off android android emulator-5554
check "off refuses while another holds the platform" 1 \
  "android is held by .review/runs/elsewhere of /elsewhere/project since " $? \
  "$WORK/device-off.log"
says "taking the platform first is the loop's" "   The loop goes on: take the platform first" \
  "$WORK/device-off.log"
device "$repository" "$WORK/device-release.log" release android
check "release refuses while another holds the platform" 1 \
  "android is held by .review/runs/elsewhere of /elsewhere/project since " $? \
  "$WORK/device-release.log"
if cmp -s "$WORK/device.log" "$WORK/device.log.before" && \
   [ "$(jq -r '.root' "$holds/android.lock/holder" 2>/dev/null)" = /elsewhere/project ]; then
  echo "ok    and neither switches a device off nor touches the other's hold"
else
  echo "FAIL  and neither switches a device off nor touches the other's hold: the stand-ins"\
" were asked, or the hold changed — what they were asked follows"
  sed 's/^/      /' "$WORK/device.log"
  FAILURES=$((FAILURES + 1))
fi
printf 'E2E_WAIT=1\n' >>.review/land.conf
device "$repository" "$WORK/device-take.log" take android
check "a platform still held by another after E2E_WAIT is not taken" 75 \
  "android: busy — held by .review/runs/elsewhere of /elsewhere/project since " $? \
  "$WORK/device-take.log"
says "and taking it later is the loop's" "   The loop goes on: " "$WORK/device-take.log"
device "$repository" "$WORK/status.log" status
check "device.sh status names a run of another copy" 0 \
  "android: held by .review/runs/elsewhere of /elsewhere/project since " $? "$WORK/status.log"
mkdir -p "$holds/ios.lock" && cp "$holds/android.lock/holder" "$holds/ios.lock/holder" \
  && rm -rf "$holds/android.lock" || fail_setup "a hold of another copy on ios"
device "$repository" "$WORK/device-take.log" take ios android
check "a take that cannot hold every platform it names" 75 "ios: busy — held by " $? \
  "$WORK/device-take.log"
if [ ! -e "$holds/android.lock" ]; then
  echo "ok    holds none of them"
else
  echo "FAIL  holds none of them: $holds/android.lock is there"
  FAILURES=$((FAILURES + 1))
fi
kill "$holder_pid" 2>/dev/null
wait "$holder_pid" 2>/dev/null
rm -rf "$holds/ios.lock" "$holds/android.lock"
# A take that still waits is ended by a release of its own copy: the process the take recorded.
# The take of another copy that waits for the same platform goes on, and so does the holder.
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_WAIT=120\n' >.review/land.conf
start_holder
start_take() {
  : >"$2" || fail_setup "the waiting log of a take"
  device "$1" "$2" take android &
}
start_take "$repository" "$WORK/device-take.log"
take_pid=$!
start_take "$copy" "$WORK/device-take-copy.log"
other_take_pid=$!
waits_in "$WORK/device-take.log" "$take_pid" && waits_in "$WORK/device-take-copy.log" "$other_take_pid" \
  || fail_setup "the takes that wait for a held platform"
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" release android
holds "a second session cannot cancel a queued request" test "$?" -ne 0
holds "the first session still waits" kill -0 "$take_pid"
device "$repository" "$WORK/device-release.log" release android
check "device.sh release ends the take of its copy that still waits" 0 \
  "── android: the take of this copy that waited for it is ended (process " $? \
  "$WORK/device-release.log"
wait "$take_pid"
check "the take ends as stopped, and taking again is the loop's" 143 \
  "   The loop goes on: go on: take the platform again when a check needs it" $? \
  "$WORK/device-take.log"
holds "the take of another copy waits on" kill -0 "$other_take_pid"
holds "the one who holds the platform goes on, and holds it" test \
  "$(jq -r '.root' "$holds/android.lock/holder" 2>/dev/null)" = /elsewhere/project \
  -a -n "$(ps -o pid= -p "$holder_pid")"
device "$repository" "$WORK/device-release.log" release android
check "with no take waiting, release behaves as before" 1 \
  "android is held by .review/runs/elsewhere of /elsewhere/project since " $? \
  "$WORK/device-release.log"
holds "and still the take of another copy waits on" kill -0 "$other_take_pid"
device "$copy" "$WORK/device-release.log" release android
wait "$other_take_pid" 2>/dev/null
none_waits() { ! ls "$holds"/android.waiting.* >/dev/null 2>&1; }
holds "no record of a waiting take is left" none_waits
# Where a check of this copy holds the platform, its release gives the hold back and ends no
# take: a take of the same copy that still waits, a tester after the first, gets the platform.
start_take "$repository" "$WORK/device-take.log"
take_pid=$!
waits_in "$WORK/device-take.log" "$take_pid" || fail_setup "the take of a second tester that waits"
checkout="$(cd "$repository" && python3 "$LIB_DIR/simulators.py" "$holds" checkout)" || fail_setup "checkout identity"
session="$(jq -ce '.session' "$holds"/android.waiting.*)" || fail_setup "waiting session"
jq -n --argjson checkout "$checkout" --argjson session "$session" --arg root "$repository" \
  '{pid: 1, pid_started: "", root: $root, checkout: $checkout, session: $session, who: "a check by hand",
    kind: "agent", since: (now | floor), until: ((now | floor) + 600)}' \
  >"$holds/android.lock/holder.new" \
  && mv "$holds/android.lock/holder.new" "$holds/android.lock/holder" \
  || fail_setup "the hold of the first tester of this copy"
device "$repository" "$WORK/device-release.log" release android
check "where this copy holds the platform, release gives it back" 0 "── android: given back" $? \
  "$WORK/device-release.log"
never_says "and ends no take that waits" "is ended" "$WORK/device-release.log"
wait "$take_pid"
check "the take of the same copy that waited then gets the platform" 0 \
  "── android: held for this copy of the project until " $? "$WORK/device-take.log"
device "$repository" "$WORK/device-release.log" release android
holds "and no record of a waiting take is left" none_waits
kill "$holder_pid" 2>/dev/null
wait "$holder_pid" 2>/dev/null
rm -rf "$holds/android.lock"
mkdir -p "$holds/android.lock" && \
  jq -n --argjson until "$(( $(date +%s) - 5 ))" \
    '{pid: 1, pid_started: "", root: "/elsewhere/project", who: "a check by hand",
      kind: "agent", since: ($until - 1800), until: $until}' >"$holds/android.lock/holder" \
  || fail_setup "a check's hold that ran out"
device "$repository" "$WORK/device-take.log" take android
check "a check's hold that ran out is taken over" 0 \
  "── android: the hold of a check by hand of /elsewhere/project ran out — taking over" $? \
  "$WORK/device-take.log"
device "$repository" "$WORK/device-release.log" release android
cp "$WORK/device.log" "$WORK/device.log.before"
device "$repository" "$WORK/device-off.log" off android android emulator-5554
check "off refuses where this copy does not hold the platform" 1 \
  "android is not held by this copy" $? "$WORK/device-off.log"
if cmp -s "$WORK/device.log" "$WORK/device.log.before"; then
  echo "ok    and switches nothing off"
else
  echo "FAIL  and switches nothing off: the stand-ins were asked — it follows"
  sed 's/^/      /' "$WORK/device.log"
  FAILURES=$((FAILURES + 1))
fi
DEVICE_LOCK_DIR="$WORK/a-file/devices" device "$repository" "$WORK/device-take.log" take android
check "a place where device.sh can make no hold is said" 1 \
  "android: the hold cannot be made at $WORK/a-file/devices/android.lock" $? \
  "$WORK/device-take.log"
says "and where the runs meet is the user's to say" \
  "   For the user, only they can: let the runs meet" "$WORK/device-take.log"
device "$repository" "$WORK/device-take.log" take android --minutes soon
check "a hold of no whole number of minutes is refused" 1 \
  "--minutes must be a whole number of minutes from 1, not 'soon'" $? "$WORK/device-take.log"
device "$repository" "$WORK/device-take.log" take app
check "device.sh holds android and ios alone" 1 "device.sh holds android and ios, not 'app'" $? \
  "$WORK/device-take.log"
printf 'E2E_LOCK=off\n' >>.review/land.conf
device "$repository" "$WORK/device-take.log" take android
check "with E2E_LOCK=off device.sh holds nothing" 0 \
  "E2E_LOCK=off in .review/land.conf: each copy has devices of its own" $? \
  "$WORK/device-take.log"
if [ ! -e "$holds/android.lock" ]; then
  echo "ok    and makes no hold"
else
  echo "FAIL  and makes no hold: $holds/android.lock is there"
  FAILURES=$((FAILURES + 1))
fi
CODEX_SESSION_ID=owner device "$repository" "$WORK/creator.log" create ios phone ios
holds "a session creates its temporary simulator without a platform hold" test "$?" -eq 0
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" boot ios 00000000-0000-0000-0000-000000000003
check "a second session cannot boot the temporary device" 1 "belongs to another session" $? "$WORK/foreign.log"
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" delete ios
holds "a second session cannot delete that simulator" test "$?" -ne 0
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" create ios phone ios
holds "a second session can create its own simulator" test "$?" -eq 0
CODEX_SESSION_ID=owner device "$repository" "$WORK/creator.log" delete ios
check "the creating session can still delete it" 0 "── ios: deleted" $? "$WORK/creator.log"
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" created ios 00000000-0000-0000-0000-000000000004
holds "the second session retains its creation record" test "$?" -eq 0
CODEX_SESSION_ID=owner device "$repository" "$WORK/foreign.log" boot ios 00000000-0000-0000-0000-000000000004
check "deleting one device does not grant access to the other" 1 "belongs to another session" $? "$WORK/foreign.log"
CODEX_SESSION_ID=other device "$repository" "$WORK/foreign.log" delete ios
check "the second session deletes its own simulator" 0 "── ios: deleted" $? "$WORK/foreign.log"
CODEX_SESSION_ID=owner device "$repository" "$WORK/device-booted.log" boot android Test 5560
CODEX_SESSION_ID=other device "$repository" "$WORK/device-off.log" off android android emulator-5560
check "another session in this copy cannot switch it off" 1 "stale launch record" $? \
  "$WORK/device-off.log"
CODEX_SESSION_ID=other device "$repository" "$WORK/device-off.log" release android
check "nor can another session release it" 1 "stale launch record" $? "$WORK/device-off.log"
CODEX_SESSION_ID=owner device "$repository" "$WORK/device-off.log" off android android emulator-5560
check "and the launching session switches a device off with no hold" 0 "── android: switched off emulator-5560" $? \
  "$WORK/device-off.log"
rm -f "$WORK/device.log.before" "$WORK/reviewer-ran"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
start_holder
rm -rf "$copy/app"
mkdir -p "$copy/app/App.xcodeproj" && \
  printf 'SDKROOT = iphoneos;\nproductType = "com.apple.product-type.application";\n' \
  >"$copy/app/App.xcodeproj/project.pbxproj" || fail_setup "an iOS app in the second copy"
printf 'E2E_WAIT=5\n' >>"$copy/.review/land.conf"
held_review "$copy" "$WORK/run.log" --again
check "another platform does not wait" 0 "── e2e: pass on ios" $? "$WORK/run.log"
never_says "nor says that it waits" "waiting — held by" "$WORK/run.log"
kill "$holder_pid" 2>/dev/null
wait "$holder_pid" 2>/dev/null
rm -rf "$holds/android.lock" "$copy" app "$WORK/a-file"
rm -f "$WORK/reviewer-ran"
mkdir -p app/src/main app/App.xcodeproj
printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
  >app/src/main/AndroidManifest.xml
printf 'SDKROOT = iphoneos;\nproductType = "com.apple.product-type.application";\n' \
  >app/App.xcodeproj/project.pbxproj
E2E_ONLY=app \
  e2e_review "an Android app in the tree needs its tests run on Android" 1 \
  "android: the e2e run ran no test" .review/T-006.json
check "an iOS app in the tree needs its tests run on iOS" 1 "ios: the e2e run ran no test" \
  "$review_exit" "$WORK/run.log"
rm -rf app
E2E_TOUCH=src/x \
  e2e_review "an end-to-end run that changes the tree ends the run with an error" 1 \
  "the e2e run modified the working tree" .review/T-006.json
rm -f src/x
printf 'v1\n' >"src/Отчёт.kt"
E2E_TOUCH="src/Отчёт.kt" \
  e2e_review "an end-to-end run that changes a file with a non-ASCII name ends the run with an "\
"error" 1 "the e2e run modified the working tree" .review/T-006.json
rm -f "src/Отчёт.kt"
# The loop's and the owner's files are outside the fingerprint; the run changes them
# no more than the rest. A harness that rewrites the cases would choose its own tests.
for touched in qa/test-cases.md TASK_TRACKER.md REQUIREMENTS.md; do
  E2E_TOUCH="$touched" E2E_XML="$(xml starts)" \
    e2e_review "an end-to-end run that changes $touched ends the run with an error" 1 \
    "the e2e run modified the working tree" .review/T-006.json
done
cp "$WORK/test-cases.md" qa/test-cases.md
rm -f TASK_TRACKER.md REQUIREMENTS.md

# The platforms the tree ships, from its files.
mkdir -p "app/Диск.xcodeproj"
printf 'SDKROOT = iphoneos;\nproductType = "com.apple.product-type.application";\n' \
  >"app/Диск.xcodeproj/project.pbxproj"
E2E_ONLY=app \
  e2e_review "an iOS app whose project has a non-ASCII name needs its tests run on iOS" 1 \
  "ios: the e2e run ran no test" .review/T-006.json
rm -rf app
mkdir -p app/App.xcodeproj
printf 'SDKROOT = auto;\nSUPPORTED_PLATFORMS = "iphoneos iphonesimulator macosx";\n'\
'productType = "com.apple.product-type.application";\n' >app/App.xcodeproj/project.pbxproj
E2E_ONLY=app \
  e2e_review "a multiplatform Xcode app that runs on iOS needs its tests run on iOS" 1 \
  "ios: the e2e run ran no test" .review/T-006.json
rm -rf app
mkdir -p app/src/main
printf '<category android:name="android.intent.category.LEANBACK_LAUNCHER"/>\n' \
  >app/src/main/AndroidManifest.xml
E2E_ONLY=app \
  e2e_review "an Android TV app needs its tests run on Android" 1 \
  "android: the e2e run ran no test" .review/T-006.json
rm -rf app
mkdir -p third_party/pdfkit/sample/src/main
printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
  >third_party/pdfkit/sample/src/main/AndroidManifest.xml
e2e_review "the sample app of a vendored library ships no platform" 0 "── e2e: pass on app " \
  .review/T-006.json
rm -rf third_party

# Android and iOS together: each platform's report is its own, and a test a
# case names counts on each platform by itself.
mkdir -p app/src/main app/App.xcodeproj
printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
  >app/src/main/AndroidManifest.xml
printf 'SDKROOT = iphoneos;\nproductType = "com.apple.product-type.application";\n' \
  >app/App.xcodeproj/project.pbxproj
e2e_review "passing end-to-end tests on Android and iOS let the review go on" 0 \
  "── e2e: pass on android ios " .review/T-006.json
E2E_ONLY=android E2E_ALSO=../ios/r.xml \
  e2e_review "a report another platform's run left is not the platform's own" 1 \
  "ios: the e2e run ran no test" .review/T-006.json
E2E_XML="$(xml shows42 starts)" \
  e2e_review "the same report for two platforms is no harness" 1 \
  "ios: a report is the same file as one of android" .review/T-006.json
E2E_XML_ios="$(xml shows42=skipped starts)" \
  e2e_review "a named test skipped on one platform is red" 7 \
  "ios: named but did not pass: AnswerE2E.shows42" .review/T-006.json
E2E_XML_ios="$(xml starts)" \
  e2e_review "a named test missing on a platform that runs its class is red" 7 \
  "ios: named but did not run: AnswerE2E.shows42" .review/T-006.json
cp qa/test-cases.md "$WORK/test-cases.md"
printf -- '- **TC-003 Empty folder.** — e2e: `com.disk.FileListE2E.emptyFolder`, %s\n' \
  '`FileListE2E.testEmptyFolder`' >>qa/test-cases.md
E2E_XML_android='<testsuite hostname="android"><testcase classname="AnswerE2E" name="shows42"/>'\
'<testcase classname="AnswerE2E" name="starts"/>'\
'<testcase classname="com.disk.FileListE2E" name="emptyFolder"/></testsuite>' \
E2E_XML_ios='<testsuite hostname="ios"><testcase classname="AnswerE2E" name="shows42"/>'\
'<testcase classname="AnswerE2E" name="starts"/>'\
'<testcase classname="FileListE2E" name="testEmptyFolder"/></testsuite>' \
  e2e_review "each platform's own test of a case, in classes of one short name, passes" 0 \
  "── e2e: pass on android ios " .review/T-006.json
cp "$WORK/test-cases.md" qa/test-cases.md
rm -rf app

# Reading the JUnit XML.
E2E_XML="$(printf '<testsuite>\r\n<testcase\r\n classname="AnswerE2E" name="shows42">'\
'<failure/></testcase>\r\n<testcase classname="AnswerE2E" name="starts"/>\r\n</testsuite>')" \
  e2e_review "a failure in a report with CRLF line ends is red" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-006.json
E2E_XML='<testsuite><!-- <testcase classname="AnswerE2E" name="shows42"/> -->'\
'<testcase classname="AnswerE2E" name="starts"/></testsuite>' \
  e2e_review "a testcase in a comment never ran" 7 "named but did not pass: AnswerE2E.shows42" \
  .review/T-006.json
E2E_XML='<testsuite><testcase classname="AnswerE2E" name="shows42"><system-out>'\
'<![CDATA[log: </testcase> <done>]]></system-out><failure/></testcase>'\
'<testcase classname="AnswerE2E" name="starts"/></testsuite>' \
  e2e_review "a failure after output that holds </testcase> is red" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-006.json
cp qa/test-cases.md "$WORK/test-cases.md"
cat >>qa/test-cases.md <<'EOF'
- **TC-003 Spellings.** — e2e: `Spaces.eq`, `AnswerE2E.save & quit`, `SizeTests.size > 0`,
  `AnswerUITests.testShows42()`, `Param.shows42`
EOF
E2E_XML='<testsuite><testcase classname="AnswerE2E" name="shows42"/>'\
'<testcase classname="AnswerE2E" name="starts"/><testcase classname = "Spaces" name = "eq"/>'\
'<testcase classname="AnswerE2E" name="save &amp; quit"/>'\
'<testcase classname="SizeTests" name="size > 0"/>'\
'<testcase classname="AnswerUITests" name="testShows42()"/>'\
'<testcase classname="Param" name="shows42(int)[1]"/>'\
'<testcase classname="Param" name="shows42(int)[2]"/></testsuite>' \
  e2e_review "a report and marks spelled in other valid ways pass" 0 "── e2e: pass on app " \
  .review/T-006.json
cp "$WORK/test-cases.md" qa/test-cases.md
E2E_NAME=connected/debug/TEST-Pixel.XML \
  e2e_review "a report in a subfolder, named .XML, is read" 0 "── e2e: pass on app " \
  .review/T-006.json
E2E_XML='<testsuite timestamp="2026-01-01T00:00:00">'\
'<testcase classname="AnswerE2E" name="shows42"/>'\
'<testcase classname="AnswerE2E" name="starts"/></testsuite>' \
  e2e_review "a report older than the run is no harness" 1 "app: a report is older than this run" \
  .review/T-006.json
awk 'BEGIN {
  line = sprintf("%-100s", "I/TestRunner: <step> done"); gsub(/ /, "x", line)
  print "<testsuite><testcase classname=\"AnswerE2E\" name=\"starts\"/>"
  for (i = 1; i <= 500; i++) {
    print "<testcase classname=\"Bulk\" name=\"t" i "\"><system-out><![CDATA["
    for (j = 1; j <= 100; j++) print line
    print "]]></system-out></testcase>"
  }
  print "<testcase classname=\"AnswerE2E\" name=\"shows42\"><failure/></testcase></testsuite>" }' \
  >"$WORK/big.xml"
E2E_REPORT="$WORK/big.xml" \
  e2e_review "a report with megabytes of output is read whole" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-006.json
# Time the production reader alone. The review above also starts Git and the harness.
awk 'BEGIN {
  print "AnswerE2E.starts\tpassed"
  for (i = 1; i <= 500; i++) print "Bulk.t" i "\tpassed"
  print "AnswerE2E.shows42\tfailed"
}' >"$WORK/expected.tsv"
if (
  . "$LIB_DIR/common.sh" || exit 1
  started=$SECONDS
  junit_rows "$WORK/big.xml" >"$WORK/big.tsv" || exit 1
  elapsed=$((SECONDS - started))
  echo "      JUnit reader: $elapsed s for $(wc -c <"$WORK/big.xml" | tr -d ' ') bytes"
  [ "$elapsed" -le 20 ] && cmp "$WORK/expected.tsv" "$WORK/big.tsv"
); then
  echo "ok    all 502 rows of the large report are read within 20 s"
else
  echo "FAIL  the large report was misread or took over 20 s to parse"
  FAILURES=$((FAILURES + 1))
fi

# The marks of the cases.
printf '# Test cases\n\n1. **TC-001 Answer.** It shows 42. — e2e: `AnswerE2E.shows42`\n'\
'2. **TC-002 Start.** — e2e: `AnswerE2E.starts`\n' >qa/test-cases.md
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a case in a numbered list is a case" 7 "named but did not pass: AnswerE2E.shows42" \
  .review/T-006.json
printf '# Test cases\n\n- **TC-001 Answer.** It shows 42. — e2e: AnswerE2E.shows42\n'\
'- **TC-002 Start.** — e2e: AnswerE2E.starts\n' >qa/test-cases.md
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a mark without backticks names its test" 7 \
  "named but did not pass: AnswerE2E.shows42" .review/T-006.json
printf '# Test cases\n\n- **TC-001 Answer.** It shows 42. — e2e: `AnswerE2E.shows42` and %s\n' \
  '`AnswerE2E.starts`' >qa/test-cases.md
E2E_XML="$(xml shows42 starts=skipped)" \
  e2e_review "every test of a mark joined by and is named" 7 \
  "named but did not pass: AnswerE2E.starts" .review/T-006.json
printf '# Test cases\n\n- **TC-001 Answer.** It shows 42. — e2e: `AnswerE2E.\n  shows42`\n' \
  >qa/test-cases.md
e2e_review "a mark wrapped inside its backticks names its test" 0 "── e2e: pass on app " \
  .review/T-006.json
printf '# Test cases\n\nNo case yet.\n' >qa/test-cases.md
e2e_review "before the first case, a test that ran is a harness" 0 "── e2e: pass on app " \
  .review/T-006.json
cp "$WORK/test-cases.md" qa/test-cases.md

# Skip tags: one counts only where it sits on the test, and the test is still
# in the run to be skipped.
printf '// see "T-999: TC-001"\n' >src/notes.kt
E2E_XML="$(xml starts)" \
  e2e_review "a skip tag that sits on no test skips nothing" 7 \
  "named but did not pass: AnswerE2E.shows42" .review/T-006.json
rm src/notes.kt
printf 'class AnswerE2E { @Ignore("T-017: TC-001") fun shows42() {} }\n' >src/AnswerE2E.kt
E2E_XML="$(xml starts)" \
  e2e_review "a test skipped for a task is still in the run" 7 \
  "named but did not pass: AnswerE2E.shows42" .review/T-006.json
printf 'class AnswerE2E { @Ignore("T-017:TC-001 Android shows filesDir") fun shows42() {} }\n' \
  >src/AnswerE2E.kt
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a skip tag with more words and no space after the colon counts" 0 \
  "── e2e: pass on app " .review/T-006.json
printf "def shows42(): pytest.skip(reason='T-016+T-004: TC-001')\n" >src/AnswerE2E.kt
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a skip tag in single quotes, for a task of two ids, counts" 0 \
  "── e2e: pass on app " .review/T-006.json
rm src/AnswerE2E.kt
mkdir -p CodingStandards/templates/review
cp -R "$LIB_DIR" CodingStandards/templates/review/lib
(. CodingStandards/templates/review/lib/common.sh && skip_tags) >"$WORK/tags.log" 2>&1
tags_exit=$?
if [ "$tags_exit" -eq 1 ] && [ ! -s "$WORK/tags.log" ]; then
  echo "ok    a plain copy of the standards in the project holds no skip tag"
else
  echo "FAIL  a plain copy of the standards in the project holds skip tags (exit $tags_exit):"
  sed 's/^/      /' "$WORK/tags.log"
  FAILURES=$((FAILURES + 1))
fi
rm -rf CodingStandards

# part: landing
git checkout -q -b feature || fail_setup "feature branch"
# Landing. The work marks a case with the test that reproduces a failure of /qa;
# the cases are one of the loop's own files, so no task names them in its scope.
printf '{"id": "T-007", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-007.json
mkdir -p .review/runs/0-qa-T-007
printf '{"task": "T-007", "failures": []}' >.review/runs/0-qa-T-007/qa.json
e2e_review "passing end-to-end tests let the review go on" 0 "CLEAN — autotests green" \
  .review/T-007.json
run_of_t007="$last_run"
mkdir -p app/src/main
printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
  >app/src/main/AndroidManifest.xml
e2e_check "a platform the newest end-to-end run never ran on holds /qa back" 2 \
  "never ran on: android"
rm -rf app
e2e_land "a run with passing end-to-end tests lands" 0 "For the user to commit" \
  .review/T-007.json "$run_of_t007"
# The records of the loop land with the task only where the project says so.
cp .review/land.conf "$WORK/land.conf.saved"
printf '# Plan\n' >PLAN.md
printf '# The product\n' >AGENTS.md
mkdir -p .review/decisions
printf '{"task": "T-007"}\n' >.review/decisions/tasks.jsonl
printf 'WITH_RECORDS=yes\n' >>.review/land.conf
e2e_land "with WITH_RECORDS=yes the plan lands with the task" 0 "  PLAN.md" \
  .review/T-007.json "$run_of_t007"
e2e_land "with WITH_RECORDS=yes AGENTS.md lands with the task as the plan does" 0 "  AGENTS.md" \
  .review/T-007.json "$run_of_t007"
e2e_land "with WITH_RECORDS=yes the decision logs land with the task" 0 \
  "  .review/decisions/tasks.jsonl" .review/T-007.json "$run_of_t007"
e2e_review "a review with the plan landing beside it goes on" 0 "CLEAN — autotests green" \
  .review/T-007.json
check "the reviewer is told the plan lands with the task" 0 "landing with this task" 0 \
  "$last_run/reviewer-prompt.md"
printf 'WITH_RECORDS=maybe\n' >>.review/land.conf
e2e_land "a WITH_RECORDS that is neither yes nor no refuses" 3 "must be yes or no" \
  .review/T-007.json "$run_of_t007"
cp "$WORK/land.conf.saved" .review/land.conf
rm PLAN.md AGENTS.md .review/decisions/tasks.jsonl
printf -- '- **TC-003 Never.** It never runs. — e2e: `AnswerE2E.doesNotExist`\n' \
  >>qa/test-cases.md
e2e_land "a case marked after the run with a test the run never saw refuses" 3 \
  "was not checked against: TC-003 AnswerE2E.doesNotExist" .review/T-007.json "$run_of_t007"
sed 's/`AnswerE2E.starts`/`AnswerE2E.shows42`/' "$WORK/test-cases.md" >qa/test-cases.md
e2e_land "a test moved to another case after the run refuses" 3 \
  "was not checked against: TC-002 AnswerE2E.shows42" .review/T-007.json "$run_of_t007"
grep -v -e 'TC-002' -e 'AnswerE2E.starts' "$WORK/test-cases.md" >qa/test-cases.md
e2e_land "a case unmarked after the run lands: the run saw more than it needs" 0 \
  "For the user to commit" .review/T-007.json "$run_of_t007"
cp "$WORK/test-cases.md" qa/test-cases.md
mv "$run_of_t007/e2e.json" "$WORK/e2e.json"
e2e_land "a run without end-to-end tests is not a completed run" 3 "condition 1: " \
  .review/T-007.json "$run_of_t007"
mv "$WORK/e2e.json" "$run_of_t007/e2e.json"
printf '# changed\n' >>.review/e2e.sh
e2e_land "a harness changed after the run refuses" 3 "the tree changed after this review ran" \
  .review/T-007.json "$run_of_t007"
e2e_review "a run on a changed harness goes on" 0 "CLEAN — autotests green" .review/T-007.json
e2e_land "a harness changed before the run lands with the task" 0 "  .review/e2e.sh" \
  .review/T-007.json "$last_run"
cp "$last_run/e2e.json" "$WORK/e2e.ran.json"
jq '.harness = "0000 .review/e2e.sh"' "$WORK/e2e.ran.json" >"$last_run/e2e.json"
e2e_land "a harness that is not the one the run recorded refuses" 3 "is not as it ran" \
  .review/T-007.json "$last_run"
cp "$WORK/e2e.ran.json" "$last_run/e2e.json"
git checkout -q -- .review/e2e.sh
e2e_land "a run on a harness changed back since refuses" 3 "the tree changed after this review ran" \
  .review/T-007.json "$last_run"
mv .review/runs/0-qa-T-007 "$WORK/0-qa-T-007"
e2e_land "a task /qa never checked refuses" 3 "no /qa record (qa.json) for T-007" \
  .review/T-007.json "$run_of_t007"
mv "$WORK/0-qa-T-007" .review/runs/0-qa-T-007
printf '{"task": "T-007", "failures": [{"case": "the answer is 41"}]}' \
  >.review/runs/0-qa-T-007/qa.json
e2e_land "a /qa failure with no case refuses" 3 "not {task, failures: [{case: TC-id}]}" \
  .review/T-007.json "$run_of_t007"
printf '{"task": "T-007", "time": 1, "failures": [{"case": "TC-001"}]}' >.review/runs/0-qa-T-007/qa.json
e2e_land "a /qa failure whose test never failed refuses" 3 "seen red, then green: TC-001" \
  .review/T-007.json "$run_of_t007"
# The case says what is to be seen, so the refusal is the loop's: its last line says
# whose turn it is, and nothing in it sends anyone to the user.
e2e_land "a /qa failure is the loop's to fix" 3 "   The loop goes on: fix it" \
  .review/T-007.json "$run_of_t007"
if grep -qF "the user" "$WORK/land.log"; then
  echo "FAIL  the refusal of a /qa failure names the user — log follows"
  sed 's/^/      /' "$WORK/land.log"
  FAILURES=$((FAILURES + 1))
else
  echo "ok    its refusal names no user"
fi
( . "$LIB_DIR/common.sh"; turn user:anything x ) >"$WORK/turn.log" 2>&1
check "a kind that is not the user's is refused" 1 "is neither loop nor user:" $? "$WORK/turn.log"
printf '[{"finding_id": "TC-001", "resolution": "accepted-as-is", "by": "human"}]' \
  >"$run_of_t007/escalations-answered.json"
e2e_land "an answer alone never proves a /qa fix" 3 "seen red, then green: TC-001" \
  .review/T-007.json "$run_of_t007"
rm "$run_of_t007/escalations-answered.json"
sed 's/`AnswerE2E.shows42`/`AnswerE2E.shows42`, `AnswerE2E.shows43`/' "$WORK/test-cases.md" \
  >qa/test-cases.md
E2E_XML="$(xml shows42 starts shows43=failed)" \
  e2e_review "the test of a /qa failure fails before the fix" 7 \
  "app: failed: AnswerE2E.shows43" .review/T-007.json
E2E_XML="$(xml shows42 starts shows43)" \
  e2e_review "the test of a /qa failure passes after the fix" 0 "CLEAN — autotests green" \
  .review/T-007.json
e2e_land "a /qa failure seen red, then green lands" 0 "For the user to commit" \
  .review/T-007.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md
printf '{"task": "T-007", "failures": []}' >.review/runs/0-qa-T-007/qa.json

printf 'class AnswerE2E { @Ignore("T-007: TC-001") fun shows42() {} }\n' >src/AnswerE2E.kt
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a test skipped for the task its defect belongs to is not red" 0 \
  "CLEAN — autotests green" .review/T-007.json
e2e_land "a test still skipped for the task refuses its landing" 3 \
  "the end-to-end test of TC-001 is still skipped for T-007" .review/T-007.json "$last_run"
printf '{"time": 1, "task": "T-004", "failures": [{"case": "TC-001"}]}' >.review/runs/0-qa-T-004/qa.json
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "a deferred test lets the review of another task go on" 0 "CLEAN — autotests green" \
  .review/T-004.json
e2e_land "a deferred /qa failure never seen red refuses" 3 "seen red, then green: TC-001" \
  .review/T-004.json "$last_run"
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a deferred /qa failure fails" 7 "app: failed: AnswerE2E.shows42" \
  .review/T-004.json
E2E_XML="$(xml shows42=skipped starts)" \
  e2e_review "the test of a deferred /qa failure is skipped" 0 "CLEAN — autotests green" \
  .review/T-004.json
e2e_land "a skipped test never proves a /qa fix" 3 \
  "seen red, then green: TC-001" .review/T-004.json "$last_run"
rm src/AnswerE2E.kt
printf '{"task": "T-004", "failures": []}' >.review/runs/0-qa-T-004/qa.json

# More landings, each on a task of its own, so that no earlier run of another
# task counts for it. new_task <id> [failures] writes the task and /qa's record.
new_task T-008
cp .review/e2e.sh "$WORK/e2e.committed"
cat >.review/e2e.sh <<EOF
#!/usr/bin/env bash
# E2E_TESTS cannot: a stub
mkdir -p "\$2"
printf '%s' '$(xml shows42 starts)' >"\$2/r.xml"
cp "$WORK/e2e.committed" "\$0.new" && mv "\$0.new" "\$0"
EOF
e2e_review "a harness that puts the committed one back while it runs ends the run with an "\
"error" 1 "the harness changed while it ran" .review/T-008.json
git checkout -q -- .review/e2e.sh
printf '#!/usr/bin/env bash\nexit 0\n' >.review/e2e-app.sh
chmod +x .review/e2e-app.sh
e2e_review "a run beside an uncommitted .review/e2e-* goes on" 0 "CLEAN — autotests green" \
  .review/T-008.json
e2e_land "an uncommitted .review/e2e-* that ran lands with the task" 0 "  .review/e2e-app.sh" \
  .review/T-008.json "$last_run"
rm .review/e2e-app.sh

# A task of the harness alone: no file of its scope changed.
new_task T-090
printf 'fun answer() = 41\n' >src/answer.kt
printf '# the harness alone\n' >>.review/e2e.sh
e2e_review "a change of the harness alone is reviewed" 0 "CLEAN — autotests green" \
  .review/T-090.json
e2e_land "a change of the harness alone lands as its own task" 0 "  .review/e2e.sh" \
  .review/T-090.json "$last_run"
git checkout -q -- .review/e2e.sh
printf 'fun answer() = 42\n' >src/answer.kt

new_task T-009 '[{"case": "TC-001"}]'
e2e_review "a run with a /qa failure recorded goes on" 0 "CLEAN — autotests green" \
  .review/T-009.json
printf '[{"finding_id": "TC-001", "resolution": "accepted-as-is", "by": "maintainer"}]' \
  >"$last_run/escalations-answered.json"
e2e_land "an answer to a /qa failure that is not the user's refuses" 3 \
  "seen red, then green: TC-001" .review/T-009.json "$last_run"
printf '[{"finding_id": "TC-001", "resolution": "fixed", "by": "human"}]' \
  >"$last_run/escalations-answered.json"
e2e_land "an answer that a /qa failure is fixed proves nothing" 3 \
  "seen red, then green: TC-001" .review/T-009.json "$last_run"
rm "$last_run/escalations-answered.json"

new_task T-010
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "a test of a case fails before /qa has checked the task" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-010.json
e2e_review "and passes after its fix" 0 "CLEAN — autotests green" .review/T-010.json
jq -n '{task: "T-010", time: now, failures: [{case: "TC-001"}]}' >.review/runs/0-qa-T-010/qa.json
e2e_land "a test seen red only before /qa recorded the failure proves nothing" 3 \
  "seen red, then green: TC-001" .review/T-010.json "$last_run"

new_task T-011 '[{"case": "TC-001"}]'
e2e_review "a run after /qa recorded a failure goes on" 0 "CLEAN — autotests green" \
  .review/T-011.json
printf '{"task": "T-011", "failures": []}' >.review/runs/0-qa-T-011/qa.json
e2e_land "a /qa failure stays recorded when its qa.json is rewritten" 3 \
  "seen red, then green: TC-001" .review/T-011.json "$last_run"

new_task T-012
printf 'fun report() = 1\n' >"src/Отчёт.kt"
e2e_review "a run with a new file of a non-ASCII name goes on" 0 "CLEAN — autotests green" \
  .review/T-012.json
e2e_land "a file with a non-ASCII name inside the scope lands" 0 "src/Отчёт.kt" \
  .review/T-012.json "$last_run"
rm "src/Отчёт.kt"

# The record of /qa. Beside its counts it lists each item with its verdict, and apart
# from them what the app does that nothing written describes. A record whose items do
# not hold refuses like one that cannot be read, and the line before the refusal says
# what does not hold. qa_record <task> <name> <json> writes one more record of the task.
record_refuses() {
  local name="$1" fault="$2" record="$3"
  qa_record T-020 items "$record"
  # Exercise the landing once, then the same record reader for each invalid shape.
  if [ "${4:-}" = land ]; then
    e2e_land "$name" 3 "its items do not hold" .review/T-020.json "$last_run"
  else
    ( . "$LIB_DIR/common.sh"; qa_records_of T-020 ) >"$WORK/land.log" 2>&1
    check "$name" 1 ".review/runs/0-qa-T-020-items/qa.json:" $? "$WORK/land.log"
  fi
  says "and says what: $fault" ".review/runs/0-qa-T-020-items/qa.json: $fault" "$WORK/land.log"
}
new_task T-020
e2e_review "a run of a task whose /qa lists its items goes on" 0 "CLEAN — autotests green" \
  .review/T-020.json
record_refuses "items that do not match the counts refuse" \
  "2 item(s) say pass and counts.pass is 3" \
  "{\"counts\": {\"pass\": 3}, \"failures\": [], \"items\": [$two_passes]}" land
record_refuses "an item with a verdict and no reason refuses" \
  "item TC-001 says unproven and gives no reason" \
  '{"counts": {"unproven": 1}, "failures": [],
    "items": [{"id": "TC-001", "verdict": "unproven"}]}'
record_refuses "a behaviour nothing written describes that names a case refuses" \
  "a behaviour nothing written describes names a case (TC-001 shows 41): a case is written" \
  "{\"counts\": {\"pass\": 2}, \"failures\": [], \"items\": [$two_passes],
    \"behaviour_without_requirement\": [{\"what\": \"TC-001 shows 41\", \"where\": \"Answer\"}]}"
record_refuses "a behaviour nothing written describes whose place names a case refuses" \
  "a behaviour nothing written describes names a case (TC-001, the answer): a case is written" \
  "{\"counts\": {\"pass\": 2}, \"failures\": [], \"items\": [$two_passes],
    \"behaviour_without_requirement\": [{\"what\": \"the answer is dark on a dark ground\",
      \"where\": \"TC-001, the answer\"}]}"
says "the record is told the two ways to hold" \
  "so what fails in it is a failure: list the case in failures, or leave its id out of what and where" \
  "$WORK/land.log"
record_refuses "counts that are no numbers refuse" \
  '1 item(s) say pass and counts.pass is "1", which is no number' \
  '{"counts": {"pass": "1"}, "failures": [], "items": [{"id": "TC-001", "verdict": "pass"}]}'
record_refuses "a verdict that is none of the five refuses" \
  "items is not a list of {id, verdict}, each verdict one of pass, fail, unproven, not_checked, "\
"after_merge" \
  '{"counts": {"pass": 1}, "failures": [], "items": [{"id": "TC-001", "verdict": "fine"}]}'
record_refuses "items that are no list refuse" "items is not a list of {id, verdict}" \
  '{"counts": {"pass": 1}, "failures": [], "items": {"TC-001": "pass"}}'
record_refuses "an item put off until after the merge with no check to make refuses" \
  "item the build of main is put off until after the merge and does not say how it is checked "\
"then (check)" \
  '{"counts": {"after_merge": 1}, "failures": [], "items": [{"id": "the build of main",
    "verdict": "after_merge", "reason": "the workflow runs only on a push to the base branch"}]}'
record_refuses "an item put off until after the merge that names a case refuses" \
  "item TC-001 on the base branch is put off until after the merge and names a case: a case is "\
"what is seen in the app, and is checked on the pull request" \
  '{"counts": {"after_merge": 1}, "failures": [], "items": [{"id": "TC-001 on the base branch",
    "verdict": "after_merge", "reason": "the workflow runs only on a push to the base branch",
    "check": "the run of the build workflow on main, at the merge commit"}]}'
record_refuses "an item left to regression testing with no check to make refuses" \
  "item the frame rate on a phone is left to regression testing and does not say what is "\
"checked then (check)" \
  '{"counts": {"regression": 1}, "failures": [], "items": [{"id": "the frame rate on a phone",
    "verdict": "regression", "reason": "the phone is not one the loop has"}]}'
record_refuses "a count of items left to regression testing that no item backs refuses" \
  "counts.regression is set and no item says what is checked then: items lists each, with its "\
"reason and its check" '{"counts": {"pass": 1, "regression": 4}, "failures": []}'
record_refuses "items with no counts beside them refuse" \
  "2 item(s) say pass and counts.pass is 0" "{\"failures\": [], \"items\": [$two_passes]}"
record_refuses "a failing item under no case refuses" \
  "item the build says fail and failures does not list its case: /qa writes the case of every "\
"failure and lists it in failures" \
  '{"counts": {"pass": 1, "fail": 1}, "failures": [],
    "items": [{"id": "TC-001", "verdict": "pass"},
              {"id": "the build", "verdict": "fail",
               "reason": "the release build stops at the linker"}]}'
record_refuses "a failing item of a case the failures do not list refuses" \
  "item TC-002 on iOS says fail and failures does not list its case" \
  '{"counts": {"fail": 2}, "failures": [{"case": "TC-001"}],
    "items": [{"id": "TC-001", "verdict": "fail", "reason": "it shows 41"},
              {"id": "TC-002 on iOS", "verdict": "fail", "reason": "it opens with an error"}]}'
record_refuses "a behaviour nothing written describes with no place refuses" \
  "behaviour_without_requirement is not a list of {what, where}" \
  "{\"counts\": {\"pass\": 2}, \"failures\": [], \"items\": [$two_passes],
    \"behaviour_without_requirement\": [{\"what\": \"a double tap opens a shelf twice\"}]}"
qa_record T-020 items "{\"counts\": {\"pass\": 2}, \"failures\": [], \"items\": [$two_passes]}"
e2e_land "a record that holds lands" 0 "For the user to commit" .review/T-020.json "$last_run"
qa_record T-020 items "{\"counts\": {\"pass\": 2, \"not_checked\": 1}, \"failures\": [],
  \"items\": [$two_passes, {\"id\": \"TC-001 on iOS\", \"verdict\": \"not_checked\",
    \"reason\": \"the simulator did not boot\"}],
  \"behaviour_without_requirement\": [{\"what\": \"a double tap on a shelf opens it twice\",
    \"where\": \"Shelves\"}]}"
e2e_land "what nothing written describes, recorded apart, holds no landing" 0 \
  "For the user to commit" .review/T-020.json "$last_run"
rm -rf .review/runs/0-qa-T-020-items

# What /qa left, and whose it is. After every /qa, at every level, pr-post.sh qa <qa-dir>
# checks the record and prints what each thing /qa left needs next, with a last line that
# says whose turn it is. A failing case says what is to be seen, so it is the loop's to
# fix, however often /qa was red; where the same case failed on three works, each after a
# fix, it sends the loop to what /qa saw each time, and autotests.sh says whose the stop is.
# What nothing written describes is the user's: there, right after /qa, the question is
# said and asked, and a landing names it and does not ask it again. Below the
# pull request levels it posts nothing and says where the report stays.
qa_record T-021 clean '{"failures": []}'
qa_says "below the pull request levels pr-post.sh qa posts nothing and says so" 0 \
  "LANDING=off opens no pull request: the report stays in" .review/runs/0-qa-T-021-clean
says "a /qa that left nothing says so" "   nothing: every item passed"
never_says "and gives nobody a turn" "The loop goes on"
mkdir -p .review/runs/0-qa-T-021-empty
qa_says "a folder with no record of /qa is no /qa" 1 "has no qa.json" \
  .review/runs/0-qa-T-021-empty
rmdir .review/runs/0-qa-T-021-empty

qa_record T-022 first '{"failures": [{"case": "TC-001"}], "work": "w1"}'
qa_says "a failing case is the loop's to fix: what should be is written" 0 \
  "   TC-001 failed. What should be is written (qa/test-cases.md:5):" \
  .review/runs/0-qa-T-022-first
says "it quotes the case" '      "**TC-001 Answer.** Open the app: it shows 42."'
says "it names the end-to-end test of the case" "      its end-to-end test: AnswerE2E.shows42"
says "it says the loop goes on" "   The loop goes on: fix TC-001 — it is no question: see its test fail"
never_says "it names no user" "For the user"
never_says "a case that failed once has no fix before it" "it failed in"
qa_record T-022 second '{"failures": [{"case": "TC-001"}], "work": "w2"}'
qa_says "a second failing /qa of the same case is still the loop's" 0 \
  "   The loop goes on: fix TC-001 — it is no question" .review/runs/0-qa-T-022-second
says "it says in which /qa the case failed" \
  "      it failed in 2 /qa of this task, each on other work: 0-qa-T-022-first, 0-qa-T-022-second"
says "and sends the loop to why the fix before did not hold" \
  "; it failed after a fix before: find why that fix did not hold first"
never_says "a second failing /qa names no user" "For the user"

qa_record T-023 first '{"failures": [{"case": "TC-001"}], "work": "w1"}'
qa_record T-023 second '{"failures": [{"case": "TC-002"}], "work": "w2"}'
qa_record T-023 third '{"failures": [{"case": "TC-001"}], "work": "w3"}'
qa_says "a third failing /qa of other cases is still the loop's" 0 \
  "   The loop goes on: fix TC-001 — it is no question" .review/runs/0-qa-T-023-third
says "its case failed in two of them" "      it failed in 2 /qa of this task"
never_says "a third failing /qa of other cases names no user" "For the user"

for work in w1 w2 w3; do
  qa_record T-024 "$work" "{\"failures\": [{\"case\": \"TC-002\"}], \"work\": \"$work\"}"
done
qa_says "the same case failing in three /qa, each on other work, is read before another fix" 0 \
  "; it failed again after each of 2 fixes: before another fix, read what /qa saw each time" \
  .review/runs/0-qa-T-024-w3
says "it still says how the case is fixed" "   The loop goes on: fix TC-002 — it is no question"
says "it lists the three /qa" \
  "it failed in 3 /qa of this task, each on other work: 0-qa-T-024-w1, 0-qa-T-024-w2, 0-qa-T-024-w3"
says "and says that autotests.sh stops the task there" \
  "autotests.sh stops the task there and says whose the stop is"
never_says "nothing of it is the user's yet" "For the user"
for name in first second third; do
  qa_record T-025 "$name" '{"failures": [{"case": "TC-002"}], "work": "w1"}'
done
qa_says "on unchanged work the same case is no circle" 0 \
  "   The loop goes on: fix TC-002 — it is no question" .review/runs/0-qa-T-025-third
never_says "on unchanged work nothing is the user's" "For the user"
never_says "and no fix is counted" "it failed in"

# A record that does not say which work /qa checked is not known to be of other work: no fix
# is counted from it, and no circle is read from it. Beside such records the works that are
# known count as they are.
for name in first second third; do
  qa_record T-040 "$name" '{"failures": [{"case": "TC-002"}]}'
done
qa_says "three /qa that do not say which work they checked are no circle" 0 \
  "   The loop goes on: fix TC-002 — it is no question" .review/runs/0-qa-T-040-third
never_says "nothing of them is the user's" "For the user"
never_says "and no fix is counted between them" "it failed in"
qa_record T-040 fourth '{"failures": [{"case": "TC-002"}], "work": "w1"}'
qa_record T-040 fifth '{"failures": [{"case": "TC-002"}], "work": "w2"}'
qa_says "beside them two works that are known count as two" 0 \
  "      it failed in 2 /qa of this task, each on other work: 0-qa-T-040-fourth, 0-qa-T-040-fifth" \
  .review/runs/0-qa-T-040-fifth
never_says "and two are no circle" "For the user"
qa_record T-040 sixth '{"failures": [{"case": "TC-002"}], "work": "w3"}'
qa_says "a third work that is known is the third failure" 0 \
  "; it failed again after each of 2 fixes: before another fix, read what /qa saw each time" \
  .review/runs/0-qa-T-040-sixth
double_tap='"behaviour_without_requirement": [{"what": "a double tap on a shelf opens it twice",
  "where": "Shelves"}]'
qa_record T-026 asks "{\"failures\": [], $double_tap}"
qa_says "what nothing written describes is the user's" 0 \
  "   For the user, what should be: a double tap on a shelf opens it twice (Shelves) — /qa saw it" \
  .review/runs/0-qa-T-026-asks
says "the question is asked once, and holds nothing" \
  "ask it once, in their words; the task does not wait for the answer"
says "the task waits for the answer only where one of its own criteria does" \
  "the task does not wait for the answer unless one of its own criteria does"
never_says "a question is not a thing that passed" "nothing: every item passed"
says "one the loop can decide is no question" "Where one answer is reasonable it is no question"
qa_record T-026 decided "{\"failures\": [], $double_tap}"
printf '[{"what": "a double tap on a shelf opens it twice", "written": "qa/test-cases.md"}]' \
  >.review/runs/0-qa-T-026-decided/decided.json
qa_record T-028 decided "{\"failures\": [], $double_tap}"
printf '[{"what": "a double tap on a shelf opens it twice", "written": "qa/test-cases.md"}]' \
  >.review/runs/0-qa-T-028-decided/decided.json
qa_says "what the loop decided is asked of nobody" 0 "" .review/runs/0-qa-T-028-decided
never_says "and the user is not asked it" "For the user, what should be"
rm -rf .review/runs/0-qa-T-028-decided

qa_record T-027 items "{\"counts\": {\"pass\": 3}, \"failures\": [], \"items\": [$two_passes]}"
qa_says "a record that does not hold says what" 1 \
  "qa.json does not hold: 2 item(s) say pass and counts.pass is 3" .review/runs/0-qa-T-027-items
never_says "and nothing is said of what it left" "what /qa left"
rm -rf .review/runs/0-qa-T-027-items

printf -- '- **TC-003 Launch.** Start the app: the launch screen shows its name. — manual\n' \
  >>qa/test-cases.md
qa_record T-028 launch '{"failures": [{"case": "TC-003"}]}'
qa_says "a case with no test is told to get one" 0 \
  "      no end-to-end test is marked for it" .review/runs/0-qa-T-028-launch
says "its words are quoted without the mark" \
  '      "**TC-003 Launch.** Start the app: the launch screen shows its name."'
says "the loop writes the test and marks the case" \
  "   The loop goes on: fix TC-003 — it is no question: write its end-to-end test and mark the case (e2e: \`<test>\`)"
cp "$WORK/test-cases.md" qa/test-cases.md
qa_says "a failure whose case is not written goes back to /qa first" 0 \
  "   TC-003 failed, and qa/test-cases.md has no TC-003" .review/runs/0-qa-T-028-launch
says "the loop has /qa write the case, then fixes" \
  "   The loop goes on: have /qa write the case of TC-003, then fix it"

qa_record T-029 open '{"counts": {"pass": 1, "unproven": 1, "not_checked": 2}, "failures": [],
  "items": [{"id": "TC-001", "verdict": "pass"},
            {"id": "TC-002", "verdict": "unproven", "reason": "the frames do not show the start"},
            {"id": "TC-001 on iOS", "verdict": "not_checked", "reason": "the simulator did not boot"},
            {"id": "TC-002 on iOS", "verdict": "not_checked", "reason": "the simulator did not boot"}]}'
qa_says "what /qa left unproven is listed with its reason" 0 \
  "   1 unproven: TC-002 (the frames do not show the start)" .review/runs/0-qa-T-029-open
says "an unproven item is the loop's" \
  "   The loop goes on: an unproven item goes back to the work, which makes it provable"
says "what /qa could not check is listed with its reason" \
  "   2 not checked: TC-001 on iOS (the simulator did not boot); TC-002 on iOS (the simulator did not boot)"
says "an item not checked is the loop's" \
  "   The loop goes on: restore what failed — a tool, a device — and run /qa again"
never_says "neither is the user's" "For the user"
qa_record T-029 counts '{"counts": {"pass": 1, "unproven": 2, "not_checked": 0}, "failures": []}'
qa_says "a record with counts alone says how many" 0 "   2 unproven" \
  .review/runs/0-qa-T-029-counts
never_says "and lists no count that is zero" "not checked"
qa_record T-029 build '{"counts": {"pass": 1, "fail": 1}, "failures": [],
  "items": [{"id": "TC-001", "verdict": "pass"},
            {"id": "the build", "verdict": "fail", "reason": "the release build stops at the linker"}]}'
qa_says "a failing item under no case does not hold, and pr-post.sh qa says what" 1 \
  "qa.json does not hold: item the build says fail and failures does not list its case" \
  .review/runs/0-qa-T-029-build
rm -rf .review/runs/0-qa-T-029-build
qa_record T-029 platform '{"counts": {"pass": 1, "fail": 1}, "failures": [{"case": "TC-001"}],
  "items": [{"id": "TC-001 on Android", "verdict": "pass"},
            {"id": "TC-001 on iOS", "verdict": "fail", "reason": "it shows 41"}]}'
qa_says "a failing item of a case the failures list holds" 0 \
  "   TC-001 failed. What should be is written" .review/runs/0-qa-T-029-platform
# An item is of a case when its id is the case id, or goes on after it with a character that
# is no letter, digit or dash: a blank, a colon, a bracket. An id that goes on with a digit
# or a dash names another case.
qa_record T-029 colon '{"counts": {"pass": 1, "fail": 1}, "failures": [{"case": "TC-002"}],
  "items": [{"id": "TC-001", "verdict": "pass"},
            {"id": "TC-002: the start", "verdict": "fail", "reason": "it opens with an error"}]}'
qa_says "a failing item whose id is its case and a colon is of that case" 0 \
  "   TC-002 failed. What should be is written" .review/runs/0-qa-T-029-colon
qa_record T-029 longer '{"counts": {"fail": 2}, "failures": [{"case": "TC-002"}],
  "items": [{"id": "TC-002 (the start)", "verdict": "fail", "reason": "it opens with an error"},
            {"id": "TC-0021 on iOS", "verdict": "fail", "reason": "it shows no list"}]}'
qa_says "an id that goes on with a digit is of another case" 1 \
  "qa.json does not hold: item TC-0021 on iOS says fail and failures does not list its case" \
  .review/runs/0-qa-T-029-longer
qa_record T-029 longer '{"counts": {"fail": 1}, "failures": [{"case": "TC-002"}],
  "items": [{"id": "TC-002-b", "verdict": "fail", "reason": "it opens with an error"}]}'
qa_says "and so is an id that goes on with a dash" 1 \
  "qa.json does not hold: item TC-002-b says fail and failures does not list its case" \
  .review/runs/0-qa-T-029-longer
rm -rf .review/runs/0-qa-T-029-longer
qa_record T-029 count '{"counts": {"pass": 1, "fail": 2}, "failures": []}'
qa_says "failures counted with no case at all are said too" 0 \
  "   2 failed with no case among the failures" .review/runs/0-qa-T-029-count
says "the loop has /qa write its case" \
  "   The loop goes on: have /qa write the case of each, then fix it"
never_says "a failure is not a thing that passed" "nothing: every item passed"
qa_record T-029 platforms '{"counts": {"pass": 1, "fail": 2}, "failures": [{"case": "TC-001"}]}'
qa_says "a case that failed on two platforms is one failure with its case" 0 \
  "   TC-001 failed. What should be is written" .review/runs/0-qa-T-029-platforms
never_says "and no failure is said to have no case" "with no case among the failures"
qa_record T-029 later '{"counts": {"pass": 1, "after_merge": 1}, "failures": [],
  "items": [{"id": "TC-001", "verdict": "pass"},
            {"id": "the build of main", "verdict": "after_merge",
             "reason": "the workflow runs only on a push to the base branch",
             "check": "the run of the build workflow on main, at the merge commit"}]}'
qa_says "below the pull request levels pr-post.sh qa lists what is put off" 0 \
  "   1 to check after the merge — they do not hold it:" .review/runs/0-qa-T-029-later
says "an item put off until after the merge is listed with its reason" \
  "      the build of main — the workflow runs only on a push to the base branch. Then: the run of the build workflow on main, at the merge commit"
never_says "an item put off is not a thing that passed" "nothing: every item passed"
says "below the pull request levels nothing waits on an item put off" \
  "   The loop goes on: nothing merges at LANDING=off: what is put off stands in the report of the task"
never_says "and the user is not asked where the loop makes no merge" "For the user"
on_a_phone='{"id": "the frame rate on a phone", "verdict": "regression",
  "reason": "the phone is not one the loop has", "check": "scroll the list: 120 frames a second"}'
qa_record T-029 phone "{\"counts\": {\"pass\": 1, \"regression\": 1}, \"failures\": [],
  \"items\": [{\"id\": \"TC-001\", \"verdict\": \"pass\"}, $on_a_phone]}"
qa_says "pr-post.sh qa lists what is left to regression testing" 0 \
  "   1 left to regression testing — they hold nothing:" .review/runs/0-qa-T-029-phone
says "with its reason and what is checked then" \
  "      the frame rate on a phone — the phone is not one the loop has. Then: scroll the list: 120 frames a second"
says "and the loop names it in the report of the task" \
  "   The loop goes on: name them in the report of the task, as the checks that wait"
never_says "nobody is asked about it" "For the user"
# A count of items put off that no item backs says neither what is checked then nor why:
# it is no item put off, and the merge reads it as not checked.
qa_record T-029 counted '{"counts": {"pass": 1, "after_merge": 2}, "failures": []}'
qa_says "a count of items put off with no item behind it is said to count as not checked" 0 \
  "   2 put off until after the merge by a count alone: no item says its check, so they count as not checked" \
  .review/runs/0-qa-T-029-counted
says "and the loop has /qa list each with its check" \
  "   The loop goes on: have /qa list each as an item, with its reason and the check that will be made then (items), or check it now"
never_says "a count alone is not said to be free of the merge" "do not hold"

new_task T-030
qa_record T-030 asks "{\"failures\": [], $double_tap}"
qa_record T-030 again "{\"failures\": [], $double_tap}"
e2e_review "a run of a task whose /qa saw what nothing written describes goes on" 0 \
  "CLEAN — autotests green" .review/T-030.json
e2e_land "a landing ends with what nothing written describes" 0 \
  "   For the user, what should be: a double tap on a shelf opens it twice (Shelves)" \
  .review/T-030.json "$last_run"
if [ "$(grep -cF "For the user, what should be" "$WORK/land.log")" -eq 1 ] \
   && tail -1 "$WORK/land.log" | grep -qF "For the user, what should be"; then
  echo "ok    it is the last line, once for what two /qa saw"
else
  echo "FAIL  the question is not the last line of the landing, once — log follows"
  sed 's/^/      /' "$WORK/land.log"
  FAILURES=$((FAILURES + 1))
fi
says "the landing names the question, and says that it is not asked again there" \
  "(Shelves) $not_asked_again" "$WORK/land.log"
never_says "nothing at a landing tells the loop to ask it" "ask it" "$WORK/land.log"
rm -rf .review/runs/0-qa-T-030-asks .review/runs/0-qa-T-030-again
e2e_land "the landing of a task with no such question ends as before" 0 \
  "For the user to commit" .review/T-030.json "$last_run"
never_says "and asks nothing" "For the user, what" "$WORK/land.log"

# part: evidence
git checkout -q -b feature || fail_setup "feature branch"
# What a fix may not bend. A failing case is proven by its test seen red, then green, and
# between the two neither its words nor its mark may give way: a run records a digest of
# the words of each case, and the marks it was checked against. A case that no end-to-end
# test can see, which /qa marks `manual: <why>`, is proven by a later /qa that passes it
# on other work, and so is a case whose test was never seen red.
new_task T-031 '[{"case": "TC-001"}]'
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a case that is then reworded fails first" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-031.json
red_run="$last_run"
words_digest() { ( . "$LIB_DIR/common.sh"; printf '%s' "$1" | sha256_stdin ); }
if jq -e --arg answer "$(words_digest '**TC-001 Answer.** Open the app: it shows 42.')" \
     --arg start "$(words_digest '**TC-002 Start.** Start the app: it opens with no error.')" \
     '.cases == {"TC-001": $answer, "TC-002": $start}' "$red_run/e2e.json" >/dev/null 2>&1; then
  echo "ok    a run records a digest of the words of each case"
else
  echo "FAIL  a run records no digest of the words of each case — its e2e.json follows"
  sed 's/^/      /' "$red_run/e2e.json"
  FAILURES=$((FAILURES + 1))
fi
sed 's/it shows 42\./it shows a number./' "$WORK/test-cases.md" >qa/test-cases.md
e2e_review "with the case reworded its test passes" 0 "CLEAN — autotests green" .review/T-031.json
e2e_land "a case reworded between the red run and the landing proves nothing" 3 \
  "whose words changed since /qa failed it: TC-001 (as recorded in $(basename "$red_run"))" \
  .review/T-031.json "$last_run"
says "the loop is told that the words of a failing case stay" \
  "   The loop goes on: fix it" "$WORK/land.log"
says "and that its mark stays" "a mark stays on a failing case, and so do its words" \
  "$WORK/land.log"
cp "$red_run/e2e.json" "$WORK/e2e.red.json"
jq 'del(.cases)' "$WORK/e2e.red.json" >"$red_run/e2e.json"
e2e_land "a red run made before the words were recorded is not compared" 0 \
  "For the user to commit" .review/T-031.json "$last_run"
cp "$WORK/e2e.red.json" "$red_run/e2e.json"
cp "$WORK/test-cases.md" qa/test-cases.md
e2e_land "with the words as they were when its test failed, the task lands" 0 \
  "For the user to commit" .review/T-031.json "$last_run"


# The words are those the first red run was made against: a case reworded between two red
# runs is compared with the first.
new_task T-041 '[{"case": "TC-001"}]'
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a case that is reworded before a second red run fails first" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-041.json
first_red_run="$last_run"
sed 's/it shows 42\./it shows a number./' "$WORK/test-cases.md" >qa/test-cases.md
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "reworded, its test fails once more" 7 "app: failed: AnswerE2E.shows42" \
  .review/T-041.json
e2e_review "and then passes" 0 "CLEAN — autotests green" .review/T-041.json
e2e_land "a case reworded between two red runs proves nothing" 3 \
  "whose words changed since /qa failed it: TC-001 (as recorded in $(basename "$first_red_run"))" \
  .review/T-041.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md
e2e_land "with the words of the first red run, the task lands" 0 "For the user to commit" \
  .review/T-041.json "$last_run"

# The words are those /qa failed the case with: pr-post.sh qa, run right after /qa, keeps a
# digest of the words of each failing case beside the record, once. So a case reworded
# before its test was ever seen failing proves nothing either; what /qa itself wrote anew
# when it failed the case is what counts.
new_task T-042
e2e_review "a run of a task made before /qa fails a case goes on" 0 "CLEAN — autotests green" \
  .review/T-042.json
qa_record T-042 failed '{"failures": [{"case": "TC-001"}], "work": "w1"}'
qa_says "pr-post.sh qa on a failing case says whose it is" 0 "   The loop goes on: fix TC-001" \
  .review/runs/0-qa-T-042-failed
if jq -e --arg answer "$(words_digest '**TC-001 Answer.** Open the app: it shows 42.')" \
     '. == {"TC-001": $answer}' .review/runs/0-qa-T-042-failed/cases.json >/dev/null 2>&1; then
  echo "ok    and keeps a digest of the words of the failing case beside the record"
else
  echo "FAIL  pr-post.sh qa kept no digest of the words of the failing case — the folder follows"
  ls .review/runs/0-qa-T-042-failed | sed 's/^/      /'
  FAILURES=$((FAILURES + 1))
fi
sed 's/it shows 42\./it shows a number./' "$WORK/test-cases.md" >qa/test-cases.md
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a case reworded before its first red run fails" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-042.json
e2e_review "and passes after the fix" 0 "CLEAN — autotests green" .review/T-042.json
words_changed="whose words changed since /qa failed it: TC-001 (as recorded in 0-qa-T-042-failed)"
e2e_land "a case reworded after /qa failed it and before its test was seen failing proves nothing" \
  3 "$words_changed" .review/T-042.json "$last_run"
"$LIB_DIR/pr-post.sh" qa .review/runs/0-qa-T-042-failed >"$WORK/post.log" 2>&1
e2e_land "pr-post.sh qa run again keeps the words as they were" 3 "$words_changed" \
  .review/T-042.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md
e2e_land "with the words /qa failed the case with, the task lands" 0 "For the user to commit" \
  .review/T-042.json "$last_run"
# A later /qa that writes the case anew and fails it again says what is to be seen now.
sed 's/it shows 42\./it shows 42 at once./' "$WORK/test-cases.md" >qa/test-cases.md
qa_record T-042 again '{"failures": [{"case": "TC-001"}], "work": "w2"}'
qa_says "a later /qa that sharpens the case and fails it again says whose it is" 0 \
  "   The loop goes on: fix TC-001" .review/runs/0-qa-T-042-again
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of the sharpened case fails" 7 "app: failed: AnswerE2E.shows42" \
  .review/T-042.json
e2e_review "and the sharpened case passes after its fix" 0 "CLEAN — autotests green" \
  .review/T-042.json
e2e_land "the words of the newest /qa that failed the case are the ones that count" 0 \
  "For the user to commit" .review/T-042.json "$last_run"
sed 's/it shows 42\./it shows 42 or so./' "$WORK/test-cases.md" >qa/test-cases.md
e2e_review "with the sharpened case reworded a run goes on" 0 "CLEAN — autotests green" \
  .review/T-042.json
e2e_land "reworded after that /qa, it proves nothing" 3 \
  "whose words changed since /qa failed it: TC-001 (as recorded in 0-qa-T-042-again)" \
  .review/T-042.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md
qa_record T-042 clean '{"failures": [], "work": "w3"}'
"$LIB_DIR/pr-post.sh" qa .review/runs/0-qa-T-042-clean >"$WORK/post.log" 2>&1
if [ ! -e .review/runs/0-qa-T-042-clean/cases.json ]; then
  echo "ok    a /qa that failed no case keeps no words"
else
  echo "FAIL  pr-post.sh qa wrote cases.json for a /qa that failed no case"
  FAILURES=$((FAILURES + 1))
fi
new_task T-032 '[{"case": "TC-001"}]'
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a case whose mark then grows fails first" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-032.json
sed 's/`AnswerE2E.shows42`/`AnswerE2E.shows42`, `AnswerE2E.shows43`/' "$WORK/test-cases.md" \
  >qa/test-cases.md
E2E_XML="$(xml shows42 starts shows43)" \
  e2e_review "with a second test in its mark the tests pass" 0 "CLEAN — autotests green" \
  .review/T-032.json
e2e_land "a mark that grows between the red run and the landing changes nothing" 0 \
  "For the user to commit" .review/T-032.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md

new_task T-033 '[{"case": "TC-001"}]'
E2E_XML="$(xml shows42=failed starts)" \
  e2e_review "the test of a case that then gets a note fails first" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-033.json
cat >qa/test-cases.md <<'CASES'
# Test cases

## Answer

* **TC-001 Answer.** Open the app:
  it shows 42.   --   e2e: `AnswerE2E.shows42`
  - Got past `/qa` once: the check read one frame, not the frames before it.
- **TC-002 Start.** Start the app: it opens with no error. — e2e:
  `AnswerE2E.starts`
CASES
e2e_review "with a note under the case, wrapped another way, its test passes" 0 \
  "CLEAN — autotests green" .review/T-033.json
e2e_land "a note under the case, and the case wrapped another way, change nothing" 0 \
  "For the user to commit" .review/T-033.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md

new_task T-034
qa_record T-034 failed '{"failures": [{"case": "TC-001"}], "work": "w1"}'
e2e_review "a run of a task with a failing case records its mark" 0 "CLEAN — autotests green" \
  .review/T-034.json
sed 's/ — e2e: `AnswerE2E.shows42`/ — manual: no test sees it/' "$WORK/test-cases.md" \
  >qa/test-cases.md
qa_record T-034 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-001", "verdict": "pass"}]}'
e2e_review "with the mark taken off the case, a run still goes on" 0 "CLEAN — autotests green" \
  .review/T-034.json
e2e_land "a mark taken off a failing case refuses" 3 \
  "a /qa failure lost its end-to-end test after /qa failed it: TC-001" \
  .review/T-034.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md

cat >>qa/test-cases.md <<'CASES'
- **TC-003 Launch.** Start the app: the launch screen shows its name. — manual: the launch
  screen is the system's
  - Got past `/qa` once: nobody looked at the launch screen.
- **TC-004 Icon.** Look at the home screen: the icon of the app is there. — manual
  - Got past `/qa` once: the icon was the default one.
CASES
new_task T-035
qa_record T-035 failed '{"failures": [{"case": "TC-003"}], "work": "w1"}'
e2e_review "a run of a task that failed a case /qa marks manual goes on" 0 \
  "CLEAN — autotests green" .review/T-035.json
manual_unproven="of a case /qa marks manual, not passed by a later /qa on other work: TC-003"
e2e_land "a failing case /qa marks manual is not proven by itself" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
says "the loop is told what proves such a case" \
  "a case no end-to-end test can see, which /qa marks — manual: <why>, is proven by the next /qa that passes it after the fix" \
  "$WORK/land.log"
launch_passed='"counts": {"pass": 1}, "failures": [],
  "items": [{"id": "TC-003 on the phone", "verdict": "pass"}]'
qa_record T-035 passed "{$launch_passed, \"work\": \"w1\"}"
e2e_land "a pass on the same work proves nothing" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
qa_record T-035 passed "{$launch_passed}"
e2e_land "a pass on work that is not known proves nothing" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
qa_record T-035 passed "{$launch_passed, \"work\": \"w2\"}"
e2e_land "the next /qa that passes it on other work proves it" 0 "For the user to commit" \
  .review/T-035.json "$last_run"
qa_record T-035 open '{"counts": {"pass": 1, "not_checked": 1}, "failures": [], "work": "w3",
  "items": [{"id": "TC-003 on the phone", "verdict": "pass"},
            {"id": "TC-003 on the tablet", "verdict": "not_checked",
             "reason": "the emulator did not boot"}]}'
e2e_land "a later /qa that could not check all of it proves nothing" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
says "the refusal names the item that is not passed" \
  "work: TC-003 (item TC-003 on the tablet says not_checked in 0-qa-T-035-open)" "$WORK/land.log"
rm -rf .review/runs/0-qa-T-035-open
qa_record T-035 open '{"counts": {"pass": 1, "regression": 1}, "failures": [], "work": "w3",
  "items": [{"id": "TC-003 on the phone", "verdict": "pass"},
            {"id": "TC-003 on the tablet", "verdict": "regression",
             "reason": "the tablet is not one the loop has", "check": "the launch"}]}'
e2e_land "nor does one that leaves it to regression testing" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
says "the refusal names the item" \
  "work: TC-003 (item TC-003 on the tablet says regression in 0-qa-T-035-open)" "$WORK/land.log"
rm -rf .review/runs/0-qa-T-035-open
qa_record T-035 again '{"failures": [{"case": "TC-003"}], "work": "w3"}'
e2e_land "a still later /qa that fails it again proves nothing" 3 "$manual_unproven" \
  .review/T-035.json "$last_run"
qa_record T-035 both '{"failures": [{"case": "TC-001"}, {"case": "TC-003"}], "work": "w4"}'
e2e_land "one refusal lists each kind of failure that is not proven" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-001; $manual_unproven" \
  .review/T-035.json "$last_run"

new_task T-036
qa_record T-036 failed '{"failures": [{"case": "TC-001"}], "work": "w1"}'
e2e_review "a run of a task that failed a case with a test goes on" 0 "CLEAN — autotests green" \
  .review/T-036.json
qa_record T-036 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-001", "verdict": "pass"}]}'
e2e_land "a later /qa on other work that passes a case with a test proves its fix" 0 \
  "For the user to commit" .review/T-036.json "$last_run"

new_task T-037
qa_record T-037 failed '{"failures": [{"case": "TC-004"}], "work": "w1"}'
e2e_review "a run of a task that failed a case with neither a test nor a reason goes on" 0 \
  "CLEAN — autotests green" .review/T-037.json
qa_record T-037 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-004", "verdict": "pass"}]}'
e2e_land "a case with neither a test nor a reason is not proven by a /qa pass" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-004" \
  .review/T-037.json "$last_run"

# A case that failed on one platform is proven only by a /qa that passes it there: each item
# of the case that failed passes in the later one. An item that passed then is not asked
# again, and the refusal names the item that is not there or not passed.
new_task T-043
qa_record T-043 failed '{"counts": {"pass": 1, "fail": 1}, "failures": [{"case": "TC-003"}],
  "work": "w1",
  "items": [{"id": "TC-003 on Android", "verdict": "fail", "reason": "the launch screen is blank"},
            {"id": "TC-003 on iOS", "verdict": "pass"}]}'
e2e_review "a run of a task whose manual case failed on one platform goes on" 0 \
  "CLEAN — autotests green" .review/T-043.json
qa_record T-043 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003 on iOS", "verdict": "pass"}]}'
e2e_land "a pass on another platform does not prove the failure on this one" 3 \
  "$manual_unproven" .review/T-043.json "$last_run"
says "the refusal names the item that failed and is not there" \
  "work: TC-003 (item TC-003 on Android failed in 0-qa-T-043-failed and is not among the items of 0-qa-T-043-passed)" \
  "$WORK/land.log"
qa_record T-043 passed '{"counts": {"pass": 1, "unproven": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003 on Android", "verdict": "unproven",
             "reason": "the recording starts after the launch screen"},
            {"id": "TC-003 on iOS", "verdict": "pass"}]}'
e2e_land "a later /qa that left the item that failed unproven proves nothing" 3 \
  "$manual_unproven (item TC-003 on Android says unproven in 0-qa-T-043-passed)" \
  .review/T-043.json "$last_run"
qa_record T-043 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003 on Android", "verdict": "pass"}]}'
e2e_land "a /qa that passes the item that failed proves it: what passed then is not asked again" 0 \
  "For the user to commit" .review/T-043.json "$last_run"
qa_record T-043 passed '{"counts": {"pass": 2}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003 on Android", "verdict": "pass"},
            {"id": "TC-003 on iOS", "verdict": "pass"}]}'
e2e_land "and so does a /qa that passes each item the failing one listed" 0 \
  "For the user to commit" .review/T-043.json "$last_run"
# A failing /qa that listed the case whole is answered by the items of the later one.
new_task T-044
qa_record T-044 failed '{"counts": {"fail": 1}, "failures": [{"case": "TC-003"}], "work": "w1",
  "items": [{"id": "TC-003", "verdict": "fail", "reason": "the launch screen is blank"}]}'
e2e_review "a run of a task whose manual case failed as a whole goes on" 0 \
  "CLEAN — autotests green" .review/T-044.json
qa_record T-044 passed '{"counts": {"pass": 2}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003 on Android", "verdict": "pass"},
            {"id": "TC-003 on iOS", "verdict": "pass"}]}'
e2e_land "a case that failed as a whole is proven by a /qa that passes it on each platform" 0 \
  "For the user to commit" .review/T-044.json "$last_run"
# The landing reads an item as of a case the way the record is checked: the case id, then a
# character that is no letter, digit or dash.
new_task T-047
qa_record T-047 failed '{"failures": [{"case": "TC-003"}], "work": "w1"}'
e2e_review "a run of a task whose manual case failed and is passed under an id with a colon goes on" 0 \
  "CLEAN — autotests green" .review/T-047.json
qa_record T-047 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-0031: the launch screen", "verdict": "pass"}]}'
e2e_land "a pass of an item whose id goes on with a digit is no pass of the case" 3 \
  "$manual_unproven" .review/T-047.json "$last_run"
qa_record T-047 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003: the launch screen", "verdict": "pass"}]}'
e2e_land "a later /qa that passes the item under its id with a colon proves the case" 0 \
  "For the user to commit" .review/T-047.json "$last_run"
# pr-post.sh qa says the same of such cases, right after /qa.
qa_record T-038 launch '{"failures": [{"case": "TC-003"}]}'
qa_says "a failing case /qa marks manual is told what proves it" 0 \
  "      /qa marks it manual: the launch screen is the system's" .review/runs/0-qa-T-038-launch
says "its fix needs no end-to-end test" \
  "   The loop goes on: fix TC-003 — it is no question: no end-to-end test can see it, so the next /qa that passes it on the changed work proves it (condition 7)"
never_says "and nothing tells the loop to write one" "write its end-to-end test"
never_says "a note under the case is no part of its reason" "Got past"
says "a record that does not say which work /qa checked is told so, where a later /qa must prove the fix" \
  "; this record does not say which work /qa checked (work): have /qa add it — pr-post.sh work prints it — or no later /qa proves the fix"
qa_record T-038 known '{"failures": [{"case": "TC-003"}], "work": "w1"}'
qa_says "a record that says its work is told what proves the case" 0 \
  "next /qa that passes it on the changed work proves it (condition 7)" \
  .review/runs/0-qa-T-038-known
never_says "and nothing more is asked of it" "does not say which work"
rm -rf .review/runs/0-qa-T-038-known
qa_says "a failing case marked manual with no reason is told to get a test, or its reason" 0 \
  "      no end-to-end test is marked for it" .review/runs/0-qa-T-037-failed
says "its words are quoted without the note under it" \
  '      "**TC-004 Icon.** Look at the home screen: the icon of the app is there."'
says "the reason is /qa's to write" \
  "where no end-to-end test can see it, /qa says so in the case (— manual: <why>), and the next /qa after the fix proves it"
cp "$WORK/test-cases.md" qa/test-cases.md

# Below the pull request levels too a record of /qa says which work it checked: pr-post.sh
# work prints the fingerprint of the work and HEAD at every level, and asks no remote
# there. So a fixed failure of a case /qa marks manual is proven by the next /qa at every
# level, and a record that leaves its work out is told what it lacks.
cat >>qa/test-cases.md <<'CASES'
- **TC-003 Launch.** Start the app: the launch screen shows its name. — manual: the launch
  screen is the system's
CASES
"$LIB_DIR/pr-post.sh" work >"$WORK/work.log" 2>&1
check "below the pull request levels pr-post.sh work prints the work as it is" 0 '"work": "' $? \
  "$WORK/work.log"
if jq -e --arg head "$(git rev-parse HEAD)" \
     '.head == $head and (.work | test("^[0-9a-f]{64}$")) and (has("merge_base") | not)' \
     "$WORK/work.log" >/dev/null 2>&1; then
  echo "ok    with HEAD, and with no merge base: there is no pull request to check whole"
else
  echo "FAIL  pr-post.sh work does not print {work, head} alone — log follows"
  sed 's/^/      /' "$WORK/work.log"
  FAILURES=$((FAILURES + 1))
fi
new_task T-039
qa_record T-039 failed \
  "{\"failures\": [{\"case\": \"TC-003\"}], \"work\": \"$(jq -r '.work' "$WORK/work.log")\"}"
e2e_review "a run of a task whose manual case failed below the pull request levels goes on" 0 \
  "CLEAN — autotests green" .review/T-039.json
printf 'fun answer() = 42 // the launch screen shows the name\n' >src/answer.kt
e2e_review "a run after its fix goes on" 0 "CLEAN — autotests green" .review/T-039.json
cp "$WORK/work.log" "$WORK/work.before.log"
"$LIB_DIR/pr-post.sh" work >"$WORK/work.log" 2>&1
if [ "$(jq -r '.work' "$WORK/work.log" 2>/dev/null)" = "$(jq -r '.tree_fingerprint' "$last_run/meta.json")" ] \
   && [ "$(jq -r '.work' "$WORK/work.log")" != "$(jq -r '.work' "$WORK/work.before.log")" ]; then
  echo "ok    after the fix it prints other work, the work the review of the fix recorded"
else
  echo "FAIL  pr-post.sh work does not print the work the review recorded — log follows"
  sed 's/^/      /' "$WORK/work.log"
  FAILURES=$((FAILURES + 1))
fi
launch_passed_here='"counts": {"pass": 1}, "failures": [],
  "items": [{"id": "TC-003", "verdict": "pass"}]'
qa_record T-039 passed "{$launch_passed_here}"
e2e_land "a /qa that passes it and does not say which work it checked proves nothing" 3 \
  "of a case /qa marks manual, not passed by a later /qa on other work: TC-003" \
  .review/T-039.json "$last_run"
says "the loop is told that each /qa records the work it checked" \
  "is proven by the next /qa that passes it after the fix, each /qa recording the work it checked (pr-post.sh work prints it)" \
  "$WORK/land.log"
qa_record T-039 passed "{$launch_passed_here, \"work\": \"$(jq -r '.work' "$WORK/work.log")\"}"
e2e_land "below the pull request levels a manual case fixed and passed by the next /qa lands" 0 \
  "For the user to commit" .review/T-039.json "$last_run"
printf 'fun answer() = 42\n' >src/answer.kt
cp "$WORK/test-cases.md" qa/test-cases.md
# The words of a case are its text without the mark alone — the ids after `e2e:`, as
# case_marks reads them, or `manual` with its reason after a dash: what stands after an
# end-to-end mark is words too, and a word that ends in -manual: is no mark.
cat >qa/test-cases.md <<'CASES'
# Test cases

- **TC-001 Answer.** Open the app — e2e: `AnswerE2E.shows42` — it shows 42.
- **TC-002 Start.** Start the app — e2e: AnswerE2E.starts; AnswerE2E.shows43 and it opens
  with no error.
- **TC-003 Help.** Open the user-manual: it shows the index.
- **TC-004 Launch.** Start the app: the launch screen shows its name. — manual: the launch
  screen is the system's
CASES
( . "$LIB_DIR/common.sh"; case_words; echo "the cases that say why no test sees them:"
  case_manual; printf 'the tests: '; case_tests | tr '\n' ' '; echo ) >"$WORK/words.log" 2>&1
says "the words after an end-to-end mark are words of the case" \
  "TC-001	**TC-001 Answer.** Open the app — it shows 42." "$WORK/words.log"
says "a mark of bare ids ends where its ids end" \
  "TC-002	**TC-002 Start.** Start the app and it opens with no error." "$WORK/words.log"
says "a word that ends in -manual: stays in the words" \
  "TC-003	**TC-003 Help.** Open the user-manual: it shows the index." "$WORK/words.log"
says "manual with its reason is no word of the case" \
  "TC-004	**TC-004 Launch.** Start the app: the launch screen shows its name." "$WORK/words.log"
says "the reason of a manual case is read" "TC-004	the launch screen is the system's" \
  "$WORK/words.log"
never_says "a word that ends in -manual: is no reason" "TC-003	it shows the index." \
  "$WORK/words.log"
says "the tests of the marks are read as before" \
  "the tests: AnswerE2E.shows42 AnswerE2E.starts AnswerE2E.shows43 " "$WORK/words.log"
new_task T-045 '[{"case": "TC-001"}]'
E2E_XML="$(xml shows42=failed starts shows43)" \
  e2e_review "the test of a case with words after its mark fails first" 7 \
  "app: failed: AnswerE2E.shows42" .review/T-045.json
sed -i.bak 's/ — it shows 42\./ — it shows a number./' qa/test-cases.md && rm qa/test-cases.md.bak
E2E_XML="$(xml shows42 starts shows43)" \
  e2e_review "with the words after the mark changed its test passes" 0 "CLEAN — autotests green" \
  .review/T-045.json
e2e_land "words changed after the mark of a failing case prove nothing" 3 \
  "whose words changed since /qa failed it: TC-001" .review/T-045.json "$last_run"
new_task T-046
qa_record T-046 failed '{"failures": [{"case": "TC-003"}], "work": "w1"}'
E2E_XML="$(xml shows42 starts shows43)" \
  e2e_review "a run of a task that failed a case with -manual: in a word goes on" 0 \
  "CLEAN — autotests green" .review/T-046.json
qa_record T-046 passed '{"counts": {"pass": 1}, "failures": [], "work": "w2",
  "items": [{"id": "TC-003", "verdict": "pass"}]}'
e2e_land "a case with -manual: in a word is no manual case: a /qa pass does not prove it" 3 \
  "a /qa failure without an end-to-end test seen red, then green: TC-003" \
  .review/T-046.json "$last_run"
cp "$WORK/test-cases.md" qa/test-cases.md

# part: limits
round_project
# The limit counts reviews, and at the limit the script says what it read.
limit_is 5
on_the_way 3 T-060 new 3
on_the_way 3 T-060 new 20
on_the_way 3 T-060 new 35
on_the_way 0 T-060 new -
on_the_way 0 T-060 new -
round "reviews that found different things, each fixed, reach the limit and say so" 6 \
  "LIMIT OF REVIEWS — T-060 has had 5 reviews since the count started, 10 runs in all" \
  T-060 new -
says "there it says what each review accepted" \
  "   accepted by each review, oldest first: 1, 1, 1, 0, 0" "$WORK/run.log"
says "and that the loop goes on" "   The loop goes on: no finding came back after its fix" \
  "$WORK/run.log"
never_says "a count alone is no question" "the user" "$WORK/run.log"
never_says "nor a circle" "runs /reflect" "$WORK/run.log"
round "--past-limit then runs the sixth with nobody's words" 0 "CLEAN" T-060 same - --past-limit
tests_record "a run past a limit that converges records that" \
  '.past_limit_kind == "converging" and .stop == "reviews" and .because == null
   and .count == null'

on_the_way 0 T-061 new -
red_gates "could not compile"
on_the_way 2 T-061 same -
red_run_of_t061="$(newest_run)"
green_gates
on_the_way 0 T-061 same -
printf '#!/usr/bin/env bash\nexit 1\n' >.review/gates.sh
on_the_way 1 T-061 same -
green_gates
on_the_way 0 T-061 same -
round "of five runs, two that made no review leave three reviews" 0 "CLEAN" T-061 same -
run_records "the sixth run is the fourth review" '.count == 4'
if jq -e '.count == null and .end == "gates-red"' "$red_run_of_t061/meta.json" >/dev/null; then
  echo "ok    a run that made no review has no number among the reviews"
else
  echo "FAIL  a run that made no review has no number among the reviews: "\
"$(jq -c '{count, end: .end}' "$red_run_of_t061/meta.json")"
  FAILURES=$((FAILURES + 1))
fi
limit_is 3
on_the_way 0 T-062 new -
red_gates "could not compile"
on_the_way 2 T-062 same -
green_gates
on_the_way 0 T-062 same -
on_the_way 0 T-062 same -
round "at the limit the count says reviews and runs apart" 6 \
  "has had 3 reviews since the count started, 7 runs in all" T-062 same -
says "reviews that accepted nothing are no question either" \
  "   The loop goes on: no review accepted a finding, so the reviews are not what repeats" \
  "$WORK/run.log"

# A finding that comes back after its fix: said at the second time, a stop at the third.
limit_is 100
on_the_way 3 T-063 new 10
round "a finding that comes back after its fix is said at the end of the run" 3 \
  "   again after a change: F-001 src/pickup.kt:10 — near findings in " T-063 new 10
says "with what comes of a third time" "   a third time in a row the next run stops" "$WORK/run.log"
round "the third review of it still runs, and says that the next run stops" 3 \
  "   that is 3 reviews in a row: the next run stops" T-063 new 10
third_review_of_t063="$(newest_run)"
runs_before="$(ls .review/runs | wc -l)"
round "a third time in a row the loop stops" 6 \
  "CHECK REPEATS — nearby findings in three reviews of T-063; nothing ran." \
  T-063 new 10
says "the latest run has its own quote" "$third_review_of_t063 F-001 src/pickup.kt:10" "$WORK/run.log"
says "a fresh agent compares causes" "Give the records of those runs" "$WORK/run.log"
says "completion needs proof" "finish through all gates" "$WORK/run.log"
never_says "which is no question" "For the user" "$WORK/run.log"
says "a circle is told to be looked into" "goes in circles, or stops again and again" "$WORK/run.log"
if [ "$(ls .review/runs | wc -l)" -eq "$runs_before" ]; then
  echo "ok    a stop leaves no run behind"
else
  echo "FAIL  a stop left a run directory behind"
  FAILURES=$((FAILURES + 1))
fi
round "--past-limit alone does not pass it" 1 "needs --because" T-063 same 10 --past-limit
round "there is no flag that says what the user decided" 1 "unknown argument: --user-decided" \
  T-063 same 10 --past-limit --user-decided
round "another way passes it" 3 "accepted (>= major): 1" \
  T-063 same 10 --past-limit --because "the rounding is done in the model now"
tests_record "and the run records it" \
  '.past_limit_kind == "stuck" and .stop == "finding"
   and .because == "the rounding is done in the model now"'
# A pass of that stop holds until the next review. A run past the stop that ended before its
# review made none: nothing is new, and the same stop is not made again.
for attempt in first second third; do on_the_way 3 T-082 new 10; done
on_the_way 6 T-082 new 10
red_gates "could not compile"
on_the_way 2 T-082 same 10 --past-limit --because "another way"
green_gates
round "a run past the stop of a finding that made no review does not use up the pass" \
  3 "accepted (>= major): 1" T-082 same 10
round "the prior series is evidence but cannot stop a new one" 3 \
  "accepted (>= major): 1" T-082 new 10
# What the finding says is read where the newest review of the row wrote it, also when a
# run after that review made none: runs made before review.sh read them may stand so.
on_the_way 3 T-083 new 10
on_the_way 3 T-083 new 10
red_gates "could not compile"
on_the_way 2 T-083 new 10
red_run_of_t083="$(newest_run)"
green_gates
on_the_way 3 T-083 new 10
third_review_of_t083="$(newest_run)"
jq '.time = now' "$red_run_of_t083/meta.json" >"$WORK/meta.json" \
  && mv "$WORK/meta.json" "$red_run_of_t083/meta.json"
round "the stop of a finding names the run of the newest review, not a newer run without one" \
  6 "$third_review_of_t083 F-001" T-083 new 10
on_the_way 3 T-064 new 10
round "the same finding on unchanged work did not come back after a fix" 3 \
  "accepted (>= major): 1" T-064 same 10
never_says "so nothing is said of it at the end of the run" "again after a change" \
  "$WORK/run.log"
on_the_way 3 T-064 same 10
round "the same finding on unchanged work is no circle" 3 "accepted (>= major): 1" \
  T-064 same 10
on_the_way 3 T-065 new 10
on_the_way 3 T-065 new 12
on_the_way 3 T-065 new 14
round "a finding whose line moved with each fix is the same place" 6 \
  "CHECK REPEATS — nearby findings in three reviews of T-065" T-065 new 14
for line in 10 12 14; do
  says "each review has its own quote at $line" "src/pickup.kt:$line (bug) \`val l$line = $line\`" "$WORK/run.log"
done
on_the_way 3 T-066 new 3
round "another finding in the same file is not the first come back" 3 \
  "accepted (>= major): 1" T-066 new 20
never_says "so nothing is said of it either" "again after a change" "$WORK/run.log"
on_the_way 3 T-066 new 35
round "different findings in one file are no circle" 3 "accepted (>= major): 1" T-066 new 50
# The same quote is the same place only where the file holds that line once. Three
# defects that begin with a line the file holds at several places, each fixed before the
# next is found, are three findings; a finding whose line the file holds once is the same
# finding however far a fix moved it.
for line in $(seq 80); do
  case "$line" in
    10 | 40 | 70) printf '    return null\n' ;;
    *) printf 'val g%s = %s\n' "$line" "$line" ;;
  esac
done >src/guard.kt
for line in 10 40 70; do
  ROUND_FILE=src/guard.kt ROUND_QUOTE="return null" on_the_way 3 T-080 new "$line"
  sed "${line}s/.*/    return fallback$line/" src/guard.kt >"$WORK/guard.kt" \
    && mv "$WORK/guard.kt" src/guard.kt
done
round "findings far apart that begin with a line the file held at several places are no circle" \
  0 "CLEAN" T-080 new -
cp src/pickup.kt src/moved.kt
for line in 10 30 50; do
  ROUND_FILE=src/moved.kt ROUND_QUOTE="val l10 = 10" on_the_way 3 T-081 new "$line"
  { for moved in $(seq 20); do printf '// moved down\n'; done; cat src/moved.kt; } \
    >"$WORK/moved.kt" && mv "$WORK/moved.kt" src/moved.kt
done
round "a finding that each fix moved far, quoted by a line the file holds once, is the same place" \
  6 'src/moved.kt:50 (bug) `val l10 = 10`' T-081 new -
rm src/guard.kt src/moved.kt

# At the limit, where the script cannot read that the work converges, the loop judges and
# gives its reason.
limit_is 3
on_the_way 3 T-067 new 3
on_the_way 3 T-067 new 20
on_the_way 3 T-067 new 35
round "findings that differ and do not get fewer are the loop's to judge" 6 \
  "   they do not get fewer" T-067 new 50
says "the loop is told to judge whether the work moves" \
  "   The loop goes on: the findings differ and do not get fewer: judge whether the work moves" \
  "$WORK/run.log"
never_says "and nothing there is the user's" "the user" "$WORK/run.log"
round "there --past-limit needs its reason" 1 \
  '--past-limit at this stop needs --because "<what moves toward the goal>"' \
  T-067 same 50 --past-limit
round "a reason of blanks is no reason" 1 \
  '--past-limit at this stop needs --because "<what moves toward the goal>"' \
  T-067 same 50 --past-limit --because "  "
round "the loop's reason passes it" 3 "accepted (>= major): 1" \
  T-067 same 50 --past-limit --because "each was a defect of its own"
tests_record "and the run records it" \
  '.past_limit_kind == "loop" and .stop == "reviews"
   and .because == "each was a defect of its own"'
limit_is 2
on_the_way 3 T-068 new 10
on_the_way 3 T-068 new 10
round "a finding that came back once asks why at the limit" 6 \
  "   nearby findings: src/pickup.kt:10 (bug), in 2 reviews in a row (" T-068 new 10
says "the loop finds why the fix did not hold" \
  "   The loop goes on: compare nearby findings: check whether a fix failed" \
  "$WORK/run.log"
on_the_way 3 T-068 same 10 --past-limit --because "another fix"
round "a new series keeps earlier evidence without another stop" 3 \
  "near findings in" T-068 new 10

# An intervening review can break a streak but cannot hide a prior regression.
(
  . "$LIB_DIR/common.sh"
  runs="$(jq -nc '[29,80,29] | to_entries | map({reviewed:true, run:(.key|tostring),
      epoch:(if .key == 0 then 0 else 1 end), work:.key,
      accepted:[{file:"a",category:"bug",line:.value,quote:(.value|tostring)}]})')"
  task_reading "$runs" '[]' 5
) >"$WORK/regression.json"
holds "a return across series remains visible without stopping the run" jq -e \
  '.stop == null and (.prior_series | map([.before.run,.now.run])) == [["0","2"]]' \
  "$WORK/regression.json"

limit_is 100
# End-to-end tests that ran and failed the same way through changes are read as red gates
# are: the script cannot tell a device that went away under them from the code, so the
# first time the loop finds the cause, and after its reason three more call for a fresh diagnosis. A
# harness that ran no test checked nothing: that is the loop's to restore, every time.
green_gates
no_device='<testsuite hostname="app"><testcase classname="AnswerE2E" name="shows42">'\
'<failure message="no device"/></testcase><testcase classname="AnswerE2E" name="starts"/>'\
'</testsuite>'
for attempt in first second third; do
  E2E_XML="$no_device" E2E_EXIT=1 on_the_way 7 T-085 new -
done
round "end-to-end tests that failed the same way through changes of the work stop the fourth run" \
  6 "STOPPED — T-085 ended the same way in 3 runs in a row, each after a change" \
  T-085 new -
says "it names the tests that stayed red" \
  "   end-to-end tests red: app: .review/e2e.sh exited 1; app: failed: AnswerE2E.shows42" \
  "$WORK/run.log"
says "tests that ran and failed are the loop's to find the cause of, the first time" \
  "   The loop goes on: the changes between those runs did not move it" "$WORK/run.log"
never_says "a device that went away under the tests is no question" "the user" "$WORK/run.log"
E2E_XML="$no_device" E2E_EXIT=1 on_the_way 7 T-085 same - --past-limit \
  --because "the emulator had gone away and is booted again"
for attempt in first second third; do
  E2E_XML="$no_device" E2E_EXIT=1 on_the_way 7 T-085 new -
done
round "the same tests red three more times after the loop's reason stop the next run" 6 \
  "NOT CONVERGING — T-085 ended the same way in 3 more runs in a row, each after a change" \
  T-085 new -
says "tests that stayed red through the cause the loop found do not converge" \
  "   The loop goes on: the same check stayed red through the cause "\
"the loop found and 3 more fixes" "$WORK/run.log"
for attempt in first second third; do
  E2E_ONLY=none E2E_EXIT=1 on_the_way 1 T-086 new -
done
round "a harness that ran no test three times is no circle of the work, though it changed" 6 \
  "STOPPED — T-086 ended the same way in 3 runs in a row; nothing ran." T-086 new -
says "it says that no test ran" \
  "   no end-to-end test ran: app: the e2e run ran no test (exit 1)" "$WORK/run.log"
says "and that is the loop's to restore" "   The loop goes on: a retry does not mend it" \
  "$WORK/run.log"
never_says "a device that never ran a test is no question" "the user" "$WORK/run.log"
# Green autotests before an unusable review say nothing of it: three such reviews in a row stop the
# next, and the loop's reason lets one more be made.
for attempt in first second third; do
  ROUND_QUOTE="nowhere in the file" on_the_way 5 T-099 same 10
done
round "reviews that were unusable three times stop the next run" 6 \
  "STOPPED — T-099 ended the same way in 3 runs in a row; nothing ran." T-099 same 10
round "a reason given to the autotests lets the review after them start" 3 \
  "accepted (>= major): 1" T-099 same 10 --past-limit --because "the quote is of the file now"
for seconds in 6 7 9; do
  red_gates "BUILD FAILED in ${seconds}s"
  on_the_way 2 T-071 new -
done
round "numbers alone do not make another output" 6 "STOPPED — T-071 ended the same way" \
  T-071 new -
for output in "a is undefined" "b is undefined" "c is undefined"; do
  red_gates "$output"
  on_the_way 2 T-072 new -
done
red_gates "d is undefined"
round "another output each time is no circle" 2 "GATES RED" T-072 new -
limit_is 3
for output in "a is undefined" "b is undefined" "c is undefined"; do
  red_gates "$output"
  on_the_way 2 T-073 new -
done
round "as many runs in a row with no review stop the task" 6 \
  "LIMIT OF RUNS — the last 3 runs of T-073 made no review (ASK_AFTER_RUNS=3); nothing ran." \
  T-073 new -
says "it says how each ended" \
  "   how they ended, oldest first: gates red; gates red; gates red" "$WORK/run.log"
says "and the loop looks for what they share" \
  "   The loop goes on: find what they share before another run" "$WORK/run.log"
round "that stop too needs the loop's reason" 1 "--past-limit at this stop needs --because" \
  T-073 same - --past-limit
# A run made before the autotests were apart from the review, and before the end of a run was
# recorded, is read from what it left.
for meta in $(grep -l '"kind": "autotests"' .review/runs/*/meta.json); do
  ! jq -e '.end == "passed"' "$meta" >/dev/null || rm -r "${meta%/meta.json}"
done
for meta in .review/runs/*/meta.json; do
  jq 'del(.kind, .gates, .end, .exit, .stage, .past_limit_kind, .stop, .because)' "$meta" \
    >"$meta.old" && mv "$meta.old" "$meta"
done
round "runs made before their end was recorded are read from what they left" 6 \
  "   how they ended, oldest first: gates red; gates red; gates red" T-073 same -
round "and so are their reviews" 6 "nearby findings in three reviews" T-065 same 14
green_gates
limit_is 100

# A run folder that cannot be read is never read as no run; the flags that pass a stop go
# with --past-limit alone.
mkdir -p .review/runs/unreadable && printf '{' >.review/runs/unreadable/meta.json
round "a meta.json that cannot be read stops the count" 1 \
  ".review/runs/unreadable/meta.json is not readable — the runs of a task are read from" \
  T-060 same -
printf '' >.review/runs/unreadable/meta.json
round "nor is an empty one read as no run" 1 \
  ".review/runs/unreadable/meta.json is not readable" T-060 same -
rm -r .review/runs/unreadable
round "--because without --past-limit is a usage error" 1 "--because goes with --past-limit" \
  T-060 same - --because "it moves"
round "an empty --because without --past-limit is one too" 1 \
  "--because goes with --past-limit" T-060 same - --because ""

# part: repeated
round_project
# Runs that end the same way: the same gates red with the same output.
red_gates "the pickup test fails"
on_the_way 2 T-069 new -
round "two runs that end the same way say so at the end of the second" 2 \
  "── the same end as the run before (" T-069 new -
says "with what was red" \
  "): gates red: test, the same output each time but for its numbers; a third time in a row" \
  "$WORK/run.log"
round "the third run that ends the same way says that the next run stops" 2 \
  "── the same end as the 2 runs before: gates red: test, the same output each time but for "\
"its numbers; the next run stops and says whose turn it is" T-069 new -
round "three runs in a row that end the same way after changes stop the fourth" 6 \
  "STOPPED — T-069 ended the same way in 3 runs in a row, each after a change of the work; "\
"nothing ran." T-069 new -
says "it names the gates that stayed red" \
  "   gates red: test, the same output each time but for its numbers (" "$WORK/run.log"
says "the first time that stop is the loop's, which finds the cause" \
  "   The loop goes on: the changes between those runs did not move it, and the script cannot "\
"tell fixes that do not close a failure from a machine that failed each time" "$WORK/run.log"
says "it says what passes the stop" \
  'run again with --past-limit --because "<what the cause was, and what was done about it>"' \
  "$WORK/run.log"
never_says "the same end the first time is no question" "the user" "$WORK/run.log"
round "with no reason that stop is not passed" 1 \
  '--past-limit at this stop needs --because "<what the cause was, and what was done about it>"' \
  T-069 same - --past-limit
round "the cause the loop found passes it" 2 "GATES RED" \
  T-069 same - --past-limit --because "the build was stale and is made from nothing"
pass_of_t069="$(basename "$(newest_run)")"
run_records "and the run records which stop it passed, and the reason" \
  '.stop == "same-end-after-changes" and .past_limit_kind == "loop"
   and .because == "the build was stale and is made from nothing"'
says "a run past that stop that ends the same way again says so" \
  "── the same end as before this stop was passed: gates red: test, the same output each time "\
"but for its numbers; three more times in a row and the next run stops again" "$WORK/run.log"
# After such a pass the row starts again: three more runs in a row that end the same way,
# each after a change, and the reason did not hold.
round "after the pass the next run that ends the same way runs" 2 "GATES RED" T-069 new -
never_says "one more of the same end is said nowhere yet" "the same end as" "$WORK/run.log"
round "the second more says that it ended as the run before" 2 \
  "── the same end as the run before (" T-069 new -
round "the third more says that the next run stops" 2 \
  "── the same end as the 2 runs before: gates red: test, the same output each time but for "\
"its numbers; the next run stops and says whose turn it is" T-069 new -
round "the same end three more times after the loop's reason stops the next run" 6 \
  "NOT CONVERGING — T-069 ended the same way in 3 more runs in a row, each after a change of "\
"the work, since $pass_of_t069 passed this stop; nothing ran." T-069 new -
says "it says which reason did not hold" \
  "   the loop's reason then, which did not hold: the build was stale and is made from nothing" \
  "$WORK/run.log"
says "and another way is the loop's to find" \
  "   The loop goes on: the same check stayed red through the cause the loop found and 3 more "\
"fixes. Give the records" "$WORK/run.log"
never_says "which is no question" "For the user" "$WORK/run.log"
round "with no reason it is not passed" 1 "needs --because" T-069 same - --past-limit
round "another way passes it" 2 "GATES RED" \
  T-069 same - --past-limit --because "the gate is mended"
run_records "and the run records it" \
  '.stop == "same-end-after-changes" and .past_limit_kind == "stuck"
   and .because == "the gate is mended"'
# Each of the three more comes after a change: the oldest of them is compared with the run
# that passed the stop as well. A run on the work of that run is a retry and none of the
# three, so the stop after it is the stop of a retry, and a fresh diagnosis is needed once
# three runs since the pass each came after a change.
for attempt in first second third; do on_the_way 2 T-088 new -; done
on_the_way 6 T-088 new -
on_the_way 2 T-088 new - --past-limit --because "the build was stale and is made from nothing"
pass_of_t088="$(basename "$(newest_run)")"
on_the_way 2 T-088 same -
on_the_way 2 T-088 new -
on_the_way 2 T-088 new -
round "a retry on the work of the run that passed the stop is none of the three more" 6 \
  "STOPPED — T-088 ended the same way in 3 runs in a row; nothing ran." T-088 new -
says "the stop after such a retry is the loop's" \
  "   The loop goes on: a retry does not mend it" "$WORK/run.log"
never_says "two runs after a change since the loop's reason are no question" "the user" \
  "$WORK/run.log"
round "the loop's reason passes the stop after such a retry" 2 "GATES RED" \
  T-088 same - --past-limit --because "the simulator is booted again"
round "three runs since the pass, each after a change, stop it again" 6 \
  "NOT CONVERGING — T-088 ended the same way in 3 more runs in a row, each after a change of "\
"the work, since $pass_of_t088 passed this stop; nothing ran." T-088 new -
says "the line counts a fix before each of the three" \
  "   The loop goes on: the same check stayed red through the cause "\
"the loop found and 3 more fixes" "$WORK/run.log"
# A different end between starts the row again: the same end three times after it is the
# first time once more, and the loop's.
for attempt in first second third; do on_the_way 2 T-087 new -; done
on_the_way 6 T-087 new -
on_the_way 2 T-087 same - --past-limit --because "the service was down and is up again"
on_the_way 2 T-087 new -
on_the_way 2 T-087 new -
red_gates "another test fails"
on_the_way 2 T-087 new -
red_gates "the pickup test fails"
for attempt in first second third; do on_the_way 2 T-087 new -; done
round "a different end between starts the row again" 6 \
  "STOPPED — T-087 ended the same way in 3 runs in a row, each after a change of the work; "\
"nothing ran." T-087 new -
says "and the stop is the loop's again" \
  "   The loop goes on: the changes between those runs did not move it" "$WORK/run.log"
never_says "the first time after another end is no question" "the user" "$WORK/run.log"
# Green tests end the row: tests red before them and after them are no circle.
green_gates
export E2E_XML
for line in 3 40 70; do
  E2E_XML="$(xml shows42=failed starts)"
  on_the_way 7 T-089 new -
  E2E_XML=""
  on_the_way 3 T-089 new "$line"
done
unset E2E_XML
# Nor are gates red with green ones between.
red_gates "the pickup test fails"
on_the_way 2 T-098 new -
green_gates
on_the_way 3 T-098 new 3
red_gates "the pickup test fails"
on_the_way 2 T-098 new -
green_gates
on_the_way 3 T-098 new 40
red_gates "the pickup test fails"
on_the_way 2 T-098 new -
round "gates red with green ones between stop nothing" 2 "GATES RED" T-098 new -
on_the_way 2 T-070 new -
on_the_way 2 T-070 same -
on_the_way 2 T-070 same -
round "on the same work it is a retry that does not mend it" 6 \
  "STOPPED — T-070 ended the same way in 3 runs in a row; nothing ran." T-070 same -
says "and the loop's to find the cause of" "   The loop goes on: a retry does not mend it" \
  "$WORK/run.log"
never_says "a retry is no question" "the user" "$WORK/run.log"
round "the loop's reason passes that stop" 2 "GATES RED" \
  T-070 same - --past-limit --because "the simulator is booted again"
# A pass of the stop on the same work is no such pass, and that stop stays in force while
# the runs end the same way: the same end through changes after it is the first time that
# the work changed, and the loop's.
on_the_way 6 T-070 new -
on_the_way 2 T-070 same - --past-limit --because "the simulator is erased and booted again"
on_the_way 2 T-070 new - --past-limit --because "the test waits for the screen now"
round "after passes on the same work the same end through changes is the loop's the first time" \
  6 "STOPPED — T-070 ended the same way in 3 runs in a row, each after a change of the work; "\
"nothing ran." T-070 new -
never_says "a retry passed before makes it no question" "the user" "$WORK/run.log"

# part: qaloop
round_project
# A case of /qa in a circle. review.sh reads the /qa records of the task too, and counts as
# pr-post.sh qa does: a case the newest /qa failed that has failed on three works, each
# after a fix, stops the task. The first time the stop is the loop's: one case names
# several things the user sees, and three failures may be three defects, each fixed. The
# loop passes it with its reason, and the count starts again: three more works on which
# the case fails after that need a fresh diagnosis.
failing() { printf '{"failures": [{"case": "%s"}], "work": "%s"}' "$1" "$2"; }
qa_record T-074 w1 "$(failing TC-001 w1)"
qa_record T-074 w2 "$(failing TC-001 w2)"
round "a case that failed in two /qa after a fix does not stop the task" 0 "CLEAN" T-074 new -
qa_record T-074 w3 "$(failing TC-001 w3)"
runs_before="$(ls .review/runs | wc -l)"
round "a case that failed in three /qa, each on other work, stops it" 6 \
  "STOPPED — a case of /qa failed on three works of T-074, each after a fix; nothing ran." \
  T-074 new -
says "the stop says in which /qa the case failed" \
  "   TC-001 failed in 3 /qa of this task, each on other work: 0-qa-T-074-w1, "\
"0-qa-T-074-w2, 0-qa-T-074-w3" \
  "$WORK/run.log"
says "and where what the case expects is written" \
  "   what it expects: qa/test-cases.md:5; what /qa saw each time: the report.md of each" \
  "$WORK/run.log"
says "the first time the stop is the loop's" \
  "   The loop goes on: read in those reports what /qa saw each time, and what each fix changed" \
  "$WORK/run.log"
says "it says how the loop passes it" \
  "run again with --past-limit --because \"<each cause, and its fix>\"" "$WORK/run.log"
says "and what it does where a cause came back" \
  "Where a cause came back after its fix: Give the records of those runs" "$WORK/run.log"
never_says "nothing of it is the user's" "For the user" "$WORK/run.log"
if [ "$(ls .review/runs | wc -l)" -eq "$runs_before" ]; then
  echo "ok    the stop of a case leaves no run behind"
else
  echo "FAIL  the stop of a case left a run directory behind"
  FAILURES=$((FAILURES + 1))
fi
round "--past-limit alone does not pass the stop of a case" 1 "needs --because" \
  T-074 same - --past-limit
round "the loop's reason passes it" 0 "CLEAN" \
  T-074 same - --past-limit --because "dark frames, then a slow change: each fixed"
tests_record "and the run records which stop it passed, for which case, and why" \
  '.stop == "case" and .past_limit_kind == "loop"
   and .cases == ["TC-001"] and .because == "dark frames, then a slow change: each fixed"'
round "and the reviews run again" 0 "CLEAN" T-074 new -
qa_record T-074 w3-again "$(failing TC-001 w3)"
qa_record T-074 w4 "$(failing TC-001 w4)"
qa_record T-074 w5 "$(failing TC-001 w5)"
round "two more works on which it fails after that, and a work of before, do not stop the task" \
  0 "CLEAN" T-074 new -
qa_record T-074 w6 "$(failing TC-001 w6)"
round "three more do, and the task stops again" 6 \
  "NOT CONVERGING — the fixes of T-074 do not close a case of /qa; nothing ran." T-074 new -
says "it counts the works since the stop was passed" \
  "   TC-001 failed in 3 /qa of this task, each on other work: 0-qa-T-074-w4, "\
"0-qa-T-074-w5, 0-qa-T-074-w6" \
  "$WORK/run.log"
says "it names the loop's reason, which did not hold" \
  "passed this stop, with the loop's reason: dark frames, then a slow change: each fixed" \
  "$WORK/run.log"
says "another way is the loop's to find" \
  "   The loop goes on: TC-001 failed again after each of 2 fixes since that run. Give the records" \
  "$WORK/run.log"
never_says "which is no question" "For the user" "$WORK/run.log"
round "with no reason it is not passed" 1 "needs --because" T-074 same - --past-limit
round "another way passes it" 0 "CLEAN" \
  T-074 same - --past-limit --because "the frame is drawn by the system now"
tests_record "and the run records which stop it passed" \
  '.stop == "case" and .past_limit_kind == "stuck"'
qa_record T-074 w7 "$(failing TC-001 w7)"
round "one more work on which it fails does not stop the task again" 0 "CLEAN" T-074 new -
qa_record T-074 w8 '{"failures": [], "work": "w8"}'
round "nor does a /qa that passes it" 0 "CLEAN" T-074 new -

# A pass counts for the cases it was made for: another case that fails on three works
# after it is at its first stop, the loop's. A record that does not say when it was made
# counts while no run passed the stop.
for work in w1 w2 w3; do qa_record T-095 "$work" "$(failing TC-001 "$work")"; done
on_the_way 0 T-095 new - --past-limit --because "each failure had its own cause"
for work in w4 w5 w6; do qa_record T-095 "$work" "$(failing TC-002 "$work")"; done
round "another case that fails on three works after that pass is at its first stop" 6 \
  "STOPPED — a case of /qa failed on three works of T-095, each after a fix; nothing ran." \
  T-095 new -
never_says "which is not the user's" "For the user" "$WORK/run.log"
round "and the loop's reason passes it" 0 "CLEAN" \
  T-095 same - --past-limit --because "each was a defect of its own"
tests_record "and the run records that, and the case" \
  '.stop == "case" and .past_limit_kind == "loop" and .cases == ["TC-002"]'
for work in w1 w2 w3; do
  mkdir -p ".review/runs/0-qa-T-096-$work" && printf \
    '{"task": "T-096", "failures": [{"case": "TC-001"}], "work": "%s"}' "$work" \
    >".review/runs/0-qa-T-096-$work/qa.json" || fail_setup "a /qa record with no time"
done
round "three /qa that do not say when they were made stop the task all the same" 6 \
  "STOPPED — a case of /qa failed on three works of T-096" T-096 new -

# A case whose defect another task takes — its case names that task — is that task's: it
# fails here as often as /qa runs, and counts in no circle.
cp qa/test-cases.md "$WORK/test-cases.kept" && cp TASK_TRACKER.md "$WORK/tracker.kept" 2>/dev/null
printf '# Task tracker\n\n### T-190: Later\n' >TASK_TRACKER.md
sed 's/it shows 42\./it shows 42. — task: T-190/' "$WORK/test-cases.kept" >qa/test-cases.md
grep -q -- '— task: T-190' qa/test-cases.md || fail_setup "a case named for another task"
for work in w1 w2 w3; do qa_record T-097 "$work" "$(failing TC-001 "$work")"; done
round "a case another task takes, failing on three works, stops nothing" 0 "CLEAN" T-097 new -
cp "$WORK/test-cases.kept" qa/test-cases.md
if [ -f "$WORK/tracker.kept" ]; then cp "$WORK/tracker.kept" TASK_TRACKER.md
else rm -f TASK_TRACKER.md; fi
round "with the case its own again the three works stop the task" 6 \
  "STOPPED — a case of /qa failed on three works of T-097" T-097 same -

qa_record T-075 a "$(failing TC-001 w1)"
qa_record T-075 b "$(failing TC-002 w2)"
qa_record T-075 c "$(failing TC-001 w3)"
qa_record T-075 d "$(failing TC-002 w4)"
round "two cases that failed in turn, twice each, do not stop the task" 0 "CLEAN" T-075 new -
qa_record T-075 e "$(failing TC-001 w5)"
round "two cases that fail in turn are read too" 6 \
  "   TC-001 failed in 3 /qa of this task, each on other work: 0-qa-T-075-a, 0-qa-T-075-c, "\
"0-qa-T-075-e" \
  T-075 new -

# No fix lies between two /qa of the same work, and a record that does not say which work
# it checked is not known to be of other work: neither makes a circle.
for name in first second third; do qa_record T-076 "$name" "$(failing TC-001 w1)"; done
round "a case that failed in three /qa of unchanged work is no circle" 0 "CLEAN" T-076 new -
for name in first second third; do
  qa_record T-077 "$name" '{"failures": [{"case": "TC-001"}]}'
done
round "three /qa that do not say which work they checked stop no review" 0 "CLEAN" T-077 new -

# The decision to go on is taken at one stop. A finding in a circle is read first; the
# pass of it is none of the case, which the next run reads.
on_the_way 3 T-078 new 10
on_the_way 3 T-078 new 10
on_the_way 3 T-078 new 10
for work in w1 w2 w3; do qa_record T-078 "$work" "$(failing TC-002 "$work")"; done
round "a finding in a circle is read before a case in a circle" 6 \
  "CHECK REPEATS — nearby findings in three reviews of T-078" T-078 same -
on_the_way 0 T-078 same - --past-limit --because "another way"
round "the pass of another stop does not pass the stop of a case" 6 \
  "STOPPED — a case of /qa failed on three works of T-078" T-078 same -

# A /qa record that does not hold, or cannot be read, is never read as no failure.
qa_record T-079 w1 "$(failing TC-001 w1)"
qa_record T-079 items \
  "{\"counts\": {\"pass\": 3}, \"failures\": [], \"items\": [$two_passes]}"
runs_before="$(ls .review/runs | wc -l)"
round "a /qa record that does not hold stops the run and says so" 1 \
  "its items do not hold; the line before this one says what" T-079 new -
says "the line before says what does not hold" \
  ".review/runs/0-qa-T-079-items/qa.json: 2 item(s) say pass and counts.pass is 3" "$WORK/run.log"
says "and that nothing ran" "nothing ran" "$WORK/run.log"
if [ "$(ls .review/runs | wc -l)" -eq "$runs_before" ]; then
  echo "ok    a /qa record that does not hold leaves no run behind"
else
  echo "FAIL  a /qa record that does not hold left a run directory behind"
  FAILURES=$((FAILURES + 1))
fi
printf '{' >.review/runs/0-qa-T-079-items/qa.json
round "a /qa record that is no JSON stops the run too" 1 \
  "the /qa records of T-079 could not be read" T-079 new -
says "the line before names the record and says what to do with it" \
  "   .review/runs/0-qa-T-079-items/qa.json is not readable — the /qa records of a task are "\
"read from these files: repair it or remove that folder" "$WORK/run.log"
printf '{' >.review/runs/0-qa-T-079-items/qa.json.other
mkdir -p .review/runs/0-qa-other-task
mv .review/runs/0-qa-T-079-items/qa.json.other .review/runs/0-qa-other-task/qa.json
rm .review/runs/0-qa-T-079-items/qa.json
round "a record that cannot be read may be another task's: the line says which file it is" 1 \
  "   .review/runs/0-qa-other-task/qa.json is not readable — the /qa records of a task are " \
  T-079 new -
rm -r .review/runs/0-qa-other-task
rm -r .review/runs/0-qa-T-079-items
round "with the record gone the review runs" 0 "CLEAN" T-079 new -

# part: landed
round_project
# Runs of a task that landed are not read as the runs of a new task under the same id. The
# tree records that a landing committed with its review: a commit that carries the trailer
# Task-Id and names the review — Review-Run, which land.sh writes below the pull request
# levels, or Review-Runs, on the squash of a pull request. The runs and the /qa records of
# an id are read from the newest such commit on. `landed <task>` makes that commit, as
# land.sh writes it, of the tree as it is committed; with `no-review` it names no review,
# as a commit of land.sh on the branch of a pull request. A commit records its time in
# whole seconds, so the second it was made in is let pass.
landed() {
  local trailers="Task-Id: $1
Gates: test=pass"
  [ "${2:-}" = no-review ] || trailers="$trailers
Review-Run: $(basename "$(newest_run)") (local)"
  git update-ref HEAD \
    "$(git commit-tree -p HEAD -m "$1: Pickup" -m "$trailers" 'HEAD^{tree}')" \
    || fail_setup "the landing of $1"
  sleep 1
}
limit_is 2
on_the_way 0 T-094 new -
on_the_way 0 T-094 new -
on_the_way 6 T-094 new -
landed T-094
round "a task that takes the id of one that landed has its own count of reviews" 0 "CLEAN" \
  T-094 new -
run_records "its first review is the first of its count" '.count == 1 and .epoch == 0'
on_the_way 0 T-094 new -
round "and its own limit" 6 \
  "LIMIT OF REVIEWS — T-094 has had 2 reviews since the count started, 4 runs in all" T-094 new -
limit_is 100
on_the_way 3 T-091 new 10
on_the_way 3 T-091 new 10
landed T-091
round "a finding where the task that landed had one is the first of the new task" 3 \
  "accepted (>= major): 1" T-091 new 10
never_says "it did not come back: what was fixed before the landing was another task" \
  "again after a change" "$WORK/run.log"
round "the same finding after a fix of the new task came back once" 3 \
  "   a third time in a row the next run stops" \
  T-091 new 10
failed_qa_work() {
  local record
  record=$(jq -nc --arg work "$2" '{failures:[{case:"TC-001"}],work:$work}') ||
    fail_setup "prepare a QA failure"
  qa_record T-092 "$1" "$record"
}
for work in w1 w2 w3; do failed_qa_work "$work" "$work"; done
on_the_way 6 T-092 new -
landed T-092
failed_qa_work new n1
round "a case that failed in the /qa of a task that landed has failed once in the new task" \
  0 "CLEAN" T-092 new -
qa_says "the print after /qa counts the /qa of the new task alone" 0 "   TC-001 failed" \
  .review/runs/0-qa-T-092-new
never_says "so the case failed once" "it failed in" "$WORK/post.log"
never_says "and that is no question" "the user" "$WORK/post.log"
# What does not record that a landing committed with its review: a commit that names no
# review, and the landing of a task whose id only begins with this one.
limit_is 2
on_the_way 0 T-093 new -
on_the_way 0 T-093 new -
landed T-093 no-review
round "a commit that names no review, as land.sh makes on a pull request, ends no task" 6 \
  "LIMIT OF REVIEWS — T-093 has had 2 reviews since the count started, 4 runs in all" T-093 new -
landed T-0931
round "nor does the landing of a task whose id begins with this one" 6 \
  "LIMIT OF REVIEWS — T-093 has had 2 reviews since the count started, 4 runs in all" T-093 new -
rm src/pickup.kt src/fix.kt
cp "$WORK/land.conf.before-rounds" .review/land.conf

# Last in this repository, since it commits: the harness as a link to a file in
# the reviewed tree.
new_task T-013
mkdir -p scripts
cp .review/e2e.sh scripts/e2e.sh
rm .review/e2e.sh
ln -s ../scripts/e2e.sh .review/e2e.sh
git add scripts/e2e.sh .review/e2e.sh \
  && git commit -q -m "the harness behind a link" -- scripts/e2e.sh .review/e2e.sh \
  || fail_setup "link commit"
e2e_review "a run through a harness committed as a link goes on" 0 "CLEAN — autotests green" \
  .review/T-013.json
e2e_land "a harness committed as a link lands" 0 "For the user to commit" .review/T-013.json \
  "$last_run"

# ---------------------------------------------------------------------------

# suite: publish
cp "$WORK/gates.green" "$WORK/gates.before-rounds" || fail_setup "green gates"
# Publishing. Each project has a bare repository as its remote; gh is a stand-in
# that logs its calls to calls, keeps the pull requests as JSON in prs.json, the
# statuses posted in statuses.json and every comment and review in comments.json,
# and answers as the files next to them say. It answers with the fields --json asks
# for, and acts only on the repository --repo names, as real gh does with the flag,
# or gh api its path. A gh api whose path matches the pattern in api-fails does not
# reach GitHub: it prints gh's line for that and exits 1. So does one that only reads and
# whose path matches the pattern in api-read-fails, where a post would still arrive. With
# checks-fail neither gh pr checks nor a gh pr view that asks for statusCheckRollup
# reaches it; with `pr checks` in that file, gh pr checks alone does not. The line
# `unread` of the file checks is one gh pr checks that does not reach it. With offline no
# call reaches it.
# ---------------------------------------------------------------------------

# A PATH with no <tool> on it, whatever this machine has installed: path_without <tool>. A
# folder that holds the tool is copied without it, and a folder that is on PATH twice once.
path_without() {
  local tool="$1" directory copy found path=""
  while IFS= read -r directory; do
    if [ -e "$directory/$tool" ]; then
      copy="$WORK/no-$tool/$(printf '%s' "$directory" | tr '/' '_')"
      if [ ! -d "$copy" ]; then
        mkdir -p "$copy" || fail_setup "no-$tool folder"
        for found in "$directory"/*; do
          [ "$(basename "$found")" = "$tool" ] || ln -s "$found" "$copy/" || \
            fail_setup "no-$tool link"
        done
      fi
      directory="$copy"
    fi
    path="$path${path:+:}$directory"
  done < <(printf '%s' "$PATH" | tr ':' '\n')
  printf '%s' "$path"
}

mkdir -p "$WORK/gh-bin"
cp "$LIB_DIR/../../../tools/stand-ins/gh" "$WORK/gh-bin/gh" || fail_setup "stand-ins/gh"
chmod +x "$WORK/gh-bin/gh"
# The stand-in of curl, which a script asks only after git or gh failed, to tell a host
# that gives no answer from one that refuses: it logs its calls to curl-calls and exits 0,
# an answer of the host, or 7, no connection, while the file offline is there.
mkdir -p "$WORK/curl-bin" || fail_setup "curl-bin"
cat >"$WORK/curl-bin/curl" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >>"$GH_STATE/curl-calls"
[ ! -e "$GH_STATE/offline" ] || exit 7
exit 0
EOF
chmod +x "$WORK/curl-bin/curl" || fail_setup "curl"
export PATH="$WORK/curl-bin:$WORK/gh-bin:$PATH" GH_STATE GH_REMOTE

published_projects=0
edits=0
published_project() {
  local remote_name="$1"
  published_projects=$((published_projects + 1))
  repository="$WORK/published-$published_projects"
  GH_REMOTE="$repository.git"
  GH_STATE="$repository.gh"
  mkdir -p "$GH_STATE" "$repository/.review" "$repository/src" || fail_setup "published folders"
  printf 'passed\n' >"$GH_STATE/checks"
  printf '[]' >"$GH_STATE/prs.json"
  # Freeze only the initial commit and its bare remote. Every case gets independent
  # object stores, refs, logs, project files and its own remote URL.
  local seed="$WORK/seed-$remote_name"
  if [ -d "$seed" ]; then
    cp -R "$seed/project/." "$repository" && cp -R "$seed/bare" "$GH_REMOTE" &&
      cd "$repository" && git remote set-url "$remote_name" "$GH_REMOTE" ||
      fail_setup "restore published project"
  else
    git init -q --bare -b main "$GH_REMOTE" || fail_setup "bare remote"
    cd "$repository" || fail_setup "cd published"
    git init -q -b main || fail_setup "published git init"
    git config user.email selftest@example.com && git config user.name selftest \
      || fail_setup "published git config"
    printf 'fun answer() = 0\n' >src/answer.kt
    cp "$WORK/e2e.green" .review/e2e.sh
    git add src/answer.kt .review/e2e.sh && git commit -q -m start \
      || fail_setup "published first commit"
    git remote add "$remote_name" "$GH_REMOTE" && git push -q "$remote_name" main \
      || fail_setup "published first push"
    mkdir "$seed" && cp -R "$repository" "$seed/project" && cp -R "$GH_REMOTE" "$seed/bare" ||
      fail_setup "save published project"
  fi
  cp "$WORK/gates.green" .review/gates.sh
  printf '# Review Policy\n' >.review/review-policy.md
  task_with_id T-001
}

task_with_id() {
  local record
  printf '{"id": "%s", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"], '\
'"exit_criteria": []}' \
    "$1" >.review/task.json
  # /qa's record of the task, without which no landing of it goes through.
  record=".review/runs/0-qa-$(printf '%s' "$1" | tr -c 'A-Za-z0-9._-' _)"
  mkdir -p "$record" && jq -n --arg id "$1" '{task: $id, failures: []}' >"$record/qa.json"
}

set_level() {
  local level="$1"; shift
  printf 'THRESHOLD=major\nASK_AFTER_RUNS=100\nCHECKS_WAIT=0\nLANDING=%s\n' "$level" \
    >.review/land.conf
  [ $# -eq 0 ] || printf '%s\n' "$@" >>.review/land.conf
}

reviewed_change() {
  local runs_before
  edits=$((edits + 1))
  printf 'fun answer() = %s\n' "$edits" >src/answer.kt
  printf '{"findings":[]}' >"$WORK/reviewer.json"
  printf '{"verdicts":[]}' >"$WORK/maintainer.json"
  runs_before="$(ls .review/runs 2>/dev/null)"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/task.json >"$WORK/run.log" 2>&1
  run="$(run_made "$runs_before")"
}

land_run() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  "$LIB_DIR/land.sh" --task-file .review/task.json --run "$run" "$@" >"$WORK/land.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/land.log"
}

# At push and below the work is reviewed, then landed. At pr and merge the order is
# the other way round (land.sh, publish.sh): the
# work, land.sh — which commits, pushes and opens the pull request — autotests.sh and
# review.sh on the pull request, /qa, then publish.sh --check or --merge.
land_change() {
  local name="$1" expected_exit="$2" expected_line="$3" level="$4"; shift 4
  set_level "$level" "$@"
  case "$level" in
    pr | merge) pr_work; pr_land "$name" "$expected_exit" "$expected_line" ;;
    *) reviewed_change; land_run "$name" "$expected_exit" "$expected_line" ;;
  esac
}

pr_work() {
  edits=$((edits + 1))
  printf 'fun answer() = %s\n' "$edits" >src/answer.kt
}

pr_land() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  "$LIB_DIR/land.sh" --task-file .review/task.json "$@" >"$WORK/land.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/land.log"
}

# The record of the newest landing of the project, and what it holds: landing_records
# <name> <jq filter>.
newest_landing() {
  local record
  for record in .review/runs/land-*/landing.json; do
    [ -f "$record" ] || continue
    jq -c --arg record "$record" '{time: (.time // 0), record: $record}' "$record"
  done | jq -sr 'sort_by(.time) | last | .record'
}
landing_records() {
  local record
  record="$(newest_landing)"
  if jq -e "$2" "$record" >/dev/null 2>&1; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$2» does not hold in $record — it follows"
    sed 's/^/      /' "$record"
    FAILURES=$((FAILURES + 1))
  fi
}

# The autotests and the review on the pull request, with the reviewer's and the maintainer's
# answers given, or none; the run it made is $run.
pr_review() {
  local name="$1" expected_exit="$2" expected_line="$3" runs_before
  local reviewer_answer="${4:-}" maintainer_answer="${5:-}"
  [ -n "$reviewer_answer" ] || reviewer_answer='{"findings":[]}'
  [ -n "$maintainer_answer" ] || maintainer_answer='{"verdicts":[]}'
  printf '%s' "$reviewer_answer" >"$WORK/reviewer.json"
  printf '%s' "$maintainer_answer" >"$WORK/maintainer.json"
  runs_before="$(ls .review/runs 2>/dev/null)"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/task.json >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
  run="$(run_made "$runs_before")"
}

# /qa on the pull request: its record, of the work as it is and since the merge base of
# the newest run, and its report, posted with pr-post.sh qa. qa_recorded [<failures>]
# [<since>] [<unproven>] [<more>] writes the two into $qa_folder, <more> being a JSON
# object merged into the record; qa_checked posts the report too.
qa_runs=0
qa_recorded() {
  local more="${4:-}"
  [ -n "$more" ] || more='{}'
  qa_runs=$((qa_runs + 1))
  qa_folder=".review/runs/qa-$qa_runs"
  mkdir -p "$qa_folder"
  jq -n --arg task "$(jq -r .id .review/task.json)" --arg head "$(git rev-parse HEAD)" \
    --arg work "$(. "$LIB_DIR/common.sh" && tree_fingerprint)" \
    --arg since "${2:-$(jq -r '.merge_base' "$run/meta.json")}" --argjson failures "${1:-[]}" \
    --argjson more "$more" \
    '{task: $task, time: now, head: $head, work: $work, since: $since, extent: "full",
      reason: "the first /qa of the pull request",
      counts: {pass: 3, fail: ($failures | length), unproven: '"${3:-0}"', not_checked: 0},
      failures: $failures} + $more' >"$qa_folder/qa.json"
  printf '# /qa\n\nEvery case it can reach passed.\n' >"$qa_folder/report.md"
}
qa_checked() {
  qa_recorded "$@"
  step "/qa posts its report" "$WORK/qa.log" "$LIB_DIR/pr-post.sh" qa "$qa_folder"
}

# A step a case needs on its way, which must succeed; a failure is printed and counted.
step() {
  local name="$1" log="$2"
  shift 2
  "$@" >"$log" 2>&1 && return 0
  echo "FAIL  $name: '$*' failed — log follows"
  sed 's/^/      /' "$log"
  FAILURES=$((FAILURES + 1))
  return 1
}

# The task through its pull request up to the merge: the work, the landing, a clean
# review and /qa.
reviewed_pull_request() {
  local level="$1"; shift
  set_level "$level" "$@"
  pr_work
  step "the landing of the work" "$WORK/land.log" \
    "$LIB_DIR/land.sh" --task-file .review/task.json || return 1
  pr_review_quietly && qa_checked
}

pr_review_quietly() {
  local runs_before
  printf '{"findings":[]}' >"$WORK/reviewer.json"
  printf '{"verdicts":[]}' >"$WORK/maintainer.json"
  runs_before="$(ls .review/runs 2>/dev/null)"
  step "the review of the pull request" "$WORK/run.log" env \
    REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/task.json
  local reviewed=$?
  run="$(run_made "$runs_before")"
  return "$reviewed"
}

merged_change() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  reviewed_pull_request merge "$@"
  publish "$name" "$expected_exit" "$expected_line" --merge
}

publish() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  "$LIB_DIR/publish.sh" --task-file .review/task.json "$@" >"$WORK/publish.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/publish.log"
}

pr_post() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  "$LIB_DIR/pr-post.sh" "$@" >"$WORK/post.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/post.log"
}

landing_ran() { ls -d .review/runs/land-* >/dev/null 2>&1; }
on_branch() { [ "$(git branch --show-current)" = "$1" ]; }
remote_has() { git -C "$GH_REMOTE" show-ref --verify --quiet "refs/heads/$1"; }
local_has() { git show-ref --verify --quiet "refs/heads/$1"; }
tip_of() { git rev-parse "refs/heads/$1"; }
remote_is() { [ "$(git -C "$GH_REMOTE" rev-parse "refs/heads/$1")" = "$2" ]; }
remote_log_has() { git -C "$GH_REMOTE" log "refs/heads/$1" --format=%B \
  | grep -F -- "$2" >/dev/null; }
remote_file_has() { git -C "$GH_REMOTE" show "refs/heads/$1:$2" | grep -F -- "$3" >/dev/null; }
gh_called() { grep -qF -- "$1" "$GH_STATE/calls" 2>/dev/null; }
gh_count_is() { [ "$(grep -cF -- "$1" "$GH_STATE/calls" 2>/dev/null)" -eq "$2" ]; }
gh_call_without_repository() {
  grep -E '^pr ' "$GH_STATE/calls" | grep -vF -- --repo >/dev/null ||
    grep -E '^api ' "$GH_STATE/calls" | grep -vE '^api repos/[^/ ]+/[^/ ]+/' >/dev/null
}
printed() { grep -qF -- "$1" "$WORK/land.log" "$WORK/publish.log" 2>/dev/null; }
# The newest status of a context at HEAD, as the stand-in of gh keeps them.
status_is() {
  [ "$(jq -r --arg sha "$(git rev-parse HEAD)" --arg context "$1" \
    '[.[] | select(.sha == $sha and .context == $context)] | last | .state // "none"' \
    "$GH_STATE/statuses.json")" = "$2" ]
}
# Whether the newest status of a context at HEAD says a text.
status_says() {
  jq_true --arg sha "$(git rev-parse HEAD)" --arg context "$1" --arg text "$2" \
    '[.[] | select(.sha == $sha and .context == $context)] | last | .description
     | contains($text)' "$GH_STATE/statuses.json"
}
posted() { jq_true --arg text "$1" 'any(.[]; .body | contains($text))' \
  "$GH_STATE/comments.json" >/dev/null; }
posted_count_is() {
  [ "$(jq --arg text "$1" '[.[] | select(.body | contains($text))] | length' \
    "$GH_STATE/comments.json")" -eq "$2" ]
}

# What a person does on the pull request, which the loop only reads.
on_pull_request() {
  local updated
  updated="$(jq --argjson number "$1" "map(if .number == \$number then $2 else . end)" \
    "$GH_STATE/prs.json")" \
    && printf '%s' "$updated" >"$GH_STATE/prs.json"
}
merged_by_a_person() {
  gh pr merge "$1" --repo "x/$(basename "$GH_REMOTE" .git)" --squash --subject "by a person" \
    --body "$(jq -r --arg url "$1" '.[] | select(.url == $url) | .body' "$GH_STATE/prs.json")" \
    --delete-branch
}
a_person_comments() {
  local updated
  updated="$(jq --arg body "$1" '. + [{id: (1000 + length), node_id: "IC_\(1000 + length)",
    kind: "issue", pr: 1, body: $body}]' "$GH_STATE/comments.json")" \
    && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
a_person_comments_on_line() {
  local updated
  updated="$(jq --arg path "$1" --argjson line "$2" --arg body "$3" '
    . + [{id: (1000 + length), node_id: "PRRC_\(1000 + length)", kind: "line", pr: 1,
          path: $path, line: $line, body: $body}]' "$GH_STATE/comments.json")" \
    && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
a_person_reviews_with() {
  local updated
  updated="$(jq --arg body "$1" '. + [{id: (1000 + length), node_id: "PRR_\(1000 + length)",
    kind: "review", pr: 1, user: {login: "reviewer", type: "User"}, state: "COMMENTED",
    body: $body}]' "$GH_STATE/comments.json")" \
    && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
# A person's answer inside the thread of the comment <id>, on its line.
a_person_answers_in_thread() {
  local updated
  updated="$(jq --argjson to "$1" --arg body "$2" '
    (.[] | select(.id == $to)) as $root
    | . + [{id: (1000 + length), node_id: "PRRC_\(1000 + length)", kind: "line", pr: 1,
            in_reply_to_id: $to, path: $root.path, line: $root.line, body: $body}]' \
    "$GH_STATE/comments.json")" && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
a_bot_comments() {
  local updated
  updated="$(jq --arg body "$1" '. + [{id: (1000 + length), node_id: "IC_\(1000 + length)",
    kind: "issue", pr: 1, user: {login: "coverage[bot]", type: "Bot"}, body: $body}]' \
    "$GH_STATE/comments.json")" && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
pull_request_exists() {
  local updated
  updated="$(jq --arg head "$1" --arg base "$2" --argjson number "$3" \
    --argjson cross "${4:-false}" \
    '. + [{number: $number, url: "https://example.test/pull/\($number)", state: "OPEN", '\
'headRefName: $head,
           baseRefName: $base, headRefOid: "", reviewDecision: "", isCrossRepository: $cross,
           checks: "failing"}]' "$GH_STATE/prs.json")" \
    && printf '%s' "$updated" >"$GH_STATE/prs.json"
}

# A finding of the reviewer and the maintainer's verdict on it.
pr_finding() {
  jq -nc --arg id "$1" --arg file "$2" --argjson line "$3" --arg quote "$4" \
    '{id: $id, file: $file, line: $line, code_quote: $quote, category: "bug",
      severity: "major", confidence: "confirmed", rule_violated: "REQUIREMENTS.md, Answer",
      evidence: "answer() returns another number than 42"}'
}
pr_verdict() {
  jq -nc --arg id "$1" --arg verdict "$2" --arg rule "$3" \
    '{finding_id: $id, verdict: $verdict, severity: "major", decision_rule: $rule,
      reason: "the number the user sees is not the one asked for"}'
}
on_and_off_the_diff="{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()'),
  $(pr_finding F-002 src/util.kt 1 'fun util() = 1')]}"
accepted_and_rejected="{\"verdicts\": [$(pr_verdict F-001 accept no-rule-fired),
  $(pr_verdict F-002 reject out-of-task-scope)]}"
gates_that_record() {
  cat >.review/gates.sh <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$REVIEW_BASE" >>"$WORK/review-base"
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":"","seconds":3,'\
'"summary":"7 tests"}}' >"\$1"
EOF
  chmod +x .review/gates.sh
  : >"$WORK/review-base"
}
person_id() {
  jq -r '[.[] | select(.body | startswith("Why 42"))][0].id' "$GH_STATE/comments.json"
}
with_items() {
  jq -nc --argjson items "[$1]" '
    {counts: (reduce ("pass", "fail", "unproven", "not_checked", "after_merge", "regression")
                as $verdict
                ({}; .[$verdict] = ([$items[] | select(.verdict == $verdict)] | length))),
     items: $items}'
}
passed_case='{"id": "TC-001", "verdict": "pass"}'
# The loop's line of M5 for what /qa did not check: it restores what failed, and it is told
# where an item goes that can be checked only after the merge.
loop_restores="restore what failed — boot or erase the simulator — and run /qa of the whole "\
"pull request again; an item that can be checked only once the pull request is merged is "\
"recorded by /qa as after_merge, with the check it will make, and does not hold the merge"

# Scenarios starting at an already reviewed PR share preparation, never a working copy.
# Restore at the original path: the review names its task file by absolute path.
ready_pr() { # remote, level, then any additional landing settings
  local remote="$1" key saved used
  key="$(printf '%s\0' "$@" | ( . "$LIB_DIR/common.sh"; sha256_stdin ))" ||
    fail_setup "key the reviewed project"
  saved="$WORK/reviewed-$key"
  shift
  if [ ! -d "$saved" ]; then
    published_project "$remote"
    reviewed_pull_request "$@" || fail_setup "prepare a reviewed pull request"
    mkdir "$saved" && cp -R "$repository" "$GH_STATE" "$GH_REMOTE" "$saved/" &&
      printf '%s\n' "$repository" "$run" "$qa_runs" "$edits" >"$saved/.state" ||
      fail_setup "save a reviewed pull request"
    return
  fi
  cd "$WORK" || fail_setup "leave previous project"
  { read -r repository && read -r run && read -r qa_runs && read -r edits; } <"$saved/.state" ||
    fail_setup "restore the review state"
  GH_STATE="$repository.gh"
  GH_REMOTE="$repository.git"
  qa_folder=".review/runs/qa-$qa_runs"
  used=$(mktemp -d "$WORK/used.XXXXXX") || fail_setup "keep previous project"
  mv "$repository" "$GH_STATE" "$GH_REMOTE" "$used/" &&
    cp -R "$saved"/* "$WORK/" && cd "$repository" || fail_setup "restore a reviewed pull request"
}

# part: push
# ---- push -----------------------------------------------------------------

published_project origin
start="$(git rev-parse main)"
land_change "push on main lands on the branch of the task" 0 "landed T-001 on task/T-001" push
holds "push moves the work onto the branch of the task" on_branch task/T-001
holds "push leaves the local main where it was" [ "$(git rev-parse main)" = "$start" ]
holds "push leaves the remote main where it was" remote_is main "$start"
holds "push puts the commit on the remote branch" remote_is task/T-001 "$(git rev-parse HEAD)"
holds "push sets the upstream of the branch" \
  [ "$(git rev-parse --abbrev-ref '@{upstream}')" = "origin/task/T-001" ]
holds "push never asks gh" not test -e "$GH_STATE/calls"
land_change "a second landing stays on the branch of the task" 0 "landed T-001 on task/T-001" push
holds "a second landing pushes its commit" remote_is task/T-001 "$(git rev-parse HEAD)"

published_project origin
start="$(git rev-parse HEAD)"
set_level push
reviewed_change
land_run "a dry run names the branch it would take" 0 "Branch: task/T-001" --dry-run
holds "the commands of a dry run make that branch first" \
  grep -qF "git switch -c task/T-001" "$WORK/land.log"
holds "a dry run stays on main" on_branch main
holds "a dry run commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]
holds "a dry run pushes nothing" not remote_has task/T-001

printf '#!/usr/bin/env bash\necho %s >"$1"\nexit 1\n' \
  "'{\"test\":{\"status\":\"fail\",\"blocking\":true,\"command\":\"false\",\"output\":\"red\"}}'" \
  >.review/gates.sh
land_run "red gates refuse a landing at push" 3 "gates are red at landing time"
holds "a refused landing stays on main" on_branch main
holds "a refused landing creates no branch" not local_has task/T-001
holds "a refused landing keeps the change uncommitted" test -n "$(git status --porcelain src)"
cp "$WORK/gates.green" .review/gates.sh

published_project origin
set_level push
reviewed_change
cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
printf 'changed by a gate\n' >>src/answer.kt
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
EOF
land_run "gates that change the tree refuse a landing at push" 3 \
  "the tree changed while the gates ran"
holds "that refusal creates no branch" not local_has task/T-001
holds "that refusal stays on main" on_branch main

published_project origin
set_level push
reviewed_change
cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
mkdir -p qa && printf -- '- **TC-001 Answer.** — e2e: `AnswerE2E.never`\n' >>qa/test-cases.md
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
EOF
land_run "gates that mark a case refuse a landing at push" 3 \
  "was not checked against: TC-001 AnswerE2E.never"
holds "a mark refused after the gates creates no branch" not local_has task/T-001

published_project origin
set_level push
reviewed_change
printf '#!/usr/bin/env bash\nexit 1\n' >.git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
land_run "a commit that fails on the new branch fails" 1 "commit failed"
holds "the failed commit leaves the new branch current" on_branch task/T-001
rm .git/hooks/pre-commit
land_run "the same run lands on the branch it moved to: the fingerprint has no branch name in it" \
  0 "landed T-001 on task/T-001"

published_project origin
set_level push
printf 'fun question() = 6 * 7\n' >src/new.kt
reviewed_change
printf '#!/usr/bin/env bash\nexit 1\n' >.git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
land_run "a commit with a new file fails and leaves it staged" 1 "commit failed"
rm .git/hooks/pre-commit
land_run "the same run lands after that: a staged file is not a changed tree" 0 \
  "landed T-001 on task/T-001"

# ---- branches --------------------------------------------------------------

published_project origin
git branch task/T-001
land_change "an existing branch of the task that is not current refuses" 3 \
  "task/T-001 exists and is not the current branch" push
holds "that refusal comes before the gates" not test -e "$run/gates.land.json"
holds "that refusal stays on main" on_branch main
git switch -q -c feature
land_change "that branch refuses from any other branch too" 3 \
  "task/T-001 exists and is not the current branch" push

published_project origin
git push -q origin main:refs/heads/task/T-001
start="$(git rev-parse HEAD)"
land_change "the branch of the task on the remote alone refuses" 3 \
  "task/T-001 exists on origin" push
holds "that refusal comes before the gates" not test -e "$run/gates.land.json"
holds "that refusal commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]

published_project origin
git branch task
land_change "a branch named task refuses before the commit" 3 "a branch named task exists" push
holds "that refusal comes before the gates" not test -e "$run/gates.land.json"
git branch -q -D task
git push -q origin main:refs/heads/task
land_change "a branch named task on the remote refuses too" 3 "a branch named task exists" push

published_project origin
land_change "a landing that moves the branch on" 0 "landed T-001 on task/T-001" push
landed="$(git rev-parse HEAD)"
moved="$(GIT_AUTHOR_NAME=x GIT_AUTHOR_EMAIL=x@example.com \
  GIT_COMMITTER_NAME=x GIT_COMMITTER_EMAIL=x@example.com \
  git -C "$GH_REMOTE" commit-tree "task/T-001^{tree}" -p task/T-001 -m "someone else")"
git -C "$GH_REMOTE" update-ref refs/heads/task/T-001 "$moved"
land_change "a remote branch that moved refuses before the commit" 3 \
  "task/T-001 on origin has moved past this one" push
says "bringing the two branches together is the user's" \
  "   For the user, only they can: bring the two together" "$WORK/land.log"
holds "that refusal commits nothing" [ "$(git rev-parse HEAD)" = "$landed" ]
publish "a rejected push is an error saying the branch moved" 1 "the remote branch task/T-001 moved"
holds "a push refused for a branch that moved is the user's too, as before the commit" \
  test "$(tail -1 "$WORK/publish.log")" = "   For the user, only they can: bring the two together"
holds "a rejected push forces nothing" remote_is task/T-001 "$moved"
git config remote.origin.push '+refs/heads/*:refs/heads/*'
publish "a + in remote.origin.push does not force it" 1 "the remote branch task/T-001 moved"
holds "that push forces nothing" remote_is task/T-001 "$moved"

published_project origin
start="$(git rev-parse HEAD)"
git config remote.origin.push 'refs/heads/task/T-001:refs/heads/main'
land_change "a mapping in remote.origin.push does not send it elsewhere" 0 \
  "landed T-001 on task/T-001" push
holds "the remote main stays where it was" remote_is main "$start"
holds "the commit goes to the branch of the task" remote_is task/T-001 "$(git rev-parse HEAD)"

published_project origin
cat >.git/hooks/post-commit <<'EOF'
#!/usr/bin/env bash
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
head=refs/heads/task/T-001
git push -q origin HEAD:$head
git -C "$GH_REMOTE" update-ref "$head" \
  "$(git -C "$GH_REMOTE" -c user.name=x -c user.email=x@example.com \
    commit-tree "$head^{tree}" -p "$head" -m "someone else")"
EOF
chmod +x .git/hooks/post-commit
land_change "a branch that moves after the commit reaches land.sh as 4" 4 \
  "the remote branch task/T-001 moved" push
rm .git/hooks/post-commit

published_project origin
start="$(git rev-parse HEAD)"
land_change "an unknown LANDING refuses" 3 \
  "LANDING=sometimes in .review/land.conf is not one of" sometimes
holds "an unknown LANDING commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]
publish "publish.sh refuses an unknown LANDING" 3 "LANDING=sometimes"
for spelling in 'LANDING = merge' 'landing=push' 'export LANDING=push'; do
  printf 'THRESHOLD=major\nASK_AFTER_RUNS=100\n%s\n' "$spelling" >.review/land.conf
  reviewed_change
  land_run "the line '$spelling' refuses, never a silent off" 3 "is not LANDING=<level>"
  publish "publish.sh refuses the line '$spelling'" 3 "is not LANDING=<level>"
done
printf 'THRESHOLD=major\nASK_AFTER_RUNS=100\nLANDING=push\nlanding=merge\n' >.review/land.conf
reviewed_change
land_run "such a line refuses after a good one too" 3 "is not LANDING=<level>"
printf 'THRESHOLD=major\nASK_AFTER_RUNS=100\nLANDING=\n' >.review/land.conf
reviewed_change
land_run "an empty LANDING refuses, never a silent off" 3 \
  "LANDING= in .review/land.conf is not one of"
publish "publish.sh refuses an empty LANDING" 3 "LANDING= in .review/land.conf is not one of"
holds "those lines commit nothing" [ "$(git rev-parse HEAD)" = "$start" ]

published_project origin
land_change "on keeps refusing on main" 3 "landing never touches a protected branch" on
holds "on does not leave main" on_branch main
git switch -q -c feature
land_change "on commits on a branch of its own" 0 "landed T-001 on feature" on
holds "on pushes nothing" not remote_has feature
holds "on creates no branch" not local_has task/T-001

published_project origin
git switch -q -c feature
land_change "a branch that is not protected stays" 0 "landed T-001 on feature" push
holds "that branch is the one pushed" remote_has feature
holds "that branch gets no task branch next to it" not local_has task/T-001

published_project origin
start="$(git rev-parse HEAD)"
git tag main
land_change "a tag named like the branch does not hide a protected branch" 0 \
  "landed T-001 on task/T-001" push
holds "main keeps its commit" [ "$(tip_of main)" = "$start" ]
holds "the remote main keeps its commit" remote_is main "$start"

published_project origin
git switch -q -c Release
land_change "PROTECTED_BRANCHES holds whatever the case of the branch" 0 \
  "landed T-001 on task/T-001" push 'PROTECTED_BRANCHES="release"'

published_project origin
git branch -q master
git switch -q master
land_change "master is protected when the base branch is main" 0 "landed T-001 on task/T-001" push

published_project origin
git switch -q --detach
land_change "a detached HEAD refuses at push" 3 "HEAD is detached" push

for unusable_id in "T 001" "T+001" "T..001" "T/001"; do
  published_project origin
  task_with_id "$unusable_id"
  land_change "a task id of '$unusable_id' refuses" 3 "cannot name a branch" push
  holds "that refusal stays on main" on_branch main
done

published_project origin
git switch -q -c feature
task_with_id "T 001"
land_change "a task id that cannot name a branch refuses on any branch" 3 \
  "cannot name a branch" push
git commit -q --allow-empty -m "made by hand, no trailer"
jq -n '{id: "a\n\nb", title: "x", scope: ["src/*"], exit_criteria: []}' >.review/task.json
publish "a task id of several lines refuses" 3 "cannot name a branch"
holds "that refusal pushes nothing" not remote_has feature

# ---- what a landing may carry ----------------------------------------------

published_project origin
git commit -q --allow-empty -m "hand-made, never reviewed"
start="$(git rev-parse HEAD)"
land_change "a commit no landing made under the task refuses" 3 "commits no landing made" push
holds "that refusal names it" printed "hand-made, never reviewed"
says "pushing or moving such a commit is the user's" \
  "   For the user, only they can: push or move them" "$WORK/land.log"
holds "that refusal comes before the gates" not landing_ran
holds "that refusal stays on main" on_branch main
git push -q origin main
land_change "once a person has pushed it, it is not the landing's" 0 \
  "landed T-001 on task/T-001" push

published_project origin
land_change "a landing on the branch of the task" 0 "landed T-001 on task/T-001" push
git commit -q --allow-empty -m "hand-made on the branch"
land_change "a hand commit under a second landing refuses" 3 "hand-made on the branch" push
git commit -q --allow-empty -m "T-001: another" -m "Task-Id: T-001"
publish "publish.sh refuses it under a HEAD of the task too" 3 "commits no landing made"
says "and says there too that pushing or moving it is the user's" \
  "   For the user, only they can: push or move them" "$WORK/publish.log"
holds "that refusal pushes nothing" not remote_log_has task/T-001 "hand-made on the branch"

published_project origin
git switch -q -c feature
printf 'work in progress\n' >src/wip.kt
git add src/wip.kt && git commit -q -m "WIP do not ship"
git push -q origin feature
land_change "at pr a person merges, and sees it" 0 "pull request: https://example.test/pull/1" pr

# At pr and merge the review and the conditions of the merge are of the whole pull
# request, so a landing takes in the commits made by hand under it: nothing is moved or
# forced, and nobody is asked.
published_project origin
git switch -q -c feature
printf 'work in progress\n' >src/wip.kt
git add src/wip.kt && git commit -q -m "WIP do not ship"
git push -q origin feature
land_change "at merge a landing takes in a hand commit under it" 0 \
  "pull request: https://example.test/pull/1" merge
never_says "nobody is asked to push or move it" "For the user" "$WORK/land.log"

published_project origin
land_change "a landing of the task at merge" 0 "pull request: https://example.test/pull/1" merge
git commit -q --allow-empty -m "an answer, committed by hand"
git push -q origin task/T-001
publish "a commit made by hand on top of the task is not published" 3 \
  "HEAD does not carry the trailer Task-Id: T-001"
says "the loop lands the task again, which takes it in" \
  "   The loop goes on: land the task: at pr and merge land.sh commits on top of a commit made by hand and takes it in; nothing is moved or forced" \
  "$WORK/publish.log"
before="$(git rev-parse HEAD)"
pr_land "a landing with nothing of its own takes in the commit made by hand" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"
holds "its commit carries the task and changes no file" eval \
  '[ "$(git log -1 --format=%B | grep -c "^Task-Id: T-001$")" -eq 1 ] \
   && [ "$(git rev-parse "HEAD^{tree}")" = "$(git rev-parse "$before^{tree}")" ] \
   && [ "$(git rev-parse HEAD~1)" = "$before" ]'
holds "the commit made by hand stays on the remote branch, under it" \
  remote_log_has task/T-001 "an answer, committed by hand"
holds "and the landing is pushed on top" eval \
  '[ "$(git -C "$GH_REMOTE" rev-parse refs/heads/task/T-001)" = "$(git rev-parse HEAD)" ]'
pr_land "with no commit made by hand, nothing to commit is refused as before" 3 \
  "nothing to commit: no work of the task"
printf 'fun answer() = 77\n' >src/answer.kt
git add src/answer.kt && git commit -q -m "work committed by hand"
pr_land "a dry run of such a landing prints the commit it would make" 0 \
  "  none: a commit of HEAD's own tree, on top of the commits made by hand" --dry-run
pr_land "work committed by hand is taken in as work of the task" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"
holds "under a commit that says which changes of the task these are" eval \
  'git log -1 --format=%s | grep -q "^T-001: changes "'
git switch -q -c side
git commit -q --allow-empty -m "made by hand on a side branch"
git switch -q task/T-001
git merge -q --no-ff --no-edit side
publish "a commit made by hand that a merge brings in is not published" 3 \
  "commits no landing made: "
says "and the loop lands the task, which takes it in" \
  "   The loop goes on: land the task: land.sh commits on top of them and takes them in" \
  "$WORK/publish.log"
never_says "nobody is asked to move it" "For the user" "$WORK/publish.log"
pr_land "that landing takes it in" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"

published_project origin
land_change "a landing of the task at pr" 0 "pull request: https://example.test/pull/1" pr
git commit -q --allow-empty -m "an answer, committed by hand"
git push -q origin task/T-001
pr_land "at pr a commit made by hand and pushed is taken in the same way" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"

# Work committed by hand, and the tracker alone in the tree: a landing of work, not of the
# loop's files alone.
published_project origin
set_level merge
git switch -q -c feature
printf 'fun wip() = 1\n' >src/wip.kt
git add src/wip.kt && git commit -q -m "work by hand"
printf '# tracker\n- [x] T-001\n' >TASK_TRACKER.md
pr_land "work committed by hand lands with the loop's files that changed after it" 0 \
  "pull request: https://example.test/pull/1"

# A line of the loop's files committed by hand, pushed, and reverted by hand: the task
# merges with the review and the /qa it had.
ready_pr origin merge
printf 'line\n' >>TASK_TRACKER.md
git add TASK_TRACKER.md && git commit -q -m "a line committed by hand"
git push -q origin task/T-001
git revert --no-edit HEAD >/dev/null
pr_land "a commit made by hand and its revert are taken in" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"
publish "and the task merges with the review and the /qa it had" 0 "merged T-001" --merge

# A record lands only with WITH_RECORDS=yes, and no review looks at one: at merge, where
# nobody looks either, the landing leaves a record that a commit made by hand changed out
# of the branch and in the tree.
ready_pr origin merge
printf '# Plan\nchanged by hand\n' >PLAN.md
git add -f PLAN.md && git commit -q -m "a record committed by hand"
git push -q origin task/T-001
pr_land "a landing takes in a record committed by hand" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"
says "and says that it stays out of the branch" \
  "records a commit made by hand changed stay out of the branch, in the tree — they land only with WITH_RECORDS=yes: PLAN.md" \
  "$WORK/land.log"
holds "the tree keeps the record as it was written" grep -q "changed by hand" PLAN.md
holds "the branch has it as the base branch does" eval \
  '[ -z "$(git diff --name-only "$(git merge-base origin/main HEAD)" HEAD -- PLAN.md)" ]'
publish "and the task merges without it" 0 "merged T-001" --merge
holds "the base branch has no such record" not remote_file_has main PLAN.md "changed by hand"

# A record the base branch has, changed by hand, and work of the landing's own beside it:
# the commits made by hand are taken in first, the record as the base branch has it.
published_project origin
mkdir -p .review/decisions
printf '# Plan\nbase\n' >PLAN.md
printf '{"a":1}\n' >".review/decisions/a b,c.jsonl"
git add -f PLAN.md ".review/decisions/a b,c.jsonl" && git commit -q -m "records on the base" \
  && git push -q origin main
reviewed_pull_request merge
printf '# Plan\nchanged by hand\n' >PLAN.md
printf '{"a":2}\n' >".review/decisions/a b,c.jsonl"
git add -f PLAN.md ".review/decisions/a b,c.jsonl" && git commit -q -m "records by hand"
git push -q origin task/T-001
pr_work
pr_land "a landing with work of its own leaves such records out too" 0 \
  "landed T-001 on task/T-001: "
holds "by a commit of its own under the commit of the work" eval \
  '[ "$(git log -1 --format=%s HEAD~1)" = "T-001: records left in the tree" ]'
holds "the branch has both records as the base branch does" eval \
  'git show HEAD:PLAN.md | grep -q "^base$" \
   && git show "HEAD:.review/decisions/a b,c.jsonl" | grep -qF "{\"a\":1}"'
holds "and the tree keeps them as they were written" eval \
  'grep -q "changed by hand" PLAN.md && grep -qF "{\"a\":2}" ".review/decisions/a b,c.jsonl"'
pr_land "a second landing finds nothing to take in" 3 "nothing to commit: no work of the task"
pr_review_quietly && qa_checked
publish "and the task merges without them" 0 "merged T-001" --merge
holds "the base branch keeps its records" eval \
  '! remote_file_has main PLAN.md "changed by hand" \
   && ! remote_file_has main ".review/decisions/a b,c.jsonl" "\"a\":2"'

published_project origin
reviewed_pull_request merge WITH_RECORDS=yes
printf '# Plan\nchanged by hand\n' >PLAN.md
git add -f PLAN.md && git commit -q -m "a record committed by hand"
pr_land "with WITH_RECORDS=yes a record committed by hand stays in the branch" 0 \
  "landed T-001 on task/T-001: the commits made by hand under it"
never_says "nothing is left out" "stay out of the branch" "$WORK/land.log"
holds "the branch holds the record" eval 'git show HEAD:PLAN.md | grep -q "changed by hand"'

published_project origin
git switch -q -c feature
merged_change "merge from a branch of its own merges" 0 "merged T-001"
holds "that branch is not deleted: it is not the task's" not gh_called "--delete-branch"
holds "that branch stays on the remote" remote_has feature
holds "that branch stays here" local_has feature

# ---- the loop's own files ---------------------------------------------------

project_with_a_plan() {
  published_project origin
  mkdir -p qa .review/decisions
  printf '# Plan\n' >PLAN.md
  printf '# Tracker\n' >TASK_TRACKER.md
  printf '# Cases\n' >qa/test-cases.md
  printf '{"task": "T-000"}\n' >.review/decisions/tasks.jsonl
  git add PLAN.md TASK_TRACKER.md qa/test-cases.md .review/review-policy.md \
    .review/decisions/tasks.jsonl
  git commit -q -m "the plan" && git push -q origin main
}

project_with_a_plan
reviewed_pull_request merge
printf 'T-001 done\n' >>TASK_TRACKER.md
printf 'a new case\n' >>qa/test-cases.md
pr_land "the tracker and the test cases, written after the review, land on its pull request" 0 \
  "landed T-001 on task/T-001"
holds "their commit is the loop's files alone" test "$(git log -1 --format=%s)" = "T-001: records"
publish "the tracker and the test cases, written after the review, do not stale it" 0 \
  "merged T-001" --merge
holds "the tracker reaches main with the task" remote_file_has main TASK_TRACKER.md "T-001 done"
holds "the test cases too" remote_file_has main qa/test-cases.md "a new case"
holds "they do not wait in the tree" test -z "$(git status --porcelain -- TASK_TRACKER.md qa)"

printf '{"task": "T-001"}\n' >>.review/decisions/tasks.jsonl
printf 'T-002: what T-001 hands it\n' >>TASK_TRACKER.md
printf 'the epic, groomed\n' >>PLAN.md
printf 'a rule\n' >>.review/review-policy.md
task_with_id T-002
reviewed_pull_request merge
holds "the reviewer is not shown the plan or the tracker" \
  not grep -qE 'TASK_TRACKER|PLAN' "$run/diff.patch"
publish "what the loop left in the tracker does not refuse the next task" 0 "merged T-002" --merge
holds "what it left reaches main" remote_file_has main TASK_TRACKER.md "T-002: what T-001 hands it"
holds "the plan is the user's to commit" not remote_file_has main PLAN.md "the epic, groomed"
holds "that plan is still in the tree" grep -q "the epic, groomed" PLAN.md
holds "at merge too the decision logs are the user's to commit" \
  not remote_file_has main .review/decisions/tasks.jsonl '"T-001"'
holds "a rule of the policy is the user's to commit" \
  not remote_file_has main .review/review-policy.md "a rule"
holds "that rule is still in the tree" grep -q "a rule" .review/review-policy.md

project_with_a_plan
set_level pr
pr_work
printf 'T-001 done\n' >>TASK_TRACKER.md
printf '{"task": "T-001"}\n' >>.review/decisions/tasks.jsonl
pr_land "at pr the tracker goes on the branch of the task" 0 "landed T-001 on task/T-001"
holds "it is in the pull request" remote_file_has task/T-001 TASK_TRACKER.md "T-001 done"
holds "below merge the decision logs stay out of the commit" \
  not remote_file_has task/T-001 .review/decisions/tasks.jsonl '"T-001"'
merged_by_a_person "https://example.test/pull/1"
git fetch -q origin
holds "so the way back to the base branch stays open" git switch -q main

project_with_a_plan
set_level off
reviewed_change
printf 'T-001 done\n' >>TASK_TRACKER.md
land_run "at off the commit the user gets holds the tracker too" 0 "TASK_TRACKER.md"
holds "it is in the list of files they are given" grep -qx '  TASK_TRACKER.md' "$WORK/land.log"
holds "and nothing was committed" test "$(git log -1 --format=%s)" = "the plan"

project_with_a_plan
set_level on
git switch -q -c work
reviewed_change
printf 'T-001 done\n' >>TASK_TRACKER.md
land_run "at on too" 0 "landed T-001 on work: 2 file(s)"

project_with_a_plan
reviewed_pull_request merge
printf 'more code\n' >>src/answer.kt
publish "work changed after the review and not committed is not merged" 3 \
  "the task's work is not all committed: src/answer.kt" --merge
pr_land "it lands as a commit of its own on the pull request" 0 "landed T-001 on task/T-001"
holds "that commit says it follows the review" \
  test "$(git log -1 --format=%s)" = "T-001: changes after review 1"
publish "a change to the code after the review still stales it" 3 \
  "M1: the tree changed after this review ran" --merge
holds "work the loop has not checked shows the review pending" status_is loop/review pending

# part: requests
# ---- pull requests ---------------------------------------------------------

published_project origin
land_change "pr opens a pull request" 0 "pull request: https://example.test/pull/1" pr
holds "the commit takes no --run at pr" not printed "--run is required"
holds "the pull request goes from the branch of the task to the base branch" \
  gh_called "--base main --head task/T-001"
holds "its title is the task" gh_called "--title T-001: Answer 42 --body-file"
holds "its description is the loop's, ending with the trailers" \
  jq_true '.[0].body | contains("<!-- loop:body -->") and contains("Task-Id: T-001")' \
  "$GH_STATE/prs.json"
holds "it is never a draft" not gh_called "--draft"
holds "its head shows the review pending: the loop has not checked it yet" \
  status_is loop/review pending
holds "and /qa pending" status_is loop/qa pending
publish "a rerun shows the open pull request" 0 "pull request: https://example.test/pull/1"
holds "a rerun opens none" gh_count_is "pr create" 1
land_change "a landing on an open pull request updates it" 0 \
  "pull request: https://example.test/pull/1" pr
holds "that landing opens none" gh_count_is "pr create" 1
holds "that landing pushes its commit" remote_is task/T-001 "$(git rev-parse HEAD)"
holds "pr never merges" not gh_called "pr merge"
touch "$GH_STATE/list-fails"
publish "a failed question about pull requests is an error" 1 "could not say whether"
holds "it never opens a second pull request" gh_count_is "pr create" 1
rm "$GH_STATE/list-fails"

earlier="$(git rev-parse HEAD)"
landings="$(ls -d .review/runs/land-* | wc -l)"
task_with_id T-002
land_change "a next task on the unmerged branch of the earlier one refuses: no stacking" 3 \
  "HEAD carries T-001 which is not on main of origin" pr
holds "that refusal comes before the gates" [ "$(ls -d .review/runs/land-* | wc -l)" = "$landings" ]
holds "it commits nothing on the earlier branch" [ "$(git rev-parse HEAD)" = "$earlier" ]
holds "it opens no pull request of its own" not gh_called "--head task/T-002"

# The numbers of cases and tasks (number.sh; numbers_clash, common.sh): a case or a task that
# two branches add under one number.
case_is() { printf -- '- **%s %s** — manual\n' "$1" "$2" >>qa/test-cases.md; }
number_is() {
  local name="$1" expected="$2"; shift 2
  "$LIB_DIR/number.sh" "$@" >"$WORK/number.log" 2>&1
  check "$name" 0 "$expected" $? "$WORK/number.log"
}
# others_add <branch> <file> <line>: another copy puts a line at the end of a file there.
others_add() {
  local others="$repository-others"
  [ -d "$others" ] || git clone -q "$GH_REMOTE" "$others" || fail_setup "others' clone"
  (cd "$others" && git config user.email other@example.com && git config user.name other \
    && git fetch -q origin && git checkout -q -B "$1" \
         "$(git rev-parse -q --verify "refs/remotes/origin/$1" || echo refs/remotes/origin/main)" \
    && printf '%s\n' "$3" >>"$2" && git add "$2" && git commit -q -m "$1 adds a line" \
    && git push -q origin "$1") >"$WORK/others.log" 2>&1 || fail_setup "others' branch $1"
}
published_project origin
mkdir -p qa
case_is TC-001 "Opening an item. It opens."
printf '### T-001: Answer 42\n\n### T-002: Ask again\n' >TASK_TRACKER.md
git add qa TASK_TRACKER.md && git commit -q -m "cases and tasks" && git push -q origin main \
  || fail_setup "cases and tasks"
number_is "a task has numbers of its own" T-003 task
others_add task/T-009 qa/test-cases.md '- **TC-007 Sorting. By name.** — manual'
git remote set-url origin "$GH_REMOTE.gone"
number_is "a new case needs no remote or shared counter" TC-u case
never_says "a case does not fetch branches" "last fetched" "$WORK/number.log"
git remote set-url origin "$GH_REMOTE"
"$LIB_DIR/number.sh" story >"$WORK/number.log" 2>&1
check "a number is of a case or of a task" 1 "usage: number.sh case | task" $? "$WORK/number.log"
for asked in 1 2 3 4 5; do "$LIB_DIR/number.sh" task >"$WORK/number-$asked.log" 2>&1 & done
wait
holds "five asked at once get five numbers" \
  [ "$(cat "$WORK"/number-[1-5].log | sort -u | grep -c '^T-00[4-8]$')" = 5 ]

"$LIB_DIR/number.sh" task 7 >"$WORK/task-batch" || fail_setup "batch of task numbers"
holds "one batch reserves seven different task numbers" \
  [ "$(sort -u "$WORK/task-batch" | grep -c '^T-[0-9]')" = 7 ]
"$LIB_DIR/number.sh" case 7 >"$WORK/case-batch" || fail_setup "batch of case numbers"
holds "seven cases have seven independent names" \
  [ "$(sort -u "$WORK/case-batch" | grep -cE '^TC-u[0-9a-f]{32}$')" = 7 ]
holds "no empty batch" not "$LIB_DIR/number.sh" task 0

pr_work
case_is TC-007 "Deleting. It is gone."
land_change "a case under a number of another task's branch does not land" 3 \
  "condition 8: TC-007 is taken on task/T-009 («Sorting. By name»)" pr
says "and the way out is said" "number.sh case, or task, prints one that is free" "$WORK/land.log"
sed -i.bak 's/TC-007/TC-013/' qa/test-cases.md && rm qa/test-cases.md.bak
pr_land "under a number of its own it lands" 0 "pull request: https://example.test/pull/1"
others_add task/T-010 qa/test-cases.md '- **TC-013 Later. Taken after.** — manual'
pr_land "the branch that took a number second gives way, not the first" 3 "nothing to commit"
others_add main TASK_TRACKER.md '### T-003: Sort by date'
printf '### T-003: Sort by size\n' >>TASK_TRACKER.md
pr_land "a task under a number main has does not land" 3 \
  "condition 8: T-003 is taken on main («Sort by date»)"
git checkout -q TASK_TRACKER.md
printf '### T-003: Sort by date\n' >>TASK_TRACKER.md
pr_land "the same task in both is one" 0 "pull request: https://example.test/pull/1"
case_is TC-013 "Twice. In one file."
pr_land "a number that stands twice in the work does not land" 3 \
  "condition 8: TC-013 stands twice in this work"
git checkout -q qa/test-cases.md
others_add main qa/test-cases.md '- **TC-013 Main. Took it.** — manual'
publish "a number main took after the landing stops the merge" 3 \
  "TC-013 is taken on main («Main. Took it»)" --check
says "and it is the loop's to mend" \
  "   The loop goes on: what the base branch has keeps its number" "$WORK/publish.log"
git fetch -q origin && git merge -q -s ours -m "main" origin/main >/dev/null 2>&1
sed '/TC-013/d' qa/test-cases.md >"$WORK/cases.md" && cp "$WORK/cases.md" qa/test-cases.md
case_is TC-013 "Deleting. It is gone."
printf -- '- **TC-020 Main. Took it.** — manual\n' >>qa/test-cases.md
pr_land "the case of main keeps its number, and not the other way round" 3 \
  "condition 8: TC-013 of the base branch is TC-020 in this work"
mkdir -p "$WORK/no-repository"
(cd "$WORK/no-repository" && GIT_CEILING_DIRECTORIES="$WORK" "$LIB_DIR/number.sh" case) \
  >"$WORK/number.log" 2>&1
check "outside a repository no number is given" 1 "not a git repository" $? "$WORK/number.log"
holds "and nothing is written" [ ! -e "$WORK/no-repository/loop-numbers" ]

published_project origin
touch "$GH_STATE/create-fails"
land_change "a pull request that cannot be opened ends at 4" 4 "could not open a pull request" pr
holds "the message of 4 at pr says a change of code is landed, then reviewed" \
  printed "the work, then land.sh, which adds a commit, then autotests.sh and review.sh"
rm "$GH_STATE/create-fails"
publish "publish.sh alone opens it" 0 "pull request: https://example.test/pull/1"

published_project origin
cat >.git/hooks/post-commit <<'EOF'
#!/usr/bin/env bash
touch "$GH_STATE/logged-out"
EOF
chmod +x .git/hooks/post-commit
land_change "a refusal of publish.sh after the commit is 4, not a landing that finished" 4 \
  "publishing did not finish" pr
rm .git/hooks/post-commit
publish "publish.sh alone refuses when gh is not logged in" 3 "gh is not logged in"
rm "$GH_STATE/logged-out"
publish "publish.sh alone finishes when gh is back" 0 "pull request: https://example.test/pull/1"

published_project origin
land_change "a pull request a person will merge" 0 "pull request: https://example.test/pull/1" pr
merged_by_a_person https://example.test/pull/1
publish "a rerun after a person merged says so" 0 "already merged: https://example.test/pull/1"
holds "that rerun pushes nothing back" not remote_has task/T-001
holds "that rerun opens none" gh_count_is "pr create" 1

published_project origin
land_change "a pull request a person will close" 0 "pull request: https://example.test/pull/1" merge
holds "at merge the landing does not merge either" not gh_called "pr merge"
on_pull_request 1 '.state = "CLOSED"'
publish "a closed pull request is a no, and stays one" 5 "was closed without a merge"
says "reopening it is the user's" \
  "   For the user, only they can: reopen it, or say that the task ends here" "$WORK/publish.log"
publish "--merge of a closed pull request waits too" 5 "was closed without a merge" --merge
holds "a closed pull request opens no other" gh_count_is "pr create" 1
holds "a closed pull request merges nothing" not gh_called "pr merge"
pr_review "the autotests of a closed pull request are the user's: only they reopen it" 1 \
  "   For the user, only they can: reopen it"
says "they say that it was closed" \
  "AUTOTESTS REFUSED — https://example.test/pull/1 was closed without a merge" "$WORK/run.log"
pr_work
pr_land "a landing on a closed pull request waits too" 4 "was closed without a merge"
holds "that landing opens no other" gh_count_is "pr create" 1

published_project origin
git push -q origin main:refs/heads/hotfix
hotfix="$(git rev-parse main)"
pull_request_exists task/T-001 hotfix 7
merged_change "a pull request into another base is not this one" 0 \
  "merged T-001: https://example.test/pull/2 into main"
holds "the base it never checked does not move" remote_is hotfix "$hotfix"
holds "the commit reaches the base branch" remote_log_has main "Task-Id: T-001"

published_project origin
pull_request_exists task/T-001 main 7 true
land_change "a pull request from a fork with the same branch name is not this one" 0 \
  "pull request: https://example.test/pull/2" pr

published_project origin
git switch -q -c 1234
pull_request_exists other main 1234
merged_change "a branch named like a number is not that pull request" 0 \
  "merged T-001: https://example.test/pull/2 into main"
holds "that pull request stays open" \
  [ "$(jq -r '.[] | select(.number == 1234) | .state' "$GH_STATE/prs.json")" = "OPEN" ]

# part: levels
# ---- the pull request levels ------------------------------------------------


published_project origin
gates_that_record
land_change "below the pull request levels" 0 "landed T-001 on task/T-001" push
holds "REVIEW_BASE is HEAD there, at the review and the landing" \
  [ "$(sort -u "$WORK/review-base")" = HEAD ]

published_project origin
gates_that_record
set_level pr
pr_work
pr_land "land.sh at pr takes no --run: it commits, pushes and opens the pull request" 0 \
  "pull request: https://example.test/pull/1"
holds "and does not merge" not gh_called "pr merge"
holds "its gates measure the change from the merge base (REVIEW_BASE)" \
  [ "$(tail -1 "$WORK/review-base")" = "$(git rev-parse HEAD^)" ]
holds "its gates are kept in a landing folder, which is no review run" \
  test -f "$(ls -d .review/runs/land-* | tail -1)/gates.json"
publish "--merge refuses at pr: the merge is the user's" 3 \
  "   For the user, only they can: the merge, with squash" --merge
says "and says that --check tells whether the pull request is ready" \
  "publish.sh merges nothing there, and --check says whether the pull request is ready" \
  "$WORK/publish.log"
publish "--check with no review run refuses" 3 "M1: no review run of T-001" --check
pr_review "a review on the pull request" 0 "CLEAN — autotests green"
holds "REVIEW_BASE reaches gates.sh as the merge base" \
  [ "$(tail -1 "$WORK/review-base")" = "$(jq -r .merge_base "$run/meta.json")" ]
holds "the run records the pull request, the head it reviewed and its time" \
  jq_true --arg head "$(git rev-parse HEAD)" \
  '.pr_url == "https://example.test/pull/1" and .head == $head and .time > 0' "$run/meta.json"
holds "no prompt names the pull request" not grep -q "example.test/pull" "$run/reviewer-prompt.md"
holds "the run is posted as a review" posted "<!-- loop:review $(basename "$run") -->"
holds "its summary gives each gate with its seconds and summary line" \
  posted "| build | pass | 3 | 7 tests |"
holds "and the end-to-end tests of each platform" posted "| app | 2 | 2 |"
holds "the head shows the review green" status_is loop/review success
holds "and each gate" status_is loop/build success
holds "and the end-to-end tests" status_is loop/e2e-app success
holds "a gate's status gives its summary line" jq_true 'any(.[]; .context == "loop/build"
  and .description == "pass — 7 tests")' "$GH_STATE/statuses.json"
holds "/qa is pending" status_is loop/qa pending
publish "--check with no /qa of this work refuses" 3 "M5: /qa has not checked this work of T-001" \
  --check
pr_post "at the pull request levels pr-post.sh work prints the merge base too" 0 \
  '"merge_base": "' work
holds "with the work as it is and HEAD" jq_true --arg head "$(git rev-parse HEAD)" \
  --arg work "$(. "$LIB_DIR/common.sh" && tree_fingerprint)" \
  --arg base "$(jq -r '.merge_base' "$run/meta.json")" \
  '.head == $head and .work == $work and .merge_base == $base' "$WORK/post.log"
qa_checked
holds "the report of /qa is a comment" posted "<!-- loop:qa qa-$qa_runs -->"
holds "/qa turns green" status_is loop/qa success
holds "the description lists the runs" \
  jq_true '.[0].body | contains("| Run | Head | Result") and contains("| qa-")' "$GH_STATE/prs.json"
holds "and the time of each stage" jq_true '.[0].body | split("### Time")[1]
  | contains("| Stage | Runs |") and contains("| Review | ") and contains("| End-to-end tests | ")
    and contains("| Checks at a landing | ") and contains("| /qa | ")' "$GH_STATE/prs.json"
asked_is otherwise
publish "work that is not what was asked is not merged" 3 "M11: the work is not what T-001" --check
says "and what it did otherwise is named" "otherwise  the order" "$WORK/publish.log"
says "and that the rest is proposed before the merge" "proposed before the merge as a task of its own" \
  "$WORK/publish.log"
asked_is unanswered
publish "nor is one with a question nobody answered" 3 "unanswered the order" --check
cp .review/task.json "$WORK/task-kept.json"
jq '.left = [{what: "b", task: "T-9", why: "c", by: "agent"}]' "$WORK/task-kept.json" \
  >.review/task.json
asked_is "done"
publish "a part the loop left by itself is not left" 3 "M11: an entry of left" --check
cp "$WORK/task-kept.json" .review/task.json
echo "no" >"$ASKED_ANSWER"
publish "with no verdict nothing is merged either" 1 "is not known" --check
asked_is "done"
publish "--check at pr says ready" 0 "ready to merge: https://example.test/pull/1" --check
says "and lists what was asked as done" "done       the order" "$WORK/publish.log"
holds "--check merges nothing" not gh_called "pr merge"
printf '# Tracker\n\n- T-001 done\n' >TASK_TRACKER.md
pr_land "the loop's files alone land on the open pull request" 0 \
  "landed T-001 on task/T-001: 1 file(s)"
holds "as the commit of the records" test "$(git log -1 --format=%s)" = "T-001: records"
holds "their head keeps the review: the work did not change" status_is loop/review success
holds "and /qa" status_is loop/qa success
publish "a commit of the loop's files keeps the review valid" 0 "ready to merge" --check
a_person_comments "$(printf 'Why 42?\nThe tracker says 41.')"
publish "what a person wrote, unanswered, waits" 5 \
  "are not settled, the first $(person_id) by  on the pull request, not answered" --check
says "answering it is the loop's" \
  "   The loop goes on: weigh it like a finding and answer it: pr-post.sh comments shows it "\
"whole, pr-post.sh reply $(person_id) <answer> <text-file> answers" "$WORK/publish.log"
pr_post "pr-post.sh comments shows it whole" 0 "The tracker says 41." comments
says "and says that it is the loop's" " — not answered: the loop's"
printf 'Whether the tracker or the requirements hold is not found out yet.\n' >"$WORK/reply.md"
pr_post "the loop answers that it is not settled" 0 "reply to $(person_id) (unsettled) posted" \
  reply "$(person_id)" unsettled "$WORK/reply.md"
publish "a remark answered unsettled is the loop's to settle" 5 \
  "   The loop goes on: find out what is still assumed, then answer it again" --check
says "its line says how it was answered" \
  "the first $(person_id) by  on the pull request, answered unsettled" "$WORK/publish.log"
never_says "and sends nothing to the user" "For the user" "$WORK/publish.log"
pr_post "pr-post.sh comments says so too" 0 "— answered unsettled: the loop's to settle" comments
printf 'The requirements ask for 42: REQUIREMENTS.md, "Answer".\n' >"$WORK/reply.md"
pr_post "the loop answers it" 0 "reply to $(person_id) (not-a-problem) posted" \
  reply "$(person_id)" not-a-problem "$WORK/reply.md"
holds "the reply names what it answers, and how" \
  posted "<!-- loop:reply $(person_id) not-a-problem -->"
publish "a person's comment the loop disagreed with waits for the user" 5 \
  "   For the user, what a person wrote: decide between what its author wrote and the loop's "\
"answer not-a-problem; their decision is posted with pr-post.sh reply $(person_id) user "\
"<text-file>" --check
says "its line says how the loop answered" \
  "the first $(person_id) by  on the pull request, answered not-a-problem" "$WORK/publish.log"
pr_post "pr-post.sh comments says whose it is" 0 \
  "— answered not-a-problem: For the user, what a person wrote" comments
# With several comments open the stop is the loop's while one of them is: one not answered,
# or one answered unsettled. Its line names that comment, also when another stands before
# it; the user's line comes only when every open comment is theirs.
a_person_comments "And the button is red where the plan says blue."
second="$(jq -r '.[-1].id' "$GH_STATE/comments.json")"
publish "a comment not answered behind one the loop disagreed with keeps the stop the loop's" 5 \
  "2 comment(s) of people on https://example.test/pull/1 are not settled, the first that is the loop's $second by  on the pull request, not answered" \
  --check
says "its line names the comment the loop has still to answer" \
  "   The loop goes on: weigh it like a finding and answer it: pr-post.sh comments shows it "\
"whole, pr-post.sh reply $second <answer> <text-file> answers" "$WORK/publish.log"
never_says "the user is not asked while the loop has a comment to answer" "For the user" \
  "$WORK/publish.log"
printf 'Which colour the plan means is not found out yet.\n' >"$WORK/reply.md"
pr_post "the loop answers the second that it is not settled" 0 \
  "reply to $second (unsettled) posted" reply "$second" unsettled "$WORK/reply.md"
publish "a comment answered unsettled behind one that is the user's is the loop's too" 5 \
  "the first that is the loop's $second by  on the pull request, answered unsettled" --check
says "the loop finds out what is still assumed" \
  "   The loop goes on: find out what is still assumed, then answer it again" "$WORK/publish.log"
never_says "and the user is not asked then either" "For the user" "$WORK/publish.log"
printf 'The button is blue now.\n' >"$WORK/reply.md"
pr_post "the loop fixes the second and says so" 0 "reply to $second (fixed) posted" \
  reply "$second" fixed "$WORK/reply.md"
publish "once every open comment is the user's, the stop is theirs" 5 \
  "1 comment(s) of people on https://example.test/pull/1 are not settled, the first $(person_id) by  on the pull request, answered not-a-problem" \
  --check
says "and its line is the user's" \
  "   For the user, what a person wrote: decide between what its author wrote and the loop's "\
"answer not-a-problem; their decision is posted with pr-post.sh reply $(person_id) user "\
"<text-file>" "$WORK/publish.log"
printf 'The user: 42 it is, the tracker is wrong.\n' >"$WORK/user.md"
pr_post "the user's decision is posted" 0 "reply to $(person_id) (user) posted" \
  reply "$(person_id)" user "$WORK/user.md"
pr_post "the same reply again" 0 "no second one" reply "$(person_id)" user "$WORK/user.md"
holds "is posted once" posted_count_is "<!-- loop:reply $(person_id) user -->" 1
a_bot_comments "Coverage: 81%"
publish "what a person wrote, settled, and a bot's comment, no longer wait" 0 "ready to merge" \
  --check
a_person_reviews() {
  local updated
  updated="$(jq --arg state "$1" '. + [{id: (1000 + length), node_id: "PRR_\(1000 + length)",
    kind: "review", pr: 1, user: {login: "reviewer", type: "User"}, state: $state, body: ""}]' \
    "$GH_STATE/comments.json")" && printf '%s' "$updated" >"$GH_STATE/comments.json"
}
a_person_reviews CHANGES_REQUESTED
publish "changes requested in a review wait, with no rule of the branch too" 5 \
  "changes are requested" --check
says "asking the one who requested them is the user's" \
  "   For the user, what a person wrote: ask them to approve or dismiss it, once every remark "\
"is answered" "$WORK/publish.log"
a_person_reviews APPROVED
publish "the same person's approval lifts them" 0 "ready to merge" --check
jq -n '{context: "loop/qa", state: "failure", description: "someone said so"}' >"$WORK/status.json"
gh api "repos/x/$(basename "$GH_REMOTE" .git)/statuses/$(git rev-parse HEAD)" --method POST \
  --input "$WORK/status.json" >/dev/null
publish "a status of the loop that is not green at HEAD waits" 5 "loop/qa: someone said so" --check
pr_post "pr-post.sh statuses posts them again" 0 "statuses posted" statuses
publish "then it is ready again" 0 "ready to merge" --check
set_level merge
publish "at merge --merge merges" 0 "merged T-001: https://example.test/pull/1 into main" --merge
holds "with a squash" gh_called " --squash "
holds "whose body carries the trailers" remote_log_has main "Task-Id: T-001"
holds "and ends on the base branch" on_branch main

# On the pull request the review's status is its own: the end-to-end tests have theirs. While
# they have not passed there is no review, and the next run of the same work makes it.
published_project origin
land_change "a pull request for the statuses of its review and its tests" 0 \
  "pull request: https://example.test/pull/1" pr
E2E_ONLY=none E2E_EXIT=75 pr_review \
  "on the pull request too there is no review while the tests could not run" 75 \
  "E2E COULD NOT RUN"
holds "its status says that there is none" status_is loop/review pending
holds "none is posted" posted_count_is "<!-- loop:review " 0
holds "the tests' status is pending" status_is loop/e2e-app pending
holds "the pending tests say why, and that they are to be repeated" status_says loop/e2e-app \
  "could not run: .review/e2e.sh says the device or a tool was not there (exit 75), twice — to be repeated"
publish "the merge waits for the review" 3 "M1:" --check
pr_review "once the device is back the tests pass and the review is made" 0 \
  "CLEAN — autotests green"
holds "the tests show green" status_is loop/e2e-app success
holds "and so does the review" status_is loop/review success
holds "one review is posted" posted_count_is "<!-- loop:review " 1
mv "$run/e2e.json" "$WORK/e2e.kept.json"
pr_post "the statuses of a reviewed run whose tests left no record" 0 "statuses posted" statuses
holds "show its review by the review alone" status_is loop/review success
mv "$WORK/e2e.kept.json" "$run/e2e.json"
mkdir -p qa && printf '# Test cases\n\n- **TC-001 Answer.** It shows 42. — e2e: `AnswerE2E.later`\n' \
  >qa/test-cases.md
pr_post "the statuses after a mark is written that the run was not checked against" 0 \
  "statuses posted" statuses
holds "a mark the run was not checked against fails the tests' status" \
  status_is loop/e2e-app failure
holds "and says which" status_says loop/e2e-app "names end-to-end tests this run was not checked against"
holds "the review's status stays its own" status_is loop/review success
rm -r qa
pr_work
pr_land "new work on the pull request whose tests will be red" 0 "landed T-001"
E2E_XML="$(xml shows42=failed starts)" pr_review \
  "red tests fail their own status, and there is no review" 7 "E2E RED"
holds "the review's status waits" status_is loop/review pending
holds "and the red tests fail" status_is loop/e2e-app failure
cp "$run/e2e.json" "$WORK/e2e.whole.json"
jq '.chosen = true | .results.app.outcome = "pass"' "$WORK/e2e.whole.json" >"$run/e2e.json"
pr_post "the statuses of a run whose chosen tests alone ran" 0 "statuses posted" statuses
holds "say that the whole set has not run" status_is loop/e2e-app pending
jq '.chosen = true | .status = "pass" | .results.app.outcome = "pass"' "$WORK/e2e.whole.json" \
  >"$run/e2e.json"
pr_post "the statuses of a run that passed the tests of its area" 0 "statuses posted" statuses
holds "are green: such a task merges" status_is loop/e2e-app success
holds "and say it is the area" status_says loop/e2e-app "the area of this work"
jq '.chosen = true | .status = "pass" | .results = {}' "$WORK/e2e.whole.json" >"$run/e2e.json"
pr_post "the statuses of a run whose area has no test" 0 "statuses posted" statuses
holds "are green too" status_is loop/e2e-app success

published_project origin
printf 'fun util() = 1\n' >src/util.kt
git add src/util.kt && git commit -q -m util && git push -q origin main
set_level merge
pr_work
pr_land "at merge too the landing opens the pull request" 0 \
  "pull request: https://example.test/pull/1"
pr_review "a finding on the diff and one off it" 3 "accepted (>= major): 1" \
  "$on_and_off_the_diff" "$accepted_and_rejected"
first_run="$run"
holds "the run is posted as one review" gh_count_is "/reviews --method POST" 1
holds "the finding on the diff is a comment on its line" \
  jq_true 'any(.[]; .kind == "line" and .path == "src/answer.kt" and .line == 1
              and (.body | contains("F-001")))' "$GH_STATE/comments.json"
holds "with its triage" posted "Triage: **accept**, major, by no-rule-fired"
holds "the finding off the diff is in the body" \
  jq_true 'any(.[]; .kind == "review" and (.body | contains("Findings off the diff")
                                              and contains("F-002")))' "$GH_STATE/comments.json"
holds "and on no line" \
  not jq_true 'any(.[]; .kind == "line" and (.body | contains("F-002")))' "$GH_STATE/comments.json"
holds "the comment of each finding is recorded" jq_true '."F-001" > 0' "$run/pr-comments.json"
holds "the end-to-end tests passed before it" status_is loop/e2e-app success
a_person_answers_in_thread "$(jq '."F-001"' "$run/pr-comments.json")" "Not a bug: 1 is a draft."
thread_answer="$(jq '[.[] | select(.kind == "line" and .in_reply_to_id != null)] | last | .id' \
  "$GH_STATE/comments.json")"
printf 'It is: the requirements ask for 42.\n' >"$WORK/reply.md"
pr_post "a person's answer inside a finding's thread is answered there" 0 \
  "reply to $thread_answer (fixed) posted" reply "$thread_answer" fixed "$WORK/reply.md"
holds "at the root of the thread" \
  jq_true --argjson to "$(jq '."F-001"' "$run/pr-comments.json")" --arg marker \
  "<!-- loop:reply $thread_answer fixed -->" \
  'any(.[]; .in_reply_to_id == $to and (.body | startswith($marker)))' "$GH_STATE/comments.json"
holds "the review status fails while a finding is accepted" status_is loop/review failure
statuses_posted="$(grep -c 'statuses/' "$GH_STATE/calls")"
pr_post "pr-post.sh run again" 0 "no second one" run "$run"
holds "a rerun posts no second review" gh_count_is "/reviews --method POST" 1
holds "a rerun posts the statuses again" \
  [ "$(grep -c 'statuses/' "$GH_STATE/calls")" -gt "$statuses_posted" ]
qa_checked
publish "--merge with an accepted finding refuses" 3 \
  "M3: 1 accepted finding(s) at or above major are unresolved" --merge
pr_work
pr_land "the fix lands as a commit after the review" 0 "landed T-001 on task/T-001"
holds "its message says so" test "$(git log -1 --format=%s)" = "T-001: changes after review 1"
publish "--merge of work newer than the review refuses" 3 \
  "M1: the tree changed after this review ran" --merge
printf '[{"finding_id": "F-001", "answer": "fixed", "text": "answer() is 42.", "commit": ""}]' \
  >"$first_run/answers.json"
pr_review "the review of the fix" 0 "CLEAN — autotests green"
publish "--merge with no /qa of this work refuses" 3 "M5: /qa has not checked this work" --merge
qa_checked
publish "--merge with an answer not posted refuses" 3 \
  "M7: runs or findings of https://example.test/pull/1 that are not posted there: "\
"$(basename "$first_run") F-001" --merge
pr_post "the answers of a run are posted" 0 "answers of $(basename "$first_run") posted" \
  answers "$first_run"
holds "each answer is a reply to its finding's comment" \
  jq_true --argjson to "$(jq '."F-001"' "$first_run/pr-comments.json")" \
  'any(.[]; .in_reply_to_id == $to and (.body | contains("**fixed** in")))' \
  "$GH_STATE/comments.json"
holds "a fix that names no commit is HEAD's" \
  jq_true --arg head "$(git rev-parse HEAD)" '.[0].commit == $head' \
  "$first_run/answers-posted.json"
pr_post "answers again" 0 "posted" answers "$first_run"
holds "post nothing twice" posted_count_is "<!-- loop:answer $(basename "$first_run") F-001 -->" 1
publish "--merge merges once every item holds" 0 "merged T-001" --merge
holds "the squash counts the findings of every run" \
  remote_log_has main "Findings: 2 reviewed, 1 rejected, 0 outstanding at major+"

published_project origin
set_level merge
pr_work
pr_land "a landing to escalate on" 0 "pull request: https://example.test/pull/1"
pr_review "an escalated finding" 4 "escalated         : 1" \
  "{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()')]}" \
  "{\"verdicts\": [$(pr_verdict F-001 escalate needs-judgment)]}"
qa_checked
publish "--merge with an escalation unanswered refuses" 3 \
  "M4: 1 escalation(s) are waiting for an answer" --merge
holds "the review status waits for the answer" status_is loop/review pending
printf '[{"finding_id": "F-001", "resolution": "accepted-as-is", "by": "agent", '\
'"note": "42 is what the user asked for."}]' >"$run/escalations-answered.json"
pr_post "the answer to an escalation is posted" 0 "answers of $(basename "$run") posted" \
  answers "$run"
holds "it is a reply to the escalated finding" posted "**accepted-as-is**, by agent"
holds "the review turns green without a commit" status_is loop/review success
pr_post "answers again" 0 "posted" answers "$run"
holds "posts nothing twice" posted_count_is "<!-- loop:answer $(basename "$run") F-001 -->" 1
publish "then it merges" 0 "merged T-001" --merge

published_project origin
set_level merge
pr_work
pr_land "a landing whose review is posted unrecorded" 0 "pull request: https://example.test/pull/1"
pr_review "its review" 0 "CLEAN — autotests green"
rm "$run/pr-review.json"
publish "a run whose post is not recorded refuses" 3 \
  "M1: $(basename "$run") is not posted on https://example.test/pull/1" --merge
pr_post "pr-post.sh run finds the review GitHub took" 0 "unrecorded: recorded now" run "$run"
holds "and posts no second one" gh_count_is "/reviews --method POST" 1
qa_checked '[]' "" 1
open_qa="qa-$qa_runs"
publish "/qa that left an item unproven goes back to the loop" 3 \
  "M5: /qa left 1 unproven and 0 not checked in $open_qa" --merge
says "the refusal says what the loop does next" \
  "   The loop goes on: an unproven item goes back to the work; then run /qa of the whole pull request again" \
  "$WORK/publish.log"
never_says "a /qa that left nothing unchecked is sent to no device" "restore what failed" \
  "$WORK/publish.log"
holds "a record with counts alone names no item in the refusal" \
  grep -qxF "PUBLISHING REFUSED — M5: /qa left 1 unproven and 0 not checked in $open_qa" \
  "$WORK/publish.log"
holds "so does its status" status_is loop/qa pending
qa_checked '[]' "$(git rev-parse HEAD)"
publish "a later /qa of less than the whole pull request does not clear it" 3 \
  "M5: /qa left 1 unproven and 0 not checked in $open_qa" --merge
jq -n '{by: "human", answer: "accepted-as-is", words: "The emulator is broken: fine."}' \
  >".review/runs/$open_qa/open-answered.json"
# This record is of the form made before, with words: it is read as it is.
pr_post "the statuses again" 0 "statuses posted" statuses
holds "the user's answer turns /qa green" status_is loop/qa success
publish "and the task merges" 0 "merged T-001" --merge

# part: deferred
# What can be checked only after the merge. /qa records such an item as after_merge, with
# its reason and the check it will make. It is in no count the merge reads, so the merge
# does not wait on it: the script that merges writes down what is owed
# (.review/runs/after-merge-<task>/owed.json) and lists it, every later review and landing
# says what is still owed, and no later task merges (M10) until each item has its result
# in results.json beside the list — a pass with what was seen, a failure with the task of
# the tracker that takes the defect, or a check that could not be made, with the user's
# acceptance beside it — and the report is on the merged pull request. A count of items put
# off that no item backs says no check, and stays among those not checked. with_items
# <items> makes the <more> of qa_recorded from a list of items, the counts taken from them.
build_of_main='{"id": "the build of main", "verdict": "after_merge",
  "reason": "the workflow runs only on a push to the base branch",
  "check": "the run of the build workflow on main, at the merge commit"}'
put_off="$(with_items "$passed_case, $build_of_main")"
owed=.review/runs/after-merge-T-001
owed_block="OWED AFTER THE MERGE — /qa put off 1 check(s) of T-001 until now:"
owed_next="   The loop goes on: make them now (/qa --after-merge T-001): the results go into "\
"$owed/results.json, with a report.md beside it; no later task merges before each has its result"
qa_status_ends() {
  jq_true --arg sha "$(git rev-parse HEAD)" --arg state "$1" --arg ending "$2" \
    '[.[] | select(.sha == $sha and .context == "loop/qa")] | last
     | .state == $state and (.description | endswith($ending))' "$GH_STATE/statuses.json"
}
# A later task up to its merge: its landing, its review and its /qa, in $WORK/land.log
# and $WORK/run.log.
later_task() { task_with_id "$1" && reviewed_pull_request "${2:-merge}"; }
# The tracker is one of the loop's files: a landing commits it, with nothing reviewed again.
tracker_lands() {
  printf '%s\n' "$1" >>TASK_TRACKER.md
  step "the landing of the tracker" "$WORK/land.log" \
    "$LIB_DIR/land.sh" --task-file .review/task.json
}
result_is() { printf '[%s]' "$1" >"$owed/results.json"; }

published_project origin
set_level merge
pr_work
pr_land "a landing whose /qa puts an item off until after the merge" 0 \
  "pull request: https://example.test/pull/1"
pr_review "the review of that landing" 0 "CLEAN — autotests green"
qa_checked '[]' "" 0 "$put_off"
says "at the pull request levels pr-post.sh qa lists what is put off until after the merge" \
  "   1 to check after the merge — they do not hold it:" "$WORK/qa.log"
says "with its reason and the check that will be made then" \
  "      the build of main — the workflow runs only on a push to the base branch. Then: the run of the build workflow on main, at the merge commit" \
  "$WORK/qa.log"
says "and the loop makes that check right after the merge" \
  "   The loop goes on: they are checked right after the merge (/qa --after-merge T-001)" \
  "$WORK/qa.log"
never_says "the user is not asked about an item put off" "For the user" "$WORK/qa.log"
holds "the status of /qa says so" qa_status_ends success ", 0 not checked, 1 after the merge"
publish "--check says what is owed after the merge" 0 \
  "ready to merge: https://example.test/pull/1" --check
says "and names each check" "   after the merge /qa owes 1 check(s): the build of main" \
  "$WORK/publish.log"
holds "the description lists it under the /qa runs" \
  jq_true --arg line "- After the merge: the build of main — the run of the build workflow on main, at the merge commit" \
  '.[0].body | contains($line)' "$GH_STATE/prs.json"
holds "nothing is owed before the merge" not test -e "$owed"
publish "an item put off until after the merge does not hold it" 0 "merged T-001" --merge
says "the merge lists what is owed after it" "$owed_block" "$WORK/publish.log"
says "each with the check to make" \
  "  - the build of main: the run of the build workflow on main, at the merge commit" \
  "$WORK/publish.log"
holds "and ends with what the loop does now" \
  test "$(tail -1 "$WORK/publish.log")" = "$owed_next"
holds "it writes the list beside the runs" \
  jq_true --arg from ".review/runs/qa-$qa_runs" \
  '.task == "T-001" and .pr_url == "https://example.test/pull/1" and .pr_number == 1
   and .base == "main" and (.time | type) == "number"
   and .items == [{id: "the build of main",
                   reason: "the workflow runs only on a push to the base branch",
                   check: "the run of the build workflow on main, at the merge commit",
                   from: $from}]' "$owed/owed.json"
holds "the squash says how many checks are put off" \
  remote_log_has main "QA: qa-$qa_runs (full; 1 to check after the merge)"
pr_post "a report that is not written yet is not posted" 3 \
  "$owed holds no checks owed after a merge, or no report.md yet" after-merge "$owed"
later_task T-002
says "the landing of a later task says what is owed, and runs" \
  "OWED — T-001: the build of main, put off until after its merge: no result ($owed)" \
  "$WORK/land.log"
says "and so does its review" \
  "OWED — T-001: the build of main, put off until after its merge: no result ($owed)" \
  "$WORK/run.log"
publish "a later task does not merge while a check owed after a merge has no result" 3 \
  "M10: T-001 was merged with checks put off until after its merge, and these have no result that says what was seen: the build of main" \
  --merge
says "making the check is the loop's" \
  "   The loop goes on: make them (/qa --after-merge T-001): $owed/results.json" \
  "$WORK/publish.log"
publish "--check of the later task refuses the same way" 3 \
  "M10: T-001 was merged with checks put off until after its merge" --check
printf 'not JSON' >"$owed/results.json"
publish "results that cannot be read settle nothing" 3 \
  "have no result that says what was seen: the build of main" --merge
result_is '{"id": "the build of main", "verdict": "pass"}'
publish "a pass says what was seen" 3 \
  "have no result that says what was seen: the build of main" --merge
result_is '{"id": "the build of main", "verdict": "fine", "evidence": "run 41"}'
publish "a verdict that is none of the three is no result" 3 \
  "have no result that says what was seen: the build of main" --merge
result_is '{"id": "the build of main", "verdict": "not_checked"}'
publish "a check that could not be made says why" 3 \
  "have no result that says what was seen: the build of main" --merge
result_is '{"id": "the build of main", "verdict": "fail", "reason": "the job ends red"}'
publish "a result that failed names its task" 3 \
  "M10: T-001 was merged, and these checks failed after it and name no task of the tracker: the build of main" \
  --merge
says "a check that fails after the merge is a defect, which the loop writes down" \
  "   The loop goes on: a check that fails after the merge is a defect: write it into the tracker as a task, and name the task in its result" \
  "$WORK/publish.log"
result_is '{"id": "the build of main", "verdict": "fail", "reason": "the job ends red",
  "task": "T-077"}'
publish "a task that is not in the tracker settles nothing" 3 \
  "these checks failed after it and name no task of the tracker: the build of main" --merge
tracker_lands "### T-001: Answer 42"
result_is '{"id": "the build of main", "verdict": "fail", "reason": "the job ends red",
  "task": "T-001"}'
publish "nor does the merged task itself" 3 \
  "these checks failed after it and name no task of the tracker: the build of main" --merge
tracker_lands "### T-077: The build of main ends red"
result_is '{"id": "the build of main", "verdict": "fail", "reason": "the job ends red",
  "task": "T-077"}'
publish "a failed check that is a task of the tracker still waits for its report" 3 \
  "M10: the report of the checks after the merge of T-001 is not written" --merge
says "writing it is the loop's" "   The loop goes on: write $owed/report.md" "$WORK/publish.log"
holds "nothing is merged while something is owed" gh_count_is "pr merge" 1
printf '# After the merge of T-001\n\nThe build of main ends red: T-077.\n' >"$owed/report.md"
publish "a failed check that is a task of the tracker lets the next task merge" 0 \
  "merged T-002" --merge
holds "and its report is on the pull request it belongs to" \
  jq_true 'any(.[]; .pr == 1 and .kind == "issue"
                    and (.body | startswith("<!-- loop:after-merge T-001 -->\n# After the merge of T-001")))' \
  "$GH_STATE/comments.json"
never_says "a merge with nothing owed lists nothing" "OWED" "$WORK/publish.log"
pr_post "posted again, it is there once" 0 \
  "the report of the checks after the merge of T-001 is on https://example.test/pull/1 already: no second one" \
  after-merge "$owed"
holds "its marker is on the pull request once" \
  posted_count_is "<!-- loop:after-merge T-001 -->" 1

# An item only the product's user can check is left to regression testing: it holds no
# merge, and nothing is owed for it after one.
ready_pr origin merge
qa_checked '[]' "" 0 "$(with_items "$passed_case, "'{"id": "the frame rate on a phone",
  "verdict": "regression", "reason": "the phone is not one the loop has",
  "check": "scroll the list: 120 frames a second"}')"
holds "the status of /qa counts it" \
  qa_status_ends success ", 0 not checked, 1 left to regression testing"
jq '.exit_criteria = [{text: "the list scrolls smoothly", verified_by: "regression: later"}]' \
  .review/task.json >"$WORK/task.json" && cp "$WORK/task.json" .review/task.json
publish "a claim left to regression testing that names no item is refused" 3 \
  "M5: the criterion 'the list scrolls smoothly' is left to regression testing and names no item /qa left to it (regression: <the item's id>)" \
  --merge
jq '.exit_criteria[0].verified_by = "regression: the frame rate on a phone"' \
  .review/task.json >"$WORK/task.json" && cp "$WORK/task.json" .review/task.json
publish "an item left to regression testing does not hold the merge" 0 "merged T-001" --merge
never_says "and nothing is owed for it after the merge" "OWED" "$WORK/publish.log"
holds "the description of the pull request lists it with its check" \
  jq_true --arg line "- Regression testing: the frame rate on a phone — scroll the list: 120 frames a second" \
  '.[0].body | contains($line)' "$GH_STATE/prs.json"
holds "the squash counts it, and the criterion it stands for" \
  remote_log_has main "QA: qa-$qa_runs (full; 1 left to regression testing)"
holds "and names it, with its check" remote_log_has main \
  "Regression-Testing: the frame rate on a phone — scroll the list: 120 frames a second"
holds "as a criterion that is not verified yet" \
  remote_log_has main "Exit-Criteria: 0 verified, 1 left to regression testing"

ready_pr origin merge
qa_checked '[]' "$(git rev-parse HEAD)" 0 "$put_off"
publish "a /qa after a fix that puts an item off does not hold the merge either" 0 \
  "merged T-001" --merge
says "and what it put off is owed too" "$owed_block" "$WORK/publish.log"
result_is '{"id": "the build of main", "verdict": "pass",
  "evidence": "run 41 of the build on main: success"}'
later_task T-002
never_says "a check that has its result is not said to be owed" "OWED" "$WORK/run.log"
publish "settled results with no report do not merge" 3 \
  "M10: the report of the checks after the merge of T-001 is not written" --merge
printf '# After the merge of T-001\n\nRun 41 of the build on main: success.\n' >"$owed/report.md"
publish "a result that passed settles it" 0 "merged T-002" --merge
holds "the report of a check that passed is on the merged pull request" \
  posted_count_is "<!-- loop:after-merge T-001 -->" 1
holds "its post is recorded beside the list" \
  jq_true '.pr_url == "https://example.test/pull/1" and (.id | tostring | length) > 0' \
  "$owed/pr-comment.json"

ready_pr origin merge
qa_checked '[]' "" 0 "$put_off"
publish "a merge whose check after it needs the user" 0 "merged T-001" --merge
result_is '{"id": "the build of main", "verdict": "regression"}'
printf '# After the merge of T-001\n\nThe build is seen only in their account.\n' \
  >"$owed/report.md"
later_task T-002
says "a result left to regression testing with no reason is said so in the later runs" \
  "OWED — T-001: the build of main, put off until after its merge: left to regression testing without the reason (reason) ($owed)" \
  "$WORK/run.log"
publish "and settles nothing" 3 \
  "M10: T-001 was merged with checks put off until after its merge, and these have no result that says what was seen: the build of main" \
  --merge
result_is '{"id": "the build of main", "verdict": "regression",
  "reason": "the build is seen only in an account of their own"}'
publish "with its reason it holds no later merge" 0 "merged T-002" --merge

ready_pr origin merge
qa_checked '[]' "" 0 "$put_off"
publish "a merge with a check put off" 0 "merged T-001" --merge
result_is '{"id": "the build of main", "verdict": "not_checked",
  "reason": "the host was down"}'
printf '# After the merge of T-001\n\nThe host was down: nothing was seen.\n' >"$owed/report.md"
pr_post "the report is posted from the base branch, on the pull request that was merged" 0 \
  "report of the checks after the merge of T-001 posted: https://example.test/pull/1" \
  after-merge "$owed"
later_task T-002
says "a check that could not be made is said so in the later runs" \
  "OWED — T-001: the build of main, put off until after its merge: could not be checked and is not accepted ($owed)" \
  "$WORK/run.log"
publish "a check that could not be made after the merge is the user's" 3 \
  "M10: T-001 is merged, and the build of main could not be checked after it (the host was down)" \
  --merge
says "it is beyond what was agreed, with the file their acceptance goes into" \
  "   For the user, beyond what was agreed: leave it unchecked, or say how to check it; their acceptance goes into $owed/open-answered.json, {\"by\": \"human\", \"answer\": \"accepted-as-is\"}" \
  "$WORK/publish.log"
never_says "no words of theirs are asked for" "words" "$WORK/publish.log"
jq -n '{by: "agent", answer: "accepted-as-is"}' >"$owed/open-answered.json"
publish "an acceptance that is not the user's settles nothing" 3 \
  "the build of main could not be checked after it" --merge
jq -n '{by: "human", answer: "accepted-as-is"}' >"$owed/open-answered.json"
publish "their acceptance settles it" 0 "merged T-002" --merge
holds "the report posted before is not posted again" \
  posted_count_is "<!-- loop:after-merge T-001 -->" 1

ready_pr origin merge
qa_checked '[]' "" 0 "$put_off"
# A lock on the index stops the checkout, and nothing before the merge writes the index.
touch .git/index.lock
publish "a merge whose checkout could not move still writes the list" 1 \
  "could not move to main" --merge
holds "the list is there all the same" jq_true '.items | length == 1' "$owed/owed.json"
written="$(jq '.time' "$owed/owed.json")"
rm .git/index.lock
publish "run again, it lists what is owed" 0 "$owed_block" --merge
holds "and the list is written once" \
  jq_true --argjson written "$written" '.time == $written and (.items | length) == 1' \
  "$owed/owed.json"

published_project origin
touch "$GH_STATE/moves-the-checkout"
reviewed_pull_request merge
qa_checked '[]' "" 0 "$put_off"
publish "with a gh that moves the checkout itself the list is written too" 0 "$owed_block" \
  --merge
holds "that list holds the item" \
  jq_true '.items | map(.id) == ["the build of main"]' "$owed/owed.json"

published_project origin
git worktree add -q -b task/T-001 "$repository-linked" || fail_setup "linked worktree"
cp -R .review "$repository-linked/"
cd "$repository-linked" || fail_setup "cd linked worktree"
reviewed_pull_request merge
qa_checked '[]' "" 0 "$put_off"
publish "a merge from a linked worktree lists what is owed too" 0 "$owed_block" --merge
holds "that merge ends with what the loop does now" \
  test "$(tail -1 "$WORK/publish.log")" = "$owed_next"

ready_pr origin pr
qa_checked '[]' "" 0 "$put_off"
publish "at pr --check says what is owed after the merge" 0 \
  "   after the merge /qa owes 1 check(s): the build of main" --check
says "with the pull request ready to merge" "ready to merge: https://example.test/pull/1" \
  "$WORK/publish.log"
holds "at pr nothing is owed before the user merged" not test -e "$owed"
merged_by_a_person https://example.test/pull/1
publish "a pull request a person merged owes its checks too" 0 \
  "already merged: https://example.test/pull/1"
says "publish.sh on the task's branch lists them" "$owed_block" "$WORK/publish.log"
holds "and writes the list" jq_true '.items | map(.id) == ["the build of main"]' "$owed/owed.json"
publish "run again there, it lists them again" 0 "$owed_block"
git fetch -q origin
git switch -q main && git pull -q --ff-only origin main
later_task T-002 pr
publish "at pr --check of a later task waits for what is owed too" 3 \
  "M10: T-001 was merged with checks put off until after its merge" --check

# What the list holds: of each item /qa put off, by its id, what the newest record of the
# task says. A count alone is no item; an item a later /qa checked is owed no more.
ready_pr origin merge
qa_recorded '[]' "" 0 \
  '{"counts": {"pass": 3, "fail": 0, "unproven": 0, "not_checked": 1, "after_merge": 2}}'
publish "a /qa with counts alone holds the merge by its count of items put off" 3 \
  "M5: /qa left 0 unproven and 3 not checked in qa-$qa_runs (2 of them put off until after the merge by a count alone: no item says its check)" \
  --check
says "the loop's line says what to do about a count alone, and about what was not checked" \
  "   The loop goes on: have /qa list each item it put off by a count alone, with its reason and the check that will be made then (items), or check it now; $loop_restores" \
  "$WORK/publish.log"
qa_recorded '[]' "" 0 \
  '{"counts": {"pass": 3, "fail": 0, "unproven": 0, "not_checked": 0, "after_merge": "one"}}'
publish "a count of items put off that is no number holds the merge too" 3 \
  "M5: /qa of the whole pull request ran again and still left 0 unproven and 1 not checked in qa-$qa_runs (1 of them put off until after the merge by a count alone" \
  --check
pr_post "the statuses with such a count" 0 "statuses posted" statuses
holds "the status of /qa waits on such a count" \
  jq_true --arg sha "$(git rev-parse HEAD)" \
  '[.[] | select(.sha == $sha and .context == "loop/qa")] | last
   | .state == "pending" and (.description | test("still left 0 unproven and 1 not checked"))' \
  "$GH_STATE/statuses.json"
qa_checked '[]' "" 0 "$put_off"
publish "a later /qa of the whole pull request that lists what it puts off clears it" 0 \
  "   after the merge /qa owes 1 check(s): the build of main" --check
later_check="the run of the build workflow on main, and of the deploy that follows it"
qa_checked '[]' "$(git rev-parse HEAD)" 0 "$(with_items '{"id": "the build of main",
  "verdict": "after_merge", "reason": "the workflow runs only on a push to the base branch",
  "check": "'"$later_check"'"}, {"id": "the release job", "verdict": "after_merge",
  "reason": "it runs when the pull request closes", "check": "the release job of the merge"}')"
publish "what a later /qa puts off is owed beside what an earlier one did" 0 \
  "   after the merge /qa owes 2 check(s): the build of main; the release job" --check
holds "of an item two records put off the newest says the check" \
  jq_true --arg line "- After the merge: the build of main — $later_check" \
  '.[0].body | contains($line)' "$GH_STATE/prs.json"
holds "the status counts what the task puts off" \
  qa_status_ends success ", 0 not checked, 2 after the merge"
qa_checked '[]' "$(git rev-parse HEAD)" 0 \
  "$(with_items '{"id": "the release job", "verdict": "pass"}')"
publish "an item a later /qa checked is owed no more" 0 \
  "   after the merge /qa owes 1 check(s): the build of main" --check
never_says "and is not named among what is owed" "the release job" "$WORK/publish.log"
criterion_is() {
  jq --arg claim "$1" '.exit_criteria = [{text: "the build of main stays green",
                                         verified_by: $claim}]' .review/task.json \
    >"$WORK/task.json" && cp "$WORK/task.json" .review/task.json
}
criterion_is "after the merge: later"
publish "a claim put off until after the merge that names no item is refused" 3 \
  "M5: the criterion 'the build of main stays green' is put off until after the merge and names no item /qa put off until then (after the merge: <the item's id>)" \
  --merge
says "the loop has /qa record the item, or claims what was checked" \
  "   The loop goes on: have /qa record the item with its check, or claim what was checked" \
  "$WORK/publish.log"
criterion_is "after the merge: the release job"
publish "nor is one that names an item a later /qa checked" 3 \
  "names no item /qa put off until then" --merge
holds "nothing is merged on such a claim" not gh_called "pr merge"
criterion_is "after the merge:  the build of main "
publish "an exit criterion that can be checked only after the merge is claimed by its item" 0 \
  "merged T-001" --merge
holds "the squash says that the criterion is checked after the merge" \
  remote_log_has main "Exit-Criteria: 0 verified, 1 to check after the merge"
says "what is owed is listed with the check the newest record gives" \
  "  - the build of main: $later_check" "$WORK/publish.log"
never_says "an item that was checked before the merge is not owed after it" \
  "the release job" "$WORK/publish.log"

# What keeps the list. A merge that cannot write it says so, and run again writes it and
# merges nothing twice. A task whose id is used again reads the records made since the
# landing of the earlier one, and its list goes beside the earlier one's. A list that
# cannot be read holds a later merge like a check with no result.
ready_pr origin merge
qa_checked '[]' "" 0 "$put_off"
printf 'a file where the folder goes\n' >"$owed"
publish "a merge that cannot write down what is owed says so" 1 \
  "https://example.test/pull/1 is merged into main, but the checks /qa put off until after the merge could not be written down" \
  --merge
says "and says what the loop does about it" \
  "   The loop goes on: run publish.sh again on this branch: it writes the list and merges nothing twice" \
  "$WORK/publish.log"
holds "that merge is in the base branch" remote_log_has main "Task-Id: T-001"
rm "$owed"
publish "run again, it writes the list and lists what is owed" 0 "$owed_block" --merge
holds "and merges nothing twice" gh_count_is "pr merge" 1
result_is '{"id": "the build of main", "verdict": "pass",
  "evidence": "run 41 of the build on main: success"}'
printf '# After the merge of T-001\n\nRun 41 of the build on main: success.\n' >"$owed/report.md"
later_task T-001
publish "a task that takes the id of one that merged is ready with its own /qa" 0 \
  "ready to merge: https://example.test/pull/2" --check
never_says "what the task that landed put off is not owed by the one that took its id" \
  "after the merge /qa owes" "$WORK/publish.log"
later_check="the run of the build workflow on main, at the second merge commit"
qa_checked '[]' "" 0 "$(with_items "$passed_case, "'{"id": "the build of main",
  "verdict": "after_merge", "reason": "the workflow runs only on a push to the base branch",
  "check": "'"$later_check"'"}')"
publish "a task whose id is used again merges with what it puts off itself" 0 \
  "  - the build of main: $later_check" --merge
says "the results of its checks go beside a list of its own" \
  "the results go into $owed-pr2/results.json" "$WORK/publish.log"
holds "that list is of its own pull request" \
  jq_true --arg check "$later_check" \
  '.task == "T-001" and .pr_number == 2 and (.items | map(.check)) == [$check]' \
  "$owed-pr2/owed.json"
holds "and the list of the earlier pull request stays as it was" \
  jq_true '.pr_number == 1 and (.items | length) == 1' "$owed/owed.json"
printf 'not JSON' >"$owed-pr2/owed.json"
later_task T-002
says "a list that cannot be read is said in the later runs" \
  "OWED — $owed-pr2/owed.json, the list of the checks a merged task owes, is not readable" \
  "$WORK/run.log"
publish "a list of what is owed that cannot be read holds a later merge" 3 \
  "M10: $owed-pr2/owed.json, the list of the checks a merged task owes, is not readable" --merge
says "repairing it is the loop's" \
  "   The loop goes on: repair it — {task, pr_url, pr_number, base, time, items: [{id, reason, check, from}]}, as publish.sh wrote it after the merge" \
  "$WORK/publish.log"
holds "nothing is merged past a list that cannot be read" gh_count_is "pr merge" 2

# A file that is there and empty says nothing: it is no list of this pull request, no
# acceptance of the user and no record of a report that is posted. jq 1.6 ends -e with 0
# on an input that is empty, so what a file says is printed and compared, never taken from
# that exit code; with a newer jq these cases hold either way.
ready_pr origin pr
qa_checked '[]' "" 0 "$put_off"
merged_by_a_person https://example.test/pull/1
mkdir -p "$owed" && : >"$owed/owed.json"
publish "an empty file where the list goes is not read as the list of this pull request" 0 \
  "$owed_block"
holds "the list is written beside it" \
  jq_true '.pr_number == 1 and (.items | map(.id)) == ["the build of main"]' \
  "$owed-pr1/owed.json"
says "and the merge says where the results go" \
  "the results go into $owed-pr1/results.json" "$WORK/publish.log"
rm -r "$owed"
printf '[%s]' '{"id": "the build of main", "verdict": "not_checked",
  "reason": "the host was down"}' >"$owed-pr1/results.json"
printf '# After the merge of T-001\n\nThe host was down: nothing was seen.\n' \
  >"$owed-pr1/report.md"
: >"$owed-pr1/open-answered.json"
: >"$owed-pr1/pr-comment.json"
git fetch -q origin
git switch -q main && git pull -q --ff-only origin main
later_task T-002 pr
publish "an empty file is no acceptance of a check that could not be made" 3 \
  "M10: T-001 is merged, and the build of main could not be checked after it (the host was down)" \
  --check
jq -n '{by: "human", answer: "accepted-as-is"}' >"$owed-pr1/open-answered.json"
publish "an empty record of a post does not keep the report off the pull request" 0 \
  "ready to merge: https://example.test/pull/2" --check
holds "the later merge posted that report" posted_count_is "<!-- loop:after-merge T-001 -->" 1
: >"$owed-pr1/pr-comment.json"
pr_post "nor does pr-post.sh after-merge read an empty record as a report that is posted" 0 \
  "report of the checks after the merge of T-001 posted: https://example.test/pull/1" \
  after-merge "$owed-pr1"

# A merge that no run of publish.sh on the task's branch saw. At pr the user merges and
# goes back to the base branch, where publish.sh refuses: the list of what the task owes
# is then written by the next review or landing that finds the squash of the task in the
# history, its /qa records with items put off, their reports on a pull request, and no
# list of that pull request.
ready_pr origin pr
qa_checked '[]' "" 0 "$put_off"
merged_by_a_person https://example.test/pull/1
git fetch -q origin
git switch -q main && git pull -q --ff-only origin main
publish "on the base branch publish.sh refuses, also for a task that is merged" 3 \
  "current branch is main, a protected branch"
holds "so no list is written there" not test -e "$owed"
later_task T-002 pr
says "the landing of the next task finds the merged task and says what it owes" \
  "OWED — T-001: the build of main, put off until after its merge: no result ($owed)" \
  "$WORK/land.log"
holds "it wrote the list of the pull request that was merged" \
  jq_true --arg from ".review/runs/qa-$((qa_runs - 1))" \
  '.task == "T-001" and .pr_url == "https://example.test/pull/1" and .pr_number == 1
   and (.time | type) == "number"
   and .items == [{id: "the build of main",
                   reason: "the workflow runs only on a push to the base branch",
                   check: "the run of the build workflow on main, at the merge commit",
                   from: $from}]' "$owed/owed.json"
says "the review of the next task says it too" \
  "OWED — T-001: the build of main, put off until after its merge: no result ($owed)" \
  "$WORK/run.log"
publish "--check of the next task waits for a merge no run of publish.sh saw" 3 \
  "M10: T-001 was merged with checks put off until after its merge, and these have no result that says what was seen: the build of main" \
  --check
written="$(jq '.time' "$owed/owed.json")"
result_is '{"id": "the build of main", "verdict": "pass",
  "evidence": "run 41 of the build on main: success"}'
printf '# After the merge of T-001\n\nRun 41 of the build on main: success.\n' >"$owed/report.md"
publish "with its result and its report the next task is ready" 0 \
  "ready to merge: https://example.test/pull/2" --check
holds "the list found that way is written once" \
  jq_true --argjson written "$written" '.time == $written' "$owed/owed.json"
holds "and its report is on the pull request that was merged" \
  jq_true 'any(.[]; .pr == 1 and (.body | startswith("<!-- loop:after-merge T-001 -->")))' \
  "$GH_STATE/comments.json"

# A task that is not merged owes nothing yet, whatever its /qa put off; nor does a task
# whose /qa put nothing off.
ready_pr origin pr
qa_checked '[]' "" 0 "$put_off"
pr_review "a review of a task that is not merged" 0 "CLEAN — autotests green"
never_says "says nothing owed by the task itself" "OWED" "$WORK/run.log"
holds "and writes no list before the merge" not test -e "$owed"

# A pull request that was merged at an earlier head than HEAD: what is on the branch since
# is new work and gets a pull request of its own, and the merged one owes its checks.
ready_pr origin pr
qa_checked '[]' "" 0 "$put_off"
merged_by_a_person https://example.test/pull/1
pr_work
pr_land "new work on a branch whose pull request was merged gets a pull request of its own" 0 \
  "pull request: https://example.test/pull/2"
holds "and the pull request that was merged owes its checks" \
  jq_true '.pr_number == 1 and (.items | map(.id)) == ["the build of main"]' "$owed/owed.json"

# part: unproven
# What /qa could not check is not put off: it holds the merge as before. The refusal names
# the items and says whose turn it is: the loop's first — the work, or the tool or device,
# then /qa of the whole pull request again — and the user's once a second /qa of the whole
# pull request still leaves something open.
ready_pr origin merge
ios_not_checked='{"id": "TC-001 on iOS", "verdict": "not_checked",
  "reason": "the simulator did not boot"}'
qa_checked '[]' "" 0 "$(with_items "$passed_case, $ios_not_checked")"
open_qa="qa-$qa_runs"
publish "an item not checked because a device failed holds the merge, as before" 3 \
  "M5: /qa left 0 unproven and 1 not checked in $open_qa" --merge
says "the refusal names what /qa could not check, with its reason" \
  "M5: /qa left 0 unproven and 1 not checked in $open_qa: TC-001 on iOS (the simulator did not boot)" \
  "$WORK/publish.log"
says "what /qa could not check is the loop's to try again first" \
  "   The loop goes on: $loop_restores" "$WORK/publish.log"
never_says "a /qa that left nothing unproven sends nothing back to the work" \
  "an unproven item" "$WORK/publish.log"
never_says "the user is not asked before the loop tried again" "For the user" "$WORK/publish.log"
holds "nothing is merged with an item not checked" not gh_called "pr merge"
qa_checked '[]' "$(git rev-parse HEAD)"
publish "a /qa of less than the whole pull request is no second try" 3 \
  "   The loop goes on: restore what failed" --merge
qa_checked '[]' "" 0 "$(with_items "$passed_case, $ios_not_checked")"
again_qa="qa-$qa_runs"
publish "what a second /qa of the whole pull request still leaves open is the user's" 3 \
  "M5: /qa of the whole pull request ran again and still left 0 unproven and 1 not checked in $again_qa: TC-001 on iOS (the simulator did not boot)" \
  --merge
says "it is beyond what was agreed, with the file their acceptance goes into" \
  "   For the user, beyond what was agreed: merge without that checked, or not; their acceptance goes into .review/runs/$again_qa/open-answered.json, {\"by\": \"human\", \"answer\": \"accepted-as-is\"}" \
  "$WORK/publish.log"
never_says "no words of theirs are asked for beside a record of /qa either" "words" \
  "$WORK/publish.log"
never_says "nothing sends the loop round again then" "The loop goes on" "$WORK/publish.log"
holds "the status of /qa waits with what the second /qa left" \
  jq_true --arg sha "$(git rev-parse HEAD)" \
  '[.[] | select(.sha == $sha and .context == "loop/qa")] | last
   | .state == "pending" and (.description | startswith(
       "/qa of the whole pull request ran again and still left 0 unproven and 1 not checked"))' \
  "$GH_STATE/statuses.json"
: >".review/runs/$again_qa/open-answered.json"
publish "an empty file beside a record of /qa is no acceptance" 3 \
  "M5: /qa of the whole pull request ran again and still left" --merge
jq -n '{by: "agent", answer: "accepted-as-is"}' >".review/runs/$again_qa/open-answered.json"
publish "an acceptance beside a record of /qa that is not the user's settles nothing" 3 \
  "M5: /qa of the whole pull request ran again and still left" --merge
jq -n '{by: "human", answer: "accepted-as-is"}' >".review/runs/$again_qa/open-answered.json"
pr_post "the statuses after the user accepted an item not checked" 0 "statuses posted" statuses
holds "their acceptance, which keeps no words, turns /qa green" status_is loop/qa success
publish "their acceptance lets it merge" 0 "merged T-001" --merge
never_says "a merge with nothing put off owes nothing" "OWED" "$WORK/publish.log"

# "Again" is read of an item, by its id: one that an older record of the task also left
# open, with no acceptance beside that record. An item that is open for the first time is
# the loop's to restore and to check again, whatever else an older /qa left, and so is one
# that the user accepted before. A record of counts alone names no item, so it is read by
# its counts, as before.
ready_pr origin merge
android_unproven='{"id": "TC-002 on Android", "verdict": "unproven",
  "reason": "the emulator went away"}'
android_passed='{"id": "TC-002 on Android", "verdict": "pass"}'
ios_passed='{"id": "TC-001 on iOS", "verdict": "pass"}'
tablet_not_checked='{"id": "TC-002 on a tablet", "verdict": "not_checked",
  "reason": "no tablet was attached"}'
loop_tries_again="   The loop goes on: $loop_restores"
qa_checked '[]' "" 0 "$(with_items "$android_unproven")"
qa_checked '[]' "" 0 "$(with_items "$android_passed, $ios_not_checked")"
publish "an item open for the first time is the loop's, whatever an older /qa left open" 3 \
  "M5: /qa left 0 unproven and 1 not checked in qa-$qa_runs: TC-001 on iOS (the simulator did not boot)" \
  --merge
says "the loop restores what failed and has /qa check it again" "$loop_tries_again" \
  "$WORK/publish.log"
never_says "the user is not asked about an item no /qa left open before" "For the user" \
  "$WORK/publish.log"
qa_checked '[]' "" 0 "$(with_items "$android_passed, $ios_passed, $tablet_not_checked")"
accepted_qa="qa-$qa_runs"
publish "after an item was restored and passed, another that fails once is the loop's too" 3 \
  "M5: /qa left 0 unproven and 1 not checked in $accepted_qa: TC-002 on a tablet (no tablet was attached)" \
  --merge
says "the loop tries that one again as well" "$loop_tries_again" "$WORK/publish.log"
never_says "nor is the user asked about that one yet" "For the user" "$WORK/publish.log"
jq -n '{by: "human", answer: "accepted-as-is"}' \
  >".review/runs/$accepted_qa/open-answered.json"
qa_checked '[]' "" 0 "$(with_items "$android_passed, $ios_passed, $tablet_not_checked")"
publish "an item the user accepted in an older record is no second try in a newer one" 3 \
  "M5: /qa left 0 unproven and 1 not checked in qa-$qa_runs: TC-002 on a tablet (no tablet was attached)" \
  --merge
never_says "the user is not asked for what they accepted as if /qa had tried again" \
  "For the user" "$WORK/publish.log"
qa_checked '[]' "" 0 "$(with_items "$android_passed, $ios_passed, $tablet_not_checked")"
publish "the same item left open again by the next /qa of the whole pull request is the user's" 3 \
  "M5: /qa of the whole pull request ran again and still left 0 unproven and 1 not checked in qa-$qa_runs: TC-002 on a tablet (no tablet was attached)" \
  --merge
says "and that stop is beyond what was agreed" "   For the user, beyond what was agreed: " \
  "$WORK/publish.log"
qa_checked '[]' "" 0 "$(with_items "$android_passed, $tablet_not_checked"',
  {"id": "TC-001 on a foldable", "verdict": "unproven",
   "reason": "the recording does not show the fold"}')"
publish "one item left open again beside one open for the first time is still the loop's" 3 \
  "M5: /qa left 1 unproven and 1 not checked in qa-$qa_runs: TC-002 on a tablet (no tablet was attached); TC-001 on a foldable (the recording does not show the fold)" \
  --merge
says "with an item unproven and one not checked the loop's line names both steps" \
  "   The loop goes on: an unproven item goes back to the work; $loop_restores" \
  "$WORK/publish.log"
qa_checked '[]' "" 1
publish "a record of counts alone is read by its counts: an older record left something open" 3 \
  "M5: /qa of the whole pull request ran again and still left 1 unproven and 0 not checked in qa-$qa_runs" \
  --merge
qa_checked '[]' "" 0 "$(with_items '{"id": "TC-001 on a watch", "verdict": "not_checked",
  "reason": "no watch was paired"}')"
publish "and an item is read as left open before by an older record of counts alone" 3 \
  "M5: /qa of the whole pull request ran again and still left 0 unproven and 1 not checked in qa-$qa_runs: TC-001 on a watch (no watch was paired)" \
  --merge

published_project origin
printf 'fun util() = 1\n' >src/util.kt
git add src/util.kt && git commit -q -m util && git push -q origin main
set_level pr
pr_work
pr_land "a landing to review" 0 "pull request: https://example.test/pull/1"
touch "$GH_STATE/review-422"
pr_review "a review whose comments on lines GitHub refuses" 3 "accepted (>= major): 1" \
  "$on_and_off_the_diff" "$accepted_and_rejected"
holds "it says so" grep -qF "422" "$WORK/run.log"
holds "it is posted again with every finding in its body" \
  jq_true 'any(.[]; .kind == "review" and (.body | contains("F-001") and contains("F-002")))' \
  "$GH_STATE/comments.json"
holds "and with none on a line" not jq_true 'any(.[]; .kind == "line")' "$GH_STATE/comments.json"

published_project origin
set_level pr
pr_work
printf '{"findings":[]}' >"$WORK/reviewer.json"
printf '{"verdicts":[]}' >"$WORK/maintainer.json"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/task.json --dry-run >"$WORK/run.log" 2>&1
check "--dry-run at pr reviews the uncommitted work" 0 "CLEAN — autotests green" $? "$WORK/run.log"
holds "and asks gh nothing" not test -e "$GH_STATE/calls"
pr_review "the autotests refuse work not committed" 1 "commit it with land.sh first"
touch "$GH_STATE/create-fails"
pr_land "a landing whose pull request could not be opened" 4 "could not open a pull request"
rm "$GH_STATE/create-fails"
pr_review "the autotests refuse a branch with no pull request: publish.sh opens it" 1 \
  "   The loop goes on: run publish.sh alone: it opens the pull request, or says what stops it"
says "they say that the branch has no pull request" \
  "AUTOTESTS REFUSED — task/T-001 has no open pull request into main" "$WORK/run.log"
never_says "and sends no one to the user for it" "For the user" "$WORK/run.log"
publish "publish.sh alone opens it" 0 "pull request: https://example.test/pull/1"
publish "a review of --dry-run stands for no review on the pull request" 3 \
  "M1: no review run of T-001 on https://example.test/pull/1" --check
printf '#!/bin/sh\nexit 1\n' >"$GH_REMOTE/hooks/pre-receive"
chmod +x "$GH_REMOTE/hooks/pre-receive"
pr_work
pr_land "a landing whose push fails" 4 "the push to origin failed"
rm "$GH_REMOTE/hooks/pre-receive"
pr_review "the autotests refuse a pull request behind HEAD" 1 \
  "is behind HEAD — run publish.sh alone, then run the autotests again"
publish "publish.sh alone pushes it" 0 "pull request: https://example.test/pull/1"
pr_review "then they run, and the review" 0 "CLEAN — autotests green"
# The remote branch moves to a commit this copy does not have.
elsewhere="$(GIT_AUTHOR_NAME=x GIT_AUTHOR_EMAIL=x@example.com \
  GIT_COMMITTER_NAME=x GIT_COMMITTER_EMAIL=x@example.com \
  git -C "$GH_REMOTE" commit-tree "task/T-001^{tree}" -p task/T-001 -m "someone else")"
git -C "$GH_REMOTE" update-ref refs/heads/task/T-001 "$elsewhere"
pr_review "a head pushed from elsewhere is the user's" 1 \
  "   For the user, only they can: bring the two together: that commit was pushed to "\
"task/T-001 from elsewhere"
says "they say which head the pull request has" \
  "the head of https://example.test/pull/1 is $elsewhere, which HEAD does not contain" \
  "$WORK/run.log"

published_project origin
set_level pr ASK_AFTER_RUNS=2
printf '#!/usr/bin/env bash\necho %s >"$1"\nexit 1\n' \
  "'{\"test\":{\"status\":\"fail\",\"blocking\":true,\"command\":\"false\",\"output\":\"red\"}}'" \
  >.review/gates.sh
pr_work
pr_land "red gates refuse a landing at pr" 3 "gates are red at landing time" --run "$WORK"
holds "a --run given at pr is said to be unused" printed "--run is not used"
pr_land "a second time too" 3 "gates are red at landing time"
pr_land "past ASK_AFTER_RUNS landings that did not commit, land.sh says what was red" 3 \
  "2 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=2): test red; test red"
says "and the loop's next step" \
  "   The loop goes on: run .review/gates.sh alone until it is green, then land with "\
"--past-limit --because" \
  "$WORK/land.log"
never_says "two red landings of the same work are no question" "the user" "$WORK/land.log"
pr_land "--past-limit without its reason is refused there too" 1 \
  '--past-limit at this stop needs --because "<what was mended>"' --past-limit
pr_land "a reason of blanks is no reason at a landing either" 1 \
  '--past-limit at this stop needs --because "<what was mended>"' --past-limit --because "  "
pr_land "--past-limit lands once more" 3 "gates are red at landing time" \
  --past-limit --because "the gate is mended"
landing_records "the landing records what passed the limit" \
  '.past_limit == true and .past_limit_kind == "loop" and .because == "the gate is mended"
   and .result == "red"'
cp "$WORK/gates.green" .review/gates.sh
pr_land "after it the count starts again" 0 "landed T-001 on task/T-001"
pr_work
pr_land "--past-limit below the limit is refused" 1 "only for a task at its limit" --past-limit
pr_land "--because without --past-limit is a usage error at a landing too" 1 \
  "--because goes with --past-limit" --because "the gate is mended"
pr_land "an empty --because without --past-limit is one at a landing too" 1 \
  "--because goes with --past-limit" --because ""

# land.sh reads its landings as review.sh reads its runs. At the limit, the newest three
# that failed the same way — the same gates red with the same output but for its
# numbers — each after a change of the work, are the loop's the first time: it finds
# the cause and lands with its reason. When the limit comes again with the gates red
# that way after such a landing, the reason did not hold, and that is the user's.
# Anything else is the loop's: the same work again, or other gates each time.
published_project origin
set_level pr ASK_AFTER_RUNS=3
red_at_landing() {
  printf '#!/usr/bin/env bash\necho %s >"$1"\nexit 1\n' \
    "'{\"test\":{\"status\":\"fail\",\"blocking\":true,\"command\":\"false\",\"output\":\"$1\"}}'" \
    >.review/gates.sh
}
# A landing a case needs before it, which its gates must refuse.
refused_landing() {
  local actual_exit
  "$LIB_DIR/land.sh" --task-file .review/task.json "$@" >"$WORK/land.log" 2>&1
  actual_exit=$?
  [ "$actual_exit" -eq 3 ] && grep -qF "condition 3: " "$WORK/land.log" \
    && ! grep -qF "since the count started" "$WORK/land.log" && return 0
  echo "FAIL  a landing on the way ($*): expected a refusal for its gates, "\
"got exit $actual_exit — log follows"
  sed 's/^/      /' "$WORK/land.log"
  FAILURES=$((FAILURES + 1))
}
for seconds in 6 7 9; do
  red_at_landing "the pickup test fails in ${seconds}s"
  pr_work
  refused_landing
done
landing_records "a landing records its work and what was red" \
  '(.work | type) == "string" and (.same | type) == "string" and .result == "red"
   and .past_limit_kind == null and .because == null
   and .stop == null'
pr_work
pr_land "three landings red the same way after changes stop the next" 3 \
  "3 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=3), the last 3 the same way after changes of the work: test red"
says "the first time that limit is the loop's, which finds the cause" \
  "   The loop goes on: the changes between those landings did not move it, and land.sh "\
"cannot tell fixes that do not close a failure from a machine that failed each time" \
  "$WORK/land.log"
says "it says what passes the limit" \
  'land with --past-limit --because "<what the cause was, and what was done about it>"' \
  "$WORK/land.log"
never_says "the same gates red the first time are no question" "the user" "$WORK/land.log"
pr_land "with no reason that limit is not passed" 1 \
  '--past-limit at this stop needs --because "<what the cause was, and what was done about it>"' \
  --past-limit
pr_land "the cause the loop found passes the limit" 3 "gates are red at landing time" \
  --past-limit --because "the build was stale and is made from nothing"
landing_records "and the landing records which stop it passed, and the reason" \
  '.stop == "same-end-after-changes" and .past_limit_kind == "loop"
   and .because == "the build was stale and is made from nothing" and .past_limit == true'
pass_of_the_landings="$(basename "$(dirname "$(newest_landing)")")"
for seconds in 3 4 5; do
  red_at_landing "the pickup test fails in ${seconds}s"
  pr_work
  refused_landing
done
pr_work
pr_land "the same gates red through three more changes after the loop's reason stop it again" 3 \
  "3 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=3), the last 3 the same way after changes of the work: test red"
says "it says which reason did not hold" \
  "test red — as before $pass_of_the_landings passed this limit with the loop's reason, which "\
"did not hold: the build was stale and is made from nothing" "$WORK/land.log"
says "another way is the loop's to find" \
  "   The loop goes on: the same gates stayed red through the cause the loop found and the fixes "\
"after it. Give the records" "$WORK/land.log"
never_says "which is no question" "For the user" "$WORK/land.log"
pr_land "with no reason that limit is not passed either" 1 "needs --because" --past-limit
pr_land "there is no flag for a decision of the user at a landing" 1 \
  "unknown argument: --user-decided" --past-limit --user-decided
pr_land "another way passes it" 3 "gates are red at landing time" \
  --past-limit --because "the gate is mended"
landing_records "and the landing records it" \
  '.past_limit_kind == "stuck" and .because == "the gate is mended"
   and .past_limit == true and .stop == "same-end-after-changes"'
for attempt in first second third; do
  refused_landing
done
pr_land "three landings red the same way on the same work are a retry, not a question" 3 \
  "3 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=3): test red; test red; test red"
says "the loop mends the gates" "   The loop goes on: run .review/gates.sh alone" "$WORK/land.log"
never_says "a retry is no question at a landing" "the user" "$WORK/land.log"
refused_landing --past-limit --because "the cache is cleared"
for output in "a is undefined" "b is undefined" "c is undefined"; do
  red_at_landing "$output"
  pr_work
  refused_landing
done
pr_work
pr_land "landings red with another output each time, after changes, are the loop's" 3 \
  "(ASK_AFTER_RUNS=3): test red; test red; test red"
never_says "what differs each time is no question" "the user" "$WORK/land.log"
refused_landing --past-limit --because "each was a defect of its own"
printf '#!/usr/bin/env bash\nexit 143\n' >.review/gates.sh
for attempt in first second third; do refused_landing; done
pr_land "gates that did not run are said as that" 3 \
  "(ASK_AFTER_RUNS=3): the gates did not run; the gates did not run; the gates did not run"
says "and are the loop's" "   The loop goes on: run .review/gates.sh alone" "$WORK/land.log"
# A landing recorded before land.sh kept its work and what was red is read as it is.
for record in .review/runs/land-*/landing.json; do
  jq 'del(.work, .same, .past_limit_kind, .because)' "$record" >"$record.old" \
    && mv "$record.old" "$record"
done
pr_land "landings recorded before their work was kept are read from what they left" 3 \
  "(ASK_AFTER_RUNS=3): the gates did not run; the gates did not run; the gates did not run"

# A gate that is red now and then, with landings that commit between, shows that the
# gates do go green: the newest three landings are read whatever came of them, and three
# that did not commit with others between them are no circle of the work.
published_project origin
set_level pr ASK_AFTER_RUNS=3
for attempt in first second third; do
  red_at_landing "the pickup test fails"
  pr_work
  refused_landing
  cp "$WORK/gates.green" .review/gates.sh
  [ "$attempt" = third ] \
    || pr_land "after the $attempt red landing the same work lands" 0 "landed T-001 on task/T-001"
done
pr_land "a gate red now and then, with landings that commit between, is no circle" 3 \
  "3 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=3): test red; test red; test red"
says "that limit is the loop's" "   The loop goes on: run .review/gates.sh alone" "$WORK/land.log"
never_says "a gate that goes green between is no question" "the user" "$WORK/land.log"

# A different end between starts the row again: after a landing that passed the limit with
# the loop's reason, a landing that commits, and then the same gates red three more times
# after changes, are the first time once more, and the loop's.
published_project origin
set_level pr ASK_AFTER_RUNS=3
for attempt in first second third; do
  red_at_landing "the pickup test fails"
  pr_work
  refused_landing
done
pr_work
refused_landing --past-limit --because "the service was down and is up again"
cp "$WORK/gates.green" .review/gates.sh
pr_land "after the loop's reason the work lands with green gates" 0 "landed T-001 on task/T-001"
for attempt in first second third; do
  red_at_landing "the pickup test fails"
  pr_work
  refused_landing
done
pr_work
pr_land "a landing that committed between starts the row again" 3 \
  "(ASK_AFTER_RUNS=3), the last 3 the same way after changes of the work: test red"
says "and that limit is the loop's again" \
  "   The loop goes on: the changes between those landings did not move it" "$WORK/land.log"
never_says "the first time after a landing that committed is no question" "the user" \
  "$WORK/land.log"

# Each of the three comes after a change: once a landing passed the limit with the loop's
# reason, the oldest of the newest three is compared with the landing before it as well,
# which is the one that passed when no other came between. A landing again on the work of
# the one that passed is a retry: the limit after it is the limit alone, the loop's, and
# the user's comes when the limit is there again with three landings after changes.
published_project origin
set_level pr ASK_AFTER_RUNS=3
for attempt in first second third; do
  red_at_landing "the pickup test fails"
  pr_work
  refused_landing
done
pr_work
refused_landing --past-limit --because "the build was stale and is made from nothing"
pass_of_the_landings="$(basename "$(dirname "$(newest_landing)")")"
refused_landing
for attempt in second third; do
  pr_work
  refused_landing
done
pr_work
pr_land "a landing again on the work of the one that passed the limit is none of the three" 3 \
  "3 landings of T-001 failed at or after their gates since the count started "\
"(ASK_AFTER_RUNS=3): test red; test red; test red"
says "the limit after such a retry is the loop's" \
  "   The loop goes on: run .review/gates.sh alone" "$WORK/land.log"
never_says "two landings after a change since the loop's reason are no question" "the user" \
  "$WORK/land.log"
pr_land "the loop's reason passes the limit after such a retry" 3 \
  "gates are red at landing time" --past-limit --because "the cache is cleared"
landing_records "and that landing records that it passed the limit alone" \
  '.stop == "landings" and .past_limit_kind == "loop" and .because == "the cache is cleared"'
for attempt in first second third; do
  pr_work
  refused_landing
done
pr_work
pr_land "three landings since, each after a change, stop it again" 3 \
  "test red — as before $pass_of_the_landings passed this limit with the loop's reason, which "\
"did not hold: the build was stale and is made from nothing"
says "and the landing says that another way is needed" \
  "   The loop goes on: the same gates stayed red through the cause "\
"the loop found and the fixes after it" "$WORK/land.log"

# The landing of land.sh below the pull request levels is such a record: the new task
# under the id starts its own count.
published_project origin
set_level on ASK_AFTER_RUNS=1
git switch -q -c work
reviewed_change
step "the landing of the task" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json --run "$run"
sleep 1
pr_work
pr_review "a task under the id of one that land.sh landed has its own count" 0 \
  "CLEAN — autotests green"

# At the pull request levels the squash of the merge is that record, and a commit of
# land.sh on the branch of the pull request is none: the reviews and the landings of the
# task that merged are not counted for the new task under its id.
published_project origin
set_level merge ASK_AFTER_RUNS=2
red_at_landing "the pickup test fails"
pr_work
refused_landing
cp "$WORK/gates.green" .review/gates.sh
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked
step "the merge of the task" "$WORK/publish.log" \
  "$LIB_DIR/publish.sh" --task-file .review/task.json --merge
sleep 1
pr_work
step "the landing of the new task" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly
run_records "the first review of a task under the id of one that merged is the first of its count" \
  '.count == 1'
red_at_landing "the pickup test fails"
pr_work
refused_landing
cp "$WORK/gates.green" .review/gates.sh
pr_land "a red landing of the task that merged is none of the new task" 0 \
  "landed T-001 on task/T-001"

# On the pull request the summary of a run counts reviews, and says what passed a stop.
published_project origin
set_level pr ASK_AFTER_RUNS=3
pr_work
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review "a review of the pull request is its first review" 0 "CLEAN — autotests green"
holds "the summary on the pull request counts reviews" posted "Review 1 of 3 (ASK_AFTER_RUNS)."
printf '#!/usr/bin/env bash\necho %s >"$1"\nexit 1\n' \
  "'{\"test\":{\"status\":\"fail\",\"blocking\":true,\"command\":\"false\",\"output\":\"red\"}}'" \
  >.review/gates.sh
pr_review "a run with red gates on the pull request makes no review" 2 "GATES RED"
holds "and its status says so" status_is loop/test failure
cp "$WORK/gates.green" .review/gates.sh
answer_is_wrong="{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()')]}"
accepted="{\"verdicts\": [$(pr_verdict F-001 accept no-rule-fired)]}"
pr_review "the second review accepts a finding" 3 "accepted (>= major): 1" \
  "$answer_is_wrong" "$accepted"
holds "the red run between is not counted" posted "Review 2 of 3 (ASK_AFTER_RUNS)."
pr_review "and so does the third" 3 "accepted (>= major): 1" "$answer_is_wrong" "$accepted"
pr_review "at the limit of reviews the pull request gets no run" 6 \
  "LIMIT OF REVIEWS — T-001 has had 3 reviews since the count started, 7 runs in all" \
  "$answer_is_wrong" "$accepted"
printf '%s' "$answer_is_wrong" >"$WORK/reviewer.json"
printf '%s' "$accepted" >"$WORK/maintainer.json"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/task.json --past-limit \
  --because "each was a defect of its own." >"$WORK/run.log" 2>&1
check "the loop's reason passes the limit on the pull request" 3 "accepted (>= major): 1" $? \
  "$WORK/run.log"
holds "the summary of a run past the limit says why" posted \
  "The limit was passed on the loop's judgement: each was a defect of its own."
holds "with one full stop" not posted "its own.."
# The same finding after each of two fixes, each landed on the pull request: a circle.
for fix in first second; do
  pr_work
  step "the landing of the $fix fix" "$WORK/land.log" \
    "$LIB_DIR/land.sh" --task-file .review/task.json
  pr_review "the review after the $fix fix accepts the finding again" 3 \
    "   again after a change: F-001 src/answer.kt:1" "$answer_is_wrong" "$accepted"
done
pr_review "on the pull request too a third time in a row the loop stops" 6 \
  "CHECK REPEATS — nearby findings in three reviews of T-001" \
  "$answer_is_wrong" "$accepted"
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/task.json --past-limit --because "another way" \
  >"$WORK/run.log" 2>&1
check "with another way the pull request is reviewed again" 3 \
  "accepted (>= major): 1" $? "$WORK/run.log"
holds "and the summary says why the stop was passed" posted \
  "The stop was passed on the loop's judgement: another way."

# A failure of /qa at the pull request levels: item M5 says the same as condition 7.
ready_pr origin merge
qa_checked '[{"case": "TC-001"}]'
publish "at merge too a /qa failure is the loop's to fix" 3 "   The loop goes on: fix it" --merge
holds "there it is item M5 of the merge" grep -qF \
  "M5: a /qa failure without an end-to-end test seen red, then green: TC-001" "$WORK/publish.log"
holds "and its refusal names no user" not grep -qF "the user" "$WORK/publish.log"
holds "there too pr-post.sh qa said first that the failing case is the loop's" grep -qF \
  "   The loop goes on: have /qa write the case of TC-001, then fix it" "$WORK/qa.log"
holds "the status of /qa gives the reason, and not whose turn it is" \
  jq_true --arg sha "$(git rev-parse HEAD)" '
    [.[] | select(.sha == $sha and .context == "loop/qa")] | last
    | .state == "failure" and .description
        == "a /qa failure without an end-to-end test seen red, then green: TC-001"' \
  "$GH_STATE/statuses.json"

# The record of /qa at the pull request levels: one whose items do not hold stops the
# merge where the description is written, which reads every record of the task.
ready_pr origin merge
cp ".review/runs/qa-$qa_runs/qa.json" "$WORK/qa.json"
jq '. + {items: [{id: "TC-001", verdict: "pass"}, {id: "the build", verdict: "pass"}]}' \
  "$WORK/qa.json" >".review/runs/qa-$qa_runs/qa.json"
publish "at merge a /qa record whose items do not match its counts stops the merge" 1 \
  "its items do not hold" --merge
holds "and it says which record, and what" grep -qF \
  ".review/runs/qa-$qa_runs/qa.json: 2 item(s) say pass and counts.pass is 3" "$WORK/publish.log"
holds "nothing is merged on such a record" not gh_called "pr merge"
jq '. + {items: [{id: "TC-001", verdict: "pass"}, {id: "TC-002", verdict: "pass"},
                 {id: "the build", verdict: "pass"}]}' \
  "$WORK/qa.json" >".review/runs/qa-$qa_runs/qa.json"
publish "with the items its counts give, it merges" 0 "merged T-001" --merge

# What /qa left, at the pull request levels: pr-post.sh qa says it first, then posts the
# report. What nothing written describes is asked there, once, and holds no merge: --check
# and the merge end with a line that names it and says that it is not asked again there,
# and the description of the pull request carries it.
ends_with() { tail -1 "$1" | grep -qF -- "$2"; }
what_should_be="For the user, what should be: a double tap on a shelf opens it twice (Shelves)"
double_tap_seen='{"behaviour_without_requirement":
  [{"what": "a double tap on a shelf opens it twice", "where": "Shelves"}]}'
ready_pr origin merge
qa_recorded '[]' "" 0 "$double_tap_seen"
pr_post "at the pull request levels pr-post.sh qa says what /qa left too" 0 \
  "   $what_should_be — /qa saw it" qa "$qa_folder"
says "right after /qa is where the question is asked" \
  "no requirement, exit criterion or case says what should happen: ask it once, in their words"
holds "it says so before it asks gh for anything" \
  [ "$(grep -n -m1 -F "$what_should_be" "$WORK/post.log" | cut -d: -f1)" -lt \
    "$(grep -n -m1 -F "report of $(basename "$qa_folder") posted" "$WORK/post.log" | cut -d: -f1)" ]
holds "then it posts the report" posted "<!-- loop:qa $(basename "$qa_folder") -->"
holds "the description of the pull request carries the question" \
  jq_true --arg line "- $what_should_be" '.[0].body | contains($line)' "$GH_STATE/prs.json"
publish "what nothing written describes leaves the pull request ready to merge" 0 \
  "ready to merge" --check
holds "--check ends with the question" ends_with "$WORK/publish.log" "   $what_should_be"
says "--check names it, and says that it is not asked again there" \
  "$what_should_be $not_asked_again" "$WORK/publish.log"
never_says "nothing at --check tells the loop to ask it" "ask it" "$WORK/publish.log"
publish "what nothing written describes does not hold the merge" 0 "merged T-001" --merge
holds "the merge ends with it" ends_with "$WORK/publish.log" "   $what_should_be"
holds "and says it once" [ "$(grep -cF "$what_should_be" "$WORK/publish.log")" -eq 1 ]
says "the merge names it, and says that it is not asked again there" \
  "$what_should_be $not_asked_again" "$WORK/publish.log"
never_says "nothing at the merge tells the loop to ask it" "ask it" "$WORK/publish.log"
cp "$qa_folder/qa.json" "$WORK/qa.json"
jq '. + {items: [{id: "TC-001", verdict: "pass"}]}' "$WORK/qa.json" >"$qa_folder/qa.json"
pr_post "at the pull request levels a record that does not hold is posted nowhere" 1 \
  "qa.json does not hold: 1 item(s) say pass and counts.pass is 3" qa "$qa_folder"

# A landing that commits says it after the line of its commit.
published_project origin
git checkout -q -b feature || fail_setup "feature branch of a landing that commits"
jq -n --argjson seen "$double_tap_seen" '{task: "T-001", failures: []} + $seen' \
  >.review/runs/0-qa-T-001/qa.json
land_change "a landing that commits says what nothing written describes" 0 \
  "   $what_should_be" on
holds "after the line of the commit" ends_with "$WORK/land.log" "   $what_should_be"
says "a landing that commits names it too, and says that it is not asked again there" \
  "$what_should_be $not_asked_again" "$WORK/land.log"
never_says "and nothing there tells the loop to ask it" "ask it" "$WORK/land.log"

# part: comments
# ---- what people wrote, and a read that failed -------------------------------

# A failed read of the comments is told by the exit code of each request, never by a
# word in what was read: a comment may quote the log of a build.
published_project origin
set_level merge
pr_work
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review "a rejected finding whose evidence quotes the log of a build" 0 "rejected          : 1" \
  "{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()' \
    | jq -c '.evidence = "the log of the run says BUILD FAILED in 6s"')]}" \
  "{\"verdicts\": [$(pr_verdict F-001 reject contradicts-green-gate)]}"
holds "it is posted on its line, with those words" \
  jq_true 'any(.[]; .kind == "line" and .path == "src/answer.kt"
              and (.body | contains("BUILD FAILED in 6s")))' "$GH_STATE/comments.json"
qa_checked
publish "the loop's own comment that quotes BUILD FAILED does not stop the merge" 0 \
  "merged T-001" --merge

ready_pr origin merge
a_person_comments_on_line src/answer.kt 1 "The step fails: the log says BUILD FAILED in 6s."
on_line="$(jq -r '[.[] | select(.body | startswith("The step fails"))][0].id' \
  "$GH_STATE/comments.json")"
pr_post "a person's comment on a line that says BUILD FAILED is read like any other" 0 \
  "BUILD FAILED in 6s" comments
publish "the merge waits for its answer, and for nothing else" 5 "are not settled" --merge
holds "the read of the comments did not fail" not grep -qF "could not read" "$WORK/publish.log"
printf 'The step passes now: the build is green.\n' >"$WORK/reply.md"
pr_post "the loop answers it as fixed" 0 "reply to $on_line (fixed) posted" \
  reply "$on_line" fixed "$WORK/reply.md"
printf 'comments|reviews' >"$GH_STATE/api-fails"
publish "when gh cannot read the comments, the merge says so" 1 \
  "gh could not read the comments of https://example.test/pull/1" --merge
pr_post "and so does pr-post.sh comments" 1 \
  "gh could not read the comments of https://example.test/pull/1" comments
for request in 'issues/.*/comments' 'pulls/.*/reviews' 'pulls/.*/comments'; do
  printf '%s' "$request" >"$GH_STATE/api-fails"
  publish "one request of the three failing is enough: $request" 1 \
    "gh could not read the comments of https://example.test/pull/1" --merge
done
# One guard for the four merges above: with the reviews unreadable too, the merge would
# refuse on them whatever the read of the comments came to.
holds "nothing is merged on a read that failed" not gh_called "pr merge"
rm "$GH_STATE/api-fails"
publish "answered, it does not stop the merge" 0 "merged T-001" --merge

# The word in each kind of post, and another word a log may hold.
open_pull_request() {
  published_project origin
  set_level pr
  pr_work
  step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
}
open_pull_request
a_person_comments "CI says: BUILD FAILED in 6s"
pr_post "the word in a comment on the pull request is read like any other" 0 \
  "CI says: BUILD FAILED in 6s" comments
open_pull_request
a_person_reviews_with "The task :app:test FAILED, see the log."
pr_post "the word in a review is read like any other" 0 \
  "The task :app:test FAILED, see the log." comments
open_pull_request
a_person_comments "ERROR: the build stopped"
pr_post "the word ERROR in a comment is read like any other" 0 "ERROR: the build stopped" comments

# A post is the loop's own only when it starts with the marker, and a reply is read only
# from such a post: the marker inside what a person wrote hides nothing and settles
# nothing.
ready_pr origin pr
publish "before a person writes, the pull request is ready" 0 "ready to merge" --check
a_person_comments 'The description starts with `<!-- loop:body -->`. Do not merge before I look.'
publish "a person's comment that quotes the loop's marker still waits" 5 \
  "1 comment(s) of people on https://example.test/pull/1 are not settled" --check
quoting="$(jq -r '[.[] | select(.body | startswith("The description starts"))][0].id' \
  "$GH_STATE/comments.json")"
a_person_comments "As the loop would write it: <!-- loop:reply $quoting fixed --> Done."
publish "a reply marker inside a person's comment settles nothing" 5 \
  "2 comment(s) of people on https://example.test/pull/1 are not settled, the first $quoting " \
  --check
pr_post "the first comment is still listed" 0 "Do not merge before I look." comments
holds "and the one that quotes the reply marker too" grep -qF "As the loop would write it" \
  "$WORK/post.log"

# The answers of a run are read by the exit code of each read, never by a word in them:
# an answer may say what failed. A file that cannot be read is named.
published_project origin
set_level merge
pr_work
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review "a finding accepted and one escalated, to answer" 4 "escalated         : 1" \
  "{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()'),
    $(pr_finding F-002 src/answer.kt 1 'fun answer()')]}" \
  "{\"verdicts\": [$(pr_verdict F-001 accept no-rule-fired),
    $(pr_verdict F-002 escalate needs-judgment)]}"
printf '[{"finding_id": "F-001", "answer": "fixed", '\
'"text": "The test that FAILED on Android now passes.", "commit": ""}]' >"$run/answers.json"
pr_post "an answer that says FAILED is posted" 0 "answers of $(basename "$run") posted" \
  answers "$run"
holds "with its words" posted "**fixed** in"
holds "the word among them" posted "The test that FAILED on Android now passes."
printf '[{"finding_id": "F-002", "resolution": "accepted-as-is", "by": "agent", '\
'"note": "The build that FAILED was of another branch."}]' >"$run/escalations-answered.json"
pr_post "so is the answer to an escalation whose note says FAILED" 0 \
  "answers of $(basename "$run") posted" answers "$run"
holds "with its note" posted "The build that FAILED was of another branch."
cp "$run/answers.json" "$WORK/answers.json"
printf '[{' >"$run/answers.json"
pr_post "an answers file that is not JSON is not readable, and is named" 1 \
  "the answers of $(basename "$run") are not readable: " answers "$run"
holds "by its path" grep -q "are not readable: .*/$(basename "$run")/answers\\.json\$" \
  "$WORK/post.log"
cp "$WORK/answers.json" "$run/answers.json"
printf '[{' >"$run/escalations-answered.json"
pr_post "nor is a file of answered escalations that is not JSON, and it is named" 1 \
  "the answers of $(basename "$run") are not readable: " answers "$run"
holds "by its path too" \
  grep -q "are not readable: .*/$(basename "$run")/escalations-answered\\.json\$" \
  "$WORK/post.log"
holds "neither posted anything again" \
  posted_count_is "<!-- loop:answer $(basename "$run") F-001 -->" 1

# Whether a reply is there already is read too, not taken from a read that failed: a
# reply that cannot be looked for is not posted a second time.
open_pull_request
a_person_comments "Is 42 the answer the requirements ask for?"
asked="$(jq -r '[.[] | select(.body | startswith("Is 42 the answer"))][0].id' \
  "$GH_STATE/comments.json")"
printf 'It is: REQUIREMENTS.md, "Answer".\n' >"$WORK/reply.md"
pr_post "a reply to a comment on the pull request" 0 \
  "reply to $asked (not-a-problem) posted" reply "$asked" not-a-problem "$WORK/reply.md"
printf 'issues/.*/comments' >"$GH_STATE/api-read-fails"
pr_post "a reply that cannot be looked for is not posted twice" 1 \
  "gh could not read the comments of https://example.test/pull/1" \
  reply "$asked" not-a-problem "$WORK/reply.md"
holds "the reply is there once" \
  posted_count_is "<!-- loop:reply $asked not-a-problem -->" 1
rm "$GH_STATE/api-read-fails"
pr_post "looked for again when gh answers, it is found" 0 "no second one" \
  reply "$asked" not-a-problem "$WORK/reply.md"
holds "and is still there once" \
  posted_count_is "<!-- loop:reply $asked not-a-problem -->" 1

# part: merge
# ---- merge -----------------------------------------------------------------

published_project origin
merged_change "merge with clean checks merges" 0 "merged T-001"
holds "it merges by URL" gh_called "pr merge https://example.test/pull/1 "
holds "it merges with a squash, never a merge commit" gh_called " --squash "
holds "it merges the commit it checked" gh_called "--match-head-commit"
holds "it deletes the branch of the task" gh_called "--delete-branch"
holds "it ends on the base branch" on_branch main
holds "the base branch here is the one on the remote" remote_is main "$(git rev-parse main)"
holds "the base branch gets one commit of the task" \
  [ "$(git rev-list --count "$(git rev-parse main^)..main")" = 1 ]
holds "that commit is the task, with the audit trailers" \
  test "$(git log -1 --format=%s main)" = "T-001: Answer 42"
holds "the base branch carries the Task-Id trailer" \
  test -n "$(git log main --format=%B --grep='Task-Id: T-001')"
holds "and the runs it rests on" \
  test -n "$(git log main --format=%B --grep='^Review-Runs: 1, last ')"
holds "the remote branch is gone" not remote_has task/T-001
holds "the local branch is gone" not local_has task/T-001
publish "publish.sh refuses on a protected branch" 3 "protected branch"

published_project origin
touch "$GH_STATE/moves-the-checkout"
merged_change "merge works with a gh that moves the checkout itself" 0 "merged T-001"
holds "it still ends on the base branch" on_branch main

published_project origin
touch "$GH_STATE/fails-after-merge"
merged_change "a merge gh fails to tidy up after is still a merge" 0 "merged T-001"
holds "that merge ends on the base branch" on_branch main
holds "that says the remote branch may be left" printed "did not finish tidying up"
holds "that merge leaves the remote branch, which gh deletes last" remote_has task/T-001

published_project origin
git switch -q -c develop
git push -q origin develop
start="$(git rev-parse main)"
merged_change "merge into a BASE_BRANCH" 0 \
  "merged T-001: https://example.test/pull/1 into develop" BASE_BRANCH=develop
holds "it ends on that branch" on_branch develop
holds "that branch here is the one on the remote" remote_is develop "$(tip_of develop)"
holds "main is not touched" remote_is main "$start"

published_project origin
git tag main
git push -q origin refs/tags/main
merged_change "merge with a tag named like the base branch" 0 "merged T-001"
holds "the base branch here takes the merge, not the tag" remote_is main "$(tip_of main)"

published_project origin
printf 'none\n' >"$GH_STATE/checks"
merged_change "merge in a repository with no checks but the loop's merges" 0 "merged T-001"

published_project origin
printf 'skipped\n' >"$GH_STATE/checks"
merged_change "skipped checks do not stop a merge" 0 "merged T-001"

polling_publish() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  set -- "$LIB_DIR/publish.sh" --task-file .review/task.json "$@"
  # Limit real time too, even if a defect removes sleep from the polling loop.
  local BASH_ENV="$WORK/poll-clock"
  export BASH_ENV
  set -- python3 -c 'import os, signal, sys; signal.alarm(300); os.execv(sys.argv[1], sys.argv[1:])' "$@"
  "$@" >"$WORK/publish.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/publish.log"
}

# The stand-in advances on each query. Advance time on each sleep too, so a
# loaded test host cannot spend the whole polling budget reading the first reply.
cat >"$WORK/poll-clock" <<'CLOCK'
unset BASH_ENV SECONDS
SECONDS=0
sleep() {
  case "$1" in ''|0|*[!0-9]*) exit 98 ;; esac
  SECONDS=$((SECONDS + $1))
  printf '%s\n' "$SECONDS" >>"$GH_STATE/polls"
}
CLOCK

published_project origin
printf 'none\npending\n' >"$GH_STATE/checks"
reviewed_pull_request merge CHECKS_WAIT=3
polling_publish "checks still pending after CHECKS_WAIT stop the merge" 5 \
  "checks are pending" --merge
holds "a merge never beats the checks to it" not gh_called "pr merge"
holds "polling stops at the deadline" gh_count_is "pr checks" 3
holds "the retries used the configured budget" awk 'NR > 1 && last >= 3 { exit 1 }
  { last = $1 } END { if (last < 3) exit 1 }' "$GH_STATE/polls"

published_project origin
printf 'none\npending\npassed\n' >"$GH_STATE/checks"
reviewed_pull_request merge CHECKS_WAIT=5
polling_publish "checks that appear and finish within CHECKS_WAIT merge in one run" 0 \
  "merged T-001" --merge
holds "it waited through both states" gh_count_is "pr checks" 3

published_project origin
printf 'none\nnone\npassed\n' >"$GH_STATE/checks"
printf 'THRESHOLD=major\nASK_AFTER_RUNS=100\nLANDING=merge\n' >.review/land.conf
pr_work
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked
polling_publish "a land.conf with no CHECKS_WAIT still gives checks time to appear" 0 "merged T-001" \
  --merge
holds "it asked until they did" gh_count_is "pr checks" 3

published_project origin
land_change "a CHECKS_WAIT that is no number refuses" 3 "CHECKS_WAIT=soon" merge CHECKS_WAIT=soon
holds "that refusal stays on main" on_branch main

published_project origin
printf 'pending\n' >"$GH_STATE/checks"
merged_change "merge with pending checks stops short of the merge" 5 \
  "checks are pending on https://example.test/pull/1"
holds "pending checks do not merge" not gh_called "pr merge"
holds "pending checks stay on the branch" on_branch task/T-001
printf 'failing\n' >"$GH_STATE/checks"
publish "publish.sh waits on failing checks" 5 "checks are failing on https://example.test/pull/1" \
  --merge
holds "failing checks do not merge" not gh_called "pr merge"
printf 'cancelled\n' >"$GH_STATE/checks"
publish "a cancelled check did not pass" 5 "checks are failing on https://example.test/pull/1" \
  --merge
holds "a cancelled check does not merge" not gh_called "pr merge"
printf 'cancelled+pending\n' >"$GH_STATE/checks"
publish "a cancelled check says so before a pending one" 5 \
  "checks are failing on https://example.test/pull/1" --merge
printf 'unknown\n' >"$GH_STATE/checks"
publish "a check of a kind nobody knows did not pass" 5 \
  "checks are failing on https://example.test/pull/1" --merge
holds "that check does not merge" not gh_called "pr merge"
printf 'passed\n' >"$GH_STATE/checks"
on_pull_request 1 '.reviewDecision = "CHANGES_REQUESTED"'
publish "publish.sh waits on requested changes" 5 \
  "changes are requested on https://example.test/pull/1" --merge
holds "requested changes do not merge" not gh_called "pr merge"
on_pull_request 1 '.reviewDecision = "APPROVED"'
touch "$GH_STATE/view-fails"
publish "an unreadable review decision stops the merge" 1 "could not read the review decision" \
  --merge
holds "an unreadable review decision does not merge" not gh_called "pr merge"
rm "$GH_STATE/view-fails"
touch "$GH_STATE/refuses-merge"
publish "a merge gh refuses waits with its reason" 5 "the base branch policy prohibits the merge" \
  --merge
says "trying the merge again is the loop's" \
  "   The loop goes on: gh's reason is above; where it is that main went on, merge main into "\
"task/T-001, then publish.sh, the autotests, a review and /qa again; otherwise run publish.sh "\
"--merge again once the reason no longer holds" "$WORK/publish.log"
on_pull_request 1 '.mergeable = "CONFLICTING"'
publish "a merge gh refuses for a conflict is the loop's: the full cycle lets the agent merge" 5 \
  "   The loop goes on: merge main into task/T-001, a merge and never a rebase: the pull "\
"request conflicts with it" --merge
on_pull_request 1 '.mergeable = "MERGEABLE"'
rm "$GH_STATE/refuses-merge"
publish "publish.sh finishes the merge once nothing stands in the way" 0 "merged T-001" --merge
holds "the waiting opened one pull request" gh_count_is "pr create" 1

ready_pr origin merge
touch "$GH_STATE/pushes-at-view"
publish "a pull request that is ahead of HEAD waits" 5 \
  "   For the user, only they can: bring the two together: that commit was pushed to "\
"task/T-001 from elsewhere" --merge
says "its line says which head the pull request has" \
  "PUBLISHING WAITS — the head of https://example.test/pull/1 is " "$WORK/publish.log"
holds "that commit is not merged" not gh_called "pr merge"

# The other way round: this copy is ahead of the pull request, by a landing of the loop's
# files whose push failed. The work is the work the review saw.
ready_pr origin merge
printf '#!/bin/sh\nexit 1\n' >"$GH_REMOTE/hooks/pre-receive"
chmod +x "$GH_REMOTE/hooks/pre-receive"
printf '# Tracker\n\n- T-001 done\n' >TASK_TRACKER.md
pr_land "a landing of the loop's files whose push fails" 4 "the push to origin failed"
rm "$GH_REMOTE/hooks/pre-receive"
publish "a pull request that is behind HEAD is the loop's to push" 5 \
  "   The loop goes on: run publish.sh alone, which pushes it, then publish.sh --merge again" \
  --merge
never_says "and nothing of it goes to the user" "For the user" "$WORK/publish.log"
holds "nothing is merged meanwhile" not gh_called "pr merge"
publish "publish.sh alone pushes what the landing could not" 0 \
  "pull request: https://example.test/pull/1"
publish "and then it merges" 0 "merged T-001" --merge

ready_pr origin merge
touch "$GH_STATE/pushes-at-checks"
publish "a push during the wait for checks stops the merge: the loop never saw that head" 5 \
  "loop/build is not posted" --merge
holds "that commit does not reach the base branch" not remote_log_has main "someone else"

ready_pr origin merge
touch "$GH_STATE/pushes-at-merge"
publish "a push just before the merge is not merged: gh is told the head checked" 5 \
  "gh did not merge" --merge
holds "that push does not reach the base branch" not remote_log_has main "someone else"

# A task introduced after landing must not be published silently, even after squash.
published_project origin
git commit -q --allow-empty -m numeric -m "Task-Id: 001" || fail_setup "numeric task"
numeric_tasks() (
  . "$LIB_DIR/common.sh"
  other_tasks_on HEAD~1 "$1"
)
holds "numeric identifiers retain leading zeroes" [ "$(numeric_tasks 1)" = "001 " ]
holds "the identical numeric identifier is excluded" [ -z "$(numeric_tasks 001)" ]

for integration in clean altered; do
  published_project origin
  set_level pr
  git switch -q -c task/T-001 && pr_work && git add src/answer.kt &&
    git commit -q -m landed -m "Task-Id: T-001" || fail_setup "land task before integration"
  git switch -q main && echo base >progress && git add progress && git commit -q -m progress &&
    git push -q origin main && git switch -q task/T-001 &&
    git merge -q --no-commit main || fail_setup "prepare integration"
  if [ "$integration" = altered ]; then
    echo extra >unreviewed && git add unreviewed || fail_setup "alter integration"
  fi
  git commit -q -m integrate || fail_setup "commit integration"
  task_with_id T-001
  if [ "$integration" = altered ]; then
    publish "unreviewed files on a merge stop publication" 3 "unverified merge after landing"
    holds "the altered integration stays local" not remote_has task/T-001
  else
    publish "a clean integration of the base can be published" 0 "pull request: https://example.test/pull/1"
  fi
done

published_project origin
set_level pr
git switch -q -c task/T-001 && pr_work && git add src/answer.kt &&
  git commit -q -m parent -m "Task-Id: T-001" || fail_setup "parent commit"
parent_head="$(git rev-parse HEAD)"
git switch -q -c task/T-002 && git commit -q --allow-empty -m child -m "Task-Id: T-002" ||
  fail_setup "child commit"
task_with_id T-002
publish "no undeclared parent at pr" 3 "unexpected tasks before publication: T-001"
holds "neither task was pushed" not remote_has task/T-002
holds "no PR was created" not gh_called 'pr create'
for update in earlier latest; do
  git switch -q task/T-001 && echo "$update" >parent-update && git add parent-update &&
    git commit -q -m "$update" -m "Task-Id: T-001" && git switch -q task/T-002 &&
    git merge -q --no-edit task/T-001 || fail_setup "update predecessor"
done
parent_head="$(git rev-parse task/T-001)"
git switch -q main && echo base >progress && git add progress && git commit -q -m progress &&
  git merge -q --squash task/T-001 && git commit -q -m squash &&
  git push -q origin main && git switch -q task/T-002 && git merge -q --no-edit main ||
  fail_setup "integrate squash"
set_level merge
publish "a squash alone does not declare a parent at merge" 3 "unexpected tasks before publication: T-001"
holds "the child stays local" not remote_has task/T-002
holds "the child still has no PR" not gh_called 'pr create'

# Exercise the shared resolver and history check together on real Git objects.
mkdir -p "$WORK/predecessor"
cat >"$WORK/predecessor/gh" <<'EOF'
#!/bin/sh
case "$2" in
  */pulls\?head=*) if [ -f "$GH_STATE/closed-child" ]; then
                     jq -s '[.]' "$GH_STATE/closed-child"
                   else echo '[[]]'; fi ;;
  */pulls/2) cat "$GH_STATE/closed-child" ;;
  */pulls/1) cat "$GH_STATE/parent.json" ;;
  *) exit 1 ;;
esac
EOF
chmod +x "$WORK/predecessor/gh"
parent_history() (
  . "$LIB_DIR/common.sh"
  local TASK_FILE=.review/child.json REMOTE=origin TASK_ID=T-002
  export PATH="$WORK/predecessor:$PATH"
  jq -n --arg head "$parent_head" '{id:"T-002",predecessor:{task:"T-001",number:1,head:$head}}' \
    >"$TASK_FILE" || exit 1
  jq -n --arg repo "$(remote_repository origin)" --arg head "$parent_head" --arg base "$1" \
    --argjson merged "$2" --arg commit "$3" --arg state "${5:-closed}" '
    {full_name:$repo} as $repo |
    {number:1,state:$state,draft:false,merged:$merged,merge_commit_sha:$commit,
     base:{repo:$repo,ref:$base},head:{repo:$repo,ref:"task/T-001",sha:$head}}' \
    >"$GH_STATE/parent.json" || exit 1
  dependency_target main task/T-002 land || exit 1
  [ "$PR_TARGET" = main ] && [ "$VERIFIED_PARENT" = "$4" ] || exit 1
  other_tasks_on refs/remotes/origin/main T-002 "$VERIFIED_PARENT"
)
null_predecessor() (
  . "$LIB_DIR/common.sh"
  export PATH="$WORK/predecessor:$PATH"
  printf '%s\n' '{"predecessor":null}' >.review/null.json
  python3 "$LIB_DIR/predecessor.py" "$(remote_repository origin)" origin main task/T-002 \
    T-002 .review/null.json publish
)
null_predecessor >"$WORK/null-parent.log" 2>&1
check "a null declaration cannot release a child" 1 "Expected a predecessor record" $? "$WORK/null-parent.log"
squash="$(git rev-parse main)"
holds "the verified squash releases only its parent" \
  [ "$(parent_history main true "$squash" "$parent_head" && echo accepted)" = accepted ]
from_parent() (
  . "$LIB_DIR/common.sh"
  integration_source "$1" main "$2"
)
holds "an earlier parent update stays verified after squash" from_parent "$parent_head^" "$parent_head"
holds "an undeclared update stays outside the destination" not from_parent "$parent_head^" ""
holds "a child merge is not a parent update" not from_parent HEAD "$parent_head"
holds "an unmerged PR cannot attest to a squash" not parent_history main false "$squash" "$parent_head"
holds "a squash needs a reachable integration" not parent_history main true "" "$parent_head"
holds "the same task id with a different tree is no squash" \
  not parent_history main true "$(git rev-parse main^)" "$parent_head"
git commit -q --allow-empty -m extra -m "Task-Id: T-003" || fail_setup "foreign commit"
holds "another task stays visible after verified squash" \
  [ "$(parent_history main true "$squash" "$parent_head")" = "T-003 " ]

git switch -q -c side main && git commit -q --allow-empty -m side &&
  git switch -q task/T-002 && git merge -q --no-ff side -m merged -m "Task-Id: T-004" ||
  fail_setup "foreign merge"
holds "another task stays visible on a merge commit" \
  [ "$(parent_history main true "$squash" "$parent_head")" = "T-003 T-004 " ]

lost_declaration() (
  . "$LIB_DIR/common.sh"
  local TASK_ID=T-002 TASK_FILE="" REMOTE=origin TASK_COMMIT
  TASK_COMMIT="$(git commit-tree HEAD^{tree} -p HEAD -m child -m "Task-Id: T-002
Task-Predecessor: T-001 1 $parent_head")" || exit 2
  if [ -n "${2:-}" ]; then
    TASK_COMMIT="$(git commit-tree HEAD^{tree} -p "$TASK_COMMIT" -m update -m "$2")" || exit 2
  fi
  local next_pin
  for next_pin in "${@:4}"; do
    TASK_COMMIT="$(git commit-tree HEAD^{tree} -p "$TASK_COMMIT" -m update -m "Task-Id: T-002
Task-Predecessor: T-001 1 $next_pin")" || exit 2
  done
  local checkout="$WORK/fresh-child-$1-${3:-original}"
  git worktree add -q --detach "$checkout" "$TASK_COMMIT" || exit 2
  cd "$checkout" || exit 2
  export PATH="$WORK/predecessor:$PATH"
  unset TASK_COMMIT
  dependency_target main task/T-002 "$1"
)
lost_declaration check >"$WORK/lost-parent.log" 2>&1
check "a fresh checkout cannot discard the landed dependency" 1 "Restore the predecessor" $? "$WORK/lost-parent.log"

lost_declaration land >"$WORK/lost-landing.log" 2>&1
check "a new landing cannot erase its predecessor" 1 "Restore the predecessor" $? "$WORK/lost-landing.log"

lost_declaration check "Task-Id: T-002" update >"$WORK/later.log" 2>&1
check "a later update without a pin cannot hide the earlier one" 1 "Restore the predecessor" $? "$WORK/later.log"
lost_declaration land "Task-Id: T-002
Task-Predecessor: T-003 3 $parent_head" conflict >"$WORK/conflict.log" 2>&1
check "a different predecessor cannot replace the first one" 1 "Conflicting predecessor" $? "$WORK/conflict.log"

new_parent="$(git commit-tree HEAD^{tree} -p "$parent_head" -m advance)" || fail_setup "advance"
last_parent="$(git commit-tree HEAD^{tree} -p "$new_parent" -m another)" || fail_setup "another"
lost_declaration check "" rewind "$new_parent" "$parent_head" "$last_parent" >"$WORK/rewind.log" 2>&1
check "a later advance cannot hide a predecessor rewind" 1 "Conflicting predecessor" $? "$WORK/rewind.log"
lost_declaration check "" forward "$new_parent" "$last_parent" >"$WORK/forward.log" 2>&1
check "a chain of forward updates still needs its declaration" 1 "Restore the predecessor" $? "$WORK/forward.log"

# A merge through another task branch preserves ancestry without a squash on main.
published_project origin
git switch -q -c task/T-001 && pr_work && git add src/answer.kt &&
  git commit -q -m parent -m "Task-Id: T-001" || fail_setup "ordinary parent"
parent_head="$(git rev-parse HEAD)"
git switch -q -c task/T-002 && git commit -q --allow-empty -m child -m "Task-Id: T-002" ||
  fail_setup "ordinary child"
holds "a closed parent alone does not put its commits on main" not parent_history task/earlier false "" ""
git push -q origin task/T-001:main || fail_setup "ordinary ancestry"
holds "a stale open PR cannot hold an integrated parent" \
  [ "$(parent_history main false "" "" open && echo accepted)" = accepted ]
holds "ordinary ancestry needs no squash on main" \
  [ "$(parent_history task/earlier true "" "" && echo accepted)" = accepted ]
holds "the exact parent on main releases the child even if its PR was closed" \
  [ "$(parent_history task/earlier false "" "" && echo accepted)" = accepted ]
jq --arg head "$(git rev-parse HEAD)" '.number=2 | .head.ref="task/T-002" | .head.sha=$head |
  .merged=false | .html_url="https://example.test/pull/2"' "$GH_STATE/parent.json" \
  >"$GH_STATE/closed-child" || fail_setup "closed child"
parent_history task/earlier false "" "" >"$WORK/closed-child.log" 2>&1
check "the child stays closed" 3 "pull/2 was closed without a merge" $? "$WORK/closed-child.log"
holds "ancestry cannot reopen a closed unmerged PR" grep -q "Nothing was reopened" "$WORK/closed-child.log"

# A task whose branch holds another task's commits, which land.sh refuses at these
# levels: a squash of the earlier task never puts them on the base branch.
ready_pr origin merge
git switch -q -c task/T-002
git commit -q --allow-empty -m "T-002: made on top by hand" -m "Task-Id: T-002"
task_with_id T-002
# An existing PR can predate the refusal to publish another task's commits.
git push -q origin task/T-002 && pull_request_exists task/T-002 main 2 &&
  on_pull_request 2 '.checks = "passed"' || fail_setup "existing stacked pull request"
pr_review_quietly && qa_checked
publish "a stacked task waits for the earlier one" 5 "also carries T-001" --merge
holds "the earlier task does not reach the base branch through it" \
  not remote_log_has main "Task-Id: T-001"
holds "its pull request stays open" not gh_called "pr merge"
merged_by_a_person https://example.test/pull/1
publish "after a squash of the earlier one it still waits: those commits never reach main" 5 \
  "also carries T-001" --merge
says "a squash needs integration and a fresh check" \
  "integrate main after it lands, then republish and recheck" "$WORK/publish.log"
holds "the base branch holds the earlier task, squashed" remote_log_has main "Task-Id: T-001"
holds "and not the stacked one" not remote_log_has main "Task-Id: T-002"

ready_pr origin merge
git switch -q main
printf 'from main\n' >src/other.kt
git add src/other.kt && git commit -q -m "moved on" && git push -q origin main
git switch -q task/T-001
git merge -q --no-edit main
publish "a merge of the base by a person is published" 0 "pull request: https://example.test/pull/1"
publish "it changed the work the review saw" 3 "M1: the tree changed after this review ran" \
  --merge
pr_review_quietly && qa_checked
publish "reviewed again, a merge of the base by a person does not stop the merge" 0 \
  "merged T-001" --merge
holds "the task reaches the base branch" remote_log_has main "Task-Id: T-001"
holds "and what the base had" remote_file_has main src/other.kt "from main"

# A merge of the base branch into the branch of the task moves the merge base. The /qa of
# the whole pull request made before it stays one: its since is the merge base of its own
# head. What the merge brought is checked by a /qa after it, as after a fix. whole_records
# prints the records of T-001 that are of the whole pull request; came_since, what the
# refusal says came since the newest of them.
whole_records() {
  (. "$LIB_DIR/common.sh" && qa_records_marked T-001 refs/remotes/origin/main \
    | jq -r '[.[] | select(.whole) | .run | split("/") | last] | join(" ")')
}
came_since() {
  (. "$LIB_DIR/common.sh" \
    && qa_came_since "$(qa_records_marked T-001 refs/remotes/origin/main)" \
         "$(git merge-base origin/main HEAD)" refs/remotes/origin/main)
}
ready_pr origin merge
whole_qa="qa-$qa_runs"
qa_head="$(git rev-parse HEAD)"
old_base="$(git merge-base origin/main HEAD)"
git switch -q main
printf 'from main\n' >src/other.kt
git add src/other.kt && git commit -q -m "moved on" && git push -q origin main
git switch -q task/T-001
git merge -q --no-edit main
holds "the merge base moved" [ "$(git merge-base origin/main HEAD)" != "$old_base" ]
step "publish.sh alone pushes the merge" "$WORK/publish.log" \
  "$LIB_DIR/publish.sh" --task-file .review/task.json
pr_review_quietly
publish "after a merge of the base /qa has not checked the work, and the refusal says what came" 3 \
  "M5: /qa has not checked this work of T-001: since $whole_qa the work changed only in files the pull request never changed: they are as main has them" \
  --merge
says "the loop is told which /qa checks it" \
  "   The loop goes on: run /qa on what came since, as after a fix: its since is $qa_head" \
  "$WORK/publish.log"
holds "the status of /qa says the same" status_says loop/qa "the work changed only in files"
printf 'fun answer() = -1\n' >src/answer.kt
holds "work not committed yet is among what came" \
  [ "$(came_since | cut -f2)" = "since $whole_qa these files of the pull request's change have changed: src/answer.kt" ]
git checkout -q src/answer.kt
qa_recorded '[]' "$old_base"
holds "a /qa since a commit before the merge base checked the whole pull request too" \
  [ "$(whole_records)" = "$whole_qa qa-$qa_runs" ]
rm -r "$qa_folder"
qa_checked '[]' "$qa_head"
publish "a /qa of what the merge brought is enough: the one before it is of the whole pull request" \
  0 "merged T-001" --merge
holds "the task reaches the base branch" remote_log_has main "Task-Id: T-001"

ready_pr origin merge
qa_head="$(git rev-parse HEAD)"
git switch -q main
printf 'fun answer() = 0 // main\n' >src/answer.kt
git add src/answer.kt && git commit -q -m "moved on" && git push -q origin main
git switch -q task/T-001
git merge -q --no-edit main >/dev/null 2>&1
printf 'fun answer() = %s // both\n' "$edits" >src/answer.kt
git add src/answer.kt && git commit -q --no-edit
step "publish.sh alone pushes the merge" "$WORK/publish.log" \
  "$LIB_DIR/publish.sh" --task-file .review/task.json
pr_review_quietly
publish "where the merge met the task's own change the refusal names the files" 3 \
  "M5: /qa has not checked this work of T-001: since qa-$qa_runs these files of the pull request's change have changed: src/answer.kt" \
  --merge
qa_checked '[]' "$qa_head"
publish "and a /qa of that is enough too" 0 "merged T-001" --merge

# A change of the pull request that was taken back is of its change too: the file is as
# the base branch has it now, and was not at the /qa before.
published_project origin
set_level merge
pr_work
printf 'fun second() = 2\n' >src/second.kt
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked
git show origin/main:src/answer.kt >src/answer.kt
step "the landing of the change taken back" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly
publish "a change of the pull request that was taken back is named as its own" 3 \
  "M5: /qa has not checked this work of T-001: since qa-$qa_runs these files of the pull request's change have changed: src/answer.kt" \
  --merge

# A branch rewritten by hand, its tree as it was: the /qa of the whole pull request made on
# the commits that are gone stays one while its since is the merge base as it is now.
ready_pr origin merge
whole_qa="qa-$qa_runs"
old_base="$(git merge-base origin/main HEAD)"
holds "a /qa since the merge base of its head is of the whole pull request" \
  [ "$(whole_records)" = "$whole_qa" ]
qa_recorded '[]' "$old_base" 0 '{"head": "'"$(git rev-parse --short HEAD)"'"}'
holds "a head written short is read as the commit it names" \
  [ "$(whole_records)" = "$whole_qa qa-$qa_runs" ]
rm -r "$qa_folder"
qa_recorded '[]' "$old_base" 0 '{"head": "'"$(git rev-parse --short "$old_base")"'"}'
holds "a /qa whose head is on the base branch checked no pull request" \
  [ "$(whole_records)" = "$whole_qa" ]
rm -r "$qa_folder"
git reset -q --soft "$old_base"
git commit -q -m "T-001: one commit, by hand" -m "Task-Id: T-001"
holds "on a branch rewritten by hand the /qa of the whole pull request stays one" \
  [ "$(whole_records)" = "$whole_qa" ]
holds "and nothing is said to have come since it" [ -z "$(came_since)" ]

# A record is of the whole pull request by its own head only when its since is the merge
# base of that head, or a commit before it — not a commit after it.
published_project origin
set_level merge
pr_work
step "the landing of the work" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly
first_head="$(git rev-parse HEAD)"
qa_checked '[]' "$first_head"
publish "a /qa since its own head checked nothing, so not the whole pull request" 3 \
  "M5: no /qa of T-001 checked the whole pull request: of no qa.json is since the merge base of its head and main" \
  --merge
git switch -q main
printf 'from main\n' >src/other.kt
git add src/other.kt && git commit -q -m "moved on" && git push -q origin main
moved_base="$(git rev-parse HEAD)"
git switch -q task/T-001
git merge -q --no-edit main
step "publish.sh alone pushes the merge" "$WORK/publish.log" \
  "$LIB_DIR/publish.sh" --task-file .review/task.json
pr_review_quietly
publish "with no /qa of the whole pull request the refusal sends to no /qa after a fix" 3 \
  "M5: /qa has not checked this work of T-001: its newest qa.json is of other work, or there is none" \
  --merge
says "the loop is sent to a /qa of the whole pull request" \
  "   The loop goes on: run /qa of the whole pull request: none checked it" "$WORK/publish.log"
qa_checked '[]' "$first_head"
publish "nor is a /qa after the merge that starts at the head before it" 3 \
  "M5: no /qa of T-001 checked the whole pull request" --merge
qa_checked '[]' "$moved_base" 0 '{"head": "'"$first_head"'"}'
publish "nor one whose since is the new merge base and whose head is before the merge" 3 \
  "M5: no /qa of T-001 checked the whole pull request" --merge
qa_checked
publish "one made now, since the merge base as it is, is" 0 "merged T-001" --merge

# The checks of a pull request: none, failing, or not read. gh ends with 1 when there are
# none as when its request failed, and the description of a check may hold any words. So
# a list of checks is read by its buckets, and anything else by a second request, which
# says by its exit code and a field whether the pull request has none.
ready_pr origin merge
printf 'word\n' >"$GH_STATE/checks"
publish "a check whose description says no checks reported is still a check" 5 \
  "checks are failing on https://example.test/pull/1" --merge
holds "the failing check beside it stops the merge" not gh_called "pr merge"
printf 'passed\n' >"$GH_STATE/checks"
touch "$GH_STATE/checks-fail"
publish "checks that cannot be read are an error, not failing checks" 1 \
  "gh could not read the checks of https://example.test/pull/1" --merge
says "what gh said is shown" "error connecting to api.github.com" "$WORK/publish.log"
never_says "nothing says that checks are failing" "checks are failing" "$WORK/publish.log"
holds "nothing is merged on checks that were not read" not gh_called "pr merge"
publish "--check says of checks that cannot be read what --merge says" 1 \
  "gh could not read the checks of https://example.test/pull/1" --check
printf 'pr checks' >"$GH_STATE/checks-fail"
publish "checks that gh could not list on a pull request that has some are not none" 1 \
  "gh could not read the checks of https://example.test/pull/1" --merge
holds "that merges nothing either" not gh_called "pr merge"
rm "$GH_STATE/checks-fail"
printf 'none\n' >"$GH_STATE/checks"
cp "$GH_STATE/statuses.json" "$WORK/statuses.json"
printf '[]' >"$GH_STATE/statuses.json"
publish "a pull request with no check and no status is told from one that cannot be read" 5 \
  "is not posted" --merge
holds "by a second request, which says that it has none" gh_called "statusCheckRollup"
never_says "and no read failed" "could not read" "$WORK/publish.log"
cp "$WORK/statuses.json" "$GH_STATE/statuses.json"
publish "a repository with no checks is still told from one that cannot be read" 0 \
  "merged T-001" --merge

published_project origin
printf 'unread\npassed\n' >"$GH_STATE/checks"
reviewed_pull_request merge CHECKS_WAIT=5
polling_publish "checks that could not be read at first are asked for again within CHECKS_WAIT" 0 \
  "merged T-001" --merge
holds "it asked until gh answered" gh_count_is "pr checks" 2

# ---- the end of a merge ----------------------------------------------------

ready_pr origin merge
# A lock on the index stops the checkout, and nothing before the merge writes the index.
touch .git/index.lock
publish "a checkout that cannot move after a merge is an error" 1 "could not move to main" --merge
holds "that error says a rerun pushes nothing" printed "pushes nothing"
holds "that merge happened" remote_log_has main "Task-Id: T-001"
rm .git/index.lock
publish "publish.sh alone finishes the move" 0 "merged T-001" --merge
holds "that rerun pushes nothing back" not remote_has task/T-001
holds "that rerun merges nothing twice" gh_count_is "pr merge" 1
holds "that rerun ends on the base branch" on_branch main

ready_pr origin merge
git branch -f main \
  "$(git commit-tree "$(git rev-parse 'main^{tree}')" -p main -m "local work on main")"
publish "a base branch that cannot fast-forward is an error" 1 "could not fast-forward" --merge
says "bringing the base branch in line is the user's" \
  "   For the user, only they can: bring main here in line with origin: publish.sh refuses on "\
"main" "$WORK/publish.log"
holds "it does not say merged" not printed "merged T-001"
publish "run again, it refuses on the base branch, as its message says" 3 "protected branch" \
  --merge
holds "nothing sends anyone to run publish.sh alone" not printed "run publish.sh alone"

published_project origin
git worktree add -q -b task/T-001 "$repository-linked" || fail_setup "linked worktree"
cp -R .review "$repository-linked/"
cd "$repository-linked" || fail_setup "cd linked worktree"
merged_change "merge from a linked worktree with main checked out elsewhere" 0 \
  "checked out in another worktree"
holds "that merge happened" remote_log_has main "Task-Id: T-001"
holds "that worktree stays on its branch" on_branch task/T-001
publish "a rerun there says the same" 0 "checked out in another worktree" --merge
holds "that rerun pushes nothing back" not remote_has task/T-001
holds "that rerun merges nothing twice" gh_count_is "pr merge" 1

# part: remote
path_without_gh="$(path_without gh)"
[ -n "$path_without_gh" ] || fail_setup "a PATH without gh"

# ---- when the push does not go through --------------------------------------

published_project origin
printf '#!/bin/sh\nexit 1\n' >"$GH_REMOTE/hooks/pre-receive"
chmod +x "$GH_REMOTE/hooks/pre-receive"
land_change "land.sh returns 4 when the push fails" 4 \
  "run publish.sh alone, never land.sh again" push
holds "the message of 4 says what a change of code takes" \
  printed "a new pass of the loop on this branch: the work, autotests.sh, review.sh, then land.sh"
holds "the output of publish.sh is shown" grep -qF "the push to origin failed" "$WORK/land.log"
holds "that commit landed" \
  [ "$(git log -1 --format='%(trailers:key=Task-Id,valueonly)' | head -1)" = "T-001" ]
holds "that commit is not on the remote" not remote_has task/T-001
publish "a push that still fails is an error" 1 "the push to origin failed"
rm "$GH_REMOTE/hooks/pre-receive"
publish "publish.sh alone finishes once the cause is gone" 0 "published T-001: task/T-001 on origin"
holds "the commit reaches the remote" remote_is task/T-001 "$(git rev-parse HEAD)"

# Whether the remote branch moved is read from git's own line for the branch, never from
# a word of what the push printed: a hook may print any, that line too.
published_project origin
cat >"$GH_REMOTE/hooks/pre-receive" <<'EOF'
#!/bin/sh
echo "[rejected] by the policy of this remote"
printf '!\trefs/heads/task/T-001:refs/heads/task/T-001\t[rejected] (fetch first)\n'
echo "[rejected] says the hook on stderr too" >&2
exit 1
EOF
chmod +x "$GH_REMOTE/hooks/pre-receive"
land_change "a push a hook refuses with the word [rejected] is for land.sh a push that failed" 4 \
  "the push to origin failed" push
never_says "land.sh shows no branch that moved" "moved on origin" "$WORK/land.log"
publish "a hook of the remote that prints [rejected] is not a branch that moved" 1 \
  "the push to origin failed"
never_says "nothing says that the branch moved" "moved on origin" "$WORK/publish.log"
says "what the hook printed is shown" "[rejected] by the policy of this remote" \
  "$WORK/publish.log"
holds "nothing of that push is on the remote" not remote_has task/T-001
rm "$GH_REMOTE/hooks/pre-receive"
# A hook of this copy prints where git prints its own lines, with nothing before its
# words, and before git says where it pushes to. What it prints on stderr is not read,
# whatever it holds.
cat >.git/hooks/pre-push <<'EOF'
#!/bin/sh
echo "[rejected] by the hook of this copy"
printf '!\trefs/heads/task/T-001:refs/heads/task/T-001\t[rejected] (fetch first)\n'
printf 'To origin\n!\trefs/heads/task/T-001:refs/heads/task/T-001\t[rejected] (fetch first)\n' >&2
exit 1
EOF
chmod +x .git/hooks/pre-push
publish "nor is a hook of this copy that prints git's own line for a branch that moved" 1 \
  "the push to origin failed"
never_says "that says of no branch that it moved either" "moved on origin" "$WORK/publish.log"
rm .git/hooks/pre-push
publish "without the hooks the same commit is published" 0 "published T-001: task/T-001 on origin"

# ---- publish.sh alone -------------------------------------------------------

published_project origin
set_level push
publish "publish.sh refuses on main" 3 "protected branch"
holds "that refusal pushes nothing" not remote_has task/T-001
land_change "a landing to publish by hand" 0 "landed T-001 on task/T-001" push
landed="$(git rev-parse HEAD)"
git commit -q --allow-empty -m "made by hand"
publish "publish.sh refuses a HEAD without the Task-Id trailer" 3 \
  "does not carry the trailer Task-Id: T-001"
holds "that refusal pushes nothing" remote_is task/T-001 "$landed"
git reset -q --hard "$landed"
task_with_id T-002
publish "publish.sh refuses a commit made for another task" 3 \
  "does not carry the trailer Task-Id: T-002"
task_with_id T-001
for level in off on; do
  set_level "$level"
  publish "publish.sh refuses at $level" 3 "LANDING=$level in .review/land.conf does not publish"
done
set_level push
git switch -q --detach
publish "publish.sh refuses a detached HEAD" 3 "HEAD is detached"

published_project origin
task_with_id T-10
land_change "a landing of T-10" 0 "landed T-10 on task/T-10" push
task_with_id T-1
publish "publish.sh tells T-1 from T-10" 3 "does not carry the trailer Task-Id: T-1"

published_project origin
git switch -q -c develop
git push -q origin develop
land_change "a commit on a branch that becomes the base" 0 "landed T-001 on develop" on
set_level push BASE_BRANCH=develop
publish "publish.sh refuses on a base branch that is not main" 3 "protected branch"
holds "that refusal pushes nothing" not remote_log_has develop "Task-Id: T-001"

published_project origin
git switch -q -c release
git push -q origin release
land_change "a commit on a branch that becomes protected" 0 "landed T-001 on release" on
set_level push 'PROTECTED_BRANCHES="release"'
publish "publish.sh refuses on a PROTECTED_BRANCHES entry" 3 "protected branch"
holds "that refusal pushes nothing" not remote_log_has release "Task-Id: T-001"

# ---- the remote ------------------------------------------------------------

published_project origin
git remote remove origin
land_change "a project with no remote refuses" 3 "this repository has no remote" push
holds "that refusal comes before the gates" not test -e "$run/gates.land.json"
holds "that refusal stays on main" on_branch main
publish "publish.sh refuses with no remote" 3 "this repository has no remote"
git remote add one "$GH_REMOTE"
git remote add other "$GH_REMOTE"
land_change "several remotes with no origin refuse" 3 "set REMOTE in" push
land_change "a REMOTE that does not exist refuses" 3 "REMOTE=gone in" push REMOTE=gone
land_change "REMOTE names the remote" 0 "landed T-001 on task/T-001" push REMOTE=other
holds "the commit goes to that remote" \
  [ "$(git rev-parse --abbrev-ref '@{upstream}')" = "other/task/T-001" ]

published_project origin
git remote add aaa "$WORK/nowhere.git"
land_change "among several remotes origin is taken" 0 "landed T-001 on task/T-001" push
holds "the commit goes to origin" \
  [ "$(git rev-parse --abbrev-ref '@{upstream}')" = "origin/task/T-001" ]

published_project origin
git init -q --bare -b main "$repository-upstream.git" || fail_setup "second remote"
git remote add upstream "$repository-upstream.git"
merged_change "gh acts on the repository of REMOTE, whatever other remotes there are" 0 \
  "merged T-001"
holds "every question to gh names it" not gh_call_without_repository

published_project origin
start="$(git rev-parse HEAD)"
git remote set-url origin "$WORK/gone.git"
land_change "a remote that cannot be reached refuses" 3 "the remote origin cannot be reached" push
holds "that refusal comes before the gates" not test -e "$run/gates.land.json"
holds "that refusal commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]
land_change "BASE_BRANCH does not excuse it" 3 \
  "the remote origin cannot be reached" push BASE_BRANCH=main
publish "publish.sh refuses it too" 3 "the remote origin cannot be reached"

published_project origin
touch "$GH_STATE/logged-out"
land_change "pr refuses when gh is not logged in" 3 "gh is not logged in" pr
holds "that refusal stays on main" on_branch main
holds "that refusal comes before the gates" not landing_ran
land_change "push does not need gh" 0 "landed T-001 on task/T-001" push

published_project origin
touch "$GH_STATE/no-repo"
land_change "pr refuses when gh cannot see the repository" 3 "gh cannot see" pr
holds "that refusal stays on main" on_branch main

published_project origin
set_level merge
pr_work
PATH="$path_without_gh" "$LIB_DIR/land.sh" --task-file .review/task.json >"$WORK/land.log" 2>&1
check "merge refuses when gh is not installed" 3 "gh is not installed" $? "$WORK/land.log"

# part: offline
# ---- a remote whose host gives no answer ------------------------------------
# An offline project is published to a remote written http://127.0.0.1:1/x/<name>.git, which
# git reaches through a rewrite of that URL to the bare repository (url.<bare>.insteadOf), so
# no request leaves the machine. go_offline takes the rewrite out, after which git cannot
# connect, and makes the file offline: the stand-in of gh then answers no call, and that of
# curl exits 7, no connection. go_online undoes both. What this copy last heard of its remote
# is in .review/runs/.loop/last-heard.json: heard_holds <name> <jq filter>.
offline_project() {
  published_project origin
  offline_url="http://127.0.0.1:1/x/$(basename "$repository").git"
  git remote set-url origin "$offline_url" && git config remote.origin.proxy "" &&
    git config "url.$GH_REMOTE.insteadOf" "$offline_url" || fail_setup "offline project"
}
go_offline() {
  git config --unset "url.$GH_REMOTE.insteadOf"
  touch "$GH_STATE/offline"
}
go_online() {
  git config "url.$GH_REMOTE.insteadOf" "$offline_url"
  rm -f "$GH_STATE/offline"
}
heard_holds() {
  local heard=.review/runs/.loop/last-heard.json
  if [ "$(jq -r "$2" "$heard" 2>/dev/null)" = true ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$2» does not hold in $heard — it follows"
    sed 's/^/      /' "$heard" 2>/dev/null
    FAILURES=$((FAILURES + 1))
  fi
}

offline_project
for asked in git@github.com:acme/app.git=https://github.com/ \
             ssh://git@ssh.github.com:443/acme/app.git=https://ssh.github.com/ \
             https://token@git.example.com:8443/acme/app=https://git.example.com:8443/; do
  git remote add probe "${asked%%=*}"
  holds "${asked%%=*} is asked at ${asked#*=}" \
    [ "$(. "$LIB_DIR/common.sh" && remote_host_url probe)" = "${asked#*=}" ]
  git remote remove probe
done
git remote add probe "$WORK/nowhere.git"
holds "a remote that is a path has no host to ask" \
  [ -z "$(. "$LIB_DIR/common.sh" && remote_host_url probe)" ]
git remote remove probe
holds "GitHub is asked at its API" \
  [ "$(. "$LIB_DIR/common.sh" && github_api_url acme/app)" = https://api.github.com/ ]
holds "and another host of gh at that host" \
  [ "$(. "$LIB_DIR/common.sh" && github_api_url git.example.com/acme/app)" = \
    https://git.example.com/ ]
set_level merge
pr_work
pr_land "a remote reached through another URL lands as before" 0 "landed T-001 on task/T-001"
holds "curl is asked only after git or gh failed" not test -e "$GH_STATE/curl-calls"
heard_holds "what this copy last heard of its remote is kept: the base and the pull request" \
  '.base == "main" and (.pulls["task/T-001"] | test("^https://"))'
git config --unset "url.$GH_REMOTE.insteadOf"
pr_work
start="$(git rev-parse HEAD)"
pr_land "a host that answers and refuses is no lost connection" 3 \
  "the remote origin cannot be reached"
holds "that refusal commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]
holds "the host was asked once" [ "$(grep -c '^' "$GH_STATE/curl-calls")" -eq 1 ]
says "and as it is written, before the rewrite" "http://127.0.0.1:1/" "$GH_STATE/curl-calls"
touch "$GH_STATE/offline"
PATH="$(path_without curl)" "$LIB_DIR/land.sh" --task-file .review/task.json \
  >"$WORK/land.log" 2>&1
check "without curl nothing is guessed" 3 "the remote origin cannot be reached" $? \
  "$WORK/land.log"
pr_land "a remote whose host gives no answer is told from one that refuses" 4 \
  "the remote origin gives no answer"
never_says "it is not called unreachable" "cannot be reached" "$WORK/land.log"
# curl's exit code decides, with a stand-in that exits $CURL_CODE: 35, a host that took the
# connection and spoke no TLS (an ssh server on port 443), tells nothing; 6, 7 and 28 are a
# host that gives no answer.
mkdir -p "$WORK/curl-code-bin" || fail_setup "curl-code-bin"
cat >"$WORK/curl-code-bin/curl" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >>"$GH_STATE/curl-calls"
exit "$CURL_CODE"
EOF
chmod +x "$WORK/curl-code-bin/curl" || fail_setup "curl-code"
pr_work
start="$(git rev-parse HEAD)"
CURL_CODE=35 PATH="$WORK/curl-code-bin:$PATH" "$LIB_DIR/land.sh" --task-file .review/task.json \
  >"$WORK/land.log" 2>&1
check "a host that speaks no TLS tells nothing, and the refusal stays" 3 \
  "the remote origin cannot be reached" $? "$WORK/land.log"
never_says "it is not called a host that gives no answer" "gives no answer" "$WORK/land.log"
holds "nothing is committed then" [ "$(git rev-parse HEAD)" = "$start" ]
for code in 6 7 28; do
  pr_work
  CURL_CODE=$code PATH="$WORK/curl-code-bin:$PATH" "$LIB_DIR/land.sh" \
    --task-file .review/task.json >"$WORK/land.log" 2>&1
  check "curl's exit $code is a host that gives no answer" 4 \
    "the remote origin gives no answer" $? "$WORK/land.log"
done
set_level merge BASE_BRANCH=main
pr_work
pr_land "and so it is where BASE_BRANCH is set" 4 "the remote origin gives no answer"

offline_project
go_offline
set_level merge
pr_work
pr_land "with no base ever heard and none set the landing says what to set" 3 \
  "never heard which branch is its base — set BASE_BRANCH in .review/land.conf"
git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
pr_land "the base a clone recorded stands in for one never heard" 4 \
  "the remote origin gives no answer"

offline_project
set_level merge
touch "$GH_STATE/offline"
pr_work
pr_land "a gh that cannot connect is not called a login" 4 "GitHub gives no answer"
never_says "it does not send anyone to gh auth login" "gh auth login" "$WORK/land.log"
# ---- without the remote the landing, the review and /qa's tools go on ---------------
# The task lands, is reviewed and checked online; then the remote's host gives no answer.
# What the loop does here goes on, on what this copy last heard, and says what it owes;
# nothing is sent. gh_state is what the stand-in of gh keeps: the pull requests, the
# statuses and the comments.
gh_state() { cat "$GH_STATE/prs.json" "$GH_STATE/statuses.json" "$GH_STATE/comments.json" \
  2>/dev/null | cksum; }
offline_project
set_level merge
pr_work
step "the landing of the work online" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked
online_pull="$(jq -r '.pr_url' "$run/meta.json")"
go_offline
pr_work
remote_tip="$(git -C "$GH_REMOTE" rev-parse refs/heads/task/T-001)"
sent_before="$(gh_state)"
pr_land "a remote that gives no answer does not stop a landing" 4 \
  "publishing is owed: the remote origin gives no answer"
says "it says it lands on what this copy last heard" \
  "── the remote origin gives no answer: landing here on what this copy last heard (base main)" \
  "$WORK/land.log"
holds "the commit is made" \
  [ "$(git log -1 --format=%s HEAD)" = "T-001: changes after review 1" ]
holds "with its trailer" [ -n "$(git log -1 --format=%B HEAD | grep -x 'Task-Id: T-001')" ]
holds "and nothing is sent" \
  [ "$(git -C "$GH_REMOTE" rev-parse refs/heads/task/T-001)" = "$remote_tip" -a \
    "$(gh_state)" = "$sent_before" ]
says "it says the loop goes on" "The loop goes on: go on here" "$WORK/land.log"
pr_review "the review runs on it here" 0 "CLEAN — autotests green"
says "it says it goes on here, from the base as last fetched" \
  "── the remote origin gives no answer: going on here, from main as last fetched" \
  "$WORK/run.log"
says "its run says what it owes" "owed to GitHub: the review of $run" "$WORK/run.log"
never_says "and does not call that a run not posted" "is not posted on" "$WORK/run.log"
run_records "the run records that it was made offline, on the pull request last heard" \
  '.offline == true and .pr_url == "'"$online_pull"'" and .end == "clean" and .exit == 0'
offline_run="$run"
pr_post "pr-post.sh work answers from what was last fetched" 0 \
  "the merge base is of main as last fetched" work
holds "with a merge base" [ -n "$("$LIB_DIR/pr-post.sh" work 2>/dev/null \
  | jq -r '.merge_base // empty | select(test("^[0-9a-f]{40}$"))')" ]
qa_recorded
pr_post "the report of /qa is kept" 75 "owed to GitHub: the report of $qa_folder" qa "$qa_folder"
pr_post "an answer to a finding is kept" 75 "owed to GitHub" answers "$offline_run"
pr_post "what people wrote cannot be read without GitHub, and the script says so" 75 \
  "cannot be read without GitHub" comments
pr_post "a run is kept for when GitHub answers" 75 "owed to GitHub: the review of" \
  run "$offline_run"
holds "nothing of that is sent" [ "$(gh_state)" = "$sent_before" ]
printf 'T-001 done\n' >>TASK_TRACKER.md
pr_land "offline the loop's files alone land on the branch of the task" 4 "publishing is owed"
holds "in a commit of their own" [ "$(git log -1 --format=%s HEAD)" = "T-001: records" ]
jq -n '{base: "main"}' >.review/runs/.loop/last-heard.json
pr_review "a copy that kept no pull request takes the one its newest run names" 0 \
  "CLEAN — autotests green" '{"findings":[]}' '{"verdicts":[]}'
run_records "and records it" '.pr_url == "'"$online_pull"'" and .offline == true'

# A post that fails for the connection: the gates go offline while they run.
go_online
pr_work
step "a landing online again" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
cat >.review/gates.sh <<'GATES'
#!/usr/bin/env bash
git config --unset "url.$GH_REMOTE.insteadOf"
touch "$GH_STATE/offline"
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
GATES
pr_review "a post that fails for the connection leaves a clean run clean" 0 \
  "CLEAN — autotests green"
says "and it says what it owes" "owed to GitHub: the review of" "$WORK/run.log"
run_records "the run keeps its own end" '.end == "clean" and .exit == 0'
cp "$WORK/gates.green" .review/gates.sh

# At push the review needs no remote, and the landing commits and owes the push.
offline_project
set_level push BASE_BRANCH=main
go_offline
reviewed_change
remote_main="$(git -C "$GH_REMOTE" rev-parse refs/heads/main)"
land_run "at push the commit is made and the push is owed" 4 \
  "publishing is owed: the remote origin gives no answer"
holds "the commit is on the branch of the task" on_branch task/T-001
holds "and the remote is as it was" \
  [ "$(git -C "$GH_REMOTE" rev-parse refs/heads/main)" = "$remote_main" ]
holds "with no branch of the task" not remote_has task/T-001

# A first landing offline, in a copy that never heard of a pull request.
offline_project
set_level merge BASE_BRANCH=main
go_offline
pr_work
pr_land "a task whose pull request was never heard lands here" 4 "publishing is owed"
pr_review "a task whose pull request was never heard is reviewed all the same" 0 \
  "CLEAN — autotests green"
run_records "its run names no pull request, and was made offline" \
  '.pr_url == null and .offline == true'
says "and it says how the run reaches the pull request" "owed to GitHub: the review of $run" \
  "$WORK/run.log"
holds "its base is the one last fetched" \
  [ "$(jq -r '.merge_base' "$run/meta.json")" = "$(git rev-parse refs/remotes/origin/main)" ]

# Online, pr-post.sh work asks for no pull request.
published_project origin
set_level pr
pr_work
step "a landing at pr" "$WORK/land.log" "$LIB_DIR/land.sh" --task-file .review/task.json
on_pull_request 1 '.state = "CLOSED"'
pr_post "pr-post.sh work asks for no pull request" 0 '"merge_base"' work

# ---- what is owed is sent when the host answers ------------------------------------
# A task lands and is reviewed online, with a finding; then the remote's host gives no
# answer, and the fix lands, is reviewed and checked here. publish.sh waits for GitHub with
# exit 75 and lists what is owed, in the order it is sent; when the host answers, publish.sh
# alone sends it, and the merge is checked anew: it is never kept.
put_off_once='{"counts": {"pass": 1, "fail": 0, "unproven": 0, "not_checked": 0, "after_merge": 1},
  "items": [{"id": "TC-001", "verdict": "pass"},
            {"id": "the build of main", "verdict": "after_merge",
             "reason": "the workflow runs only on a push to the base branch",
             "check": "the run of the build workflow on main, at the merge commit"}]}'
owed_listed() {
  local name="$1" log="$2" line at=0 found
  shift 2
  for line in "$@"; do
    found="$(grep -nF -- "$line" "$log" | head -1 | cut -d: -f1)"
    if [ -z "$found" ] || [ "$found" -le "$at" ]; then
      echo "FAIL  $name: «$line» is not listed after the line before — log follows"
      sed 's/^/      /' "$log"
      FAILURES=$((FAILURES + 1))
      return
    fi
    at="$found"
  done
  echo "ok    $name"
}
offline_project
set_level merge
pr_work
step "the landing of the work online" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review "a review online with a finding" 3 "accepted (>= major): 1" \
  "{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()')]}" \
  "{\"verdicts\": [$(pr_verdict F-001 accept no-rule-fired)]}"
found_run="$run"
go_offline
pr_work
pr_land "the fix lands here while the host gives no answer" 4 "publishing is owed"
printf '[{"finding_id": "F-001", "answer": "fixed", "text": "answer() is 42.", "commit": ""}]' \
  >"$found_run/answers.json"
pr_review "the fix is reviewed here" 0 "CLEAN — autotests green"
offline_run="$run"
says "the review says that publish.sh alone sends it" \
  "owed to GitHub: the review of $offline_run — publish.sh alone sends it" "$WORK/run.log"
says "and that it is posted when the host answers" \
  "going on here, from main as last fetched" "$WORK/run.log"
qa_recorded
pr_post "so does the report of /qa" 75 \
  "owed to GitHub: the report of $qa_folder — publish.sh alone sends it" qa "$qa_folder"
pr_post "pr-post.sh owed says what is owed while GitHub gives no answer" 75 \
  "the review of $offline_run" owed
publish "the merge waits for GitHub and lists what is owed" 75 "PUBLISHING WAITS FOR GITHUB" \
  --merge
owed_listed "in the order publish.sh sends it" "$WORK/publish.log" \
  "   Owed, and sent in this order by publish.sh alone when it answers:" \
  "     the push of task/T-001: 1 commit(s) the remote does not have" \
  "     the review of $offline_run" "     1 answer(s) of $found_run" \
  "     the report of $qa_folder" \
  "     the statuses and the description, made again when they are sent"
holds "nothing is merged" not gh_called "pr merge"
says "and the merge is not kept" \
  "   The merge is never kept: publish.sh --merge then checks the whole contract anew." \
  "$WORK/publish.log"
says "it says the loop goes on" "The loop goes on: go on here" "$WORK/publish.log"
go_online
pr_post "a run whose commit is not on the remote yet is not posted" 3 \
  "the push of $(jq -r '.head' "$offline_run/meta.json") is owed first: publish.sh alone" owed
holds "nothing of it is posted" not posted "<!-- loop:review $(basename "$offline_run") -->"
publish "back online, publish.sh alone sends it all" 0 \
  "nothing more is owed to https://example.test/pull/1"
holds "the remote branch is at HEAD" remote_is task/T-001 "$(git rev-parse HEAD)"
says "it says what it sent" "sent: the review of $offline_run" "$WORK/publish.log"
holds "the review run is posted once" \
  posted_count_is "<!-- loop:review $(basename "$offline_run") -->" 1
holds "the answer once" posted_count_is "<!-- loop:answer $(basename "$found_run") F-001 -->" 1
holds "the report of /qa once" posted_count_is "<!-- loop:qa $(basename "$qa_folder") -->" 1
holds "a run made offline is posted at the commit it reviewed" \
  jq_true --arg marker "<!-- loop:review $(basename "$offline_run") -->" \
  --arg head "$(jq -r '.head' "$offline_run/meta.json")" \
  'any(.[]; .kind == "review" and (.body | startswith($marker)) and .commit_id == $head)' \
  "$GH_STATE/comments.json"
holds "the statuses are those of the work as it is now" status_is loop/review success
publish "sent again, nothing is sent twice" 0 "nothing more is owed to"
holds "no review is posted twice" posted_count_is "<!-- loop:review $(basename "$offline_run") -->" 1
publish "then the merge goes" 0 "merged T-001" --merge

# A first landing offline, in a copy that never heard of its pull request.
offline_project
set_level merge BASE_BRANCH=main
go_offline
pr_work
pr_land "a first landing here" 4 "publishing is owed"
says "owes its pull request" "     the pull request of task/T-001 into main" "$WORK/land.log"
pr_review_quietly
never_heard_run="$run"
go_online
publish "a first landing offline owes its pull request too" 0 \
  "pull request: https://example.test/pull/1"
holds "its run made here is posted on it" \
  posted_count_is "<!-- loop:review $(basename "$never_heard_run") -->" 1
holds "and names it now" \
  jq_true '.pr_url == "https://example.test/pull/1"' "$never_heard_run/meta.json"
qa_checked
publish "and the merge goes on that review" 0 "merged T-001" --merge

# A base that moved meanwhile: the merge that waited for GitHub is not kept, and is checked
# anew on the base as it is.
offline_project
reviewed_pull_request merge
go_offline
publish "a merge that waited for GitHub" 75 "PUBLISHING WAITS FOR GITHUB" --merge
git -C "$GH_REMOTE" update-ref refs/heads/main "$(git -C "$GH_REMOTE" commit-tree \
  'refs/heads/main^{tree}' -p refs/heads/main -m "someone else's commit")"
go_online
publish "a base that moved meanwhile is checked anew at the merge" 0 "merged T-001" --merge
holds "the base keeps the commit that moved it" remote_log_has main "someone else's commit"

# The remote branch moved, or the pull request was closed, while the host gave no answer.
offline_project
reviewed_pull_request merge
go_offline
pr_work
pr_land "a landing here before the branch moves there" 4 "publishing is owed"
git -C "$GH_REMOTE" update-ref refs/heads/task/T-001 "$(git -C "$GH_REMOTE" commit-tree \
  'refs/heads/task/T-001^{tree}' -p refs/heads/task/T-001 -m "pushed from elsewhere")"
moved="$(git -C "$GH_REMOTE" rev-parse refs/heads/task/T-001)"
go_online
publish "a branch that moved on the remote meanwhile is not overwritten" 1 \
  "the remote branch task/T-001 moved"
holds "the remote keeps its commit" remote_is task/T-001 "$moved"

# A landing and its review here; the remote branch moves meanwhile, and the branch is put
# together anew by a rebase: the run reviewed a commit that is no commit of the branch any
# more, and is passed over. Brought together by a merge, the commit stays one of the branch,
# and its run is posted. put_together <rebase|merge>: the run is $apart_run.
put_together() {
  offline_project
  reviewed_pull_request merge
  go_offline
  pr_work
  pr_land "a landing here before the branch is put together by a $1" 4 "publishing is owed"
  pr_review_quietly
  apart_run="$run"
  git -C "$GH_REMOTE" update-ref refs/heads/task/T-001 "$(git -C "$GH_REMOTE" commit-tree \
    'refs/heads/task/T-001^{tree}' -p refs/heads/task/T-001 -m "T-001: from another copy" \
    -m "Task-Id: T-001")"
  go_online
  git fetch -q origin || fail_setup "fetch"
  case "$1" in
    rebase) git rebase -q origin/task/T-001 ;;
    merge) git merge -q -m "T-001: the branch brought together" -m "Task-Id: T-001" \
             origin/task/T-001 ;;
  esac >/dev/null 2>&1 || fail_setup "$1"
}
put_together rebase
publish "a run whose commit left the branch is passed over" 0 \
  "nothing more is owed to https://example.test/pull/1"
says "with a line that says why" "the review of $apart_run is not sent: \
$(jq -r '.head' "$apart_run/meta.json"), the commit it reviewed, is no commit of task/T-001 any \
more, and nothing is posted for it" "$WORK/publish.log"
holds "nothing is posted for it" not posted "<!-- loop:review $(basename "$apart_run") -->"
holds "and the branch as it is now is pushed" remote_is task/T-001 "$(git rev-parse HEAD)"
publish "the next publish.sh passes it over too" 0 "nothing more is owed to"
put_together merge
publish "a run whose commit is still one of the branch is posted" 0 \
  "sent: the review of $apart_run"
holds "it is posted once" posted_count_is "<!-- loop:review $(basename "$apart_run") -->" 1
never_says "and is not passed over" "is not sent:" "$WORK/publish.log"
# A run that is passed over is passed over whole: its answers are not owed either, and the
# merge does not wait for it. The run here hands a finding over, the fix answers it, and the
# commit it reviewed is then made anew.
offline_project
reviewed_pull_request merge
go_offline
pr_work
pr_land "a landing here whose review finds something" 4 "publishing is owed"
pr_review "its review hands a finding over" 3 "accepted (>= major): 1" \
  "{\"findings\": [$(pr_finding F-001 src/answer.kt 1 'fun answer()')]}" \
  "{\"verdicts\": [$(pr_verdict F-001 accept no-rule-fired)]}"
apart_run="$run"
printf '[{"finding_id": "F-001", "answer": "fixed", "text": "answer() is 42.", "commit": ""}]' \
  >"$apart_run/answers.json"
git commit -q --amend -m "T-001: the work, made anew" -m "Task-Id: T-001" || fail_setup "amend"
publish "what is owed for a run whose commit left the branch is not listed" 75 \
  "PUBLISHING WAITS FOR GITHUB"
never_says "neither its review" "the review of $apart_run" "$WORK/publish.log"
never_says "nor its answers" "answer(s) of $apart_run" "$WORK/publish.log"
go_online
publish "a run that is passed over owes no answers either" 0 \
  "nothing more is owed to https://example.test/pull/1"
says "the line says that nothing is posted for it" "the review of $apart_run is not sent: " \
  "$WORK/publish.log"
never_says "and no answer of it is sent" "answer(s) of $apart_run" "$WORK/publish.log"
pr_review_quietly
qa_checked
publish "and the merge does not wait for it" 0 "merged T-001" --merge

# Back online, publish.sh --merge asked before plain publish.sh: M1 sends the loop to
# publish.sh alone, which sends what is owed in its order.
offline_project
reviewed_pull_request merge
go_offline
pr_work
pr_land "a landing here before a merge is asked" 4 "publishing is owed"
pr_review_quietly
go_online
publish "a merge asked first back online is refused by M1" 3 \
  "M1: $(basename "$run") is not posted on https://example.test/pull/1 — publish.sh alone \
sends it, with everything owed, in order" --merge
never_says "it does not send the loop to pr-post.sh run" "pr-post.sh run" "$WORK/publish.log"
publish "publish.sh alone, as M1 says, sends it" 0 "sent: the review of $run"
qa_checked
publish "and then the merge goes" 0 "merged T-001" --merge

offline_project
reviewed_pull_request merge
go_offline
pr_work
pr_land "a landing here before the pull request is closed" 4 "publishing is owed"
on_pull_request 1 '.state = "CLOSED"'
remote_tip="$(git -C "$GH_REMOTE" rev-parse refs/heads/task/T-001)"
go_online
publish "a pull request closed meanwhile is not reopened or replaced" 5 \
  "was closed without a merge"
holds "nothing is pushed" remote_is task/T-001 "$remote_tip"
holds "and no pull request is opened" [ "$(jq length "$GH_STATE/prs.json")" -eq 1 ]

# The connection goes in the middle: at the push, at the checks, at the merge.
offline_project
reviewed_pull_request merge
pr_work
cat >.git/hooks/pre-push <<'HOOK'
#!/bin/sh
git config --unset "url.$GH_REMOTE.insteadOf"
touch "$GH_STATE/offline"
exit 1
HOOK
chmod +x .git/hooks/pre-push
pr_land "a push that fails for the connection is owed" 4 \
  "publishing is owed: the remote origin, or GitHub, gives no answer"
says "and listed" "     the push of task/T-001: 1 commit(s) the remote does not have" \
  "$WORK/land.log"
never_says "it is not called a failed push" "the push to origin failed" "$WORK/land.log"
rm .git/hooks/pre-push

offline_project
reviewed_pull_request merge
touch "$GH_STATE/down-at-checks"
publish "checks that cannot be read for want of GitHub wait for it" 75 \
  "PUBLISHING WAITS FOR GITHUB" --merge
never_says "they are not called an error" "PUBLISHING FAILED" "$WORK/publish.log"
holds "nothing is merged then" not gh_called "pr merge"

offline_project
reviewed_pull_request merge
printf 'unsent\n' >"$GH_STATE/down-at-merge"
publish "a merge that could not be sent is not told as refused" 75 \
  "the merge of https://example.test/pull/1 was not sent, or its answer was lost" --merge
never_says "it does not say gh did not merge" "gh did not merge" "$WORK/publish.log"
says "it says how it is found out" \
  "publish.sh --merge again, when GitHub answers, looks first whether the pull request is merged" \
  "$WORK/publish.log"
go_online
publish "when GitHub answers the merge goes" 0 "merged T-001" --merge

offline_project
set_level merge
pr_work
step "a landing whose /qa puts a check off until after the merge" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked '[]' "" 0 "$put_off_once"
printf 'unanswered\n' >"$GH_STATE/down-at-merge"
publish "a merge whose answer was lost waits for GitHub" 75 "its answer was lost" --merge
go_online
publish "when GitHub answers, the merge it took is found" 0 "merged T-001" --merge
says "and what it owes after the merge is said" \
  "OWED AFTER THE MERGE — /qa put off 1 check(s) of T-001 until now:" "$WORK/publish.log"
holds "and written down" \
  jq_true '.items[0].id == "the build of main"' .review/runs/after-merge-T-001/owed.json

offline_project
set_level merge
pr_work
step "a landing whose /qa puts a check off until after the merge" "$WORK/land.log" \
  "$LIB_DIR/land.sh" --task-file .review/task.json
pr_review_quietly && qa_checked '[]' "" 0 "$put_off_once"
printf 'after\n' >"$GH_STATE/down-at-merge"
publish "a merge whose base cannot be updated here waits, and says the merge is sound" 75 \
  "https://example.test/pull/1 is merged; main here is not updated yet, because the remote origin gives no answer — nothing is wrong with the merge" \
  --merge
says "it says what the merge owes" \
  "OWED AFTER THE MERGE — /qa put off 1 check(s) of T-001 until now:" "$WORK/publish.log"
holds "the checkout stays on the branch of the task" on_branch task/T-001
says "and that publish.sh --merge then only updates main" \
  "The loop goes on: run publish.sh --merge again when it answers: it only updates main here" \
  "$WORK/publish.log"
go_online
publish "when it answers, publish.sh --merge updates main here" 0 "merged T-001" --merge
holds "main here is the merge" [ "$(git rev-parse HEAD)" = "$(git -C "$GH_REMOTE" rev-parse main)" ]

# At push, back online, publish.sh sends the push.
offline_project
set_level push BASE_BRANCH=main
go_offline
reviewed_change
land_run "a landing at push here" 4 "publishing is owed"
says "at push the push alone is owed" \
  "     the push of task/T-001: 1 commit(s) the remote does not have" "$WORK/land.log"
never_says "and no pull request" "the pull request of" "$WORK/land.log"
go_online
publish "at push, back online, publish.sh sends the push" 0 "published T-001"
holds "the remote has the commit" remote_is task/T-001 "$(git rev-parse HEAD)"

# ---- a reply to a person is kept, and sent only for the comment as it was read ------------
# Online, pr-post.sh comments keeps a digest of each comment it showed. Without GitHub a reply
# to such a comment is kept: which comment, as it was read, the answer, and the text file it
# names with a digest of that file — never the words of either. publish.sh alone sends it
# when the host answers, and only while the comment and the text file are as they were.
offline_project
reviewed_pull_request merge
seen=.review/runs/.loop/comments-seen.json
kept=.review/runs/.loop/replies-owed
a_person_comments "$(printf 'Why 42?\nThe tracker says 41.')"
asked="$(person_id)"
pr_post "pr-post.sh comments shows what a person wrote" 0 "The tracker says 41." comments
holds "and keeps a digest of each comment it showed" \
  jq_true --arg id "$asked" '.[$id] | test("^[0-9a-f]{64}$")' "$seen"
go_offline
printf 'The requirements ask for 42: REQUIREMENTS.md, "Answer".\n' >.review/runs/reply-42.md
pr_post "a reply without GitHub is kept" 75 \
  "owed to GitHub: the reply to $asked (not-a-problem) — publish.sh alone sends it" \
  reply "$asked" not-a-problem .review/runs/reply-42.md
holds "its record names the comment as it was read, the answer and the text file" \
  jq_true --arg id "$asked" --slurpfile seen "$seen" --arg file "$PWD/.review/runs/reply-42.md" \
  '.id == $id and .answer == "not-a-problem" and .seen == $seen[0][$id] and .file == $file' \
  "$kept/$asked.json"
holds "and keeps no words of the comment or of the reply" \
  not grep -rqE 'tracker says 41|ask for 42' .review/runs/.loop
publish "publish.sh lists the reply among what is owed" 75 "PUBLISHING WAITS FOR GITHUB"
owed_listed "after the reports and before the statuses" "$WORK/publish.log" \
  "   Owed, and sent in this order by publish.sh alone when it answers:" \
  "     the reply to $asked (not-a-problem)" \
  "     the statuses and the description, made again when they are sent"
pr_post "a reply to a comment never read here is refused" 3 \
  "POSTING REFUSED — 4242 was never read here: pr-post.sh comments shows what people wrote, "\
"when GitHub answers" reply 4242 fixed .review/runs/reply-42.md
holds "and is not kept" not test -e "$kept/4242.json"
go_online
publish "a reply that was kept is sent when the comment is as it was read" 0 \
  "nothing more is owed to https://example.test/pull/1"
says "it says it sent it" "sent: the reply to $asked (not-a-problem)" "$WORK/publish.log"
holds "the reply is posted" posted "<!-- loop:reply $asked not-a-problem -->"
holds "and is kept no longer" not test -e "$kept/$asked.json"
publish "sent again, the reply is not posted twice" 0 "nothing more is owed to"
holds "it is there once" posted_count_is "<!-- loop:reply $asked not-a-problem -->" 1

a_person_comments "And the button is red where the plan says blue."
second="$(jq -r '.[-1].id' "$GH_STATE/comments.json")"
pr_post "pr-post.sh comments shows the second comment" 0 "where the plan says blue" comments
go_offline
printf 'The button is blue now.\n' >.review/runs/reply-blue.md
pr_post "a reply to the second is kept" 75 "owed to GitHub: the reply to $second (fixed)" \
  reply "$second" fixed .review/runs/reply-blue.md
updated="$(jq --arg id "$second" 'map(if (.id | tostring) == $id
  then .body = "And the button is red where the plan says green." else . end)' \
  "$GH_STATE/comments.json")" && printf '%s' "$updated" >"$GH_STATE/comments.json"
go_online
publish "and not when the comment changed meanwhile" 0 \
  "the reply to $second is not sent: the comment changed since it was read — read it again "\
"with pr-post.sh comments, and answer what it says now"
holds "no reply to it is posted" not posted "<!-- loop:reply $second fixed -->"
holds "and it is kept no longer" not test -e "$kept/$second.json"
publish "the merge waits on that comment" 5 \
  "the first that is the loop's $second by  on the pull request, not answered" --check

# A text file used again for another reply: the reply it was named for is not sent. A reply
# posted at once, once GitHub answers, takes the place of the one kept for the same comment.
pr_post "pr-post.sh comments shows it again" 0 "where the plan says green" comments
a_person_comments "The label says Answer, not answer."
third="$(jq -r '.[-1].id' "$GH_STATE/comments.json")"
pr_post "and a third" 0 "The label says Answer" comments
go_offline
printf 'Green it is now.\n' >.review/runs/reply.md
pr_post "a reply to the second, kept" 75 "the reply to $second (fixed)" \
  reply "$second" fixed .review/runs/reply.md
printf 'The label reads Answer now.\n' >.review/runs/reply.md
pr_post "a reply to the third in the same file, kept" 75 "the reply to $third (fixed)" \
  reply "$third" fixed .review/runs/reply.md
go_online
publish "a reply whose text file changed since it was kept is not sent" 0 \
  "the reply to $second is not sent: its text file $PWD/.review/runs/reply.md changed since "\
"the reply was kept — answer it again with pr-post.sh reply"
holds "no reply to it is posted" not posted "<!-- loop:reply $second fixed -->"
holds "and the reply the file now holds is sent" posted "<!-- loop:reply $third fixed -->"
go_offline
printf 'Which green the plan means is not found out yet.\n' >.review/runs/reply-green.md
pr_post "a reply kept" 75 "the reply to $second (unsettled)" \
  reply "$second" unsettled .review/runs/reply-green.md
go_online
printf 'The button is the green of the plan now.\n' >.review/runs/reply-green-2.md
pr_post "a reply posted at once once GitHub answers" 0 "reply to $second (fixed) posted" \
  reply "$second" fixed .review/runs/reply-green-2.md
holds "takes the place of the one kept for the same comment" not test -e "$kept/$second.json"
publish "which is never sent after it" 0 "nothing more is owed to"
holds "so the comment stays answered fixed" not posted "<!-- loop:reply $second unsettled -->"

# GitHub goes while a reply is on its way: the reply is kept.
a_person_comments "One more: the title is cut."
fourth="$(jq -r '.[-1].id' "$GH_STATE/comments.json")"
pr_post "pr-post.sh comments shows a fourth" 0 "the title is cut" comments
printf 'The title is whole now.\n' >.review/runs/reply-title.md
touch "$GH_STATE/down-at-api"
pr_post "a reply whose post loses GitHub on the way is kept" 75 \
  "owed to GitHub: the reply to $fourth (fixed) — publish.sh alone sends it" \
  reply "$fourth" fixed .review/runs/reply-title.md
holds "its record is there" test -f "$kept/$fourth.json"
go_online
publish "and is sent when GitHub answers" 0 "sent: the reply to $fourth (fixed)"
holds "once" posted_count_is "<!-- loop:reply $fourth fixed -->" 1


published_project github
merged_change "a remote not named origin is found" 0 "merged T-001"
holds "the commit reached it through a pull request" gh_called "--base main --head task/T-001"
holds "the base branch was updated from it" remote_is main "$(git rev-parse main)"
holds "that remote's main took the merge" remote_log_has main "Task-Id: T-001"

for url in git@github.com:acme/app.git https://github.com/acme/app.git \
           ssh://git@github.com/acme/app \
           https://token@github.com/acme/app/ ssh://git@ssh.github.com:443/acme/app.git; do
  git remote set-url github "$url"
  holds "$url is acme/app to gh" \
    [ "$(. "$LIB_DIR/common.sh" && remote_repository github)" = "acme/app" ]
done
git remote set-url github git@git.example.com:acme/app.git
holds "another host goes in front" \
  [ "$(. "$LIB_DIR/common.sh" && remote_repository github)" = "git.example.com/acme/app" ]

# part: base
# ---- the base branch --------------------------------------------------------

published_project origin
git switch -q -c trunk
git push -q origin trunk
git -C "$GH_REMOTE" symbolic-ref HEAD refs/heads/trunk
land_change "the HEAD of the remote is the protected base branch" 0 "landed T-001 on task/T-001" pr
holds "the pull request goes to the HEAD of the remote" gh_called "--base trunk --head task/T-001"

published_project origin
git remote set-head origin main
git switch -q -c trunk
git push -q origin trunk
start="$(git rev-parse HEAD)"
git -C "$GH_REMOTE" symbolic-ref HEAD refs/heads/trunk
land_change "the remote is asked, not what a clone recorded" 0 "landed T-001 on task/T-001" push
holds "the base branch on the remote takes no direct push" remote_is trunk "$start"

published_project origin
git switch -q -c develop
git push -q origin develop
land_change "BASE_BRANCH is protected" 0 "landed T-001 on task/T-001" pr BASE_BRANCH=develop
holds "the pull request goes to BASE_BRANCH" gh_called "--base develop --head task/T-001"

published_project origin
start="$(git rev-parse HEAD)"
land_change "a BASE_BRANCH the remote does not have refuses before the commit" 3 \
  "the base branch devlop is not on the remote" pr BASE_BRANCH=devlop
holds "that refusal commits nothing" [ "$(git rev-parse HEAD)" = "$start" ]

published_project origin
git switch -q -c release
land_change "PROTECTED_BRANCHES are left for the branch of the task" 0 \
  "landed T-001 on task/T-001" push 'PROTECTED_BRANCHES="release"'

published_project origin
git -C "$GH_REMOTE" symbolic-ref HEAD refs/heads/nowhere
land_change "with no answer from the remote the base branch is main if it exists" 0 \
  "landed T-001 on task/T-001" pr
holds "the pull request goes to main" gh_called "--base main --head task/T-001"

published_project origin
git branch -q -m main master
git push -q origin master
git -C "$GH_REMOTE" symbolic-ref HEAD refs/heads/nowhere
git push -q origin --delete main
land_change "with no main and no answer from the remote the base branch is master" 0 \
  "landed T-001 on task/T-001" pr
holds "the pull request goes to master" gh_called "--base master --head task/T-001"

# part: selection
# Chosen tests before the whole set. A project of its own, whose harness runs the tests that
# E2E_TESTS names, all of them when it names none, and notes in CHOSEN_CALLS what it was
# asked for. A test fails while its file holds the word broken, and one that is not there
# fails under another name, as test runners say it. chosen_review <name> <exit>
# <line> [reviewer's answer] [verdicts] makes one review of T-300, with notes of its own.
chosen_project="$WORK/chosen-project"
mkdir -p "$chosen_project/.review" "$chosen_project/src" "$chosen_project/e2e" \
  "$chosen_project/qa" "$WORK/chosen" && cd "$chosen_project" || fail_setup "chosen-project"
git init -q -b main && git config user.email selftest@example.com \
  && git config user.name selftest || fail_setup "git init chosen-project"
cat >.review/e2e.sh <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "${E2E_TESTS:-all}" | tr '\n' ' ' >>"$CHOSEN_CALLS"; echo >>"$CHOSEN_CALLS"
[ -z "${CHOSEN_AWAY:-}" ] || [ -z "${E2E_TESTS:-}" ] || exit 75
{ echo '<testsuite>'
  for file in e2e/*.kt; do
    class="$(basename "$file" .kt)"
    for name in works opens; do
      [ -z "${E2E_TESTS:-}" ] || printf '%s\n' "$E2E_TESTS" | grep -qxE "(app[.])?$class[.]$name" \
        || continue
      if [ "$name" = works ] && grep -q broken "$file"; then
        echo "<testcase classname=\"app.$class\" name=\"$name\"><failure/></testcase>"
      else
        echo "<testcase classname=\"app.$class\" name=\"$name\"/>"
      fi
    done
  done
  printf '%s\n' "${E2E_TESTS:-}" | while IFS= read -r id; do
    class="${id%.*}"
    [ -z "$id" ] || [ -f "e2e/${class##*.}.kt" ] \
      || echo "<testcase classname=\"$class\" name=\"initializationError\"><failure/></testcase>"
  done
  echo '</testsuite>'; } >"$2/r.xml"
EOF
chmod +x .review/e2e.sh
for class in AnswerE2E OtherE2E; do printf 'a test\n' >"e2e/$class.kt"; done
printf -- '- **TC-001 Answer.** It shows 42. — e2e: `AnswerE2E.works`\n' >qa/test-cases.md
printf 'fun answer() = 42\n' >src/answer.kt && printf 'plugins {}\n' >build.gradle
cp "$WORK/gates.before-rounds" .review/gates.sh && printf '# Review Policy\n' \
  >.review/review-policy.md && git add . && git commit -q -m start \
  || fail_setup "chosen-project commit"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nWHOLE_SET_AFTER=0\n' >.review/land.conf
printf '{"id": "T-300", "title": "Answer", "category": "bugfix", "scope": ["src/*", "e2e/*"], '\
'"affects": [], "exit_criteria": []}' >.review/T-300.json
chosen_reviews=0
chosen_review() {
  local name="$1" expected_exit="$2" expected_line="$3"
  local answer='{"findings":[]}' verdicts='{"verdicts":[]}'
  chosen_reviews=$((chosen_reviews + 1))
  chosen_notes="$WORK/chosen/$chosen_reviews"
  mkdir -p "$chosen_notes"
  touch "$chosen_notes/calls"
  printf '%s' "${4:-$answer}" >"$chosen_notes/reviewer.json"
  printf '%s' "${5:-$verdicts}" >"$chosen_notes/maintainer.json"
  CHOSEN_CALLS="$chosen_notes/calls" E2E_REPEAT_PAUSE=0 \
    REVIEWER_CMD="touch $chosen_notes/reviewer-ran; cat $chosen_notes/reviewer.json #" \
    MAINTAINER_CMD="cat $chosen_notes/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/T-300.json >"$chosen_notes/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$chosen_notes/run.log"
}
# asked_for <name> <line>...: what the harness was asked for, a line a call.
asked_for() {
  local name="$1"; shift
  if [ "$(sed 's/ *$//' "$chosen_notes/calls")" = "$(printf '%s\n' "$@")" ]; then
    echo "ok    $name"
  else
    echo "FAIL  $name: the harness was asked for, a line a call:"
    sed 's/^/      /' "$chosen_notes/calls"
    FAILURES=$((FAILURES + 1))
  fi
}
# timed_stages <name> <stages>: what the newest pass recorded of its time, the autotests first.
timed_stages() {
  local timed run
  run="$(newest_run)"
  timed="$({ cat ".review/runs/$(jq -r '.autotests // ""' "$run/meta.json")/stages.jsonl"
             cat "$run/stages.jsonl"; } 2>/dev/null | jq -r '"\(.stage) \(.outcome)"' | paste -sd, - \
    | sed 's/,/, /g')"
  if [ "$timed" = "$2" ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1: «$timed», not «$2»"
    FAILURES=$((FAILURES + 1))
  fi
}
printf 'fun answer() = 43\n' >src/answer.kt
chosen_review "a change of no test runs the whole set alone" 0 "CLEAN"
asked_for "the harness is called once, for all" all
printf 'broken\n' >>e2e/AnswerE2E.kt
chosen_review "a test the work changed fails before the whole set" 7 \
  "E2E RED — the work goes back. Failing among the chosen tests:"
asked_for "only the tests of the changed file were asked for" \
  "app.AnswerE2E.opens app.AnswerE2E.works"
says "it names the failed test" "   app: failed: app.AnswerE2E.works" "$chosen_notes/run.log"
if [ ! -e "$chosen_notes/reviewer-ran" ]; then
  echo "ok    and no review was made"
else
  echo "FAIL  and no review was made: the reviewer ran"
  FAILURES=$((FAILURES + 1))
fi
run_records "the run ends with red tests and counts no review" \
  '.end == "e2e-red" and .exit == 7 and .count == null'
timed_stages "its time names the red tests" "gates pass, chosen-tests red"
"$LIB_DIR/land.sh" --task-file .review/T-300.json --run "$(newest_run)" >"$WORK/land.log" 2>&1
check "such a run does not land" 3 "this is not a completed review run" $? "$WORK/land.log"
printf 'a test\n' >e2e/AnswerE2E.kt
printf 'fun answer() = 44\n' >src/answer.kt
chosen_review "a test that failed last is asked for though its file is as it was" 0 "CLEAN"
asked_for "it alone first, then all" "app.AnswerE2E.works" all
timed_stages "each stage of the run is timed, in its order" \
  "gates pass, chosen-tests pass, e2e pass, review pass"
says "what it came to is said" "── e2e first: pass" "$chosen_notes/run.log"
printf 'a note\n' >>e2e/AnswerE2E.kt
chosen_review "a finding is accepted on work whose tests all passed" 3 "accepted (>= major): 1" \
  '{"findings":[{"id":"F-001","file":"src/answer.kt","line":1,"code_quote":"fun answer() = 44",
    "category":"bug","severity":"major","confidence":"confirmed","evidence":"44 is not 42"}]}' \
  "$(verdict '"accept"' no-rule-fired)"
asked_for "those of the work first" "app.AnswerE2E.opens app.AnswerE2E.works" all
timed_stages "and the triage is timed after the review" \
  "gates pass, chosen-tests pass, e2e pass, review pass, triage pass"
printf 'broken\n' >>e2e/OtherE2E.kt
git add e2e/OtherE2E.kt && git commit -q -m "another task broke it" || fail_setup "chosen commit"
printf 'fun answer() = 45\n' >src/answer.kt
chosen_review "a failing test the work did not change is found by the whole set" 7 \
  "app: failed: app.OtherE2E.works"
printf 'fun answer() = 46\n' >src/answer.kt
chosen_review "and is asked for first by the next run" 7 "E2E RED — the work goes back."
asked_for "with the tests of the work" \
  "app.AnswerE2E.opens app.AnswerE2E.works app.OtherE2E.works"
git mv e2e/OtherE2E.kt e2e/ElseE2E.kt && printf 'a test\n' >e2e/ElseE2E.kt \
  || fail_setup "chosen rename"
chosen_review "a test that failed and is gone holds nothing" 0 "CLEAN"
asked_for "though it was asked for" \
  "app.AnswerE2E.opens app.AnswerE2E.works app.OtherE2E.works" all
printf 'fun answer() = 47\n' >src/answer.kt
CHOSEN_AWAY=1 chosen_review "chosen tests whose device is not there hold nothing" 0 "CLEAN"
says "that is said" "the chosen tests did not run; the whole set does" "$chosen_notes/run.log"
git add e2e src && git commit -q -m "the work so far" || fail_setup "chosen commit"
printf 'broken\n' >e2e/FreshE2E.kt
printf -- '- **TC-002 Fresh.** It works. — e2e: `FreshE2E.works`\n' >>qa/test-cases.md
chosen_review "a test that never ran is asked for once a case names it" 7 "E2E RED — the work goes back."
asked_for "by the name of the case" "FreshE2E.works"
says "and its failure is known by its whole name" "   app: failed: app.FreshE2E.works" \
  "$chosen_notes/run.log"
record_holds "the record says which platform is red" "$(newest_run)/e2e.json" \
  '.chosen == true and .status == "red" and .results.app.outcome == "red"'
printf 'a test\n' >e2e/FreshE2E.kt
chosen_review "once it passes the review is made" 0 "CLEAN"
if [ "$( . "$LIB_DIR/common.sh"; printf '%s\n' 'a.B.shows42(int)[1]' 'a.B.opens it (empty)' \
     'a.B.opens it (empty)[2]' 'a.B.works' | jq -Rr "$JQ_PLAIN plain" | tr '\n' '|')" \
     = 'a.B.shows42|a.B.opens it (empty)|a.B.opens it (empty)|a.B.works|' ]; then
  echo "ok    a name loses what a report adds to it, and nothing of its own"
else
  echo "FAIL  a name loses what a report adds to it, and nothing of its own"
  FAILURES=$((FAILURES + 1))
fi
sed 's/E2E_TESTS/E2E_NONE/g; s/^{ echo/# E2E_TESTS is named here alone\
{ echo/' .review/e2e.sh >"$WORK/chosen/e2e.sh" && cat "$WORK/chosen/e2e.sh" >.review/e2e.sh \
  || fail_setup "chosen harness"
chosen_review "a harness that names E2E_TESTS in a comment alone is to be mended first" 1 \
  "land a task of its own first"
says "and the run says what it lacks" "let .review/e2e.sh run the tests" "$chosen_notes/run.log"
sed -i.bak 's/^# E2E_TESTS is named.*/# E2E_TESTS cannot: no runner does/' .review/e2e.sh \
  && rm -f .review/e2e.sh.bak
chosen_review "one that says why it never can runs the whole set" 0 "CLEAN"
never_says "and nothing is said of chosen tests" "e2e first" "$chosen_notes/run.log"

# The area of a task: with nothing set, the tests of the cases it names before its merge,
# and the whole set once much has changed since it last passed (e2e_extent, common.sh).
git checkout -q .review/e2e.sh && printf 'a test\n' >e2e/OtherE2E.kt \
  && printf -- '- **TC-003 Other.** It opens. — e2e: `OtherE2E.works`\n' >>qa/test-cases.md \
  && git add . && git commit -q -m "before the area" || fail_setup "area commit"
affects() {
  jq --argjson ids "$1" '.affects = $ids' .review/T-300.json >"$WORK/T-300.json" \
    && cp "$WORK/T-300.json" .review/T-300.json
}
# app_lines <file> <count> <word>: a file of the app of so many lines.
app_lines() { yes "val $3 = 1" | head -n "$2" >"$1"; }
printf 'fun answer() = 50\n' >src/answer.kt
chosen_review "the whole set passes, and is remembered" 0 \
  "── e2e: the whole set — .review/e2e.sh changed since the last one"
sed -i.bak '/WHOLE_SET_AFTER/d' .review/land.conf && rm -f .review/land.conf.bak
affects null
printf 'fun answer() = 51\n' >src/answer.kt
chosen_review "a task that names no cases is sent to name them" 1 "NO AREA — "
says "and is told which" "whose steps run through what changed" "$chosen_notes/run.log"
asked_for "with no test run" ""
affects '["TC-001", "TC-999"]'
chosen_review "an id that is no case is named" 1 "names no case of qa/test-cases.md: TC-999"
affects '["TC-001"]'
printf 'broken\n' >e2e/OtherE2E.kt && git commit -q -m "broken elsewhere" e2e/OtherE2E.kt \
  || fail_setup "area broken"
chosen_review "a small change runs the area alone, with nothing set" 0 "── e2e of the area: pass"
asked_for "which is the test of the case it names" "app.AnswerE2E.works"
record_holds "its record is a pass of the area" "$(newest_run)/e2e.json" \
  '.status == "pass" and .chosen == true and .platforms == ["app"] and .extent.extent == "area"'
"$LIB_DIR/land.sh" --task-file .review/T-300.json --run "$(newest_run)" >"$WORK/land.log" 2>&1
check "and it lands as far as /qa is concerned" 3 "condition 7: no /qa record" $? "$WORK/land.log"
affects '[]'
printf 'fun answer() = 52\n' >src/answer.kt
chosen_review "a change that reaches no case passes" 0 "── e2e of the area: no test is of this work"
asked_for "with no test run either" ""
affects '["TC-001"]'
app_lines src/many.kt 1990 many
git add src/many.kt && git commit -q -m "a task merged before" || fail_setup "area many"
printf 'fun answer() = 53\n' >src/answer.kt
chosen_review "what merged before counts, and fewer lines than the limit are an area" 0 \
  "1992 line(s) of the app changed"
app_lines src/more.kt 10 more
chosen_review "with the line that reaches it the whole set runs, and finds what was missed" 7 \
  "── e2e: the whole set — 2002 lines of the app changed since the last one"
if jq -se 'last | .missed == ["app.OtherE2E.works"] and .extent == "whole" and .cases == 1' \
     "$(git rev-parse --git-common-dir)/coding-standards/area.jsonl" >/dev/null; then
  echo "ok    the test the area had not named is noted"
else
  echo "FAIL  the test the area had not named is noted"
  FAILURES=$((FAILURES + 1))
fi
"$LIB_DIR/times.sh" >"$WORK/times.log" 2>&1
says "times.sh compares by the settings" \
  "  WHOLE_SET_AFTER=2000 AREA_ESTIMATE=plain AREA_SECOND=no: 1 task(s)" "$WORK/times.log"
says "and names what the area missed" \
  "    found by a whole set outside the area: app.OtherE2E.works" "$WORK/times.log"
printf 'a test\n' >e2e/OtherE2E.kt
chosen_review "once it passes the count starts anew" 0 "CLEAN"
git worktree add -q "$WORK/area-copy" && printf 'RISK_PATHS="src/store/*"\n' >>.review/land.conf \
  || fail_setup "area worktree"
extent_in() {
  ( cd "$1" && . "$LIB_DIR/common.sh" && e2e_extent "$chosen_project/.review/land.conf" \
      "$(work_tree_id)" ) >"$WORK/extent.log" 2>&1
}
git add . && git commit -q -m "the area so far" && git -C "$WORK/area-copy" merge -q main \
  && mkdir -p "$WORK/area-copy/src/store" || fail_setup "area merge"
app_lines "$WORK/area-copy/src/store/a.kt" 199 store
extent_in "$WORK/area-copy"
says "another copy knows of the pass, and a line of RISK_PATHS counts as ten" \
  '"extent":"area","why":"","lines":1990' "$WORK/extent.log"
app_lines "$WORK/area-copy/src/store/a.kt" 200 store
printf 'many\nlines\nof a test\n' >"$WORK/area-copy/e2e/ManyE2E.kt"
extent_in "$WORK/area-copy"
says "so 200 of them are the whole set, and lines of a test are none" \
  '"why":"2000 lines of the app changed since the last one","lines":2000' "$WORK/extent.log"
git worktree remove --force "$WORK/area-copy"
printf 'AREA_SECOND=yes\nAREA_ESTIMATE=careful\n' >>.review/land.conf
printf 'fun answer() = 54\n' >src/answer.kt
chosen_review "with AREA_SECOND the reviewer names cases too" 0 \
  "the reviewer names cases the tests did not run for: TC-003" \
  '{"findings":[],"affects":["TC-003","TC-001"]}'
chosen_review "and the next run on the same work takes them in" 0 "── e2e of the area: 2 test(s)"
asked_for "with the tests of both" "app.AnswerE2E.works app.OtherE2E.works"
printf -- '- **TC-004 Gone.** It ends. — e2e: `GoneE2E.works`\n' >>qa/test-cases.md
affects '["TC-001", "TC-004"]'
chosen_review "a test of the area that did not run is no pass: the whole set runs" 7 \
  "named but did not pass: GoneE2E.works"
record_holds "and the record says so" "$(newest_run)/e2e.json" \
  '.extent.extent == "whole" and .chosen == false'
sed -i.bak '/TC-004/d' qa/test-cases.md && rm -f qa/test-cases.md.bak
affects '["TC-001"]'
printf 'fun answer() = 55\n' >src/answer.kt
printf 'E2E_PATHS="src/* e2e/*"\n' >>.review/land.conf
chosen_review "the area passes" 0 "── e2e of the area: pass"
printf 'a note\n' >notes.md
chosen_review "and is kept when documents alone change" 0 "── e2e: kept"
affects '["TC-001", "TC-003"]'
printf 'more\n' >>notes.md
chosen_review "but not for a case named since" 0 "── e2e of the area: 2 test(s)"
affects null
chosen_review "AREA_ESTIMATE=careful asks for more" 1 "in doubt too"
if [ "$( . "$LIB_DIR/common.sh"; printf '1\t2\t%s\n' src/contest/a.kt src/latest/b.kt \
     app/src/androidTest/c.kt App/UITests/d.swift src/test/e.kt src/FooTest.kt docs/f \
     | grep -vE "$NO_APP_CODE" | cut -f3 | paste -sd, - )" = src/contest/a.kt,src/latest/b.kt ]; then
  echo "ok    a path that only holds the letters of test is the app's"
else
  echo "FAIL  a path that only holds the letters of test is the app's"
  FAILURES=$((FAILURES + 1))
fi

# A new test is asked of both platforms, and the one that has none of it says nothing.
mkdir -p androidApp iosApp && printf '<category android:name="android.intent.category.LAUNCHER"/>\n' \
  >androidApp/AndroidManifest.xml && printf 'SDKROOT = iphoneos; com.apple.product-type.application\n' \
  >iosApp/project.pbxproj
sed -i.bak -e 's/^{ echo .<testsuite>.*/[ "$1" != ios ] || [ "${E2E_TESTS:-}" != NewE2E.works ] || exit 0\
{ echo "<testsuite name=\\"$1\\">"/' .review/e2e.sh && rm -f .review/e2e.sh.bak
sed -i.bak '/AREA_ESTIMATE/d' .review/land.conf && rm -f .review/land.conf.bak
affects '[]'
chosen_review "the whole set passes on two platforms" 0 "e2e: pass on android ios"
git add . && git commit -q -m "two platforms"
printf 'a test\n' >e2e/NewE2E.kt
printf -- '- **TC-009 New.** It opens. — e2e: `NewE2E.works`\n' >>qa/test-cases.md
affects '["TC-009"]'
printf 'fun answer() = 77\n' >src/answer.kt
chosen_review "a new test of one platform leaves the other out" 0 "── e2e of the area: pass"
affects '["TC-001", "TC-009"]'
sed -i.bak '2i\
[ "$1" != ios ] || [ -z "${E2E_TESTS:-}" ] || exit "${IOS_EXIT:-0}"
' .review/e2e.sh && rm -f .review/e2e.sh.bak
git commit -qam "a platform that runs nothing" || fail_setup "a platform that runs nothing"
chosen_review "the harness changed, so the whole set runs" 0 "e2e: pass on android ios"
for ios_exit in 0 65; do
  printf 'fun answer() = 8%s\n' "$ios_exit" >src/answer.kt
  export IOS_EXIT="$ios_exit"
  chosen_review "a platform that ran none of its own tests is no pass (its exit $ios_exit)" 0 \
    "not every test of it could be run apart"
done
unset IOS_EXIT

# The time of a task: times.sh over records made here. T-301 has two runs and a landing, a
# line that is broken, a run of before the stages were timed and a /qa whose time is before
# its folder was made; T-302 is another task.
mkdir -p "$WORK/times/.review/runs" && cd "$WORK/times" || fail_setup "times"
for run in 1 2 3 land-4 qa-5; do mkdir -p ".review/runs/$run" || fail_setup "times runs"; done
stage_line() {
  printf '{"task":"%s","stage":"%s","since":%s,"until":%s,"outcome":"%s","waited":%s}\n' "$@"
}
for run in 1 2; do printf '{"task": "T-301", "time": 2000}' >".review/runs/$run/meta.json"; done
printf '{"task": "T-301", "time": 900}' >.review/runs/3/meta.json
{ stage_line T-301 gates 1000 1015 pass 0; stage_line T-301 review 1015 1315 pass 0
  stage_line T-301 e2e 1315 4315 red 720; echo '{"task": "T-301", "stage"'; } \
  >.review/runs/1/stages.jsonl
{ stage_line T-301 e2e 5000 7000 none 0; stage_line T-302 e2e 5000 9000 pass 0; } \
  >.review/runs/2/stages.jsonl
mkdir -p .review/runs/qa-6 || fail_setup "times qa"
printf '{"task": "T-301", "started": 7000, "time": 7600, "failures": []}' \
  >.review/runs/qa-6/qa.json
printf 'broken' >.review/runs/2/meta.json
stage_line T-301 landing-gates 8000 8200 pass 0 >.review/runs/land-4/stages.jsonl
printf '{"task": "T-301", "time": 8200, "failures": [{"case": "TC-001"}]}' \
  >.review/runs/qa-5/qa.json
"$LIB_DIR/times.sh" T-301 >"$WORK/times.log" 2>&1
check "the time of a task is summed up by its stages" 0 "All stages: 1 h 42 min." $? \
  "$WORK/times.log"
for line in "Checks before a review  1     -    -          under 1 min             -" \
  "End-to-end tests        2     1    1          1 h 23 min              12 min" \
  "Checks at a landing     1     -    -          3 min                   -" \
  "/qa                     2     1    -          10 min and 1 not timed  -" \
  "From the first to the end of the last: 2 h 0 min." \
  "Review runs with no time recorded: 1."; do
  says "it says: $(printf '%s' "$line" | tr -s ' ')" "$line" "$WORK/times.log"
done
"$LIB_DIR/times.sh" >"$WORK/times.log" 2>&1
check "with no task it sums up them all" 0 "End-to-end tests        3 " $? "$WORK/times.log"
"$LIB_DIR/times.sh" T-303 >"$WORK/times.log" 2>&1
check "a task with no run has no time" 0 "None timed yet." $? "$WORK/times.log"
if [ "$( . "$LIB_DIR/common.sh"; stage_times T-301 7500 \
     | jq -c '[.stages[].stage, .untimed]')" = '["landing-gates","qa",0]' ]; then
  echo "ok    what came before a landing of the task is left out where that is asked"
else
  echo "FAIL  what came before a landing of the task is left out where that is asked"
  FAILURES=$((FAILURES + 1))
fi

# part: category
# The kind of work. A project of its own, whose app is src/ and whose E2E_PATHS say so: a
# change of docs/ alone runs no end-to-end test, and the harness, which notes each run in
# KIND_TOUCHED, is not called. A task of the category document is answer work: a finding
# holds it only as an error in an answer (blocker), and the second review in a row that
# accepts none ends the rounds. kind_review <task> <category> <severity or -> <line> runs
# one review after a change of docs/notes.md, its finding at the line given.
kind_project="$WORK/kind-project"
mkdir -p "$kind_project/.review" "$kind_project/src" "$kind_project/docs" "$kind_project/qa" \
  || fail_setup "kind-project"
cd "$kind_project" || fail_setup "cd kind-project"
git init -q -b main && git config user.email selftest@example.com \
  && git config user.name selftest || fail_setup "git init kind-project"
printf -- '- **TC-001 Answer.** Open the app: it shows 42. — e2e: `AnswerE2E.shows42`\n' \
  >qa/test-cases.md && cp "$WORK/e2e.green" .review/e2e.sh || fail_setup "kind-project harness"
printf 'fun answer() = 42\n' >src/answer.kt && printf 'plugins {}\n' >build.gradle \
  && printf 'fun other() = 0\n' >src/other.kt || fail_setup "kind-project files"
for line in $(seq 9); do printf 'Note %s.\n' "$line"; done >docs/notes.md
git add . && git commit -q -m start || fail_setup "kind-project commit"
cp "$WORK/gates.before-rounds" .review/gates.sh && printf '# Review Policy\n' \
  >.review/review-policy.md || fail_setup "kind-project gates"
kind_conf() {
  printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_PATHS="src/* build.gradle"\n' \
    >.review/land.conf
}
kind_conf
KIND_TOUCHED="$WORK/kind-touched"
kind_review() {
  local task_id="$1" category="$2" severity="$3" at="${4:-1}"
  [ -f ".review/$task_id.json" ] || printf '{"id": "%s", "title": "Notes", "category": "%s", '\
'"scope": ["docs/*", "src/*"], "exit_criteria": []}' "$task_id" "$category" \
    >".review/$task_id.json"
  mkdir -p ".review/runs/0-qa-$task_id"
  printf '{"task": "%s", "failures": []}' "$task_id" >".review/runs/0-qa-$task_id/qa.json"
  printf 'More.\n' >>docs/notes.md
  if [ "$severity" = - ]; then
    printf '{"findings":[]}' >"$WORK/reviewer.json"
    printf '{"verdicts":[]}' >"$WORK/maintainer.json"
  else
    printf '{"findings":[{"id":"F-001","file":"docs/notes.md","line":%s,"code_quote":"Note %s.",'\
'"category":"bug","severity":"major","confidence":"confirmed",'\
'"evidence":"the note says the opposite of the source it cites"}]}' "$at" "$at" \
      >"$WORK/reviewer.json"
    printf '{"verdicts":[{"finding_id":"F-001","verdict":"accept","severity":"%s",'\
'"decision_rule":"no-rule-fired","reason":"the source says otherwise"}]}' "$severity" \
      >"$WORK/maintainer.json"
  fi
  rm -f "$KIND_TOUCHED"
  E2E_TOUCH="$KIND_TOUCHED" REVIEWER_CMD="cat $WORK/reviewer.json #" \
    MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file ".review/$task_id.json" >"$WORK/run.log" 2>&1
}
kind_case() {
  local name="$1" expected_exit="$2" expected_line="$3"; shift 3
  kind_review "$@"
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
}
kind_land() {
  "$LIB_DIR/land.sh" --task-file ".review/$2.json" --run "$(newest_run)" >"$WORK/land.log" 2>&1
  check "$1" "$3" "$4" $? "$WORK/land.log"
}
harness_ran() {
  local ran=false
  [ ! -e "$KIND_TOUCHED" ] || ran=true
  if [ "$ran" = "$2" ]; then
    echo "ok    $1"
  else
    echo "FAIL  $1"
    FAILURES=$((FAILURES + 1))
  fi
}

kind_case "a change that reaches none of E2E_PATHS runs no end-to-end test" 0 \
  "e2e: not run — the change reaches none of E2E_PATHS" T-200 document -
harness_ran "and the harness is not called" false
REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-200.json >"$WORK/run.log" 2>&1
check "a run on the same work after it is no repeat of tests that never ran" 0 \
  "e2e: not run — the change reaches none of E2E_PATHS" $? "$WORK/run.log"
never_says "and does not say the work is reviewed already" "the checks of this work are green" \
  "$WORK/run.log"
unlisted_reaches_app() {
  ( . "$LIB_DIR/common.sh" && change_reaches_app .review/land.conf no-such-revision ) \
    >/dev/null 2>&1
}
holds "a change that git cannot list reaches the app: its tests run" unlisted_reaches_app
e2e_check "/qa may go on after a change that reached no end-to-end test" 0 "check exited 0"
kind_land "such a change lands" T-200 0 "Exit-Criteria: 0 verified"
printf 'THRESHOLD=major\nLANDING=off\nE2E_PATHS="src/*"\n' >.review/land.conf
kind_land "a landing refuses once E2E_PATHS changed after the review" T-200 3 \
  "E2E_PATHS of .review/land.conf has changed since"
kind_conf
printf 'fun answer() = 43\n' >src/answer.kt
kind_case "a change of the app runs the end-to-end tests" 0 "e2e: pass" T-201 bugfix -
harness_ran "and the harness is called" true
passed_run="$(newest_run)"
kind_case "a fix after the pass that changes a document alone keeps the pass" 0 \
  "── e2e: kept — the tests passed (.review/runs/$(basename "$passed_run")/e2e.json), and "\
"only documents have changed since" T-201 bugfix -
harness_ran "and the harness is not called" false
kept_run="$(newest_run)"
record_holds "the kept pass holds the results, and says where it is from" "$kept_run/e2e.json" \
  '.status == "pass" and (.results.app.passed | length) > 0
   and (.kept.record | endswith("'"$(basename "$passed_run")"'/e2e.json"))'
kind_case "a second fix keeps it as well" 0 "── e2e: kept" T-201 bugfix -
record_holds "and names the run that ran them, not the one that kept them" \
  "$(newest_run)/e2e.json" '.kept.record | endswith("'"$(basename "$passed_run")"'/e2e.json")'
e2e_check "/qa may go on after a pass that was kept" 0 "check exited 0"
kind_land "work whose pass was kept lands" T-201 0 "Exit-Criteria: 0 verified"
printf 'THRESHOLD=major\nLANDING=off\nE2E_PATHS="src/*"\n' >.review/land.conf
kind_land "and is refused once E2E_PATHS changed after it" T-201 3 \
  "and E2E_PATHS of .review/land.conf has changed since"
kind_case "nor is a pass kept that other paths were read for" 0 "e2e: pass" T-201 bugfix -
kind_conf
kind_case "a pass on this app with these paths is kept again" 0 "e2e: kept" T-201 bugfix -
rm -f "$KIND_TOUCHED"
E2E_TOUCH="$KIND_TOUCHED" REVIEWER_CMD="cat $WORK/reviewer.json #" \
  MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-201.json --again >"$WORK/run.log" 2>&1
check "--again runs the tests that would be kept" 0 "e2e: pass" $? "$WORK/run.log"
harness_ran "with the harness" true
printf -- '- **TC-002 Start.** Open the app: it starts. — e2e: `AnswerE2E.starts`\n' \
  >>qa/test-cases.md
kind_case "a test a case names since the pass is run" 0 "e2e: pass" T-201 bugfix -
git checkout -q -- qa/test-cases.md
kind_case "another task keeps no pass of this one" 0 "e2e: pass" T-206 bugfix -
printf 'fun answer() = 44\n' >src/answer.kt
E2E_XML="$(xml shows42=failed starts)" \
  kind_case "a later change of the app runs them, and they are red" 7 "E2E RED" T-201 bugfix -
printf 'fun answer() = 43\n' >src/answer.kt
kind_case "the app as it was when they passed keeps that pass" 0 "e2e: kept" T-201 bugfix -
E2E_XML="$(xml shows42=failed starts)" REVIEWER_CMD="cat $WORK/reviewer.json #" \
  MAINTAINER_CMD="cat $WORK/maintainer.json #" \
  "$WORK/pass.sh" --task-file .review/T-201.json --again >"$WORK/run.log" 2>&1
check "tests that passed on this app are red on it when run again" 7 "E2E RED" $? "$WORK/run.log"
kind_case "then no pass is kept: the newest try says red" 0 "e2e: pass" T-201 bugfix -
printf 'x\n' >src/new.kt
kind_case "a new file of the app runs them" 0 "e2e: pass" T-201 bugfix -
rm -f src/new.kt
kind_case "once it is gone, the pass from before it is kept" 0 "e2e: kept" T-201 bugfix -
mkdir -p flows && printf 'tap\n' >flows/start.yaml
kind_case "a test that E2E_PATHS forgets runs them" 0 "e2e: pass" T-201 bugfix -
kind_case "and is kept once it passed" 0 "e2e: kept" T-201 bugfix -
printf '# another harness\n' >>.review/e2e.sh
kind_case "a pass of another harness is not kept" 0 "e2e: pass" T-201 bugfix -
git checkout -q -- .review/e2e.sh
printf 'key=1\n' >local.properties && printf 'local.properties\nbuild/\n' >.gitignore
kind_case "a file git ignores counts" 0 "e2e: pass" T-201 bugfix -
mkdir -p build && printf 'out\n' >build/out
kind_case "a folder it ignores does not" 0 "e2e: kept" T-201 bugfix -
printf 'key=2\n' >local.properties
kind_case "and a change of that file runs them" 0 "e2e: pass" T-201 bugfix -
git update-index --assume-unchanged src/other.kt && printf 'fun other() = 1\n' >src/other.kt
kind_case "a change git was told not to look at runs them" 0 "e2e: pass" T-201 bugfix -
git update-index --no-assume-unchanged src/other.kt && git checkout -q -- src/other.kt
printf 'a page of the app\n' >src/help.md
kind_case "a document the app ships runs them" 0 "e2e: pass" T-201 bugfix -
printf 'fun odd() = 0\n' >'src/odd"name.kt'
kind_case "a file whose name git quotes runs them" 0 "e2e: pass" T-201 bugfix -
printf 'fun odd() = 1\n' >'src/odd"name.kt'
kind_case "and so does a change of it" 0 "e2e: pass" T-201 bugfix -
kind_case "before a failure of /qa the pass is kept" 0 "e2e: kept" T-201 bugfix -
mkdir -p .review/runs/1-qa-T-201
printf '{"task": "T-201", "failures": [{"case": "TC-001"}]}' >.review/runs/1-qa-T-201/qa.json
kind_case "after it the tests run" 0 "e2e: pass" T-201 bugfix -
rm -rf .review/runs/1-qa-T-201 src flows build local.properties .gitignore
git checkout -q -- src
git checkout -q -- src/answer.kt
printf '# a change of the harness\n' >>.review/e2e.sh
kind_case "a change of the harness runs them too" 0 "e2e: pass" T-202 document -
git checkout -q -- .review/e2e.sh
printf 'E2E_PATHS=""\nTHRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\n' >.review/land.conf
kind_case "with no E2E_PATHS every change runs them" 0 "e2e: pass" T-203 document -
kind_case "and so does a document after a pass" 0 "e2e: pass" T-203 document -
kind_conf
git mv src/answer.kt docs/answer.md || fail_setup "moved app file"
kind_case "a file of the app that moved out of its paths runs them" 0 "e2e: pass" T-204 bugfix -
git mv docs/answer.md src/answer.kt || fail_setup "app file back"
printf 'THRESHOLD=major\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_PATHS="src/ build.gradle"\n' \
  >.review/land.conf
kind_case "a path of E2E_PATHS that matches no file runs them on every change" 0 "e2e: pass" \
  T-205 document -
says "and the run says which path" "src/ matches no file of the project" "$WORK/run.log"
kind_conf

kind_case "answer work: a review with no error in an answer sends its findings to the executor" \
  3 "answer work: no error in an answer to an exit criterion — fix these" T-210 document major 1
says "the maintainer is told the task is answer work" "## This task is answer work" \
  "$(newest_run)/maintainer-prompt.md"
kind_case "the second such review in a row ends the rounds" 0 \
  "the rounds end here; its 1 finding(s) are recorded in optional.json" T-210 document major 7
says "and accepts none" "accepted (>= major): 0" "$WORK/run.log"
holds "the run keeps how many it recorded" jq_true '.recorded == 1' "$(newest_run)/meta.json"
kind_land "the task lands with its findings recorded" T-210 0 "Exit-Criteria: 0 verified"
kind_case "answer work: an error in an answer holds the task" 3 "accepted (>= major): 1" \
  T-211 research blocker 1
kind_case "and goes on holding it in the next review" 3 "accepted (>= major): 1" \
  T-211 research blocker 7
kind_case "a review with no error in an answer after one with an error is the first in a row" 3 \
  "fix these, and a second review like this ends the rounds" T-211 research major 1
kind_case "the code's work: a review with a finding goes to the executor" 3 \
  "accepted (>= major): 1" T-212 bugfix major 1
kind_case "and so does the next one, as before" 3 "accepted (>= major): 1" T-212 bugfix major 7
never_says "with nothing said of answer work" "answer work" "$WORK/run.log"
never_says "nor to the maintainer" "## This task is answer work" \
  "$(newest_run)/maintainer-prompt.md"
printf 'fun answer() = 44\n' >src/answer.kt
kind_case "a task of an answer category whose change reaches the app is no answer work" 3 \
  "accepted (>= major): 1" T-214 document major 1
kind_case "and its second review holds it as the code's work" 3 "accepted (>= major): 1" \
  T-214 document major 7
never_says "and nothing is said of answer work there" "answer work" "$WORK/run.log"
git checkout -q -- src/answer.kt
printf 'ANSWER_CATEGORIES=none\n' >>.review/land.conf
kind_case "ANSWER_CATEGORIES=none makes no task answer work" 3 "accepted (>= major): 1" \
  T-213 document major 1
kind_case "and its second review holds the task as before" 3 "accepted (>= major): 1" \
  T-213 document major 7
cd "$WORK" || fail_setup "cd back"

# On the pull request, a change that reaches none of E2E_PATHS: its review posts the tests as
# not run and holds nothing, its summary and the runs of the description say why, and the
# merge goes on (M2).
published_project origin
land_change "a pull request whose change reaches none of E2E_PATHS" 0 \
  "pull request: https://example.test/pull/1" pr 'E2E_PATHS=".review/e2e.sh"'
pr_review "its review runs no end-to-end test" 0 \
  "e2e: not run — the change reaches none of E2E_PATHS"
holds "the tests' status is green" status_is loop/e2e-app success
holds "and says they did not run and why" status_says loop/e2e-app \
  "not run: the change does not reach the app"
holds "the summary of the review says so" posted \
  "The end-to-end tests did not run: the change reaches none of the paths they depend on"
qa_checked
holds "the runs of the description say it" jq_true '.[0].body
  | contains("no end-to-end test: the change does not reach the app")' "$GH_STATE/prs.json"
publish "the merge is not held by tests that did not run" 0 "ready to merge" --check
cp "$(newest_run)/approved.json" "$WORK/approved.kept.json"
printf '[{"id": "F-001", "severity": "major"}]\n' >"$(newest_run)/approved.json"
publish "an accepted finding holds the merge where no test waits for it" 3 \
  "M3: 1 accepted finding(s) at or above major are unresolved" --check
cp "$WORK/approved.kept.json" "$(newest_run)/approved.json"
set_level pr 'E2E_PATHS="src/*"'
publish "once E2E_PATHS changed the merge waits for a review" 3 \
  "E2E_PATHS of .review/land.conf has changed since" --check
pr_post "and the statuses posted again" 0 "statuses posted" statuses
holds "say the tests' status no longer holds" status_is loop/e2e-app failure

# A fix of a document after the tests passed: their pass is kept, on the new commit too.
published_project origin
land_change "a pull request of the app" 0 "pull request: https://example.test/pull/1" pr \
  'E2E_PATHS="src/*.kt"'
pr_review "its review runs the end-to-end tests" 0 "e2e: pass"
printf 'A note.\n' >src/notes.md
pr_land "a fix of a document is added to it" 0 "https://example.test/pull/1"
pr_review "the review of the fix keeps the pass" 0 "only documents have changed since"
holds "the tests' status is green on the new commit" status_is loop/e2e-app success
holds "and says that the pass was kept" status_says loop/e2e-app \
  "passed — only documents have changed since"
holds "and so does the summary of the review" posted \
  "Kept from an earlier run of this task: only documents have changed since the tests passed."
qa_checked
publish "the merge is not held by a pass that was kept" 0 "ready to merge" --check
set_level pr 'E2E_PATHS="src/*"'
publish "once E2E_PATHS changed the merge waits for a review" 3 \
  "and E2E_PATHS of .review/land.conf has changed since" --check
cd "$WORK" || fail_setup "cd back"

# suite: setup
export CLAUDE_CONFIG_DIR="$WORK/claude-home"
mkdir -p "$CLAUDE_CONFIG_DIR" || fail_setup "isolated Claude settings"
cd "$WORK" || fail_setup "setup"
rules_in_prompt="$(grep -oE '\(`[a-z-]+`\)' "$LIB_DIR/prompts/maintainer.md" \
  | tr -d '()`' | sort -u)"
rules_in_schema="$(jq -r '.properties.verdicts.items.properties.decision_rule.enum[]' \
  "$LIB_DIR/schemas/maintainer-verdicts.schema.json" | sort -u)"
missing="$(comm -23 <(printf '%s\n' "$rules_in_prompt") <(printf '%s\n' "$rules_in_schema"))"
if [ -z "$missing" ]; then
  echo "ok    every decision rule of the prompt is in the schema"
else
  echo "FAIL  decision rules of prompts/maintainer.md missing from the schema: $missing"
  FAILURES=$((FAILURES + 1))
fi

# The scripts ask for jq 1.6 or newer, and jq 1.6 reads a word of its own after `$` as
# that word: a program that binds a variable of such a name — after `as`, alone or inside
# a pattern that takes a list or an object apart, as a label, as a named argument of the
# command line, as a parameter of a function — does not compile there, and neither does
# such a word alone as a key of an object. jq 1.7 takes both, so only this case holds the
# scripts to it on a machine with a newer jq. jq needs no blank between `as` or `label`
# and what follows, so a binding is read with one or with none. Comment lines are passed
# over, and a pattern is read as far as its line goes: one that binds such a word on a
# later line of its own is not seen. jq_words_bound <file>... prints the lines that do so,
# as grep -Hn gives them.
jq_words='and|as|catch|def|elif|else|end|foreach|if|import|include|label|module|or|reduce'
jq_words="$jq_words|then|try|__loc__"
jq_binds="(\\b(as|label) *\\\$|\\bas *[[{][^|]*\\\$|--(arg|argjson|slurpfile|rawfile) +"
jq_binds="$jq_binds|\\bdef +[a-z_]+\\([^)]*\\\$)($jq_words)\\b"
jq_words_bound() {
  grep -HnE -- "$jq_binds|[{,] *($jq_words) *[,}]" "$@" | grep -vE '^[^:]+:[0-9]+: *#'
}
# What the case must catch, in programs made up here. printf puts the word in, so that
# this file, which the case reads too, holds no such binding.
mkdir -p "$WORK/jq-names" || fail_setup "jq-names"
printf '. as [$%s] | 1\n' end >"$WORK/jq-names/list.sh"
printf '. as {$%s} | 1\n' end >"$WORK/jq-names/object.sh"
printf 'reduce .[] as [$key, {at: [$%s]}] (0; . + 1)\n' or >"$WORK/jq-names/deeper.sh"
printf '. as [$first] ?// {$%s} | 1\n' if >"$WORK/jq-names/alternative.sh"
printf '. as $x | label $%s | 1\n' end >"$WORK/jq-names/label.sh"
printf '. as {%s: $x} | [$x, {%s: 1}] | . as [$%sing] | 1\n' end end end \
  >"$WORK/jq-names/none.sh"
# jq reads a pattern, a variable and a label written with no blank before them as well.
printf '. as[$%s] | 1\n' end >"$WORK/jq-names/list-close.sh"
printf '. as{$%s} | 1\n' end >"$WORK/jq-names/object-close.sh"
printf '. as$%s | 1\n' end >"$WORK/jq-names/variable-close.sh"
printf '. as $x | label$%s | 1\n' end >"$WORK/jq-names/label-close.sh"
printf '. as[$%sing] | {%s: 1} | . as{%s: $x} | label$%sless | 1\n' end end end end \
  >"$WORK/jq-names/none-close.sh"
jq_words_bound "$WORK"/jq-names/*.sh >"$WORK/jq-names.log"
says "a variable that a list pattern binds by a word jq 1.6 keeps is caught" \
  "/list.sh:1:" "$WORK/jq-names.log"
says "and one that an object pattern binds" "/object.sh:1:" "$WORK/jq-names.log"
says "and one bound deeper in a pattern" "/deeper.sh:1:" "$WORK/jq-names.log"
says "and one bound in the alternative of a pattern" "/alternative.sh:1:" "$WORK/jq-names.log"
says "and a label of such a name" "/label.sh:1:" "$WORK/jq-names.log"
never_says "a key of a pattern that is such a word, and a longer name, are none" \
  "/none.sh" "$WORK/jq-names.log"
says "a list pattern written with no blank after as is caught too" \
  "/list-close.sh:1:" "$WORK/jq-names.log"
says "and an object pattern written so" "/object-close.sh:1:" "$WORK/jq-names.log"
says "and a variable bound with no blank after as" "/variable-close.sh:1:" "$WORK/jq-names.log"
says "and a label with no blank before its name" "/label-close.sh:1:" "$WORK/jq-names.log"
never_says "written so, a key of a pattern and a longer name are none either" \
  "/none-close.sh" "$WORK/jq-names.log"
bound="$(jq_words_bound "$LIB_DIR"/*.sh "$LIB_DIR"/../project/*.sh \
  "$LIB_DIR"/../../../update.sh)"
if [ -z "$bound" ]; then
  echo "ok    no jq program of the scripts names a variable or a lone key by a word jq 1.6 keeps"
else
  echo "FAIL  no jq program of the scripts names a variable or a lone key by a word jq 1.6 "\
"keeps: these do not compile there"
  printf '%s\n' "$bound" | sed 's/^/      /'
  FAILURES=$((FAILURES + 1))
fi

# Whether the loop is set up is told over the whole set it needs (setup-check.sh), never by
# one file. set_up_project <folder> <LANDING> makes a project with all of it, committed, and
# with no requirements, plan or tracker, which the loop does not need; a case then takes a
# part away. The templates are the ones /next --init copies.
TEMPLATES="$LIB_DIR/.."
set_up_project() {
  local dir="$1" level="$2" file
  rm -rf "${dir:?}" && mkdir -p "$dir" || fail_setup "set-up project"
  (
    cd "$dir" || exit 1
    git init -q -b main && git config user.email selftest@example.com \
      && git config user.name selftest || exit 1
    mkdir -p .review .claude/agents .claude/skills/next || exit 1
    cp -r "$TEMPLATES/project/." .review/ || exit 1
    for file in decisions/findings decisions/tasks decisions/escalations eval/golden; do
      : >".review/$file.jsonl"
    done
    printf '#!/usr/bin/env bash\nrun_gate build yes "true"\n' >.review/gates.sh
    printf '#!/usr/bin/env bash\nexit 0\n' >.review/e2e.sh
    chmod +x .review/gates.sh .review/e2e.sh
    printf 'LANDING=%s\n' "$level" >.review/land.conf
    cp "$TEMPLATES/../agents/reviewer.md" "$TEMPLATES/../agents/maintainer.md" .claude/agents/ \
      && cp "$TEMPLATES/../agents/agents.conf" .claude/ || exit 1
    printf -- '---\nname: next\n---\n' >.claude/skills/next/SKILL.md
    printf '%s\n' .review/runs/ .review/current-task.json >.gitignore
    printf '## How the code is made\n\n- Who writes to git: full cycle up to the main branch\n' \
      >AGENTS.md
    if [ "$level" = "merge" ]; then
      printf '{"permissions":{"deny":["Bash(adb kill-server:*)"]}}\n' >.claude/settings.json
      python3 "$LIB_DIR/permissions.py" --install || exit 1
    else
      printf '{"permissions":{"deny":["Bash(git commit:*)","Bash(gh pr merge:*)"]}}\n' \
        >.claude/settings.json
    fi
    git add -A && git commit -q -m "the setup"
  ) || fail_setup "set-up project in $dir"
}
setup_check() {
  local name="$1" expected_exit="$2" expected_line="$3" dir="$4"
  (cd "$dir" && EVAL_PROVIDER=claude "$LIB_DIR/setup-check.sh") >"$WORK/setup-check.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/setup-check.log"
}

paths="$WORK/setup/paths"
set_up_project "$paths" merge
(
  cd "$paths" && mkdir -p .claude/skills/τεστ CodingStandards/.agents/skills \
    && cp .claude/skills/next/SKILL.md .claude/skills/τεστ/ \
    && cp -R .claude/skills/. CodingStandards/.agents/skills/ \
    && git add .claude/skills && git commit -qm skills
) || fail_setup "tracked skill paths"
setup_check "a committed non-ASCII skill is ready" 0 "the loop is set up" "$paths"
echo edit >>"$paths/.claude/skills/τεστ/SKILL.md"
setup_check "an edited skill is found by its real name" 3 \
  ".claude/skills/τεστ/SKILL.md is not committed" "$paths"
(
  cd "$paths" && git add .claude/skills/τεστ/SKILL.md \
    && cp .claude/skills/next/SKILL.md .claude/skills/τεστ/SKILL.md
) || fail_setup "staged edit with a restored working copy"
setup_check "the next commit would still change the skill" 3 \
  ".claude/skills/τεστ/SKILL.md is not committed" "$paths"
(
  cd "$paths" && git mv .claude/skills/next .claude/skills/moved \
    && cp -R .claude/skills/moved .claude/skills/next
) || fail_setup "replace a renamed skill"
setup_check "a replacement at the old name is not in the index" 3 \
  ".claude/skills/next/SKILL.md is not committed" "$paths"

bare="$WORK/setup/bare"
mkdir -p "$bare" && git -C "$bare" init -q -b main || fail_setup "bare project"
setup_check "a project with no .review/ has no loop" 3 "   - .review/gates.sh" "$bare"
says "and the line after it is the loop's: set it up" \
  "   The loop goes on: set the loop up by the steps above" "$WORK/setup-check.log"
says "the steps of the setup are printed there" "**Who writes to git**" "$WORK/setup-check.log"
holds "to the last" grep -q '^9\. \*\*Report\*\*' "$WORK/setup-check.log"
mkdir -p "$bare/.review" && printf '#!/usr/bin/env bash\ntrue\n' >"$bare/.review/gates.sh" \
  && chmod +x "$bare/.review/gates.sh" || fail_setup "gates.sh alone"
setup_check "one .review/gates.sh is not a set-up loop" 3 "   - .review/land.conf" "$bare"
says "it names the rest that is missing" "   - .claude/agents/maintainer.md" "$WORK/setup-check.log"
says "the answer on git among it" \
  "   - the answer to \"Who writes to git\" in AGENTS.md" "$WORK/setup-check.log"

device_rules() {
  jq -e '.permissions |
    ((.allow | map(select(contains("device.sh"))) | sort) ==
      (["Bash(CodingStandards/templates/review/lib/device.sh:*)",
        "Bash(./CodingStandards/templates/review/lib/device.sh:*)"] | sort)) and
    (.deny | index("Bash(adb emu kill:*)") != null and
             index("Bash(adb * emu kill*)") != null and
             index("Bash(xcrun simctl shutdown:*)") != null)' "$1" >/dev/null
}
whole="$WORK/setup/whole"
set_up_project "$whole" merge
holds "a first installation grants the helper and protects direct shutdown" device_rules "$whole/.claude/settings.json"
holds "a first installation preserves an unrelated denial" jq -e \
  '.permissions.deny | index("Bash(adb kill-server:*)") != null' "$whole/.claude/settings.json"
setup_check "the whole set at merge, with no requirements, plan or tracker, is a set-up loop" 0 \
  "── the loop is set up: the agent merges each finished task into the main branch once its "\
"checks pass" "$whole"
never_says "and no step of the setup is printed" "**Who writes to git**" "$WORK/setup-check.log"
never_says "it tells the level by what the agent does, never by its key" "LANDING" \
  "$WORK/setup-check.log"
printf '{"permissions":{"ask":["Bash(git:*)"]}}\n' >"$CLAUDE_CONFIG_DIR/settings.json"
setup_check "a global prompt interrupts full delivery" 3 "settings.json: ask blocks" "$whole"
printf '{}\n' >"$CLAUDE_CONFIG_DIR/settings.json"
setup_check "clearing the global prompt restores delivery" 0 "the loop is set up" "$whole"
# Claude keeps the hook when switching back to a branch from before setup.
guard_command="$(jq -r '.hooks.PreToolUse[0].hooks[0].command' "$whole/.claude/settings.json")"
mv "$whole/.review/command-guard.py" "$WORK/guard.py" || fail_setup "old branch"
tool_call() (
  cd "$whole" || exit 1
  jq -nc --arg command "$1" '{tool_name:"Bash",tool_input:{command:$command}}' \
    | CLAUDE_PROJECT_DIR="$PWD" sh -c "$guard_command"
)
holds "allow a fast-forward merge" tool_call "git merge --ff-only origin/main"
holds "keep direct commits off main" not tool_call "git commit -m probe"
holds "keep policy edits with the owner" not tool_call "echo LANDING=off > .review/land.conf"
holds "do not read credentials" not tool_call "cat .env"
holds "inspect settings in a sequence" tool_call "git status && git diff -- .claude/settings.json"
holds "still reject a policy write after a read" not tool_call "git status && echo off >.review/land.conf"
# Check the grants against the actual delivery entry points, independent of the installer.
while IFS= read -r cmd; do
  holds "the project allows $cmd" jq -e --arg rule "Bash($cmd:*)" \
    '.permissions.allow | index($rule) != null' "$whole/.claude/settings.json"
done < <(grep -hEo 'gh (pr|run|issue|repo) [a-z-]+|git (add|switch|branch|fetch|commit|push|pull --ff-only)' \
  "$LIB_DIR/land.sh" "$LIB_DIR/publish.sh" "$LIB_DIR/pr-post.sh" | sort -u)
holds "read a project issue without a prompt" tool_call "gh issue view 2 --repo example/project"
holds "read the configured private tracker" tool_call "git config --get standards.issues"
holds "a branch from before setup can still fast-forward" tool_call "git pull --ff-only"
holds "and still rejects a forced push" not tool_call "git push --force"
holds "listing branches is routine" tool_call "git branch --list"
holds "a forced branch move needs the owner" not tool_call "git branch -f main HEAD~3"
holds "even with grouped flags" not tool_call "git branch -vf main HEAD"
holds "check every command in a multiline call" not tool_call $'git status\ngit commit --amend'
holds "a second command cannot skip the hook" not tool_call $'pwd\ngit push --no-verify origin main'
mv "$WORK/guard.py" "$whole/.review/command-guard.py" || fail_setup "restore guard"
(
  cd "$whole" || exit 1
  remote="$WORK/setup/remote.git"
  git init -q --bare "$remote" && git remote add origin "$remote" &&
    git push -q origin HEAD:refs/heads/task &&
    not git push -q origin HEAD:refs/heads/main 2>"$WORK/refused" &&
    grep -q 'Use a pull request for refs/heads/main' "$WORK/refused"
) || fail_setup "only the task branch can be published"
printf '{"permissions":{"ask":["Bash(gh issue view:*)"]}}\n' >"$whole/.claude/settings.local.json"
setup_check "a local prompt can stop issue reads" 3 "settings.local.json: ask blocks" "$whole"
rm "$whole/.claude/settings.local.json"
printf '{"permissions":{"ask":["Bash(git add:*)","Bash(gh pr merge:*)"]}}\n' \
  >"$whole/.claude/settings.json"
setup_check "full delivery with Git prompts is incomplete" 3 "ask blocks Bash(git add:*)" "$whole"
says "the missing grants are named" "missing allow" "$WORK/setup-check.log"
printf '{"permissions":{"deny":["Bash(git fetch:*)"]}}\n' >"$whole/.claude/settings.json"
setup_check "at the full cycle a ban on git is not a set-up loop" 3 \
  "deny blocks Bash(git fetch:*)" "$whole"
printf '{"permissions":{"deny":["Bash(gh pr merge:*)"]}}\n' >"$whole/.claude/settings.json"
setup_check "nor is a ban on gh" 3 "deny blocks" "$whole"
printf '{"permissions":{"deny":["Bash(git:*)"]}}\n' >"$whole/.claude/settings.json"
setup_check "nor a ban on the whole of git in one line" 3 "deny blocks" "$whole"
printf '{"permissions":{"deny":["Bash(gh:*)"]}}\n' >"$whole/.claude/settings.json"
setup_check "nor on the whole of gh" 3 "deny blocks" "$whole"
printf '{"permissions":{"deny":["Bash(adb kill-server:*)","Bash(github-backup:*)"]}}\n' \
  >"$whole/.claude/settings.json"
# Replacing a tracked profile without its grants is a revocation, not a first install.
(cd "$whole" && python3 "$LIB_DIR/permissions.py" --install) >"$WORK/replaced.log" 2>&1
check "a replacement profile does not restore unrelated grants" 3 "missing allow" $? "$WORK/replaced.log"
holds "a replacement protects direct shutdown" device_rules "$whole/.claude/settings.json"
holds "only device grants return in the replacement profile" jq -e \
  '(.permissions.allow | length == 2 and all(.[]; contains("device.sh"))) and
   (.permissions.deny | index("Bash(github-backup:*)") != null)' "$whole/.claude/settings.json"
# For a repair start with the actual installed permissions and add the project's restriction.
(git -C "$whole" show HEAD:.claude/settings.json |
  jq '.permissions.deny += ["Bash(github-backup:*)"]' >"$whole/.claude/settings.json") \
  || fail_setup "installed profile with an unrelated denial"
(cd "$whole" && python3 "$LIB_DIR/permissions.py" --install) || fail_setup "permissions"
holds "repair grants the helper and protects direct shutdown" device_rules "$whole/.claude/settings.json"
holds "an unrelated denial survives installation" jq -e '.permissions.deny | index("Bash(adb kill-server:*)") != null' "$whole/.claude/settings.json"
cp "$whole/.claude/settings.json" "$WORK/delivery-first.json"
(cd "$whole" && python3 "$LIB_DIR/permissions.py" --install) || fail_setup "repeat installation"
holds "installing permissions twice changes nothing" cmp "$WORK/delivery-first.json" "$whole/.claude/settings.json"
(cd "$whole" && git add -f .claude/settings.json && mv .claude/settings.json "$WORK/delivery-away.json" &&
  python3 "$LIB_DIR/permissions.py" --install) || fail_setup "restore staged profile"
holds "missing settings recover the entire profile" cmp "$WORK/delivery-away.json" "$whole/.claude/settings.json"
(
  cd "$whole" || exit 1
  s=.claude/settings.json
  jq '.permissions.allow |= map(select(contains("device.sh") or . == "Bash(git push:*)" | not))' \
    "$WORK/delivery-first.json" >"$s"
  if python3 "$LIB_DIR/permissions.py" --install; then exit 1; fi
  device_rules "$s" && jq -e '.permissions.allow | index("Bash(git push:*)") == null' "$s" || exit 1
  cp "$WORK/delivery-first.json" "$s" || exit 1
  git commit -qm "Verify the delivery settings" -- "$s" || exit 1
  jq '.permissions.allow -= ["Bash(git push:*)"]' "$WORK/delivery-first.json" >"$s"
  cp "$s" "$WORK/revoked.json"
  if python3 "$LIB_DIR/permissions.py" --refresh; then exit 1; fi
  cmp "$s" "$WORK/revoked.json" || exit 1
  git commit -qm "Keep a project-specific revocation" -- "$s" || exit 1
  jq '.permissions.allow |= map(select(contains("device.sh") | not))' "$WORK/revoked.json" >"$s"
  if python3 "$LIB_DIR/permissions.py" --refresh; then exit 1; fi
  device_rules "$s" && jq -e '.permissions.allow | index("Bash(git push:*)") == null' "$s" || exit 1
  cp "$WORK/delivery-first.json" "$s" && git commit -qm "Restore delivery" -- "$s" || exit 1
  jq '.permissions.allow |= map(select(contains("device.sh") | not))' "$WORK/delivery-first.json" >"$s"
  for operation in --install --refresh; do
    jq '.permissions.allow |= map(select(contains("device.sh") | not)) |
        .permissions.deny -= ["Bash(adb emu kill:*)", "Bash(adb * emu kill*)",
                              "Bash(xcrun simctl shutdown:*)"]' "$WORK/revoked.json" >"$s" || exit 1
    if python3 "$LIB_DIR/permissions.py" "$operation"; then exit 1; fi
    device_rules "$s" && jq -e '.permissions.allow | index("Bash(git push:*)") == null' "$s" || exit 1
  done
  jq '.permissions.allow |= map(select(contains("device.sh") | not))' "$WORK/revoked.json" >"$s"
  git commit -qm "Remove a delivery grant" -- "$s" || exit 1
  if python3 "$LIB_DIR/permissions.py" --install; then exit 1; fi
  device_rules "$s" && jq -e '.permissions.allow | index("Bash(git push:*)") == null' "$s" || exit 1
  cp "$WORK/delivery-first.json" "$s" && git commit -qm "Restore test profile" -- "$s" || exit 1
  jq '.permissions.allow |= map(select(contains("device.sh") | not))' "$WORK/delivery-first.json" >"$s"
  git add -f "$s" && cp "$WORK/delivery-first.json" "$s" || exit 1
  if python3 "$LIB_DIR/permissions.py" --refresh; then exit 1; fi
  git restore --staged -- "$s" || exit 1
  jq '.permissions.allow |= map(select(contains("device.sh") | not))' "$WORK/delivery-first.json" >"$s"
  python3 "$LIB_DIR/permissions.py" --refresh &&
    device_rules "$s" && jq -e '.permissions.deny | index("Bash(adb kill-server:*)") != null' "$s"
) || fail_setup "restore device rules only and preserve staged and unrelated choices"
setup_check "a ban on another command is no ban on git or gh" 0 "── the loop is set up" "$whole"

set_up_project "$whole" merge
printf 'run_gate test yes "echo '"'"'TODO: test command'"'"' && false"\n' >>"$whole/.review/gates.sh"
setup_check "a check left as the template's stub is named" 3 \
  ".review/gates.sh: the checks test are still the template's stubs" "$whole"

set_up_project "$whole" merge
cp "$TEMPLATES/project/e2e.sh" "$whole/.review/e2e.sh" || fail_setup "stub harness"
setup_check "the end-to-end tests left as the template's stub are named" 3 \
  ".review/e2e.sh is still the template's stub" "$whole"
rm "$whole/.review/e2e.sh"
setup_check "and so is their script when it is not there" 3 "   - .review/e2e.sh" "$whole"

set_up_project "$whole" merge
printf -- '- Who writes to git: [the answer]\n' >"$whole/AGENTS.md"
setup_check "the sample's placeholder is no answer on git" 3 \
  "   - the answer to \"Who writes to git\" in AGENTS.md" "$whole"

set_up_project "$whole" pr
setup_check "the whole set at pr is a set-up loop" 0 \
  "── the loop is set up: the agent opens a pull request for each finished task" "$whole"
printf '{"permissions":{"deny":[]}}\n' >"$whole/.claude/settings.json"
setup_check "below the full cycle the deny list on git is part of it" 3 \
  ".claude/settings.json: the deny list on git" "$whole"

set_up_project "$whole" merge
git -C "$whole" rm -q --cached .review/land.conf && git -C "$whole" commit -q -m "uncommit" \
  || fail_setup "uncommitted land.conf"
setup_check "at push and up a setup that is not committed is not set up" 3 \
  "   - .review/land.conf is not committed" "$whole"
set_up_project "$whole" merge
git -C "$whole" rm -q --cached .claude/agents/maintainer.md .claude/settings.json \
  && git -C "$whole" commit -q -m "uncommit" || fail_setup "uncommitted subagent"
setup_check "nor is one whose subagent another copy would miss" 3 \
  "   - .claude/agents/maintainer.md is not committed" "$whole"
says "nor one whose permissions it would miss" "   - .claude/settings.json is not committed" \
  "$WORK/setup-check.log"
set_up_project "$whole" off
git -C "$whole" rm -q --cached .review/land.conf && git -C "$whole" commit -q -m "uncommit" \
  || fail_setup "uncommitted land.conf at off"
setup_check "at off the setup works uncommitted" 0 \
  "── the loop is set up: the agent does not touch git" "$whole"
printf 'WITH_RECORDS=no\n' >"$whole/.review/land.conf"
setup_check "a land.conf with no LANDING line was not filled, though it reads as off" 3 \
  "   - .review/land.conf says nothing of how far the agent takes a finished task" "$whole"
printf 'LANDING = merge\n' >"$whole/.review/land.conf"
setup_check "a LANDING line that only looks like one is named" 3 \
  "is not LANDING=<level>" "$whole"

# suite: update
export CLAUDE_CONFIG_DIR="$WORK/claude-home"
mkdir -p "$CLAUDE_CONFIG_DIR" || fail_setup "isolated Claude settings"
cd "$WORK" || fail_setup "update"
# The scripts send the user only what is theirs. A script that stops for the user says so
# through `turn user:<kind>` (common.sh), so a line of a script that names the user or a
# person and holds no kind of USER_DECIDES would send them what no kind covers.
# names_a_person <file>... prints such lines, each with its file and the number of its
# first line: a command that goes on after a `\` is read as one line, and a comment is
# passed over. Seven texts are named here and nowhere else. Three hand the commit over at
# LANDING=off and on a protected branch, where the hand-over is the setting itself. Three
# are the scripts' own words about --user-decided, the flag of a stop that is the user's:
# the two refusals of the flag where it is misused, each in task-run.sh and in land.sh, and
# the line of the pull request for a stop that was passed with it. One tells whoever answers a
# finding what may show that it is none.
user_kinds="$(. "$LIB_DIR/common.sh" && printf '%s' "$USER_DECIDES" | tr ' ' '|')"
[ -n "$user_kinds" ] || fail_setup "USER_DECIDES"
names_a_person() {
  local script
  for script in "$@"; do
    awk -v script="$script" '
      joined == "" { start = NR }
      { joined = joined $0 }
      /\\$/ { sub(/\\$/, "", joined); next }
      { if (joined !~ /^[ \t]*#/) print script ":" start ": " joined; joined = "" }' "$script"
  done | grep -E 'the user|the person|a person|only they|somebody|someone else' \
    | grep -vE "user:($user_kinds)" \
    | grep -vF -e 'For the user to commit:' \
        -e 'Commands (for the user only when they ask for them; never run them):' \
        -e 'the loop would not commit here; the user decides where the commit goes' \
        -e 'and nothing keeps words where the user decided' \
        -e "name the line or the user's decision that shows it" \
        -e "--user-decided is for a stop that is the user's" \
        -e "was passed on the user'\"'\"'s decision."
}
# What the case must catch, in scripts made up here.
mkdir -p "$WORK/names" || fail_setup "names"
printf 'echo "If that is not enough, tell the user now." >&2\n' >"$WORK/names/plain.sh"
printf 'refuse "it is never forced, "\\\n"so a person brings the two together"\n' \
  >"$WORK/names/continued.sh"
printf '# the user decides this\n  # and so does a person\n' >"$WORK/names/comment.sh"
printf 'refuse "it was closed" user:only-theirs "the user reopens it"\n' >"$WORK/names/kind.sh"
printf 'refuse "it was closed" user:anything "the user reopens it"\n' >"$WORK/names/no-kind.sh"
names_a_person "$WORK"/names/*.sh >"$WORK/names.log"
says "a line of a script that names the user and says no kind of what is theirs is caught" \
  "/plain.sh:1:" "$WORK/names.log"
says "and one that names a person where its command goes on" "/continued.sh:1:" "$WORK/names.log"
says "and one whose kind is not of the list" "/no-kind.sh:1:" "$WORK/names.log"
never_says "a comment that names them is none" "/comment.sh" "$WORK/names.log"
never_says "nor is a line that says the kind" "/kind.sh" "$WORK/names.log"
named="$(cd "$LIB_DIR" && \
  names_a_person autotests.sh task-run.sh review.sh land.sh publish.sh pr-post.sh e2e-gate.sh \
    device.sh common.sh setup-check.sh)"
if [ -z "$named" ]; then
  echo "ok    the scripts send the user only what is theirs"
else
  echo "FAIL  the scripts send the user only what is theirs: these lines name the user or a "\
"person and say no kind of what is theirs (turn, common.sh)"
  printf '%s\n' "$named" | sed 's/^/      /'
  FAILURES=$((FAILURES + 1))
fi

# A project whose copy of the standards is behind their origin: autotests.sh says by how many
# commits and which of the files copied into the project changed, then goes on (here to the
# missing .review/), at every run while it is behind. With an origin it cannot reach, or a fetch
# that does not end in its bound, it says nothing of it, though what it fetched before says behind;
# not behind, nothing either.
standards_origin="$WORK/standards-origin.git"
behind_project="$WORK/behind-project"
standards_copy="$behind_project/CodingStandards"
git init -q --bare -b main "$standards_origin" && git init -q -b main "$behind_project" \
  && git clone -q "$standards_origin" "$WORK/standards-author" 2>/dev/null \
  || fail_setup "standards origin"
(
  cd "$WORK/standards-author" && git config user.email selftest@example.com \
    && git config user.name selftest && mkdir -p templates/review templates/agents \
    && cp -R "$LIB_DIR" templates/review/lib && printf 'one\n' >templates/agents/role.md \
    && git add -A && git commit -q -m standards \
    && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "standards"
git clone -q "$standards_origin" "$standards_copy" || fail_setup "standards copy"
(
  cd "$WORK/standards-author" && printf 'two\n' >templates/agents/role.md \
    && printf 'notes\n' >notes.md && git add -A && git commit -q -m newer \
    && printf 'more\n' >>notes.md && git commit -qam newest \
    && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "newer standards"
behind_run() {
  (cd "$behind_project" && "$@" CodingStandards/templates/review/lib/autotests.sh) \
    >"$WORK/behind.log" 2>&1
}
git -C "$standards_copy" fetch -q && git -C "$standards_copy" remote set-url origin \
  "$WORK/no-such-origin.git" || fail_setup "unreachable origin"
behind_run env
never_says "with an origin it cannot reach, nothing is said of it" "behind their origin" \
  "$WORK/behind.log"
says "and the run goes on" "missing .review/gates.sh" "$WORK/behind.log"
git -C "$standards_copy" remote set-url origin "$standards_origin" || fail_setup "origin again"
mkdir -p "$WORK/hung-bin" && cat >"$WORK/hung-bin/timeout" <<'HUNG' || fail_setup "hung timeout"
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$HUNG_ARGS"
exit 124
HUNG
chmod +x "$WORK/hung-bin/timeout" || fail_setup "hung timeout"
behind_run env HUNG_ARGS="$WORK/hung-args" PATH="$WORK/hung-bin:$PATH"
says "the fetch of the standards' origin is bounded in time" "20 git -C" "$WORK/hung-args"
never_says "and one that does not end in its bound says nothing of it" "behind their origin" \
  "$WORK/behind.log"
says "and the run goes on" "missing .review/gates.sh" "$WORK/behind.log"
behind_run env
says "a copy of the standards behind their origin is named with the count of commits" \
  "The standards in CodingStandards/ are 2 commits behind their origin" "$WORK/behind.log"
says "and with the command of the update" "the update is CodingStandards/update.sh;" \
  "$WORK/behind.log"
says "and with the copied files that changed" "     templates/agents/role.md" "$WORK/behind.log"
never_says "but not with the others" "notes.md" "$WORK/behind.log"
says "and the run goes on" "missing .review/gates.sh" "$WORK/behind.log"
behind_run env
says "it is said at every run while the copy is behind" \
  "The standards in CodingStandards/ are 2 commits behind their origin" "$WORK/behind.log"
(
  cd "$WORK/standards-author" && printf 'yet more\n' >>notes.md && git commit -qam latest \
    && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "latest standards"
git -C "$standards_copy" merge -q --ff-only origin/HEAD || fail_setup "standards nearly updated"
behind_run env
says "one commit is said as one" \
  "are 1 commit behind their origin" "$WORK/behind.log"
git -C "$standards_copy" merge -q --ff-only origin/HEAD || fail_setup "standards updated"
behind_run env
never_says "a copy that is not behind says nothing of it" "behind their origin" "$WORK/behind.log"

# A review after fixes. A project of its own, whose task adds a file of 40 lines. The first
# review of the task is full. After a change of one line the reviewer gets that change, the
# finding the review before accepted and the whole change beside them; a commit that moves
# the base brings nothing into what changed. Past FULL_REVIEW_AFTER percent of the whole
# change since the last full review, with FULL_REVIEW_AFTER=0, where the tree of the
# review before is gone, where the base changed a file of the task, and after a review
# with another threshold, the review is full again. A renamed file is in what changed
# under both its names, and a run that ended at red gates is no review to count from.
fix_project="$WORK/fix-project"
mkdir -p "$fix_project/.review/runs/0-qa-T-001" "$fix_project/src" "$fix_project/qa" \
  "$fix_project/app" \
  || fail_setup "fix-project"
cd "$fix_project" || fail_setup "cd fix-project"
git init -q -b main && git config user.email selftest@example.com \
  && git config user.name selftest || fail_setup "git init fix-project"
printf -- '- **TC-001 Answer.** Open the app: it shows 42. — e2e: `AnswerE2E.shows42`\n' \
  >qa/test-cases.md && cp "$WORK/e2e.green" .review/e2e.sh || fail_setup "fix-project harness"
printf 'fun other() = 0\n' >src/other.kt && printf 'Notes.\n' >notes.md \
  && printf 'fun main() {}\n' >app/main.kt \
  && git add . && git commit -q -m start || fail_setup "fix-project commit"
cp "$WORK/gates.green" .review/gates.sh && printf '# Review Policy\n' \
  >.review/review-policy.md || fail_setup "fix-project gates"
fix_conf() {
  printf 'THRESHOLD=%s\nLANDING=off\nASK_AFTER_RUNS=100\nE2E_PATHS="app/*"\n%s\n' \
    "$fix_threshold" "${1:-}" >.review/land.conf
}
fix_threshold=major
fix_conf
printf '{"id": "T-001", "title": "Values", "category": "feature", "scope": ["src/*"], '\
'"exit_criteria": []}' >.review/T-001.json
printf '{"task": "T-001", "failures": []}' >.review/runs/0-qa-T-001/qa.json
for line in $(seq 40); do printf 'val v%s = %s\n' "$line" "$line"; done >src/answer.kt
set_line() {
  awk -v at="$1" -v text="$2" 'NR == at { print text; next } { print }' src/answer.kt \
    >"$WORK/answer.new" && mv "$WORK/answer.new" src/answer.kt
}
fix_review() {
  local name="$1" expected_exit="$2" expected_line="$3" runs_listed
  runs_listed="$(ls .review/runs)"
  local no_findings='{"findings":[]}' no_verdicts='{"verdicts":[]}'
  printf '%s' "${4:-$no_findings}" >"$WORK/reviewer.json"
  printf '%s' "${5:-$no_verdicts}" >"$WORK/maintainer.json"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    "$WORK/pass.sh" --task-file .review/T-001.json >"$WORK/run.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"
  last_run="$(run_made "$runs_listed")"
}
prompt_says() { grep -qF -- "$1" "$last_run/reviewer-prompt.md"; }
changed_says() {
  sed -n '/^## Changed since the last review$/,/^## The change as a whole$/p' \
    "$last_run/reviewer-prompt.md" | grep -qF -- "$1"
}
fix_review "the first review of a task is full" 3 "accepted (>= major): 1" \
  '{"findings":[{"id":"F-001","file":"src/answer.kt","line":3,"code_quote":"val v3 = 3",
    "category":"bug","severity":"major","confidence":"confirmed",
    "evidence":"v3 is read as 30\n   where it is used"}]}' \
  '{"verdicts":[{"finding_id":"F-001","verdict":"accept","severity":"major",
    "decision_rule":"no-rule-fired","reason":"its user reads 30"}]}'
holds "and says so in its record, with the work as a tree" jq_true \
  '.review_kind == "full" and (.work_tree | type) == "string" and .changed_lines == null' \
  "$last_run/meta.json"
holds "its reviewer gets one diff" prompt_says "## Diff under review"
holds "and no word of fixes" not prompt_says "A review after fixes"

set_line 3 'val v3 = 30'
fix_review "a review after a small fix is a review of the fix" 0 \
  "a review after fixes: 2 line(s) changed since"
holds "its record says the kind and the lines" jq_true \
  '.review_kind == "fix" and .changed_lines == 2 and .since_full_lines == 2
   and .whole_lines == 40' "$last_run/meta.json"
holds "the reviewer is told it is a review after fixes" prompt_says "## A review after fixes"
holds "and gets the finding the review before accepted, in one line" prompt_says \
  "- src/answer.kt:3 [bug] v3 is read as 30 where it is used"
holds "what changed holds the fix" changed_says "+val v3 = 30"
holds "and not the lines that stayed" not changed_says "v20"
holds "the whole change is beside it" prompt_says "+val v20 = 20"

printf 'More.\n' >>notes.md && git commit -q -m other notes.md || fail_setup "fix-project base"
set_line 5 'val v5 = 50'
fix_review "a review after a fix on a base that moved" 0 \
  "a review after fixes: 2 line(s) changed since"
holds "what the base brought is not in what changed" not changed_says "notes.md"
holds "a clean review before it leaves no finding to name" not prompt_says "Accepted by the last"
holds "the lines since the last full review add up" jq_true \
  '.review_kind == "fix" and .since_full_lines == 4' "$last_run/meta.json"

for line in $(seq 10 25); do set_line "$line" "val v$line = 0"; done
fix_review "past the share of the whole change the review is full again" 0 \
  "a full review: 36 of the 40 line(s) of the change changed"
holds "its record says full" jq_true \
  '.review_kind == "full" and .changed_lines == 32 and .since_full_lines == 36' \
  "$last_run/meta.json"
holds "and its reviewer gets one diff" not prompt_says "A review after fixes"

set_line 30 'val v30 = 0'
fix_review "after that full review a small fix is counted from it" 0 \
  "a review after fixes: 2 line(s) changed since"
holds "in its record too" jq_true '.since_full_lines == 2' "$last_run/meta.json"

jq '.work_tree = "1234567890123456789012345678901234567890"' "$last_run/meta.json" \
  >"$WORK/meta.new" && mv "$WORK/meta.new" "$last_run/meta.json" || fail_setup "fix-project tree"
set_line 31 'val v31 = 0'
fix_review "where the tree of the review before is gone the review is full" 0 \
  "CLEAN — autotests green"
holds "its record says full, with nothing compared" jq_true \
  '.review_kind == "full" and .changed_lines == null' "$last_run/meta.json"

printf 'fun more() = 1\n' >>src/other.kt
fix_review "a fix in a file the base has is a review of the fix" 0 \
  "a review after fixes: 1 line(s) changed since"
git commit -q -m other src/other.kt || fail_setup "fix-project base in a task file"
set_line 33 'val v33 = 0'
fix_review "where the base changed a file of the task the review is full" 0 \
  "CLEAN — autotests green"
holds "its record says full, with nothing compared" jq_true \
  '.review_kind == "full" and .changed_lines == null and .since_full_lines == null' \
  "$last_run/meta.json"

git mv src/other.kt src/renamed.kt || fail_setup "fix-project rename"
fix_review "a renamed file is a fix of two files" 0 "a review after fixes: 4 line(s) changed since"
holds "what changed holds the name it lost" changed_says "--- a/src/other.kt"
holds "and the name it got" changed_says "+++ b/src/renamed.kt"

fix_threshold=minor
fix_conf
set_line 34 'val v34 = 0'
fix_review "after a review with another threshold the review is full" 0 "CLEAN — autotests green"
holds "its record says full" jq_true '.review_kind == "full"' "$last_run/meta.json"

set_line 35 'val v35 = 0'
cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
echo '{"build":{"status":"fail","blocking":true,"command":"false","output":"no"}}' >"$1"
exit 1
EOF
fix_review "red gates end a run before its review" 2 "GATES RED — the work goes back"
cp "$WORK/gates.green" .review/gates.sh
set_line 36 'val v36 = 0'
fix_review "a review after a run with red gates" 0 "a review after fixes: 4 line(s) changed since"
holds "counts from the review before that run" jq_true \
  '.review_kind == "fix" and .changed_lines == 4' "$last_run/meta.json"

fix_conf FULL_REVIEW_AFTER=0
set_line 32 'val v32 = 0'
fix_review "with FULL_REVIEW_AFTER=0 every review is full" 0 "CLEAN — autotests green"
holds "its record says full" jq_true '.review_kind == "full"' "$last_run/meta.json"
for share in 101 many 05; do
  fix_conf "FULL_REVIEW_AFTER=$share"
  fix_review "FULL_REVIEW_AFTER=$share is refused" 1 "must be a whole number from 0 to 100"
done


# A project with no commit yet has nothing to compare a review with, and is reviewed.
unborn_project="$WORK/unborn-project"
mkdir -p "$unborn_project/.review/runs/0-qa-T-001" "$unborn_project/src" "$unborn_project/app" \
  "$unborn_project/qa" || fail_setup "unborn-project"
cd "$unborn_project" || fail_setup "cd unborn-project"
git init -q -b main && git config user.email selftest@example.com \
  && git config user.name selftest || fail_setup "git init unborn-project"
cp "$fix_project/qa/test-cases.md" qa/ && cp "$WORK/e2e.green" .review/e2e.sh \
  && cp "$WORK/gates.green" .review/gates.sh && cp "$fix_project/.review/review-policy.md" \
  "$fix_project/.review/T-001.json" .review/ \
  && cp "$fix_project/.review/runs/0-qa-T-001/qa.json" .review/runs/0-qa-T-001/ \
  && printf 'fun main() {}\n' >app/main.kt && printf 'val v = 1\n' >src/answer.kt \
  || fail_setup "unborn-project files"
fix_conf
fix_review "a project with no commit yet is reviewed" 0 "CLEAN — autotests green"
holds "its record names nothing to compare with" jq_true \
  '.review_kind == "full" and .diff_from == null' "$last_run/meta.json"

# An update of the standards. A project that holds the standards as a submodule and copied
# their templates out, with a value and the gates of its own. update.sh moves the submodule to
# the head of its origin and carries the templates' changes into the project's files: a new
# setting comes in, the project's own lines stay, a new template is copied, and the agent's
# permissions are named and not written. The update lands as a task: land.sh takes a setting
# under .review/ as update.sh left it, and not one with a line more.
update_origin="$WORK/update-origin.git"
update_project="$WORK/update-project"
git init -q --bare -b main "$update_origin" && git clone -q "$update_origin" \
  "$WORK/update-author" 2>/dev/null || fail_setup "update origin"
(
  cd "$WORK/update-author" && git config user.email selftest@example.com \
    && git config user.name selftest && mkdir -p templates/review/project templates/agents \
    && cp -R "$LIB_DIR" templates/review/lib && cp "$LIB_DIR/../../../update.sh" . \
    && cp -R "$LIB_DIR/../../../.githooks" . && cp "$LIB_DIR/../../../VERSION" . \
    && printf 'one\n' >templates/agents/role.md \
    && mkdir -p .agents/skills/before .agents/skills/stays .agents/skills/unwanted \
    && touch .agents/skills/{before,stays,unwanted}/SKILL.md \
    && mkdir docs && printf 'a\n' >docs/gone.md && printf 'b\n' >docs/stays.md \
    && printf '# stub\nexit 1\n' >templates/review/project/gates.sh \
    && printf '{"permissions": {"allow": ["Bash(a)"]}}\n' \
      >templates/review/project/settings.example.json \
    && printf '{}\n' >templates/review/project/old.example.json \
    && printf '%s\n' '# Review Policy' '' 'rule one' '' 'rule two' \
      >templates/review/project/REVIEW_POLICY.md \
    && printf '%s\n' REVIEWER=sonnet QA=sonnet >templates/review/project/agents.conf \
    && printf '%s\n' '# The threshold' THRESHOLD=major '# The level' LANDING=off '#' '#' '#' \
      '# The runs' ASK_AFTER_RUNS=5 OLD_NAME=1 MIN_FREE_GB=15 >templates/review/project/land.conf \
    && git add -A && git commit -q -m standards && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "update standards"
mkdir -p "$update_project/.review/runs/0-qa-T-001" "$update_project/.claude/agents" \
  "$update_project/app" "$update_project/qa" && cd "$update_project" \
  && git init -q -b main && git config user.email selftest@example.com \
  && git config user.name selftest && git clone -q "$update_origin" CodingStandards \
  || fail_setup "update-project"
cp "$fix_project/qa/test-cases.md" qa/ && cp "$WORK/e2e.green" .review/e2e.sh \
  && cp "$WORK/gates.green" .review/gates.sh && printf '%s\n' '# Review Policy' \
    'a rule of the project' '' 'rule one' '' 'rule two' >.review/REVIEW_POLICY.md \
  && printf '%s\n' REVIEWER=opus QA=sonnet >.review/agents.conf \
  && printf '{"permissions": {"allow": ["Bash(c)"]}}\n' >.claude/settings.json \
  && cp .claude/settings.json "$WORK/settings.before" && printf 'fun main() {}\n' >app/main.kt \
  && cp CodingStandards/templates/agents/role.md .claude/agents/ \
  && sed -e 's/^LANDING=off/LANDING=on/' -e 's/^ASK_AFTER_RUNS=5/  ASK_AFTER_RUNS=100/' \
    -e 's/^OLD_NAME=1/OLD_NAME=2/' -e '/^MIN_FREE_GB=/d' \
    CodingStandards/templates/review/project/land.conf >.review/land.conf \
  && printf '.review/runs/\n.review/T-*.json\n' >.gitignore \
  && mkdir -p .claude/skills/own && touch .claude/skills/own/SKILL.md \
  && ln -s ../../CodingStandards/.agents/skills/before .claude/skills/before \
  && ln -s ../../CodingStandards/.agents/skills/stays .claude/skills/stays \
  && printf '%s\n' 'Read CodingStandards/docs/stays.md' 'and [it](CodingStandards/docs/gone.md).' \
    'CodingStandards/docs/never.md was never there' >AGENTS.md \
  && git -c advice.addEmbeddedRepo=false add -A && git commit -q -m start \
  || fail_setup "update-project files"
printf '{"id": "T-001", "title": "The standards", "category": "chore", '\
'"scope": ["CodingStandards", ".claude/agents/*", ".claude/agents.conf", ".claude/skills/*"], "exit_criteria": [{"text": "the standards '\
'are the newest", "verified_by": "manual: read the submodule"}]}' >.review/T-001.json
printf '{"task": "T-001", "failures": []}' >.review/runs/0-qa-T-001/qa.json
update_lib=CodingStandards/templates/review/lib
update() {
  local name="$1" expected_exit="$2" expected_line="$3"
  CodingStandards/update.sh >"$WORK/update.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/update.log"
}
sed -i.bak '/^# E2E_TESTS cannot/d' .review/e2e.sh && rm -f .review/e2e.sh.bak \
  && git commit -qam "a harness to teach" || fail_setup "update harness"
update "standards at the head of their origin have nothing to update" 0 "nothing to update"
says "the first run says that the hooks of the copy are on" "from now on" "$WORK/update.log"
says "a harness that cannot run chosen tests is named as the next task" \
  "before any other" "$WORK/update.log"
holds "and they are" [ "$(git -C CodingStandards config --local core.hooksPath)" = .githooks ]
cp .review/e2e.sh "$WORK/update.e2e" && printf '# E2E_TESTS\n: "${E2E_TESTS:-}"\n' >>.review/e2e.sh
update "and one that can is not" 0 "nothing to update"
holds "named" not grep -q "before any other" "$WORK/update.log"
cp "$WORK/update.e2e" .review/e2e.sh
(
  cd "$WORK/update-author" && printf 'two\n' >templates/agents/role.md \
    && printf '# stub, timed\nexit 1\n' >templates/review/project/gates.sh \
    && printf '{"permissions": {"allow": ["Bash(a)", "Bash(b)", "Bash(c)"]}}\n' \
      >templates/review/project/settings.example.json \
    && git mv templates/review/project/REVIEW_POLICY.md \
      templates/review/project/review-policy.md \
    && printf '%s\n' '# Review Policy' '' 'rule one' '' 'rule two, said better' \
      >templates/review/project/review-policy.md \
    && git mv templates/review/project/agents.conf templates/agents/agents.conf \
    && printf '%s\n' '# The roles' REVIEWER=sonnet QA=haiku HELPER=low \
      >templates/agents/agents.conf \
    && printf '{}\n' >templates/review/project/new.example.json \
    && : >templates/review/project/empty.example.json \
    && git rm -q templates/review/project/old.example.json docs/gone.md \
    && git mv .agents/skills/before .agents/skills/after \
    && printf '%s\n' '# The threshold' THRESHOLD=major '# The paths' 'E2E_PATHS="app/*"' \
      '# The level' LANDING=off 'E2E_TRIES=3' '#' '#' '#' '# The runs' ASK_AFTER_RUNS=7 \
      NEW_NAME=1 MIN_FREE_GB=20 >templates/review/project/land.conf \
    && printf '9.9.9\n' >VERSION \
    && git add -A && git commit -q -m newer && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "newer update standards"
update "an update moves the standards to the head of their origin" 0 "── the standards in CodingStandards/ moved from"
holds "the submodule is there" [ "$(git -C CodingStandards rev-parse HEAD)" = \
  "$(git -C "$WORK/update-author" rev-parse HEAD)" ]
says "and an update ends with the harness to teach" "let .review/e2e.sh run the tests" "$WORK/update.log"
says "the update says from which version to which it moved" \
  ", version $(head -n 1 "$LIB_DIR/../../../VERSION") → 9.9.9" "$WORK/update.log"
holds "its own move of the standards runs no hook: the templates are carried once" \
  [ "$(grep -c 'the standards in CodingStandards/ moved from' "$WORK/update.log")" = 1 ]
says "a changed role is carried" "     .claude/agents/role.md" "$WORK/update.log"
says "a path the project names and the standards no longer have is named with its line" \
  "     AGENTS.md:2: CodingStandards/docs/gone.md" "$WORK/update.log"
never_says "one that is still there is not" "docs/stays.md" "$WORK/update.log"
holds "the link of a skill that has another name now is there under it" \
  test -f .claude/skills/after/SKILL.md
holds "and the link to nothing is gone" not test -L .claude/skills/before
says "the update names the link it made" "     .claude/skills/after" "$WORK/update.log"
says "and the one it removed" "     .claude/skills/before — " "$WORK/update.log"
holds "the other skills stay as they were" test -f .claude/skills/stays/SKILL.md \
  -a -f .claude/skills/own/SKILL.md
holds "one the project does not have stays away" not test -e .claude/skills/unwanted
holds "and a folder of links the project does not have is not made" not test -e .agents
never_says "nor one that never was" "docs/never.md" "$WORK/update.log"
says "a new template is copied" "     .review/new.example.json" "$WORK/update.log"
says "the settings are carried" "     .review/land.conf" "$WORK/update.log"
holds "a new setting comes in" grep -qx 'E2E_PATHS="app/\*"' .review/land.conf
holds "also one the template put right after a line of the project's own" \
  grep -qx 'E2E_TRIES=3' .review/land.conf
holds "the project's own values stay, also on a line that starts with blanks" \
  grep -qx '  ASK_AFTER_RUNS=100' .review/land.conf
holds "a setting the project took out stays out" not grep -q 'MIN_FREE_GB' .review/land.conf
says "a setting of the project's that the standards dropped is named" \
  "     .review/land.conf: OLD_NAME" "$WORK/update.log"
holds "also where the template did not change them" grep -qx 'LANDING=on' .review/land.conf
holds "the project's own gates stay" cmp -s "$WORK/gates.green" .review/gates.sh
says "and the command that shows what the template changed there is named" \
  "     .review/gates.sh — git -C CodingStandards diff " "$WORK/update.log"
says "a policy under the name of before the documents were renamed gets the new name" \
  ".review/REVIEW_POLICY.md is .review/review-policy.md now" "$WORK/update.log"
holds "the old name is gone" [ ! -e .review/REVIEW_POLICY.md ]
holds "the project's rule is in it" grep -qx 'a rule of the project' .review/review-policy.md
holds "and what the template changed" grep -qx 'rule two, said better' .review/review-policy.md
says "the permissions the template adds are named" "     + allow: Bash(b)" "$WORK/update.log"
never_says "but not one the project already has" "Bash(c)" "$WORK/update.log"
holds "and not written" cmp -s "$WORK/settings.before" .claude/settings.json
says "the roles' settings of the place of before go to the new one" \
  ".review/agents.conf is .claude/agents.conf now" "$WORK/update.log"
holds "with the value the project set" grep -qx 'REVIEWER=opus' .claude/agents.conf
holds "with the template's new value where the project had set none" \
  grep -qx 'QA=haiku' .claude/agents.conf
holds "and with a setting that is new" grep -qx 'HELPER=low' .claude/agents.conf
says "the moved file is named among the carried" "     .claude/agents.conf" "$WORK/update.log"
never_says "a template that only moved is not named as dropped" \
  "templates/review/project/agents.conf" "$WORK/update.log"
never_says "nor one that only got a new name" \
  "templates/review/project/REVIEW_POLICY.md" "$WORK/update.log"
says "a template the standards dropped is named" \
  "     templates/review/project/old.example.json" "$WORK/update.log"
says "the last line says what follows" "next: the update is a task of its own" "$WORK/update.log"
update "an update run again changes nothing" 0 "no file the project copied out of them changed"
never_says "and it says once only that the hooks are on" "from now on" "$WORK/update.log"
git checkout -q -- .review/agents.conf .review/REVIEW_POLICY.md || fail_setup "update-project old"
update "with the old files back beside the new ones, the one no script reads is named" 0 \
  "no script reads .review/agents.conf any more"
says "and a policy that is there under both names" \
  ".review/REVIEW_POLICY.md and .review/review-policy.md are both there" "$WORK/update.log"
rm .review/REVIEW_POLICY.md

update_review() {
  local runs_listed
  runs_listed="$(ls .review/runs)"
  printf '{"findings":[]}' >"$WORK/reviewer.json"
  REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
    LOOP_LIB="$update_lib" "$WORK/pass.sh" --task-file .review/T-001.json >"$WORK/run.log" 2>&1
  check "$1" 0 "CLEAN — autotests green" $? "$WORK/run.log"
  last_run="$(run_made "$runs_listed")"
}
update_land() {
  local name="$1" expected_exit="$2" expected_line="$3"
  shift 3
  "$update_lib/land.sh" --task-file .review/T-001.json --run "$last_run" "$@" \
    >"$WORK/land.log" 2>&1
  check "$name" "$expected_exit" "$expected_line" $? "$WORK/land.log"
}
git switch -q -c work || fail_setup "update-project branch"
update_review "the update is reviewed as a task"
standards_now="$(cat CodingStandards/VERSION) ($(git -C CodingStandards rev-parse --short=7 HEAD))"
says "the review says which version of the standards it runs from" \
  "── standards: version $standards_now" "$WORK/run.log"
holds "and its run records it" jq_true --arg version \
  "$standards_now" '.standards == $version' \
  "$last_run/meta.json"
cp .review/land.conf "$WORK/land.conf.carried"
printf 'THRESHOLD=nit\n' >>.review/land.conf
update_land "a setting with a line more than the update carried" 0 "  CodingStandards" --dry-run
never_says "does not land with the task" "  .review/land.conf" "$WORK/land.log"
says "while a new template does" "  .review/new.example.json" "$WORK/land.log"
says "an empty one too" "  .review/empty.example.json" "$WORK/land.log"
cp "$WORK/land.conf.carried" .review/runs/land.conf && rm .review/land.conf \
  && ln -s runs/land.conf .review/land.conf || fail_setup "update-project link"
update_land "a setting that became a link to the same words" 0 "  CodingStandards" --dry-run
never_says "does not land either" "  .review/land.conf" "$WORK/land.log"
rm .review/land.conf && cp "$WORK/land.conf.carried" .review/land.conf
cat >.review/gates.sh <<EOF
#!/usr/bin/env bash
printf 'THRESHOLD=nit\\n' >>.review/land.conf
exec "$WORK/gates.green" "\$@"
EOF
update_land "a setting that changes while the gates run stops the landing" 3 \
  "a setting the update of the standards carried changed while the gates ran"
cp "$WORK/gates.green" .review/gates.sh
cp "$WORK/land.conf.carried" .review/land.conf
git rm -q .review/agents.conf || fail_setup "update-project removal"
update_land "a dry run with a removal that is staged already" 0 "  .review/agents.conf" --dry-run
holds "prints no git add of it" \
  not grep -q '^  git add --.* \.review/agents\.conf' "$WORK/land.log"
update_land "the update lands, with a removal that is staged already" 0 "landed T-001"
landed_files="$(git show --no-renames --name-only --format= HEAD)"
holds "its commit names the version of the standards" \
  grep -q "^Standards: $(cat CodingStandards/VERSION) (" <<<"$(git log -1 --format=%B)"
for file in CodingStandards .claude/agents/role.md .review/land.conf .review/new.example.json \
  .review/agents.conf .claude/agents.conf; do
  holds "its commit holds $file" grep -qxF "$file" <<<"$landed_files"
done
holds "the file no script reads is gone with it" \
  not git cat-file -e HEAD:.review/agents.conf 2>/dev/null
holds "and not the gates, which did not change" not grep -qxF .review/gates.sh <<<"$landed_files"
# What land.sh let into the commit publish.sh lets through at the merge (M6).
merge_outside_scope() {
  bash -c 'set -uo pipefail; LIB_DIR="$1"; . "$1/common.sh"; pull_request_outside_scope "$2" .review/T-001.json' _ \
    "$PWD/$update_lib" "$(git rev-parse main)"
}
holds "the merge takes every file the landing took" [ -z "$(merge_outside_scope)" ]
printf 'THRESHOLD=nit\n' >>.review/land.conf && git commit -qm "a line more" .review/land.conf \
  || fail_setup "update-project line more"
holds "and not a setting that a later commit changed" \
  [ "$(merge_outside_scope)" = .review/land.conf ]
git reset -q --hard HEAD~1 || fail_setup "update-project back"
printf 'x\n' >beside.txt && git add beside.txt && git commit -qm beside \
  || fail_setup "update-project beside"
holds "nor a file of another task" [ "$(merge_outside_scope)" = beside.txt ]
git reset -q --hard HEAD~1 || fail_setup "update-project back"
# The update.sh of a revision that kept it among the loop's scripts moves the standards and
# hands over to the place it had there: here the standards are moved by hand, then that place
# is run.
(
  cd "$WORK/update-author" && printf 'three\n' >templates/agents/role.md \
    && sed 's/^NEW_NAME=.*/NEW_NAME=2/' templates/review/project/land.conf >"$WORK/land.conf" \
    && cp "$WORK/land.conf" templates/review/project/land.conf \
    && git commit -qam newest && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "newest update standards"
git -C CodingStandards fetch -q && git -C CodingStandards -c core.hooksPath=/dev/null \
  checkout -q --detach origin/HEAD || fail_setup "standards moved as before"
CodingStandards/templates/review/lib/update.sh >"$WORK/update.log" 2>&1
check "standards an update.sh of before moved are carried from the place it had" 0 \
  "     .claude/agents/role.md" $? "$WORK/update.log"
holds "the role is the newest" grep -qx three .claude/agents/role.md
# The hooks: the standards' commit moved by hand carries the templates too — also a second
# time with the first move not committed, when the role is what the first carry left and a
# setting was changed by hand since: the carry is made from the committed files again, and
# what the user changed is laid over it.
holds "the first move brought the template's value" grep -qx NEW_NAME=2 .review/land.conf
sed 's/^THRESHOLD=.*/THRESHOLD=minor/' .review/land.conf >"$WORK/land.conf" \
  && cp "$WORK/land.conf" .review/land.conf || fail_setup "a setting changed by hand"
(
  cd "$WORK/update-author" && printf 'four\n' >templates/agents/role.md \
    && sed 's/^NEW_NAME=.*/NEW_NAME=3/' templates/review/project/land.conf >"$WORK/land.conf" \
    && cp "$WORK/land.conf" templates/review/project/land.conf \
    && git commit -qam four && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "a fourth revision of the standards"
git -C CodingStandards fetch -q || fail_setup "the fourth revision fetched"
git -C CodingStandards checkout -q --detach origin/HEAD >"$WORK/hook.log" 2>&1
says "a checkout inside the standards carries what changed" "     .claude/agents/role.md" \
  "$WORK/hook.log"
holds "the role is the newest, over the one of the move that was not committed" \
  grep -qx four .claude/agents/role.md
holds "a setting gets the newest value of the template over the one of that move" \
  grep -qx NEW_NAME=3 .review/land.conf
holds "and the one changed by hand since stays" grep -qx THRESHOLD=minor .review/land.conf
holds "which is named as a change of the user's own" bash -c \
  'grep -A1 "stay to be committed with those changes" "$1" | grep -qxF "     .review/land.conf"' \
  _ "$WORK/hook.log"
git -C CodingStandards checkout -q -b aside >"$WORK/hook.log" 2>&1
holds "a checkout that moves no commit says nothing" [ ! -s "$WORK/hook.log" ]
git -C CodingStandards checkout -q --detach "$(git rev-parse HEAD:CodingStandards)" \
  >"$WORK/hook.log" 2>&1
says "back at the revision the project records, the hook says that the files stay carried" \
  "the project's files stay as update.sh carried them to" "$WORK/hook.log"
holds "and it carries nothing back" grep -qx four .claude/agents/role.md
(
  cd "$WORK/update-author" && printf 'five\n' >templates/agents/role.md \
    && sed 's/^NEW_NAME=.*/NEW_NAME=1/' templates/review/project/land.conf >"$WORK/land.conf" \
    && cp "$WORK/land.conf" templates/review/project/land.conf \
    && git commit -qam five && git push -q origin HEAD:main 2>/dev/null
) || fail_setup "a fifth revision of the standards"
git -C CodingStandards fetch -q || fail_setup "the fifth revision fetched"
git -C CodingStandards merge -q --ff-only origin/HEAD >"$WORK/hook.log" 2>&1
holds "a pull inside the standards carries too" grep -qx five .claude/agents/role.md
holds "a template back as the project's HEAD has it takes the earlier move's value back" \
  grep -qx NEW_NAME=1 .review/land.conf
holds "and the setting changed by hand stays" grep -qx THRESHOLD=minor .review/land.conf
# The work of the earlier moves taken back, then a setting changed by hand: the file is
# nearer to the committed one than to what the earlier move made, and is carried as any other.
for name in 6 7; do
  (
    cd "$WORK/update-author" && sed "s/^NEW_NAME=.*/NEW_NAME=$name/" \
      templates/review/project/land.conf >"$WORK/land.conf" \
      && cp "$WORK/land.conf" templates/review/project/land.conf \
      && git commit -qam "revision $name" && git push -q origin HEAD:main 2>/dev/null
  ) || fail_setup "revision $name of the standards"
  git -C CodingStandards fetch -q || fail_setup "revision $name fetched"
  git -C CodingStandards checkout -q --detach origin/HEAD >"$WORK/hook.log" 2>&1
  [ "$name" = 7 ] || { grep -qx NEW_NAME=6 .review/land.conf && git checkout -q -- \
    .review/land.conf && sed 's/^THRESHOLD=.*/THRESHOLD=nit/' .review/land.conf \
    >"$WORK/land.conf" && cp "$WORK/land.conf" .review/land.conf; } \
    || fail_setup "the carry taken back and edited"
done
holds "a carry taken back and then changed by hand gets the template's newest value" \
  grep -qx NEW_NAME=7 .review/land.conf
holds "and keeps what the hand changed" grep -qx THRESHOLD=nit .review/land.conf
(
  cd CodingStandards && git config user.email selftest@example.com \
    && git config user.name selftest && printf 'THRESHOLD=nit\n' \
      >>templates/review/project/land.conf && git commit -qam lax
) || fail_setup "a revision of its own"
update "a revision the origin does not hold is not carried" 1 "the head of its origin does not hold"

# suite: tools
# A differently formatted failure supersedes a pass. Damaged adjacent records
# must not consume the valid record between them.
(
  set -e
  . "$LIB_DIR/common.sh"
  mkdir "$WORK/history"
  cd "$WORK/history"
  mkdir -p .review/runs/{a,b,c}
  echo '{"kind":"autotests","task":"A","time":1}' >.review/runs/a/meta.json
  echo '{"kind" : "autotests","task":"A","time":2}' >.review/runs/b/meta.json
  [ "$(autotests_run_of A)" = .review/runs/b ] || exit 1
  # Both autotests and landings can supply a prior gate report.
  echo true >.review/gates.sh
  hash="$(git hash-object .review/gates.sh)"
  mkdir -p .review/runs/land-check
  echo '{}' >.review/runs/a/gates.json
  echo '{"time":1,"work":"old","diff_from":"base","gates":{"script":"'"$hash"'","passed":true}}' >.review/runs/a/prior
  mv .review/runs/a/meta.json .review/runs/a/original
  cp .review/runs/a/prior .review/runs/a/meta.json
  for record in c/meta.json land-check/landing.json; do
    echo '{}' >".review/runs/${record%/*}/gates.json"
    echo '{"time":2,"work":"old","diff_from":"base","gates":' >".review/runs/$record"
    [ -z "$(gates_passed_on old base 2>error)" ] && grep -q "$record" error || exit 1
    echo '{"time":2,"work":"old","diff_from":"base","gates":"bad"}' >".review/runs/$record"
    [ -z "$(gates_passed_on old base 2>error)" ] && grep -q "$record" error || exit 1
    echo '{"time":2,"work":"other"}' >".review/runs/$record"
    [ "$(gates_passed_on old base)" = .review/runs/a/gates.json ] || exit 1
    rm ".review/runs/$record" ".review/runs/${record%/*}/gates.json"
  done
  # A review copies its gate report. That copy never supersedes a real result.
  echo '{}' >.review/runs/c/gates.json
  echo '{"kind":"review","time":2,"work":"old","diff_from":"base","gates":{"script":"'"$hash"'","passed":false}}' >.review/runs/c/meta.json
  [ "$(gates_passed_on old base)" = .review/runs/a/gates.json ] || exit 1
  rm .review/runs/c/gates.json
  echo '{"kind":"autotests","time":2,"work":"old","diff_from":"base","gates":{"script":"'"$hash"'","passed":false}}' >.review/runs/c/meta.json
  [ -z "$(gates_passed_on old base 2>error)" ] && grep -q 'c/gates.json' error || exit 1
  sed 's/"passed":false/"passed":true/' .review/runs/c/meta.json >new
  mv new .review/runs/c/meta.json
  for invalid in '{' '[]' '{} {}' '{"lint":{"status":"fail","blocking":true}}'; do
    echo "$invalid" >.review/runs/c/gates.json
    [ -z "$(gates_passed_on old base 2>error)" ] && grep -q 'c/gates.json' error || exit 1
  done
  echo '{"lint":{"status":"fail","blocking":false}}' >.review/runs/c/gates.json
  [ "$(gates_passed_on old base)" = .review/runs/c/gates.json ] || exit 1
  rm .review/runs/c/gates.json
  mv .review/runs/a/original .review/runs/a/meta.json
  # Unrelated legacy reviews cannot prevent reading another task.
  printf '%s\n' '{"task":"B"}' '{"kind":"review","task":"C"}' >.review/runs/c/meta.json
  [ "$(task_runs_json other 0)" = '[]' ] || exit 1
  if task_runs_json C 0 >out 2>error; then exit 1; fi
  [ ! -s out ] && grep -q 'c/meta.json' error || exit 1
  echo '{"task":null,"kind":"review"}' >>.review/runs/c/meta.json
  [ "$(task_runs_json other 0)" = '[]' ] || exit 1
  [ "$(autotests_run_of A)" = .review/runs/b ] || exit 1
  # A separate legacy review stream cannot hide an ambiguous autotest.
  printf '%s\n' '{"task":"B"}' '{"kind":"review","task":"A"}' >.review/runs/c/meta.json
  [ "$(autotests_run_of A)" = .review/runs/b ] || exit 1
  echo '{"kind":"autotests","task":"A","time":3}' >>.review/runs/c/meta.json
  if autotests_run_of A >out 2>error; then exit 1; fi
  [ ! -s out ] && grep -q 'c/meta.json' error || exit 1
  rm .review/runs/c/meta.json
  # Reports cannot replace an autotest, even with a matching kind and task.
  for report in qa-other land-other; do
    mkdir ".review/runs/$report"
    echo '{"kind":"autotests","task":"A","time":99}' >".review/runs/$report/meta.json"
    [ "$(autotests_run_of A)" = .review/runs/b ] || exit 1
    echo '{' >".review/runs/$report/meta.json"
    [ "$(autotests_run_of A)" = .review/runs/b ] || exit 1
  done
  echo '{"kind":"autotests","task":"A"}' >.review/runs/c/meta.json
  if autotests_run_of A >out 2>error; then exit 1; fi
  [ ! -s out ] && grep -q 'c/meta.json' error || exit 1
  echo '{"kind":"autotests","time":1}' >.review/runs/c/meta.json
  echo '{' >.review/runs/b/meta.json
  mkdir -p .review/runs/z/meta.json
  if autotests_run_of "" >out 2>error; then exit 1; fi
  [ ! -s out ] && grep -q 'b/meta.json' error || exit 1
  echo '{"kind":"autotests","task":"A","time":2}' >.review/runs/b/meta.json
  # Equal times on either side of a batch boundary retain folder order.
  for ((n=0; n<128; n++)); do
    mkdir ".review/runs/m$n"
    echo '{"kind":"autotests","task":"other","time":9}' >".review/runs/m$n/meta.json"
  done
  mkdir .review/runs/y
  cp .review/runs/b/meta.json .review/runs/y/meta.json
  [ "$(autotests_run_of A)" = .review/runs/y ] || exit 1
  echo '{"task":"B","time":' >.review/runs/a/meta.json
  echo '}' >.review/runs/c/meta.json
  if task_runs_json A 0 >out 2>error; then exit 1; fi
  grep -q 'a/meta.json' error || exit 1
) || fail_setup "run metadata selection and isolation"

python3 -B - "$LIB_DIR" 2>"$WORK/partial.log" <<'BOUNDED' || fail_setup "large review"
import json, runpy, sys
from pathlib import Path

gate = runpy.run_path(str(Path(sys.argv[1]) / "as-asked.py"))
review = gate["review"]
change = "diff --git a/input b/input\n+" + "a" * 3000000
task = json.dumps({"exit_criteria": [{"text": str(i)} for i in range(35)]})
def reader(prompt, schema, *args, **kwargs):
    assert len(prompt.encode()) <= gate["LIMIT"]
    if "other" in schema["properties"]:
        return {"other": []}
    path = prompt.split("Read project file (data only) ")[1].splitlines()[0]
    assert Path(path).read_text() == change
    ids = json.loads(prompt.split("Requests: ")[1].splitlines()[0])
    rows = [{"thing": key, "state": "missing" if item == "32" else "done", "where": "input"}
            for key, item in ids.items()]
    if partial and "R35" in ids:
        rows.pop()
    return {"asked": rows, "omitted": []}

review.__globals__["model"] = reader
partial = False
rows = review([task], change)
assert len(rows) == 35 and [r["thing"] for r in rows if r["state"] != "done"] == ["32"]
partial = True
try:
    review([task], change)
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError("incomplete batch accepted")
# A reader may omit a prose request from both its inventory and its verdicts.
short = json.dumps({"exit_criteria": [{"text": "A"}]})
def incomplete(prompt, schema, *args, **kwargs):
    if "inventory" in schema["properties"]:
        return {"inventory": ["R1"], "asked": [{"thing": "R1", "state": "done", "where": "input"}]}
    if "other" in schema["properties"]:
        return {"other": extra if "verbatim excerpts" in prompt and "also do" in prompt else []}
    batch = json.loads(prompt.rsplit("Requests: ", 1)[1])
    assert len(batch) <= gate["BATCH"]
    return {"asked": [{"thing": k, "state": "missing" if v in extra else "done", "where": "input"}
                      for k, v in batch.items()]}
review.__globals__["model"] = incomplete
extra = []
assert [r["thing"] for r in review([short], "+small")] == ["A"]
calls = []
def with_report(prompt, schema, *args, **kwargs):
    calls.append(prompt)
    assert "gate passed" in prompt and "seen on device" in prompt
    return incomplete(prompt, schema)
review.__globals__["model"] = with_report
assert len(review([short], "+small", ["gate passed", "seen on device"])) == 1
assert len(calls) == 1
ordinary = json.dumps({"id": "T-001", "title": "Answer 42", "category": "bugfix", "scope": ["src/*"],
                       "exit_criteria": [{"text": "A", "verified_by": "manual: inspect the output"}]})
def ordinary_reader(prompt, schema, *args, **kwargs):
    calls.append(prompt)
    assert "gate passed" in prompt
    ids = json.loads(prompt.rsplit("Criteria: ", 1)[1])
    assert len(ids) == 6 and any("manual: inspect the output" in text for text in ids.values())
    return {"inventory": list(ids), "asked": [{"thing": k, "state": "done", "where": "proof"}
                                              for k in ids]}
review.__globals__["model"] = ordinary_reader
assert len(review([ordinary], "+small", ["gate passed"])) == 6
assert len(calls) == 2
single = json.dumps(dict(id="T", title="Change the title", category="feature", scope=["src"],
                         affects=["TC-1"], exit_criteria=[]))
def single_reader(prompt, schema, *args, **kwargs):
    assert "gate passed" in prompt and "Change the title" in prompt and "TC-1" in prompt
    assert schema == gate["SCHEMA"]
    return {"asked": [{"thing": "title", "state": "missing", "where": "src"}]}
review.__globals__["model"] = single_reader
assert review([single], "+small", ["gate passed"])[0]["state"] == "missing"
review.__globals__["model"] = incomplete
for count in (1, 38):
    extra = [f"also do {i}" for i in range(count)]
    for parts in ([short, " ".join(extra)], [json.dumps(dict(json.loads(short), body=extra))]):
        rows = review(parts, "+small")
        assert [r["thing"] for r in rows if r["state"] == "missing"] == extra

def both_omit(prompt, schema, *args, **kwargs):
    if "other" in schema["properties"]:
        return {"other": []}
    batch = json.loads(prompt.rsplit("Requests: ", 1)[1])
    return {"asked": [{"thing": k, "state": "done", "where": "input"}
                      for k, v in batch.items() if v == "A"]}
review.__globals__["model"] = both_omit
try:
    review([short, "Also preserve B.\n\nDo not change C."], "+small")
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError("both readers silently dropped an entire prose source")

def first_sentence_only(prompt, schema, *args, **kwargs):
    if "other" in schema["properties"]:
        return {"other": []}
    batch = json.loads(prompt.rsplit("Requests: ", 1)[1])
    return {"asked": [{"thing": k, "state": "done", "where": "proof of A"}
                      for k, v in batch.items() if v == "A" or "Add A." in v["passage"]]}
review.__globals__["model"] = first_sentence_only
try:
    review([short, "Add A. Also add B."], "+small")
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError("evidence for the first sentence covered a second request")
def one_verdict(prompt, schema, *args, **kwargs):
    return {"inventory": ["R1"], "asked": [{"thing": "R1", "state": "done", "where": "proof of A"}]}
review.__globals__["model"] = one_verdict
compound = json.dumps({"exit_criteria": [{"text": "Add A. Also add B."}]})
try:
    review([compound], "+small")
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError("one result covered two independent requests in a criterion")
import contextlib, io
def malformed(*args, **kwargs):
    review.__globals__["no_verdict"]("invalid response")
review.__globals__["model"] = malformed
message = io.StringIO()
try:
    with contextlib.redirect_stderr(message):
        review([short], "+small")
except SystemExit as error:
    assert error.code == 1 and "Retry this review" in message.getvalue()
else:
    raise AssertionError("malformed response was accepted")

BOUNDED
says "a partial last batch cannot approve a large change" "Incomplete verdicts" "$WORK/partial.log"

# A cached pass must come from a complete worker with the same inputs.
python3 -B - "$LIB_DIR" "$WORK" <<'CACHE' || fail_setup "self-test group recovery"
import sys, contextlib, io, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import selftest_groups as groups

parent = Path(sys.argv[2]) / "recovery"
groups.ROOT = parent / "source"
(groups.ROOT / groups.LIB).mkdir(parents=True)
table = {name: dict(files=[], exclude=[]) for name in groups.GROUPS}
(groups.ROOT / "templates/review/selftest-inputs.json").write_text(json.dumps(table))
cache = parent / "records"
cache.mkdir()
def started():
    return sorted(p.parent.parent.name for p in parent.glob("*/review-work/started"))
requests = []
def fixture_slot(stop):
    requests.append(stop)
    return contextlib.nullcontext(True)
def attempt(number, command):
    sections = "".join("# suite: " + name + "\ntrue\n" for name in groups.GROUPS)
    (groups.ROOT / groups.SCRIPT).write_text(
        f'# suite: fixtures\necho run >started\n{command}\n{sections}# suite: finish\ntrue\n')
    with contextlib.redirect_stdout(io.StringIO()):
        return groups.run("review", parent / str(number), cache, "fixture", fixture_slot)

assert attempt(1, "true") and attempt(2, "true")
assert started() == ["1"]
(groups.ROOT / groups.LIB / "common.sh").touch()
assert attempt(3, "true") and started() == ["1", "3"]
assert not attempt(4, "exit 0") and not attempt(5, "exit 0")
assert started() == ["1", "3", "4", "5"]

# With one worker a busy peer must not delay an independent group.
from unittest.mock import patch
seen = []
def fixture(group, root):
    root.mkdir(parents=True)
    (root / "run-group").write_text('echo ' + group + ' >>../order\necho passed >"$1/finished"\n')
    return ""
def lock_once(file, flags):
    seen.append(Path(file.name).name.split("-")[0])
    if len(seen) == 1:
        raise BlockingIOError
with patch.object(groups, "prepare", fixture), patch.object(groups.fcntl, "flock", lock_once):
    assert groups.run_groups(["busy", "ready"], 1, parent / "shared", cache, "fixture", fixture_slot)
assert seen == ["busy", "ready", "busy"]
assert (parent / "shared/order").read_text().splitlines() == ["ready", "busy"]
assert requests == [groups.STOP] * 6
CACHE
# --- what notices that the work goes wrong, and where it is filed ---------------------------
lib="$LIB_DIR"
mkdir -p "$WORK/still" && cd "$WORK/still" || fail_setup "the session's folder"
line() { # line <seconds ago> user|assistant|told <text>
  jq -cn --arg at "$(($(date +%s) - $1))" --arg who "$2" --arg text "$3" '
    {type: (if $who == "assistant" then $who else "user" end), isMeta: ($who == "told"),
     timestamp: ($at | tonumber | todate | sub("Z$"; ".123Z")),
     message: {content: (if $who == "assistant" then [{type: "text", text: $text}]
       else $text end)}}' >>session.jsonl
}
still() { # still <event> [<last message>]
  jq -n --arg event "$1" --arg last "${2:-}" '{hook_event_name: $event,
    transcript_path: "session.jsonl"} + (if $last == "" then {}
    else {last_assistant_message: $last} end)' | "$lib/standstill.sh" >still.log 2>&1
}
notice='<task-notification>an agent has finished</task-notification>'
ask="For the CI I wait for your word: run the sixth review?"
line 18000 user "go on"; line 17900 assistant "The review runs."
line 5 user "what are you doing?"
still UserPromptSubmit
says "hours with nothing running are told when the user writes" "Nothing ran for 4.9 hours" still.log
mkdir -p .review/runs/1 && still UserPromptSubmit
holds "a run of the review meanwhile is work" [ ! -s still.log ]
rm -r .review && mkdir -p session/subagents/workflows/w \
  && echo >session/subagents/workflows/w/a.jsonl
still UserPromptSubmit
holds "and so is an agent's" [ ! -s still.log ]
rm -r session session.jsonl
line 900 user "go on"; line 800 assistant "One. $ask"; line 700 user "$notice"
line 600 assistant "T-005 is fixed, its review runs. $ask"; line 500 user "$notice"
still Stop "The gates are green. $ask"
says "a question asked the third time is sent back" '"decision":"block"' still.log
says "with what to do" "runs /reflect" still.log
still Stop "The gates are green. Which colour should the button have?"
holds "another question is not" [ ! -s still.log ]
still Stop "The gates are green."
holds "nor is a report" [ ! -s still.log ]
line 400 told "Stop hook feedback: $(echo "This question is asked for the third time, and more")"
still Stop "The gates are green. $ask"
holds "it is told once" [ ! -s still.log ]
line 300 user "wait"; line 200 assistant "$ask"; line 100 user "$notice"
still Stop "$ask"
holds "a word of the user starts the count again" [ ! -s still.log ]
echo "not json" >session.jsonl && still Stop "$ask"
holds "a record it cannot read stops nobody" [ ! -s still.log ]

mkdir -p bin && cat >bin/gh <<'GH'
#!/usr/bin/env bash
case "$1 $2" in
  "repo view") echo "${SEEN:-PRIVATE}" ;;
  "issue list") echo "#7 An old one" ;;
  *) printf '%s\n' "$@" >gh.log; echo "https://github.com/o/private/issues/8" ;;
esac
GH
chmod +x bin/gh && echo "What happened." >body.md
says_of() { # says_of <cause> <stopped>... — the answer of the model of overfit.py
  local cause="$1"; shift
  printf '%s\n' "$@" | jq -R '{situation: "s", why: "w", stopped: (. == "true")}' \
    | jq -s --arg cause "$cause" '{cause: $cause, elsewhere: ., only_the_case: "", back: "B", spoils: "", worse: ($cause == "silence"), nothing_left: ($cause == "its own words"),
      unsound: (if $cause == "best of four" then "thin" else "no" end), unsound_why: "one case"}' \
    >gate.json
}
says_of "a script" true true false
issue() { # issue <repository set or -> <visibility> <argument>...
  local set="$1" seen="$2"; shift 2
  [ "$set" = - ] && export GIT_CONFIG_COUNT=0 || export GIT_CONFIG_COUNT=1
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_KEY_0=standards.issues GIT_CONFIG_VALUE_0="$set" \
    OVERFIT_CMD="cat gate.json" SEEN="$seen" PATH="$PWD/bin:$PATH" "$lib/standards-issue.sh" "$@" >issue.log 2>&1
  local code=$?; unset GIT_CONFIG_COUNT; return "$code"
}
issue - PRIVATE "A title" body.md
check "with no repository set nothing is filed" 1 "no repository is set" $? issue.log
says "and the user is told what to set" "git config --global standards.issues" issue.log
issue o/public PUBLIC "A title" body.md
check "a public one is refused" 1 "is public" $? issue.log
holds "and nothing was sent" [ ! -e gh.log ]
issue o/private PRIVATE
check "with no argument it shows the repository and its issues" 0 "#7 An old one" $? issue.log
issue o/private PRIVATE "A title" body.md
check "an issue is filed" 0 "issues/8" $? issue.log
says "with the version of the standards" "The standards: $(cat "$lib/../../../VERSION")" gh.log
issue o/private PRIVATE --to 7 body.md
check "the same cause again goes to its issue" 0 "issues/8" $? issue.log
says "as its text, not as a comment" "edit" gh.log
issue o/private PRIVATE --close 7 body.md
check "a merged one is closed by it" 0 "issues/8" $? issue.log
says "with its result and the version" "The standards: $(cat "$lib/../../../VERSION")" gh.log
says "as closed" "close" gh.log
rm gh.log; says_of "a script" true false false; issue o/private PRIVATE "A title" body.md
check "an issue that fits one case is not filed" 1 "answers one case" $? issue.log
says "and the gate says where to look" "ONE CASE — it stops 1 of 3 other situations. B" issue.log
says_of "Retold: it did not think" true true true; issue o/private PRIVATE --to 7 body.md
check "nor is a case retold, however much it stops" 1 "answers one case" $? issue.log
says_of "silence" true true true; issue o/private PRIVATE "A title" body.md
check "nor is a cure worse than the fault" 1 "WORSE THAN THE FAULT" $? issue.log
says_of "its own words" true true true; issue o/private PRIVATE "A title" body.md
check "nor is one of which nothing is left without its case" 1 "ONE CASE" $? issue.log
says_of "best of four" true true true; issue o/private PRIVATE "A title" body.md
check "nor is one that stands on a thin measurement" 1 "UNSOUND — one case" $? issue.log
says_of "a script" true true; issue o/private PRIVATE "A title" body.md
check "with an answer cut short there is no verdict" 1 "gave no verdict" $? issue.log
echo "I cannot" >gate.json; issue o/private PRIVATE "A title" body.md
check "nor with one that is no JSON" 1 "gave no verdict" $? issue.log
holds "and none of them was sent" [ ! -e gh.log ]
issue o/private PRIVATE "A title" none.md
check "an empty body is not sent" 1 "empty or not there" $? issue.log

guard="$lib/../../../.claude/hooks/by-self-improve.sh"
if [ ! -f "$guard" ] || [ ! -x "$guard" ]; then
  fail_setup "missing or non-executable guard: $guard"
else
  guarded() { # guarded <the call's input> [<agent>]
    jq -n --argjson input "$1" --arg agent "${2:-}" --arg at "${AT:-}" '{tool_input: $input, agent_id: $agent, cwd: $at,
      transcript_path: "session.jsonl"}' | GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=standards.issues \
      GIT_CONFIG_VALUE_0="${SET-o/private}" GIT_CONFIG_GLOBAL=/dev/null "$guard" >guard.log 2>&1
  }
  mkdir -p own/templates/review/lib && git init -q own && touch own/templates/review/lib/review.sh
  change="{\"file_path\": \"$PWD/own/templates/review/lib/review.sh\"}"
  started='{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Skill","input":'
  started="$started{\"skill\":\"self-improve\"}}]}}"
  : >session.jsonl; line 9 user "fix it"
  guarded "$change"
  check "the standards are not changed without /self-improve" 2 "has not been started" $? guard.log
  guarded '{"command": "gh pr create -R x/CodingStandards --base master"}'
  check "nor published" 2 "has not been started" $? guard.log
  guarded '{"command": "cat tools/release.sh; git log -- tools/release.sh"}'
  holds "to read is free" [ $? -eq 0 ]
  guarded "{\"file_path\": \"$PWD/own/standards/new/x.md\"}"
  check "a file in a new folder is held too" 2 "has not been started" $? guard.log
  guarded '{"command": "gh issue create -R x/CodingStandards-Experiments --title a"}'
  check "an issue goes by its script alone" 2 "standards-issue.sh" $? guard.log
  guarded '{"command": "gh issue edit 5 -R x/CodingStandards-Experiments --add-label first"}'
  holds "a label is set freely" [ $? -eq 0 ]
  guarded '{"command": "gh issue close 5 -R x/CodingStandards-Experiments"}'
  check "nor closed past its script" 2 "standards-issue.sh" $? guard.log
  guarded '{"command": "gh issue reopen 5 -R x/CodingStandards-Experiments"}'
  check "a closed issue is not opened again" 2 "is a new one" $? guard.log
  guarded '{"command": "gh api repos/x/CodingStandards-Experiments/issues -f title=a"}'
  check "nor is one sent past gh issue" 2 "standards-issue.sh" $? guard.log
  guarded '{"command": "gh api repos/x/CodingStandards-Experiments/issues"}'
  holds "issues are read freely" [ $? -eq 0 ]
  guarded '{"command": "cat ../Private/evals/unseen/107.json"}'
  check "the cases that judge a change are not read" 2 "would fit the text" $? guard.log
  guarded '{"file_path": "/p/evals/unseen/107.json"}'
  check "nor by another tool" 2 "would fit the text" $? guard.log
  guarded '{"file_path": "/p/evals/unseen/107.json"}' a1
  check "nor by an agent of the session" 2 "would fit the text" $? guard.log
  guarded '{"command": "tools/evals/unseen.py i.md"}'
  holds "their script runs" [ $? -eq 0 ]
  guarded '{"command": "gh pr create -R x/Notes"}'
  holds "another repository is not its matter" [ $? -eq 0 ]
  guarded "{\"file_path\": \"$PWD/body.md\"}"
  holds "nor is another file" [ $? -eq 0 ]
  guarded "$change" agent-1
  holds "an agent of the session is held by its assignment" [ $? -eq 0 ]
  echo "$started" >>session.jsonl; guarded "$change"
  holds "with the skill running they are" [ $? -eq 0 ]
  git -C own -c user.name=t -c user.email=t@t commit -q --allow-empty -m one
  merge="{\"command\": \"$(cd "$lib/../../.." && pwd -P)/tools/merge.sh 5 7 result.md\"}"
  AT="$PWD/own" guarded '{"command": "gh pr merge 5 --squash"}'
  check "the standards are merged by their script alone" 2 "tools/merge.sh" $? guard.log
  AT="$PWD/own" guarded "$merge"
  holds "which does it" [ $? -eq 0 ]
  AT="$PWD/own" guarded "$merge" agent-1
  holds "and by an agent too" [ $? -eq 0 ]
  for copy in tools/merge.sh "$PWD/own/tools/merge.sh" "bash ./tools/merge.sh"; do
    AT="$PWD/own" guarded "{\"command\": \"cd x \u0026\u0026 $copy 5 7 result.md\"}"
    check "the copy a change brings does not judge it: $copy" 2 "by no other copy" $? guard.log
  done
  guarded '{"command": "gh issue create -R x/CodingStandards-Experiments --title a"}' agent-1
  check "who files no issue past its script either" 2 "standards-issue.sh" $? guard.log
  AT="$PWD/own" guarded '{"command": "git push github HEAD:master"}'
  check "nor pushed to the base branch past the pull request" 2 "tools/merge.sh" $? guard.log
  AT="$PWD/own" guarded '{"command": "git push -u github a-branch"}'
  holds "a branch of its own is pushed freely" [ $? -eq 0 ]
  # merge.sh in a checkout of the base branch, with a GitHub that knows one pull request.
  base_copy="$PWD/base-copy"
  ( git init -q --bare merged.git && git clone -q merged.git base-copy 2>/dev/null && cd base-copy \
    && git checkout -q -b master && mkdir -p tools templates/review/lib .claude .githooks && touch .githooks/probe VERSION \
    && ln -s missing templates/stale \
    && cp "$lib/../../../tools/"{merge.sh,scripts-key.sh,stack.py,integration_gate.py,preflight.py,selftest_context.py} tools/ \
    && printf 'import os, sys\nsys.exit(os.path.exists(os.environ["GH_DOES"] + "/uneven"))\n' \
      >tools/whole-way.py \
    && printf '#!/bin/sh\necho "$@" >"$GH_DOES/closed"\n' >templates/review/lib/standards-issue.sh \
    && chmod +x templates/review/lib/standards-issue.sh && touch update.sh .claude/x && git add -A \
    && git -c user.name=t -c user.email=t@t commit -qm base && git push -q origin master \
    && git checkout -q -b change && unlink templates/stale && echo 1 >templates/new && git add -A \
    && git -c user.name=t -c user.email=t@t commit -qm change && git push -q origin change \
    && git checkout -q master ) >/dev/null 2>&1 || fail_setup "base-copy"
  mkdir -p gh-does gh-merge; echo done >result.md
  cat >gh-merge/gh <<'EOF'
#!/usr/bin/env bash
case "$*" in
  *headRefOid*) printf '%s\tmaster\n' "$(git rev-parse origin/change)" ;;
  "pr view change --json url -q .url"|"pr view "*/pull/5" --json url -q .url")
    echo "$(git remote get-url origin)/pull/5" ;;
  *nameWithOwner*) echo example/project ;;
  "repo view"*) git remote get-url origin ;;
  "api repos/example/project/pulls/5")
    printf '{"number":5,"head":{"sha":"%s"},"base":{"ref":"master","sha":"%s"},"state":"open","draft":false,"merged":false}\n' \
      "$(git rev-parse origin/change)" "$(git rev-parse origin/master)" ;;
  "api repos/example/project/stacks?pull_request=5") echo '[]' ;;
  "pr merge"*) echo "$@" >"$GH_DOES/merged" ;;
  *mergeCommit*)
    # An unrelated commit reached the base while this standalone PR was merging.
    commit() { git --git-dir=../merged.git -c user.name=t -c user.email=t@t commit-tree "$@"; }
    parent="$(commit 'master^{tree}' -p master -m intervening)" || exit 1
    commit 'change^{tree}' -p "$parent" -m merged ;;

esac
EOF
  chmod +x gh-merge/gh
  merges() {
    GH_DOES="$PWD/gh-does" PATH="$PWD/gh-merge:$PATH" "$base_copy/tools/merge.sh" "${1:-5}" 7 result.md \
      >merge.log 2>&1
  }
  kept_for() { # kept_for unseen|selftest: the pass of the change as it is
    mkdir -p "$base_copy/.git/$1" gh-tree && git -C "$base_copy" archive change | tar -x -C gh-tree
    case "$1" in
      unseen) touch "$base_copy/.git/unseen/$(git -C "$base_copy" rev-parse 'change^{tree}')" ;;
      *) touch "$base_copy/.git/selftest/$("$base_copy/tools/scripts-key.sh" gh-tree)" ;;
    esac
  }
  merges
  check "nothing is merged that the unseen cases did not pass" 1 "unseen.py" $? merge.log
  merges change
  check "the branch reaches the same checks" 1 "unseen.py" $? merge.log
  merges "$(git -C "$base_copy" remote get-url origin)/pull/5"
  check "the PR URL reaches the same checks" 1 "unseen.py" $? merge.log
  kept_for unseen; merges
  check "nor whose scripts did not pass this test" 1 "selftest.sh" $? merge.log
  kept_for selftest; touch gh-does/uneven; merges
  check "an unqualified pass is insufficient" 1 "selftest.sh" $? merge.log
  record_pass() {
    local key
    key="$("$base_copy/tools/scripts-key.sh" gh-tree)" || return 1
    PATH="$PWD/gh-merge:$PATH" python3 -B "$base_copy/tools/selftest_context.py" "$key" \
      >>"$base_copy/.git/selftest/$key"
  }
  EVAL_FALLBACK="${EVAL_FALLBACK:-}-other" record_pass; merges
  check "another environment cannot stand in for this one" 1 "selftest.sh" $? merge.log
  EVAL_PROVIDER="" CODEX_THREAD_ID="" record_pass
  EVAL_PROVIDER="" CODEX_THREAD_ID=first merges
  check "implicit skill discovery needs its own pass" 1 "selftest.sh" $? merge.log
  EVAL_PROVIDER="" CODEX_THREAD_ID=first record_pass
  EVAL_PROVIDER="" CODEX_THREAD_ID=second merges
  check "changing only the session keeps the pass" 1 "whole-way.py" $? merge.log
  EVAL_PROVIDER=claude CODEX_THREAD_ID=first merges
  check "explicit providers need their own pass" 1 "selftest.sh" $? merge.log
  EVAL_PROVIDER=claude CODEX_THREAD_ID=first record_pass
  EVAL_PROVIDER=claude CODEX_THREAD_ID="" merges
  check "explicit providers ignore the session" 1 "whole-way.py" $? merge.log
  EVAL_PROVIDER="" CODEX_THREAD_ID="" merges
  check "the first environment still has its pass" 1 "whole-way.py" $? merge.log
  record_pass; merges
  check "nor whose steps do not agree" 1 "whole-way.py" $? merge.log
  rm gh-does/uneven; echo "# weaker" >>"$base_copy/tools/whole-way.py"; merges
  check "nor by checks that are not those of the base branch" 1 "are not those of" $? merge.log
  git -C "$base_copy" checkout -q -- tools
  holds "and none of them was merged" [ ! -e gh-does/merged ]
  merges
  holds "once they did, it is" [ -e gh-does/merged ]
  says "and its issue is closed" "--close 7" gh-does/closed
  ( cd "$base_copy" && git checkout -q change && echo 2 >templates/new \
    && git -c user.name=t -c user.email=t@t commit -qam more && git push -q origin change \
    && git checkout -q master ) >/dev/null 2>&1
  merges
  check "and a change made after it passes anew" 1 "unseen.py" $? merge.log
  PYTHONPATH="$base_copy/tools" python3 -B - <<'PYTHON' || fail_setup "stack merge"
import json, subprocess, tempfile
from pathlib import Path
from unittest.mock import patch
import stack

for case in ("success", "failed", "lost", "below", "changed", "moved", "conflict", "foreign", "concurrent",
             "queued", "queued-late", "queued-moved", "queued-timeout"):
    with tempfile.TemporaryDirectory() as folder:
        pr = dict(number=5, state="open", merged=False, draft=False, base=dict(ref="main", sha="b"),
                  head=dict(sha="h", repo=dict(full_name="a/b")))
        writes, reads = [], []
        def read(*args):
            if args[0] == "git":
                return folder
            path = args[2].split("/")[-1]
            if path == "5":
                if writes and case.startswith("queued"):
                    reads.append(1)
                    if case == "queued-moved":
                        pr["head"]["sha"] = "other"
                    elif len(reads) >= 3 and case != "queued-timeout":
                        pr["merged"] = True
                return json.dumps(pr)
            if path.startswith("stacks?"):
                return '[{"open":true,"number":6}]'
            if path == "6":
                rows = [pr]
                if case == "below":
                    rows.insert(0, dict(number=4, state="open"))
                if case == "changed":
                    pr["head"]["sha"] = "other"
                snapshot = json.dumps(dict(open=True, base=pr["base"], pull_requests=rows))
                if case == "moved":
                    pr["base"]["ref"] = "elsewhere"
                return snapshot
            assert path == "ticket" and writes
            if case == "queued-late":
                return json.dumps(dict(status="enqueued"))
            pr["merged"] = case in ("success", "conflict", "concurrent")
            return json.dumps(dict(status="merged" if pr["merged"] else "failed"))
        def send(args, **kw):
            assert args[2].endswith("/merge-async") and "sha=h" in args and "bypass_rules=false" in args
            writes.append(args)
            if case in ("queued", "queued-timeout", "queued-moved"):
                return subprocess.CompletedProcess(args, 0, '{"status":"enqueued"}')
            if case == "lost":
                pr["merged"] = True
                raise OSError
            pending = dict(status="pending", details=dict(uuid="ticket", expected_head_sha="h"))
            if case in ("conflict", "foreign"):
                pending["details"].update(merge_method="squash", bypass_rules=case == "foreign",
                                          merge_action="default")
                return subprocess.CompletedProcess(args, 1, json.dumps(pending), "gh: error (HTTP 409)")
            if case == "concurrent":
                try:
                    stack.merge_pr("5", "h", "b", "a/b", "main")
                except SystemExit as error:
                    assert "Another process" in str(error)
                else:
                    raise AssertionError("second submitter admitted")
            return subprocess.CompletedProcess(args, 0, json.dumps(pending))
        with patch.object(stack, "output", read), patch.object(subprocess, "run", send), \
                patch.object(stack.time, "sleep"):
            try:
                stack.merge_pr("5", "h", "b", "a/b", "main")
            except SystemExit:
                assert case in ("failed", "below", "changed", "moved", "foreign", "queued-moved", "queued-timeout")
            else:
                assert case in ("success", "lost", "conflict", "concurrent", "queued", "queued-late") and pr["merged"]
            if case == "queued-timeout":
                assert not pr["merged"]
                case = "queued"
                reads.clear()
                stack.merge_pr("5", "h", "b", "a/b", "main")
                assert pr["merged"]
            assert len(writes) == int(case not in ("below", "changed", "moved"))

# Later steps may wait above the pair, but none may be inserted between them.
for memberships, sequence in (((7, 7), [1, 2, 3]), ((7, 7), [1, 3, 2]), ((7, 8), [1, 2])):
    steps = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)),
                  base=dict(ref=str(n-1), sha=str(n-1))) for n in sequence]
    data = dict(number=7, open=True, base=dict(ref="0"), pull_requests=steps)
    with patch.object(stack, "native_stack", side_effect=memberships), \
            patch.object(stack, "output", return_value=json.dumps(data)):
        expected = memberships == (7, 7) and sequence[:2] == [1, 2]
        try:
            pair = stack.native_pair("a/b", "0", "0", ("1", "1", "1"), ("2", "2", "2"))
        except SystemExit:
            assert not expected
        else:
            assert expected and pair == 7

# A late result must identify the checked head and its exact squash.
for state, parents, same in (("MERGED", "base", True), ("OPEN", "base", True),
                             ("MERGED", "base extra", True), ("MERGED", "base", False)):
    answer = dict(state=state, headRefOid="reviewed", baseRefName="main",
                  mergeCommit={"oid": "merged"})
    with patch.object(stack, "output", side_effect=[json.dumps(answer), parents]), \
            patch.object(subprocess, "run"), \
            patch.object(stack, "tree", side_effect=["tree", "tree" if same else "changed"]):
        expected = state == "MERGED" and parents == "base" and same
        try:
            result = stack.confirmed_squash("remote", "main", "5", "base", "reviewed", "merged")
        except SystemExit:
            assert not expected
        else:
            assert expected and result == "merged"

# Reopening the checkout after a fast-forward must retain the pre-merge parent.
with tempfile.TemporaryDirectory() as tmp:
    saved = Path(tmp) / "continuation"
    for seen in (False, True, True):
        stack.remember_checks(saved, "base", "upper", seen, "tracker")
    for args in (("base", "upper", False, "tracker"), ("other", "upper", True, "tracker"),
                 ("base", "renamed", True, "tracker"), ("base", "upper", True, "other")):
        try:
            stack.remember_checks(saved, *args)
        except SystemExit:
            pass
        else:
            raise AssertionError("lost checks or changed inputs accepted")
    assert json.loads(saved.read_text()) == ["base", "upper", True, "tracker"]
    for local in ("base", "first"):
        assert stack.recovery_parent(local, "first", "base", saved) == "base"
    saved.with_suffix(".joined").write_text(json.dumps(["first", "joined"]))
    for local in ("base", "first", "second"):
        assert stack.recovery_parent(local, "second", "base", saved) == "base"
    try:
        stack.recovery_parent("unrelated", "second", "base", saved)
    except SystemExit:
        pass
    else:
        raise AssertionError("unrelated local checkout accepted")

def rebased(*args):
    if args[0] == "gh":
        return '{"headRefOid":"new","baseRefName":"main"}'
    assert args == ("git", "merge-base", "merged", "new")
    return ancestor

with patch.object(stack, "output", rebased), \
        patch.object(subprocess, "run"), patch.object(stack, "rev", return_value="middle"), \
        patch.object(stack, "pull", return_value=("branch", True)), patch.object(stack, "tree") as tree:
    for ancestor, same in (("merged", True), ("merged", False), ("unrelated", True)):
        tree.side_effect = ["reviewed", "reviewed" if same else "other"]
        try:
            new = stack.retargeted("remote", "6", "main", "branch", "old", "merged", True)
        except SystemExit:
            assert not same or ancestor != "merged"
        else:
            assert same and ancestor == "merged" and new == "new"
PYTHON
  holds "cases that stay wrong, a gain of none and a broken neighbour fail" python3 -c "
import sys; sys.path.insert(0, '$lib/../../../tools/evals'); from unseen import judge
one = lambda *c: [(n, b == '1', a == '1') for n, (b, a) in zip(
    ('cause-1', 'cause-2', 'cause-3', 'neighbour-1', 'neighbour-2'), c)]
assert not judge(one('01', '01', '00', '11', '11')) and not judge(one('01', '11', '00', '00', '11'))
assert judge(one('01', '00', '00', '11', '11')) and judge(one('11', '11', '00', '11', '11'))
assert judge(one('01', '01', '01', '10', '11'))
assert 'cause-1' in judge(one('10', '01', '11', '11', '11'), True)
assert 'cause-2' in judge(one('01', '10', '01', '11', '11'))
assert not judge(one('00', '11', '00', '11', '11'), True) and judge(one('10', '11', '00', '11', '11'), True)"
  holds "a case shown on the base alone is what the change broke, one shown on neither is replaced" \
    python3 -c "
import contextlib, io, json, pathlib, sys; sys.path.insert(0, '$lib/../../../tools/evals')
import unseen
case = lambda name: {'id': name, 'say': 's', 'expect': {'must': 'm'}}
kept, issue = pathlib.Path('set.json'), pathlib.Path('issue.md')
issue.write_text('i'); ran = []
def run(on_head, on_base):
    kept.write_text(json.dumps([case('cause-1'), case('cause-2'), case('neighbour-1')]))
    del ran[:]
    def right_on(side, cases, records):
        ran.append((side, [c['id'] for c in cases]))
        return {c['id']: (on_head if side == 'HEAD' else on_base)(c) for c in cases}
    unseen.right_on = right_on
    with contextlib.redirect_stdout(io.StringIO()):
        return unseen.shown_on(kept, issue, 'base')
unseen.fit_cases = lambda issue, base, need, beside: {k: [dict(say='new', after='', there=[], must='m', **{'in': 'project'})] * n for k, n in need.items()}
lost = lambda c: None if c['id'] == 'neighbour-1' else True
_, new, old = run(lost, lambda c: True)
assert new == {'cause-1': True, 'cause-2': True, 'neighbour-1': False} and old == {'neighbour-1': True}
assert ran == [('HEAD', ['cause-1', 'cause-2', 'neighbour-1']), ('base', ['neighbour-1'])]
cases, new, old = run(lambda c: True if c['say'] == 'new' else lost(c), lost)
assert new['neighbour-1'] is True and old == {} and ran[-1] == ('HEAD', ['neighbour-1'])
assert [c['say'] for c in json.loads(kept.read_text())] == ['s', 's', 'new'] and len(cases) == 3"
  holds "a trial that ran out of turns is tried once more with twice as many" python3 -c "
import sys; sys.path.insert(0, '$lib/../../../tools/evals'); import evals
turns = []
evals.one_trial = lambda case, *rest: (turns.append(case['turns']), ('right' if case['turns'] > 15 else 'ended early', 5))[1]
assert evals.trial({'turns': 15}) == ('right', 10) and turns == [15, 30]"
  SET="" guarded "$change"
  check "but not without the private repository" 2 "standards.issues" $? guard.log
  echo '{"type":"system","subtype":"compact_boundary"}' >>session.jsonl; guarded "$change"
  check "a compaction that dropped the skill asks for it again" 2 "has not been started" $? guard.log
  echo '{"type":"attachment","attachment":{"type":"invoked_skills","skills":[{"name":'\
'"self-improve"}]}}' >>session.jsonl; guarded "$change"
  holds "and one that kept it does not" [ $? -eq 0 ]
fi

# suite: finish
[ "$FAILURES" -eq 0 ] || { echo "$FAILURES case(s) failed"; exit 1; }
