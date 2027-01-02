#!/usr/bin/env bash
#
# e2e-gate.sh — the end-to-end tests: the app driven the way its user drives it,
# on every platform the tree ships.
#
# Runs FROM THE SUBMODULE and, like land.sh, is NOT overridable: the project
# says how its end-to-end tests run (.review/e2e.sh), never whether they count.
#
# Usage, from the project root:
#   e2e-gate.sh run <run-dir> [task-id]   runs .review/e2e.sh once per platform
#                                         and writes <run-dir>/e2e.json
#                                         A task whose newest tests passed and whose work has
#                                         changed since in documents alone (tested_fingerprint,
#                                         common.sh) runs none: that pass is kept, as `kept`
#                                         of the record says — unless the harness is another,
#                                         a case names a test it had not, or /qa failed a case
#                                         since. E2E_AGAIN=true runs them.
#   e2e-gate.sh unreached <run-dir> [task-id]
#                                         runs nothing and writes <run-dir>/e2e.json for
#                                         a change that reaches none of E2E_PATHS of
#                                         land.conf; autotests.sh decides that
#                                         (change_reaches_app, common.sh)
#   e2e-gate.sh area <run-dir> <task-id> <from>
#                                         runs the tests of the work's area alone: those of
#                                         chosen and of the cases E2E_AFFECTS names; its
#                                         record is <run-dir>/e2e.json
#   e2e-gate.sh chosen <run-dir> <task-id> <from>
#                                         before the whole set: runs the tests the work since
#                                         <from> changed and those that failed last, where
#                                         .review/e2e.sh can run chosen tests (E2E_TESTS);
#                                         red, its record is <run-dir>/e2e.json
#   e2e-gate.sh before <run-dir> <task-id> <test-file>...
#                                         runs the tests of now on the version /qa
#                                         failed and writes <run-dir>/e2e-before.json
#   e2e-gate.sh check                     reads the newest e2e.json, runs nothing:
#                                         of a run or of a repeat of its tests alone
#                                         (<run>/e2e-again/<n>, autotests.sh)
#
# What counts is the JUnit XML .review/e2e.sh leaves, never its exit code: a test
# command with nothing to run exits 0. A platform has a harness when a test ran
# on it and a case of qa/test-cases.md names a test that ran (any test, while
# the file has no case yet). The one exit code that is read is 75: the harness
# says that its device or a tool was not there. The platform then runs once
# more, after E2E_REPEAT_PAUSE seconds (15; the environment only), and a second
# 75 is the environment's: its reports are not read, since nothing is known of
# the code.
#
# A targeted iOS worker must stay in the harness group or retain fd 9. Before
# leaving both, the worker itself runs "$E2E_REGISTER_WORKER" register-worker
# with fd 9 inherited, waits for success, then detaches without changing PID.
# Otherwise the gate cannot distinguish its departure from completion.
#
# Android and iOS are held while their harness runs: one run of the tests on a
# platform at a time, in every copy of every project of the user on this machine
# (E2E_LOCK, E2E_WAIT and E2E_TIMEOUT of land.conf; common.sh, "The hold on a
# platform"). A run waits while another holds the platform, and a run that was
# killed frees it by itself.
#
# Exit codes, run:
#   0  pass — no test failed, and every test a case names passed on every
#      platform that runs it
#   2  red — a test failed, e2e.sh failed, or a named test did not pass or run
#   75 the environment — the harness said so with exit 75, twice, another run
#      held the platform past E2E_WAIT, no hold on it could be made, or it did not
#      end in E2E_TIMEOUT and left no failed test; nothing is known of the code
#   1  no working harness, no test that ran, or a pipeline error
# Exit codes, chosen: 2 a chosen test failed; 0 none did, none is to run, or they could not
# run; 1 a pipeline error.
# Exit codes, unreached: 0 the record is written; 1 it is not, or land.conf names no E2E_PATHS.
# Exit codes, check:
#   0  the newest e2e.json had a harness on every platform the tree ships now,
#      and its tests ran; or its change reached none of E2E_PATHS
#   2  it did not, or the check itself could not run, with the reason on
#      stderr — a PreToolUse hook blocks on 2 and lets any other code through
#
# Requires: jq >= 1.6, git, awk

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

MODE="${1:-}"
RUN_DIR="${2:-}"
TASK_ID="${3:-}"

# check refuses with 2, the one code on which a PreToolUse hook blocks. The last
# line says where the hook lives: no settings file of the project holds it.
hold_back() {
  printf '%s\n' "$@" >&2
  echo "   This is the hook of the /qa skill (CodingStandards/.agents/skills/qa/SKILL.md):" >&2
  echo "   /qa checks the app by hand only after autotests.sh has run its end-to-end tests." >&2
  exit 2
}

case "$MODE" in
  run | unreached | chosen | area | before)
         [ -n "$RUN_DIR" ] || { echo "usage: e2e-gate.sh $MODE <run-dir> [task-id]" >&2; exit 1; }
         mkdir -p "$RUN_DIR" || exit 1
         # Resolved before the cd below, as land.sh resolves its own arguments.
         RUN_DIR="$(abspath "$RUN_DIR")" || exit 1 ;;
  check) ;;
  *)     echo "usage: e2e-gate.sh run|unreached <run-dir> [task-id] | "\
"e2e-gate.sh chosen|area <run-dir> <task-id> <from> | e2e-gate.sh check" \
           "| e2e-gate.sh before <run-dir> <task-id> <test-file>..." >&2
         exit 1 ;;
esac

PROJECT_ROOT="$(git rev-parse --show-toplevel)" || {
  [ "$MODE" != check ] || hold_back "NO E2E HARNESS — $(pwd) is not inside a git repository, "\
"so no end-to-end run can be found."
  exit 1
}
cd "$PROJECT_ROOT" || exit 1

REVIEW_DIR=".review"
HARNESS="$REVIEW_DIR/e2e.sh"

as_json_array() { jq -R . | jq -sc 'map(select(length > 0)) | unique'; }

# ---------------------------------------------------------------------------
# before — a /qa failure whose fix and test came in one change: the tests of now,
# run on the version /qa failed, show that the test catches the defect. That version
# is the head of the newest qa.json of the task with failures, and it counts only
# where it is the work /qa checked: nothing uncommitted beside it. It goes into a
# throwaway repository in a temporary folder; the named test files, the harness and
# qa/test-cases.md of now are put into it, and `run` runs there. Its e2e.json, with
# the version and the cases that record failed, becomes <run-dir>/e2e-before.json,
# which land.sh and publish.sh read as the red side of those cases
# (qa_failures_proven). Nothing of the project's tree, index or history changes, and
# nothing is published.
# Exit: 0 a marked test of each case failed there; 2 one did not: its test does not catch
# the defect, and a later /qa that passes the case proves the fix (qa_failures_proven);
# 75 the environment; 1 anything else.
# ---------------------------------------------------------------------------

if [ "$MODE" = before ]; then
  shift 3 2>/dev/null || set --
  [ -n "$TASK_ID" ] && [ $# -gt 0 ] || {
    echo "usage: e2e-gate.sh before <run-dir> <task-id> <test-file>..." >&2
    exit 1
  }
  for file in "$@"; do
    case "$file" in
      /* | ../* | */../* | *.. ) echo "a test file is named from the project root: $file" >&2
                                exit 1 ;;
    esac
  done
  # Each failed case under the number it has now (qa_records_renumbered).
  FAILED="$(for record in "$REVIEW_DIR"/runs/*/qa.json; do
      [ -f "$record" ] || continue
      jq -c --arg id "$TASK_ID" --arg run "${record%/qa.json}" \
        'select(.task == $id and (.failures // []) != [])
        | {time: (.time // 0), head: (.head // ""), work: (.work // ""), run: $run,
           failures: [.failures[] | {case}]}' "$record" 2>/dev/null
    done | jq -sc .)"
  FAILED="$(qa_records_renumbered "$FAILED")" || {
    echo "could not read the cases of qa/test-cases.md, to find each failed case" >&2
    exit 1
  }
  FAILED="$(printf '%s' "$FAILED" | jq -c 'map(del(.run, .renumbered)
      | .cases = [.failures[].case] | del(.failures)) | sort_by(.time) | last // empty')"
  REF="$(printf '%s' "$FAILED" | jq -r '.head // empty' 2>/dev/null)"
  [ -n "$REF" ] && REF="$(git rev-parse --verify --quiet "$REF^{commit}")" || {
    echo "no qa.json of $TASK_ID with a failure names a commit as the version /qa checked" \
      "(head, which pr-post.sh work prints)" >&2
    exit 1
  }
  WORK_CHECKED="$(printf '%s' "$FAILED" | jq -r '.work')"
  [ -z "$WORK_CHECKED" ] || [ "$(commit_fingerprint "$REF")" = "$WORK_CHECKED" ] || {
    echo "/qa checked work that was not committed beside $REF: that version cannot be built" \
      "again, and its failure is seen red only in a run of the task" >&2
    exit 1
  }
  # A named file that is not there now was a test file of that version, taken out since.
  for file in "$@"; do
    [ -f "$file" ] || git cat-file -e "$REF:${file#./}" 2>/dev/null \
      || { echo "no such test file, now or in $REF: $file" >&2; exit 1; }
  done
  rm -rf "$RUN_DIR/before" "$RUN_DIR/e2e-before.json" || exit 1
  COPY="$(mktemp -d)" || exit 1
  trap 'CODE=$?; rm -rf "$COPY"; say_next_step "$CODE"' EXIT
  "$LIB_DIR/export-version.sh" "$REF" "$COPY/tree" >/dev/null || exit 1
  for file in "$@"; do
    [ -e "$file" ] || [ -L "$file" ] || rm -f "$COPY/tree/$file" || exit 1
  done
  for file in "$@" "$HARNESS" "$REVIEW_DIR"/e2e-* qa/test-cases.md "$REVIEW_DIR/land.conf"; do
    [ -e "$file" ] || [ -L "$file" ] || continue
    mkdir -p "$COPY/tree/$(dirname "$file")" && cp -P -p "$file" "$COPY/tree/$file" || exit 1
  done
  ( cd "$COPY/tree" && git init -q && git add -A \
      && git -c user.name=loop -c user.email=loop@localhost -c commit.gpgsign=false \
             -c core.hooksPath=/dev/null commit -q --no-verify -m before ) >/dev/null 2>&1 || {
    echo "could not make $REF a repository of its own" >&2
    exit 1
  }
  echo "── e2e before the fix: $REF, with $*" >&2
  ( cd "$COPY/tree" && "$LIB_DIR/e2e-gate.sh" run "$RUN_DIR/before" "$TASK_ID" ) >&2
  status=$?
  case "$status" in 0 | 2) ;; *) exit "$status" ;; esac
  jq --arg ref "$REF" --argjson cases "$(printf '%s' "$FAILED" | jq -c '.cases')" \
    '.qa_failures = $cases | .before = {ref: $ref, cases: $cases, tests: $ARGS.positional}' \
    "$RUN_DIR/before/e2e.json" --args "$@" >"$RUN_DIR/e2e-before.json" || exit 1
  # Each case that record failed and that has a marked test: red where one failed there.
  UNCAUGHT="$(case_marks | jq -Rrn --slurpfile record "$RUN_DIR/e2e-before.json" "$JQ_HIT"'
    [inputs | split("\t") | select(.[1] != "") | {case: .[0], test: .[1]}] as $marks
    | [$record[0].results[]?.failed[]?] as $failed
    | [$record[0].before.cases[] as $case
       | [$marks[] | select(.case == $case) | .test] as $tests
       | select($tests != [])
       | select([$failed[] as $row | $tests[] as $test | select($row | hit($test))] == [])
       | $case]
    | join(", ")')" || exit 1
  if [ -n "$UNCAUGHT" ]; then
    echo "BEFORE THE FIX NOT RED — no marked test of $UNCAUGHT failed on $REF: the test does" \
      "not catch the defect /qa found; a later /qa that passes the case proves the fix"
    exit 2
  fi
  echo "── e2e before the fix: red on $REF — the tests catch what /qa found"
  exit 0
fi

# ---------------------------------------------------------------------------
# chosen — before the whole set. A test is of the work when the last two parts of its id, the
# class and the name, hold the name of a file the work changed. The ids are those of the
# newest run of the tests on the platform, whatever its task, and those the cases name.
# E2E_TESTS gives them to .review/e2e.sh, one a line; a harness that names that word in
# comments alone runs all its tests whatever it is given, and there nothing is run
# first. The run goes into <run-dir>/chosen, which nothing reads as a pass: only a red
# one is copied to the run's e2e.json, since it ends the run. Red is a test that was asked
# for and failed, on any platform: a failure under another name — a test runner says so of a
# test that is not there any more — is none, and the whole set runs.
# ---------------------------------------------------------------------------

# choose_tests <dir> <from> <affects>: the tests of a work, one file tests.<platform> for each
# platform that has some: those the work since <from> changed, those that failed last, and
# those of the cases <affects> names, a JSON array.
choose_tests() {
  local CHOSEN_DIR="$1" FROM="$2" AFFECTS="$3" CHANGED MARKED
  rm -rf "$CHOSEN_DIR" && mkdir -p "$CHOSEN_DIR" || return 1
  # A file that is gone, under its old name too, has no tests to run.
  CHANGED="$({ changed_names --diff-filter=d "$FROM" -- . ':(exclude).review'
      new_names . ':(exclude).review'
    } | sed 's|.*/||; s|\..*||' | sort -u | as_json_array)" || return 1
  MARKED="$(case_marks | marks_json)" || return 1
  for record in "$REVIEW_DIR"/runs/*/e2e.json "$REVIEW_DIR"/runs/*/e2e-again/*/e2e.json \
      "$REVIEW_DIR"/runs/*/chosen/e2e.json "$REVIEW_DIR"/runs/*/area/e2e.json \
      "$(shared_records)/whole-set.json"; do
    [ -f "$record" ] || continue
    jq -c 'select((.results // {}) != {}) | {time, task, chosen, status, results: (.results
      | map_values({outcome, failed, all: (.passed + .failed + .skipped)}))}' \
      "$record" 2>/dev/null
  done | jq -sc --arg task "$TASK_ID" --argjson changed "$CHANGED" --argjson marks "$MARKED" \
    --argjson affects "$AFFECTS" \
    --argjson platforms "$(platforms | as_json_array)" "$JQ_HIT$JQ_PLAIN"'
    sort_by(.time) as $records
    | $platforms[] as $platform
    | [$records[] | select((.results[$platform].all // []) != []
                           and .results[$platform].outcome != "environment")] as $ran
    | [$ran[] | select(.chosen != true)] as $whole
    # The newest whole set may have stopped early: the newest that passed had them all.
    | [($whole | last, (map(select(.status == "pass")) | last) | values
        | .results[$platform].all[]) | plain] as $known
    | ([$records[] | select(.chosen != true) | .results[].all[] | plain] | unique) as $ever
    | [$marks[].test | plain | select(. as $mark | any($ever[]; hit($mark)) | not)]
      as $new
    | ([($known + $new)[] | select((split(".") | .[-2:]) as $parts
                                   | any($changed[]; . as $name | $parts | index($name)))]
       + [$marks[] | select(.case as $case | any($affects[]; . == $case)) | .test | plain
          | . as $mark | ($known + $new)[] | select(hit($mark))]
       + ([$ran[] | select(.task == $task)] | last // {}
          | [.results[$platform].failed[]? | plain]
          | map(select(. as $id | any(($known + $new)[]; . as $there | $id | hit($there)))))
       | unique)
    | select(length > 0)
    | "tests.\($platform)\t\(join("\t"))",
      (map(select(. as $test | any($known[]; . == $test))) | select(length > 0)
       | "owed.\($platform)\t\(join("\t"))")' -r \
    | while IFS=$'\t' read -r list tests; do
        printf '%s\n' "$tests" | tr '\t' '\n' >"$CHOSEN_DIR/$list" || return 1
      done || return 1
}
# Whether each test asked for passed: on every platform that has run it before ($owed), and a new
# one, which is asked of all since nobody knows yet whose it is, on one of them at least.
JQ_AREA_PASSED='
  def area_passed($area; $owed): (.results // {} | map_values([.passed[]? | plain])) as $passed
    | all($area[]; . as $test | any($passed[][]; hit($test)))
      and all($owed[]; . as {$platform, $test} | any($passed[$platform][]?; hit($test)));
'
# run_chosen <mode>: runs the tests of <run-dir>/<mode>. `status` is the exit code of the run,
# FAILED the tests asked for that failed; where there are some, the record of the run is red.
run_chosen() {
  local CHOSEN_DIR="$RUN_DIR/$1" platform
  E2E_CHOSEN=true E2E_AGAIN=true "$LIB_DIR/e2e-gate.sh" run "$CHOSEN_DIR" "$TASK_ID" \
    >"$CHOSEN_DIR/gate.log" 2>&1 &
  CHOSEN_PID=$!
  trap 'kill -TERM "$CHOSEN_PID" 2>/dev/null; wait "$CHOSEN_PID"; exit 143' TERM
  trap 'kill -TERM "$CHOSEN_PID" 2>/dev/null; wait "$CHOSEN_PID"; exit 130' INT
  wait "$CHOSEN_PID"
  status=$?
  trap - TERM INT
  [ -f "$CHOSEN_DIR/e2e.json" ] || { cat "$CHOSEN_DIR/gate.log" >&2; exit 1; }
  FAILED="$(for platform in $(platforms); do
      [ -f "$CHOSEN_DIR/tests.$platform" ] || continue
      jq -Rc --arg platform "$platform" --slurpfile record "$CHOSEN_DIR/e2e.json" -n \
        "$JQ_HIT$JQ_PLAIN"'[inputs] as $asked | $record[0].results[$platform].failed[]?
          | select(plain as $id | any($asked[]; . as $test | $id | hit($test)))
          | "\($platform): failed: \(.)"' \
        "$CHOSEN_DIR/tests.$platform" || exit 1
    done | jq -sc .)" || exit 1
  if [ "$FAILED" != '[]' ]; then
    jq --argjson failed "$FAILED" '.status = "red" | .reasons = $failed
      | .results |= with_entries(.key as $platform | .value.outcome =
          (if any($failed[]; startswith($platform + ": ")) then "red" else "chosen" end))' \
      "$CHOSEN_DIR/e2e.json" >"$RUN_DIR/e2e.json" || exit 1
  fi
}
if [ "$MODE" = chosen ] || [ "$MODE" = area ]; then
  FROM="${4:-}"
  [ -n "$TASK_ID" ] && [ -n "$FROM" ] || {
    echo "usage: e2e-gate.sh $MODE <run-dir> <task-id> <from>" >&2
    exit 1
  }
fi
if [ "$MODE" = chosen ]; then
  harness_takes_tests || exit 0
  choose_tests "$RUN_DIR/chosen" "$FROM" '[]' || exit 1
  ls "$RUN_DIR"/chosen/tests.* >/dev/null 2>&1 || exit 0
  echo "── e2e first: $(cat "$RUN_DIR"/chosen/tests.* | sort -u | grep -c .) "\
"test(s) the work changed or that failed last"
  run_chosen chosen
  if [ "$FAILED" != '[]' ]; then
    echo "E2E RED — the work goes back. Failing among the chosen tests:"
    jq -r '.reasons[] | "   \(.)"' "$RUN_DIR/e2e.json"
    exit 2
  fi
  if [ "$status" -eq 0 ]; then
    echo "── e2e first: pass"
  else
    echo "── e2e first: the chosen tests did not run; the whole set does"
    jq -r '.reasons[] | "   \(.)"' "$RUN_DIR/chosen/e2e.json"
  fi
  exit 0
fi

# ---------------------------------------------------------------------------
# check — for the hook of /qa: no driving of the app by hand where the
# end-to-end tests never ran. Only files are read; no device is touched.
# ---------------------------------------------------------------------------

if [ "$MODE" = check ]; then
  # The newest by the time recorded inside, not by folder name: run folders are
  # named by the local clock and the process id, and neither sorts by time. A repeat of a
  # run's tests alone is in a folder of its own beside the run's files.
  NEWEST="$(for record in "$REVIEW_DIR"/runs/*/e2e.json \
      "$REVIEW_DIR"/runs/*/e2e-again/*/e2e.json; do
      [ -f "$record" ] || continue
      jq -c --arg file "$record" '{time, status, platforms, reasons, file: $file}' "$record" \
        2>/dev/null
    done | jq -sc 'sort_by(.time) | last // empty')"
  [ -n "$NEWEST" ] || hold_back \
    "NO E2E HARNESS — no end-to-end run is recorded in $REVIEW_DIR/runs/*/e2e.json." \
    "   autotests.sh runs the end-to-end tests after the gates; the app is checked by hand" \
    "   only where they ran. The harness is a task of its own and comes first."
  RECORD="$(printf '%s' "$NEWEST" | jq -r '.file')"
  case "$(printf '%s' "$NEWEST" | jq -r '.status')" in
    unreached) exit 0 ;;
    no-harness)
      hold_back "NO E2E HARNESS — the newest end-to-end run, $RECORD, found no working harness:" \
        "$(printf '%s' "$NEWEST" | jq -r '.reasons[]? | "   \(.)"')" \
        "   The harness is a task of its own and comes first." ;;
    environment | no-test)
      hold_back "E2E DID NOT RUN — the newest end-to-end run, $RECORD, could not run its tests:" \
        "$(printf '%s' "$NEWEST" | jq -r '.reasons[]? | "   \(.)"')" \
        "   Mend what stopped them, then run autotests.sh again: it repeats only the tests." ;;
  esac
  MISSING="$(platforms | as_json_array | jq -r --argjson newest "$NEWEST" \
    '. - ($newest.platforms // []) | join(" ")')"
  [ -z "$MISSING" ] || \
    hold_back "NO E2E HARNESS — the newest end-to-end run, $RECORD, never ran on: $MISSING"
  exit 0
fi

# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

REPEAT_PAUSE="${E2E_REPEAT_PAUSE:-15}"
case "$REPEAT_PAUSE" in
  ''|*[!0-9]*) echo "E2E_REPEAT_PAUSE must be a whole number of seconds, not '$REPEAT_PAUSE'" >&2
               exit 1 ;;
esac

# The hold on a platform (common.sh). With E2E_LOCK=platform the run holds android and ios
# while their harness runs, so that no other run of the loop, in any copy of any project
# of the user on this machine, uses their devices meanwhile; off, where each copy has
# devices of its own. E2E_WAIT is how long a busy platform is waited for, E2E_TIMEOUT how
# long one platform's tests may take before they are stopped (0, no limit). HOLD_LEASE and
# HOLD_RENEW, the lease and how often a living run renews it, are of the environment, for
# selftest.sh alone.
CONF="$REVIEW_DIR/land.conf"
E2E_LOCK="$(hold_lock_setting "$CONF")" || exit 1
E2E_WAIT="$(hold_seconds "$CONF" E2E_WAIT 1800)" || exit 1
E2E_TIMEOUT="$(hold_seconds "$CONF" E2E_TIMEOUT 0)" || exit 1
HOLD_LEASE="${HOLD_LEASE:-120}"
HOLD_RENEW="${HOLD_RENEW:-30}"
for setting in "HOLD_LEASE=$HOLD_LEASE" "HOLD_RENEW=$HOLD_RENEW"; do
  case "${setting#*=}" in
    ''|*[!0-9]*|0|??????????*)
      echo "${setting%%=*} must be a whole number of seconds from 1, not '${setting#*=}'" >&2
      exit 1 ;;
  esac
done
HOLD_PLACE="$(device_lock_dir "$CONF")"
HOLDER="${RUN_DIR#"$PROJECT_ROOT"/}"
RUN_TICKET=""
HELD=""
PENDING_RELEASES=""
RELEASES_REPORTED=false
RENEWER=""
HARNESS_PID=""

IOS_RUN=""
IOS_UDID=""
unset E2E_IOS_UDID REVIEW_RUN_LEASE E2E_REGISTER_WORKER E2E_ATTEMPT
take_target() {
  local model="$1" runtime="$2" code target
  if [ -z "$model$runtime" ]; then
    target="$(python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" iphone-target)" || return 75
    read -r model runtime <<<"$target" || return 75
  fi
  mkdir -p "$HOLD_PLACE" || return 1
  IOS_RUN="$(mktemp "$HOLD_PLACE/ios.run.XXXXXXXX")" || return 1
  # A fresh open can relock the marker after a crash. Only inherited descriptors
  # share this position. Write the UDID through a separate open, never through fd 9.
  exec 9<"$IOS_RUN" || return 1
  python3 -c 'import fcntl, os, secrets
fcntl.flock(9, fcntl.LOCK_EX)
os.lseek(9, secrets.randbits(61) + 1, os.SEEK_SET)' || return 1
  REVIEW_GATE_PID="$$" REVIEW_RUN_LEASE="${IOS_RUN##*/}" \
    "$LIB_DIR/device.sh" take ios --simulator "$model" "$runtime" >"$IOS_RUN"
  code=$?
  if [ "$code" = 75 ]; then
    # Nothing was reserved. Do not block on the same busy scheduler on the way out.
    exec 9>&-
    rm -f "$IOS_RUN"
    IOS_RUN=""
  fi
  [ "$code" = 0 ] || return "$code"
  IOS_UDID="$(cat "$IOS_RUN")"
  [[ "$IOS_UDID" =~ ^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$ ]]
}

# While the gate holds a platform, a child renews the lease every HOLD_RENEW seconds, and
# only while the gate lives: a gate that is killed stops renewing, and the platform is free
# again once the lease has run out.
renew_hold() {
  local ticks=0
  while sleep 1; do
    kill -0 "$$" 2>/dev/null || exit 0
    ticks=$((ticks + 1))
    [ "$ticks" -ge "$HOLD_RENEW" ] || continue
    ticks=0
    hold_renew "$1" "$HOLD_LEASE" || exit 0
  done
}
release_platform() {
  local result attempt
  if [ -n "$IOS_RUN" ] && [ -n "${HARNESS_PID:-}" ] && kill -0 -- "-$HARNESS_PID" 2>/dev/null; then
    # The watcher must wait for the last worker after the gate exits.
    exec 9>&-
    IOS_RUN="" IOS_UDID=""
    echo "ios: waiting for harness cleanup" >&2
  fi
  if [ -n "$IOS_RUN" ]; then
    # First prove ownership. Close our copy before checking for surviving tests.
    local action=release
    for attempt in first retry; do
      REVIEW_RUN_LEASE="${IOS_RUN##*/}" python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" "$action"
      result=$?
      if [ "$result" = 76 ] && [ "$action" = release ]; then
        exec 9>&-
        action=finish-run
        REVIEW_RUN_LEASE="${IOS_RUN##*/}" python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" "$action"
        result=$?
      fi
      case $result in 0|3|75|143) break ;; esac
    done
    exec 9>&-
    # An empty registry only confirms cleanup when acquisition never succeeded.
    if [ "$result" = 3 ] && [ -z "${IOS_UDID:-}" ]; then result=0; fi
    case $result in
      0) rm -f "$IOS_RUN" ;;
      *) IOS_RUN="" IOS_UDID=""; echo "ios: release pending" >&2; return 1 ;;
    esac
    IOS_RUN="" IOS_UDID=""
  fi
  [ -z "${RUN_TICKET:-}" ] || rm -f "$RUN_TICKET"
  [ -z "$RENEWER" ] || kill "$RENEWER" 2>/dev/null
  RENEWER=""
  if [ -n "$HELD" ] && ! hold_release "$HELD"; then
    echo "$HELD: device release pending" >&2
    return 1
  fi
  HELD=""
}
record_release() {
  if ! release_platform; then
    CLEANUP="$(jq -c --arg platform "$platform" \
      '. + {($platform): ($platform + ": device release pending")}' <<<"$CLEANUP")" || exit 1
    if [ -n "$HELD" ]; then
      PENDING_RELEASES="$PENDING_RELEASES $HELD"
      HELD=""
    fi
  fi
}
# A gate that is stopped stops the harness it runs — the whole process group of it — and
# leaves a targeted device with the watcher while the harness exits.
stop_gate() {
  trap '' TERM INT
  [ -z "$HARNESS_PID" ] || kill -TERM -- "-$HARNESS_PID" 2>/dev/null

  release_platform
  exit "$1"
}
trap 'stop_gate 143' TERM
trap 'stop_gate 130' INT
finish_releases() {
  local code=$? pending
  release_platform || { [ "$code" -ne 0 ] || code=75; }
  for pending in $PENDING_RELEASES; do
    # After the report the expiry watcher owns any remaining retries.
    [ "${RELEASES_REPORTED:-false}" = false ] || break
    hold_release "$pending" || { [ "$code" -ne 0 ] || code=75; }
  done
  say_next_step "$code"
  exit "$code"
}
trap finish_releases EXIT

# One call of the harness, in a process group of its own, so that a stop of the gate, the
# taker of a hold that ran out and E2E_TIMEOUT reach every process it started. Sets
# exit_code; a harness that E2E_TIMEOUT stopped leaves the file <platform>.timed-out. The
# harness starts only once its group is recorded with the hold, and never once the gate is
# gone: a gate killed at any moment leaves no harness, or one whose group the taker stops.
# 1, the group could not be recorded, and no harness ran.
call_harness() {
  local platform="$1" directory="$2" watcher=""
  local go="$RUN_DIR/e2e/$platform.go"
  rm -f "$RUN_DIR/e2e/$platform.timed-out" "$go"
  set -m
  (
    set +m
    until [ -e "$go" ]; do
      kill -0 "$$" 2>/dev/null || exit 1
      sleep 0.1
    done
    if [ "$E2E_CHOSEN" = true ]; then
      E2E_TESTS="$(cat "$RUN_DIR/tests.$platform")" || exit 1
      export E2E_TESTS
    fi
    if [ "$platform" = ios ] && [ -n "$IOS_UDID" ]; then
      python3 -B "$LIB_DIR/simulators.py" "$HOLD_PLACE" verify-run "$IOS_UDID" "${IOS_RUN##*/}" || exit 75
      export E2E_IOS_UDID="$IOS_UDID"
    fi
    if [ -n "$IOS_RUN" ]; then
      # The coordinator retains the lease. Workers inherit only the attempt lock
      # on the same descriptor, so retries and cleanup see the same survivors.
      export E2E_REGISTER_WORKER="$LIB_DIR/device.sh" E2E_ATTEMPT="${IOS_RUN##*/}.group"
      exec 8<"$IOS_RUN.group" || exit 75
      python3 -c 'import fcntl, os
fcntl.flock(8, fcntl.LOCK_EX | fcntl.LOCK_NB)
os.lseek(8, os.lseek(9, 0, os.SEEK_CUR), os.SEEK_SET)' || exit 75
      exec 9<&8 8<&- || exit 75
    fi
    exec "$HARNESS" "$platform" "$directory"
  ) </dev/null >"$RUN_DIR/e2e/$platform.log" 2>&1 &
  HARNESS_PID=$!
  set +m
  if [ -n "$HELD" ] && ! hold_group "$HELD" "$HARNESS_PID"; then
    kill -TERM -- "-$HARNESS_PID" 2>/dev/null
    wait "$HARNESS_PID" 2>/dev/null
    HARNESS_PID=""
    exit_code=1
    return 1
  fi
  if [ -n "$IOS_RUN" ]; then
    # Publish the group before the harness is allowed to start.
    if ! printf '{"group":%s,"attempt":true}\n' "$HARNESS_PID" >"$IOS_RUN.group.tmp" ||
       ! mv "$IOS_RUN.group.tmp" "$IOS_RUN.group"; then
      kill -TERM -- "-$HARNESS_PID" 2>/dev/null
      wait "$HARNESS_PID" 2>/dev/null
      HARNESS_PID=""
      return 1
    fi
  fi
  : >"$go"
  if [ "$E2E_TIMEOUT" -gt 0 ]; then
    (
      elapsed=0
      while [ "$elapsed" -lt "$E2E_TIMEOUT" ]; do
        sleep 1
        elapsed=$((elapsed + 1))
        kill -0 "$HARNESS_PID" 2>/dev/null || exit 0
      done
      : >"$RUN_DIR/e2e/$platform.timed-out"
      kill -TERM -- "-$HARNESS_PID" 2>/dev/null
    ) </dev/null >/dev/null 2>&1 &
    watcher=$!
  fi
  wait "$HARNESS_PID" 2>/dev/null
  exit_code=$?
  rm -f "$go"
  [ -z "$watcher" ] || { kill "$watcher" 2>/dev/null; wait "$watcher" 2>/dev/null; }
  if [ -n "${IOS_RUN:-}" ] && kill -0 -- "-$HARNESS_PID" 2>/dev/null; then
    release_platform
    HARNESS_PID=""
    exit_code=75
    return 1
  fi
  HARNESS_PID=""
  return 0
}
EXTENT="${E2E_EXTENT:-null}"
START="$(date +%s)"
FINGERPRINT="$(tree_fingerprint)"
# The loop's own files are outside the fingerprint, and qa/test-cases.md is one of
# them: the run is checked against the marks as they were when it began, and the
# whole tree is compared after it, so a harness that rewrites the cases is seen.
WHOLE_TREE="$(tree_fingerprint --whole)"
MARKS="$(case_marks)"
# The words of each case as they are when the run begins, as a digest: a test seen failing
# is seen failing against these words, and land.sh compares them with the words at landing.
CASE_DIGESTS="$(case_digests)" || exit 1
PLATFORMS="$(platforms)"
# E2E_CHOSEN: a run of chosen tests alone (chosen, above), on the platforms that have one.
E2E_CHOSEN="${E2E_CHOSEN:-false}"
[ "$E2E_CHOSEN" = false ] || PLATFORMS="$(for platform in $PLATFORMS; do
    [ ! -f "$RUN_DIR/tests.$platform" ] || printf '%s\n' "$platform"
  done)"
unset E2E_TESTS
# Recorded before the run: a harness that rewrites itself while it runs would
# otherwise leave another one behind as the one that ran.
HARNESS_BEFORE="$(harness_blobs)"

# The failures /qa has recorded for this task so far. A test that fails in this
# run is seen red AFTER /qa reported its case; land.sh asks for exactly that, and
# these lists keep the record when a qa.json is rewritten or its folder removed.
QA_KNOWN="$(for record in "$REVIEW_DIR"/runs/*/qa.json; do
    [ -f "$record" ] || continue
    jq -c --arg id "$TASK_ID" 'select(.task == $id) | [.failures[]?.case?]' "$record" 2>/dev/null
  done | jq -sc 'add // [] | map(select(type == "string" and test("^'"$CASE_ID_RE"'$"))) | unique')" \
  || exit 1

# A change that reaches none of E2E_PATHS: no test runs, and the record says so, bound to the tree,
# the harness and the marks as a run's is,
# with the paths it was read against.
if [ "$MODE" = unreached ]; then
  PATHS="$(read_conf "$CONF" E2E_PATHS "")"
  [ -n "$PATHS" ] || {
    echo "   $CONF names no E2E_PATHS: every change reaches the app" >&2
    exit 1
  }
  MARKED="$(printf '%s\n' "$MARKS" | marks_json)" || exit 1
  jq -n --arg task "$TASK_ID" --arg fingerprint "$FINGERPRINT" --arg harness "$HARNESS_BEFORE" \
        --argjson qa "$QA_KNOWN" --argjson marks "$MARKED" --argjson words "$CASE_DIGESTS" \
        --arg paths "$PATHS" \
    '{time: now, task: (if $task == "" then null else $task end),
      fingerprint: $fingerprint, harness: $harness, platforms: [], qa_failures: $qa,
      marks: $marks, cases: $words, status: "unreached", paths: $paths, reasons: [],
      environment: [], busy: [], unmade: [], results: {}}' >"$RUN_DIR/e2e.json" || exit 1
  echo "── e2e: not run — the change reaches none of E2E_PATHS ($PATHS)"
  exit 0
fi

# The tests of the work's area (e2e_extent, common.sh): those of choose_tests, with the cases
# the task file names (E2E_AFFECTS) and those /qa failed. Where the whole set runs they are
# only listed, so that a red one says what the estimate missed (area_noted). The record of
# the area alone is a pass as the whole set's is, `chosen`, with every platform, since one may
# have no test of the area.
if [ "$E2E_CHOSEN" = false ] && [ -n "$TASK_ID" ] && [ -n "${4:-}" ] && harness_takes_tests; then
  choose_tests "$RUN_DIR/area" "$4" \
    "$(jq -nc --argjson affects "${E2E_AFFECTS:-[]}" --argjson qa "$QA_KNOWN" \
      '$affects + $qa | unique')" || exit 1
fi
AREA="$(cat "$RUN_DIR"/area/tests.* 2>/dev/null | jq -R . | jq -sc unique)"
OWED="$(for platform in $PLATFORMS; do
    [ ! -f "$RUN_DIR/area/owed.$platform" ] \
      || jq -Rc --arg platform "$platform" '{$platform, test: .}' "$RUN_DIR/area/owed.$platform"
  done | jq -sc .)"

# Only documents changed since the tests passed: the newest try of this task's tests on the
# same files (tested_fingerprint, common.sh) and the same harness, the environment's tries
# passed over, is a pass on every platform the tree ships now, checked against every mark
# there is now, with every failure of /qa known to it, and of the area each of its tests. The record is written from that one,
# bound to this tree, and no device is waited for. A newest try that is red keeps nothing.
TESTED="$(tested_fingerprint "$CONF")" || TESTED=""
if [ "$E2E_CHOSEN" = false ] && [ -n "$TESTED" ] && [ -n "$TASK_ID" ] \
   && [ "${E2E_AGAIN:-false}" != true ]; then
  MARKED="$(printf '%s\n' "$MARKS" | marks_json)" || exit 1
  PASSED="$(for record in "$REVIEW_DIR"/runs/*/e2e.json \
      "$REVIEW_DIR"/runs/*/e2e-again/*/e2e.json; do
      [ -f "$record" ] || continue
      jq -c --arg file "$record" --arg task "$TASK_ID" --arg tested "$TESTED" \
        --arg harness "$HARNESS_BEFORE" --arg mode "$MODE" \
        'select(.task == $task and .tested == $tested and .harness == $harness
                and ($mode == "area" or .chosen != true) and .status != "environment")
         | . + {file: $file}' "$record" 2>/dev/null
    done | jq -sc --argjson marks "$MARKED" --argjson qa "$QA_KNOWN" \
      --argjson platforms "$(printf '%s\n' "$PLATFORMS" | as_json_array)" \
      --argjson area "$AREA" --argjson owed "$OWED" "$JQ_HIT$JQ_PLAIN$JQ_AREA_PASSED"'
      sort_by(.time) | last // empty
       | select(.status == "pass" and ($platforms - .platforms) == []
                and (.chosen != true or area_passed($area; $owed))
                and ($marks - .marks) == [] and ($qa - .qa_failures) == [])')"
  if [ -n "$PASSED" ]; then
    printf '%s' "$PASSED" | jq --arg fingerprint "$FINGERPRINT" --argjson qa "$QA_KNOWN" \
      --argjson marks "$MARKED" --argjson words "$CASE_DIGESTS" \
      --arg paths "$(read_conf "$CONF" E2E_PATHS "")" \
      '.kept = (.kept // {record: .file, time: .time})
       | .time = now | .fingerprint = $fingerprint | .qa_failures = $qa | .marks = $marks
       | .cases = $words | .paths = $paths | del(.file)' >"$RUN_DIR/e2e.json" || exit 1
    echo "── e2e: kept — the tests passed ($(jq -r '.kept.record' "$RUN_DIR/e2e.json")), and "\
"only documents have changed since"
    exit 0
  fi
fi

if [ "$MODE" = area ]; then
  if ls "$RUN_DIR"/area/tests.* >/dev/null 2>&1; then
    echo "── e2e of the area: $(cat "$RUN_DIR"/area/tests.* | sort -u | grep -c .) test(s)"
    run_chosen area
    if [ "$FAILED" != '[]' ]; then
      echo "E2E RED. Failing in the area of this work:"
      jq -r '.reasons[] | "   \(.)"' "$RUN_DIR/e2e.json"
      exit 2
    fi
    [ "$status" -ne 0 ] || json_holds --argjson area "$AREA" --argjson owed "$OWED" \
      "$JQ_HIT$JQ_PLAIN$JQ_AREA_PASSED"'area_passed($area; $owed)' "$RUN_DIR/area/e2e.json" || status=1
    case "$status" in
      0) jq --argjson platforms "$(printf '%s\n' "$PLATFORMS" | as_json_array)" \
           --argjson extent "$EXTENT" '.platforms = $platforms | .extent = $extent' \
           "$RUN_DIR/area/e2e.json" >"$RUN_DIR/e2e.json" || exit 1
         echo "── e2e of the area: pass"
         exit 0 ;;
      75) cp "$RUN_DIR/area/e2e.json" "$RUN_DIR/e2e.json" || exit 1
          cat "$RUN_DIR/area/gate.log"
          exit 75 ;;
    esac
    # What they came to says nothing of the work: the whole set does.
    echo "── e2e of the area: not every test of it could be run apart, so the whole set runs"
    EXTENT="$(jq -c '.extent = "whole" | .why = "the area could not be run apart"' <<<"$EXTENT")"
    trap 'stop_gate 143' TERM
    trap 'stop_gate 130' INT
  else
    if jq -e '.needs_test' <<<"$EXTENT" >/dev/null; then
      halt 1 "No end-to-end test selected for changed behaviour" loop \
        "link a test of the changed behaviour to its case and retry"
    fi
    echo "── e2e of the area: no test is of this work"
    MARKED="$(printf '%s\n' "$MARKS" | marks_json)" || exit 1
    jq -n --arg task "$TASK_ID" --arg fingerprint "$FINGERPRINT" --arg harness "$HARNESS_BEFORE" \
      --argjson platforms "$(printf '%s\n' "$PLATFORMS" | as_json_array)" \
      --argjson qa "$QA_KNOWN" --argjson marks "$MARKED" --argjson words "$CASE_DIGESTS" \
      --arg tested "$TESTED" --argjson extent "$EXTENT" \
      '{time: now, task: $task, fingerprint: $fingerprint, harness: $harness,
        platforms: $platforms, qa_failures: $qa, marks: $marks, cases: $words,
        tested: (if $tested == "" then null else $tested end), chosen: true, waited: 0,
        status: "pass", extent: $extent, reasons: [], environment: [], busy: [], unmade: [],
        results: {}}' >"$RUN_DIR/e2e.json" || exit 1
    exit 0
  fi
fi

# Each platform's tests, into <run-dir>/e2e/<platform>/, emptied first and read
# as soon as its run ends: a report another platform's run wrote there is not
# this platform's. The log and the rows go next to that folder. A platform whose
# harness said twice that its device or a tool was not there, that another run
# held past E2E_WAIT or whose requester could not be verified (BUSY),
# or whose lock directory is unavailable (UNMADE), is in
# ENVIRONMENT, with the reason, and no report is read.
PRESET_REASONS="[]"
RESULTS="{}"
ENVIRONMENT="{}"
CLEANUP="{}"
BUSY="[]"
UNMADE="[]"
TIMED_OUT="{}"
WAITED=0
add_platform() { jq -c --arg platform "$platform" '. + [$platform]' <<<"$1"; }
if [ ! -x "$HARNESS" ]; then
  PRESET_REASONS="$(jq -nc --arg reason "$HARNESS is missing or not executable" '[$reason]')"
else
  for platform in $PLATFORMS; do
    directory="$RUN_DIR/e2e/$platform"
    rm -rf "$directory" && mkdir -p "$directory" || exit 1
    rm -f "$RUN_DIR/e2e/$platform.log"
    absent=""
    if [ "$E2E_LOCK" = platform ] && [ "$platform" = ios ] &&
       ios_targeted "$CONF"; then
      began=$SECONDS
      take_target "$(read_conf "$CONF" E2E_IOS_MODEL "")" "$(read_conf "$CONF" E2E_IOS_RUNTIME "")"
      held=$?
      HOLD_WAITED=$((SECONDS - began))
      WAITED=$((WAITED + HOLD_WAITED))
      if [ "$held" != 0 ]; then
        absent="ios: targeted simulator unavailable"
        BUSY="$(add_platform "$BUSY")" || exit 1
        record_release
      fi
    elif [ "$E2E_LOCK" = platform ] && [ "$platform" != app ]; then
      RUN_TICKET="$HOLD_PLACE/$platform.run-waiting.$$"
      if request_id="$(python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" request-id)" &&
         ios_ticket "$RUN_TICKET" false "$request_id"; then
        hold_take "$platform" "$HOLDER" run "$HOLD_LEASE" "$E2E_WAIT" "$RUN_TICKET"
        held=$?
        rm -f "$RUN_TICKET"
      else
        held=$? HOLD_WAITED=0
        if [ "$held" = 75 ]; then
          HOLD_SAID="$platform: $HOLD_SAID"
        elif [ ! -d "$HOLD_PLACE" ] || [ ! -w "$HOLD_PLACE" ]; then
          HOLD_SAID="$platform: the hold cannot be made at $HOLD_PLACE/$platform.lock"
        else
          HOLD_SAID="$platform: cannot register the test run"
        fi
      fi
      RUN_TICKET=""
      WAITED=$((WAITED + HOLD_WAITED))
      case $held in
        0)  HELD="$platform"
            renew_hold "$platform" </dev/null >/dev/null 2>&1 &
            RENEWER=$! ;;
        75) absent="$HOLD_SAID"; BUSY="$(add_platform "$BUSY")" || exit 1 ;;
        *)  absent="$HOLD_SAID"; UNMADE="$(add_platform "$UNMADE")" || exit 1 ;;
      esac
    fi
    exit_code=75
    if [ -z "$absent" ]; then
      group_record=""
      if [ -n "$HELD" ]; then
        group_record="$HOLD_PLACE/$HELD.lock/group"
      elif [ -n "$IOS_RUN" ]; then
        group_record="$IOS_RUN.group"
      fi
      for try in first second; do
        # A retry starts by acquiring the platform again. Keep the first log
        # and reports intact until it is safe to start the next harness.
        if [ "$try" = second ] && [ -n "$group_record" ]; then
          began=$SECONDS
          # An immediately available device needs no wait budget. Once
          # blocked, count late wake-ups as well as unsuccessful probes.
          if ! held_group_done "$group_record"; then
            ready=false
            while [ "$SECONDS" -lt "$deadline" ]; do
              sleep 1
              if held_group_done "$group_record" && [ "$SECONDS" -le "$deadline" ]; then
                ready=true
                break
              fi
            done
            WAITED=$((WAITED + SECONDS - began))
            if [ "$ready" != true ]; then
              absent="$platform: retry could not acquire the device before the deadline (exit 75)"
              BUSY="$(add_platform "$BUSY")" || exit 1
              break
            fi
          fi
          if [ -n "$HELD" ] && ! hold_is_mine "$HOLD_PLACE/$HELD.lock"; then
            absent="$platform: hold changed before retry (exit 75)"
            BUSY="$(add_platform "$BUSY")" || exit 1
            break
          fi
        fi
        rm -rf "$directory" && mkdir -p "$directory" || exit 1
        echo "── e2e $platform" >&2
        attempt_start=$SECONDS
        call_harness "$platform" "$directory" || {
          absent="$platform: the hold cannot be made at $HOLD_PLACE/$platform.lock"
          UNMADE="$(add_platform "$UNMADE")" || exit 1
          break
        }
        [ "$exit_code" -eq 75 ] && [ "$try" = first ] || break
        echo "   .review/e2e.sh says the device or a tool was not there (exit 75): "\
"$platform will retry in $REPEAT_PAUSE s" >&2
        if [ -n "$group_record" ]; then
          deadline=$((SECONDS + E2E_WAIT - HOLD_WAITED))
          if [ "$E2E_TIMEOUT" -gt 0 ] && [ $((attempt_start + E2E_TIMEOUT)) -lt "$deadline" ]; then
            deadline=$((attempt_start + E2E_TIMEOUT))
          fi
        fi
        sleep "$REPEAT_PAUSE"
      done
      record_release
      [ "$exit_code" -ne 75 ] || [ -n "$absent" ] || \
        absent="$platform: .review/e2e.sh says the device or a tool was not there (exit 75), twice"
      if [ -f "$RUN_DIR/e2e/$platform.timed-out" ]; then
        TIMED_OUT="$(jq -c --arg platform "$platform" --arg reason "$platform: .review/e2e.sh "\
"did not end in $E2E_TIMEOUT s (E2E_TIMEOUT) and was stopped" '. + {($platform): $reason}' \
          <<<"$TIMED_OUT")" || exit 1
      fi
    fi
    reports=()
    if [ -n "$absent" ]; then
      ENVIRONMENT="$(jq -c --arg platform "$platform" --arg reason "$absent" \
        '. + {($platform): $reason}' <<<"$ENVIRONMENT")" || exit 1
    else
      while IFS= read -r -d '' report; do
        reports+=("$report")
      done < <(find "$directory" -type f -iname '*.xml' -print0)
    fi
    if [ "${#reports[@]}" -gt 0 ]; then junit_rows "${reports[@]}"; fi \
      >"$RUN_DIR/e2e/$platform.rows.tsv"
    digests="$(for report in ${reports[@]+"${reports[@]}"}; do sha256_stdin <"$report"; done \
      | as_json_array)"
    RESULTS="$(jq -Rn --argjson results "$RESULTS" --arg platform "$platform" \
        --argjson exit "$exit_code" --argjson reports "$digests" '
      [inputs | split("\t") | {id: .[0], status: .[1]}] as $rows
      | $results + {($platform): ({exit: $exit, reports: $reports,
          timestamps: [$rows[] | select(.id == "#timestamp") | .status]}
          + ([ "passed", "failed", "skipped" ]
             | map({key: .,
                    value: (. as $status | [$rows[] | select(.status == $status) | .id] | unique)})
             | from_entries))}' <"$RUN_DIR/e2e/$platform.rows.tsv")" || exit 1
  done
fi

if [ "$(harness_blobs)" != "$HARNESS_BEFORE" ]; then
  echo "   the harness changed while it ran — .review/e2e.sh and the .review/e2e-* it calls" >&2
  echo "   must stay as they are: what ran is what land.sh compares with the harness at landing" >&2
  exit 1
fi

# The end-to-end tests check, they do not change: a build that writes outside
# .gitignore changes the tree the run is bound to, and every later check of
# the fingerprint would then blame something else. The loop's and the owner's
# files count here too: the tests change none of them either.
if [ "$(tree_fingerprint --whole)" != "$WHOLE_TREE" ]; then
  echo "   the e2e run modified the working tree — .review/e2e.sh must leave it as it found it;" >&2
  echo "   most likely build output that .gitignore does not cover" >&2
  exit 1
fi

# Every test a case names, with whether a skip tag of that case sits on it: such
# a test may be skipped — its task cannot land while the tag stays (land.sh) —
# but it must still be there to be skipped.
SKIP_TAGS="$(skip_tags)"
[ $? -le 1 ] || { echo "   could not search the tree for skipped end-to-end tests" >&2; exit 1; }
MARKED="$(printf '%s\n' "$MARKS" | marks_json)" || exit 1
CASE_COUNT="$(printf '%s\n' "$MARKS" | cut -f1 | grep -c .)"
NAMED="$(printf '%s\n' "$MARKS" | cut -f2 | as_json_array)"
REQUIRED="$(printf '%s\n' "$MARKS" | awk -F'\t' '$2 != ""' \
  | while IFS=$'\t' read -r case_id test_id; do
    tagged=false
    skip_tag_on "$SKIP_TAGS" "$case_id" "$test_id" && tagged=true
    jq -nc --arg case "$case_id" --arg test "$test_id" --argjson tagged "$tagged" \
      '{case: $case, test: $test, tagged: $tagged}'
  done | jq -sc .)" || exit 1
# Chosen tests answer for themselves alone: a test a case names may be none of them.
[ "$E2E_CHOSEN" = false ] || { CASE_COUNT=0; NAMED='[]'; REQUIRED='[]'; }

# Resolve deferred platform releases before writing the final test result.
unresolved=""
for pending in $PENDING_RELEASES; do
  if hold_release "$pending"; then
    CLEANUP="$(jq -c --arg platform "$pending" 'del(.[$platform])' <<<"$CLEANUP")" || exit 1
  else
    unresolved="$unresolved $pending"
  fi
done
PENDING_RELEASES="$unresolved"

# A named test is matched on each platform by itself: a platform that runs it
# must pass it, and a platform that runs other tests of the class it ran in
# elsewhere — the same class, package and all, as a shared test is — must run
# it too. A parameterized row (shows42(int)[1]) counts for its method. A report
# whose testsuite says it ran more than a day before this run — a day, since
# time zones differ — is an old one copied over.
jq -n --arg task "$TASK_ID" --arg fingerprint "$FINGERPRINT" --arg harness "$HARNESS_BEFORE" \
      --argjson start "$START" --argjson qa "$QA_KNOWN" --argjson cases "$CASE_COUNT" \
      --argjson platforms "$(printf '%s\n' "$PLATFORMS" | as_json_array)" \
      --argjson results "$RESULTS" --argjson named "$NAMED" --argjson required "$REQUIRED" \
      --argjson marks "$MARKED" --argjson words "$CASE_DIGESTS" \
      --argjson cleanup "$CLEANUP" --argjson preset "$PRESET_REASONS" --argjson unrun "$ENVIRONMENT" --argjson busy "$BUSY" \
      --argjson unmade "$UNMADE" --argjson stopped "$TIMED_OUT" --arg tested "$TESTED" \
      --argjson extent "$EXTENT" \
      --argjson chosen "$E2E_CHOSEN" --argjson waited "$WAITED" "$JQ_HIT"'
  def class: base | if test("\\.") then sub("\\.[^.]*$"; "") else null end;
  def rows: .passed + .failed + .skipped;
  def ran: .passed + .failed;
  def stamp: .[0:19] | try (strptime("%Y-%m-%dT%H:%M:%S") | mktime) catch null;
  def once: reduce .[] as $item ([]; if any(.[]; . == $item) then . else . + [$item] end);
  def prefixed($platform): startswith($platform + ": ");
  # A platform of the environment says nothing of the code: only the others are read. One
  # that E2E_TIMEOUT stopped is read from what it left: red where a test failed, otherwise
  # its tests could not be finished, as on a platform of the environment.
  (($unrun | keys_unsorted)
   + [$stopped | keys_unsorted[] | select(($results[.].failed | length) == 0)]) as $absent
  | [$results | to_entries[] | select(.key as $platform | $absent | index($platform) | not)]
    as $there
  # A new test is asked of every platform, since nobody knows yet whose it is: one that has
  # none of the chosen tests says nothing while another ran some (area_passed asks for each).
  | (if $chosen and any($there[]; .value | ran != [])
     then [$there[] | select((.value | rows) != [] or .value.exit != 0)] else $there end)
    as $all
  | ([$cleanup[], $unrun[]] + [$stopped | to_entries[] | select(.key as $platform | $absent
                                                     | index($platform)) | .value])
    as $environment
  | ([$preset[] | {kind: "no-harness", reason: .}]
     + [$all[] | .key as $platform | select($stopped | has($platform) | not) | .value
        | if (ran | length) == 0
            then {kind: "no-test", reason: "\($platform): the e2e run ran no test (exit \(.exit))"}
          elif .exit >= 126
            then {kind: "no-harness",
                  reason: "\($platform): .review/e2e.sh could not run or was killed (exit \(.exit))"}
          elif any(.timestamps[]; stamp as $time | $time != null and $time < $start - 86400)
            then {kind: "no-harness",
                  reason: ("\($platform): a report is older than this run (testsuite timestamp "
                           + "\(.timestamps | min)) — the harness copied results it did not make")}
          elif $cases > 0
               and ([ran[] as $row | $named[] | select(. as $id | $row | hit($id))] | length) == 0
            then {kind: "no-harness",
                  reason: "\($platform): no case of qa/test-cases.md names an e2e test that ran"}
          else empty end]
     + [range(0; $all | length) as $i | range(0; $i) as $j
        | select(any($all[$i].value.reports[]; . as $digest
                     | any($all[$j].value.reports[]; . == $digest)))
        | {kind: "no-harness",
           reason: ("\($all[$i].key): a report is the same file as one of \($all[$j].key)"
                    + " — each platform writes its own")}]
    ) as $faults
  | [$faults[].reason] as $no_harness
  | ([$all[] | .key as $platform | .value
      | (if $stopped | has($platform) then $stopped[$platform]
         elif .exit != 0 then "\($platform): .review/e2e.sh exited \(.exit)" else empty end),
        (.failed[] | "\($platform): failed: \(.)")]
     + [$required[] | . as $mark
        | ([$all[].value | rows[] | select(hit($mark.test)) | class | select(. != null)]
           | unique) as $classes
        | [$all[] | {platform: .key,
             passed: [.value.passed[] | select(hit($mark.test))],
             skipped: [.value.skipped[] | select(hit($mark.test))],
             listed: [.value | rows[] | select(hit($mark.test))],
             classmate: any(.value | rows[]; class as $other
                            | any($classes[]; . == $other))}] as $on
        | if ([$on[].passed[]] | length) == 0
             and (($mark.tagged | not) or ([$on[].skipped[]] | length) == 0)
            then (if ($absent | length) == 0 then "named but did not pass: \($mark.test)"
                  else empty end)
          else
            ($on[] | select((.skipped | length) > 0 and ($mark.tagged | not))
             | "\(.platform): named but did not pass: \($mark.test)"),
            ($on[] | select((.listed | length) == 0 and .classmate)
             | "\(.platform): named but did not run: \($mark.test)")
          end]
     | once) as $red
  # The worst of the platforms: no harness, no test that ran, red, the environment, pass.
  | (if any($faults[]; .kind == "no-harness") then "no-harness"
     elif ($faults | length) > 0 then "no-test"
     elif ($red | length) > 0 then "red"
     elif ($environment | length) > 0 then "environment"
     else "pass" end) as $status
  | {time: now, task: (if $task == "" then null else $task end),
     fingerprint: $fingerprint, harness: $harness, platforms: $platforms, qa_failures: $qa,
     marks: $marks, cases: $words, tested: (if $tested == "" then null else $tested end),
     chosen: $chosen, extent: $extent, waited: $waited, status: $status,
     reasons: (if $status == "no-harness" or $status == "no-test" then $no_harness
               elif $status == "red" then $red
               elif $status == "environment" then $environment else [] end),
     environment: $environment, busy: $busy, unmade: $unmade,
     results: ($results | with_entries(.key as $platform
       | .value.outcome = (if $absent | index($platform) then "environment"
                           elif any($faults[]; .kind == "no-harness"
                                    and (.reason | prefixed($platform))) then "no-harness"
                           elif any($faults[]; .reason | prefixed($platform)) then "no-test"
                           elif any($red[]; prefixed($platform)) then "red"
                           else "pass" end)
       | if $cleanup | has($platform) then
           .value.test_outcome = .value.outcome
           | .value.cleanup = $cleanup[$platform]
           | if .value.outcome == "pass" then .value.outcome = "environment" else . end
         else . end))}' >"$RUN_DIR/e2e.json" || exit 1

RELEASES_REPORTED=true
STATUS="$(jq -r '.status' "$RUN_DIR/e2e.json")"

show_failures() {
  local platform
  jq -r '.reasons[] | "  \(.)"' "$RUN_DIR/e2e.json"
  for platform in $(jq -r '.results | to_entries[]
      | select(.value.exit != 0 or (.value.failed | length) > 0 or (.value.passed | length) == 0)
      | .key' "$RUN_DIR/e2e.json"); do
    [ -f "$RUN_DIR/e2e/$platform.log" ] || continue
    echo "  ── the end of $RUN_DIR/e2e/$platform.log"
    tail -n 20 "$RUN_DIR/e2e/$platform.log" | sed 's/^/     /'
  done
}

case "$STATUS" in
  pass)
    [ "$E2E_CHOSEN" = true ] || whole_set_passed "$RUN_DIR"
    echo "── e2e: pass on $(printf '%s' "$PLATFORMS" | tr '\n' ' ') "\
"— $(jq '[.results[].passed[]] | length' "$RUN_DIR/e2e.json") test(s) passed" ;;
  red)
    echo
    echo "E2E RED. Failing:"
    show_failures
    exit 2 ;;
  no-test)
    echo
    echo "NO END-TO-END TEST RAN — the harness is there and ran none:"
    show_failures
    turn loop "read the end of each log: a cause in the code is fixed; a device or a tool "\
"that was not there is restored, and autotests.sh run again repeats only the tests. A harness "\
"that knows its device is gone says so with exit 75 (templates/review/project/e2e.sh)"
    exit 1 ;;
  environment)
    echo
    echo "E2E COULD NOT RUN — the environment, not the code:"
    show_failures
    if [ "$UNMADE" != "[]" ]; then
      turn_unmade
    elif json_holds --argjson busy "$BUSY" '[.results | to_entries[]
           | select(.value.outcome == "environment") | .key] - $busy == []' "$RUN_DIR/e2e.json"
    then
      turn loop "run autotests.sh again later: it repeats only these tests"
    else
      turn loop "restore it, then run autotests.sh again: it repeats only these tests; the work "\
"waits, and no review is made meanwhile"
    fi
    exit 75 ;;
  *)
    echo
    if [ ! -x "$HARNESS" ]; then
      echo "NO E2E HARNESS — copy CodingStandards/templates/review/project/e2e.sh to $HARNESS,"
      echo "  make it executable and fill it for: $(printf '%s' "$PLATFORMS" | tr '\n' ' '); "\
"the harness is a task"
      echo "  of its own and comes first."
    else
      echo "NO E2E HARNESS — the harness does not test this tree; it is a task of its own and "\
"comes first:"
      show_failures
    fi
    exit 1 ;;
esac
