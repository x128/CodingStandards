#!/usr/bin/env bash
#
# autotests.sh — the gate before the review: the project's checks, .review/gates.sh, then the
# end-to-end tests of the work, .review/e2e.sh through e2e-gate.sh. review.sh starts no reviewer
# until they are green on the work as it is, and neither it nor a landing runs them again.
#
# Runs FROM THE SUBMODULE and is NOT overridable: the project says how its checks and tests run,
# never whether they count.
#
# Usage, from your project root:
#   autotests.sh [--base <ref>] [--task-file <task.json>]
#                [--past-limit [--because <why>]] [--again] [--dry-run]
#
# The work is the one review.sh reviews with the same --base, --task-file and --dry-run: the
# uncommitted work; with --base the whole branch since that ref; at LANDING=pr and merge the
# task's pull request, where what they came to is posted as statuses (pr-post.sh statuses).
#
# Nothing is run twice on the same work. Checks that were green on it, here or at a landing, are
# not run again; nor are tests that passed, as long as only documents changed since
# (e2e-gate.sh). Where the newest run is of this work and its tests have not passed, this run
# repeats only those, in that run. --again runs everything all the same.
# A test that failed and then passed in tries on the same work is flaky: the run names it at
# its end and writes it into .review/decisions/flaky.jsonl, the project's list of such tests.
#
# A run leaves .review/runs/<run>/: meta.json (kind: autotests), gates.json and e2e.json.
#
# Exit codes:
#   0  green — the checks and the end-to-end tests passed; for a change that reaches none of
#      E2E_PATHS of land.conf, the checks alone. The review is next
#   2  the checks are red. Send the work back with the output
#   7  the end-to-end tests are red. The same, unless each is flaky by the list: then the last
#      line says to run again
#   6  nothing ran: the task is at a limit, or the script read a circle in its runs or in its /qa
#      records, or the tests of the same work ended the same way in E2E_TRIES tries in a row —
#      its last line says whose turn it is (--past-limit runs once more)
#   75 the environment, not the work: the device or a tool was not there, or another run held the
#      platform past E2E_WAIT. The work waits; run again when it is back or free, and only the
#      tests are repeated
#   1  an error: no end-to-end test that ran, or no working harness; a gate that could not run or
#      changed the tree; at LANDING=pr and merge also work that is not committed, a pull request
#      that is not at HEAD, or statuses that could not be posted. When the remote or GitHub gives
#      no answer at all, the run goes on here from the base as last fetched, and publish.sh alone
#      posts the statuses later
#
# Requires: jq >= 1.6, git

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step
SCRIPT=autotests.sh
NEEDED=(gates.sh)
# shellcheck source=task-run.sh
. "$LIB_DIR/task-run.sh"

# Checked separately from existence: a gates.sh that cannot be executed exits
# 126, which is indistinguishable from a failing gate downstream, and the loop
# would send the executor off to fix code on the strength of an empty gate
# report. Copying the templates through an archive or a templating step is
# enough to lose the bit.
[ -x "$REVIEW_DIR/gates.sh" ] || {
  echo "$REVIEW_DIR/gates.sh is not executable — chmod +x $REVIEW_DIR/gates.sh" >&2
  exit 1
}

# ---------------------------------------------------------------------------
# 1. The end-to-end tests, how they are run
# ---------------------------------------------------------------------------

# The end-to-end tests run in the background of this script, so that a run that is stopped
# stops them at once: a TERM or an INT here is passed on to e2e-gate.sh, which stops its
# harness and gives back the platform it holds (common.sh, "The hold on a platform").
# e2e_gate <dir> [true] runs them into <dir> and ends with the gate's exit code; with true, as
# with --again, they run even where an earlier pass could be kept: a repeat is asked to run.
# e2e_gate <dir> <again> chosen <from> runs the chosen ones alone. How long they took is
# recorded in the run, also when they are stopped, unless an earlier pass was kept or no test
# was chosen: e2e_took <dir> <mode> <since> <exit>.
e2e_took() {
  local record="$1/e2e.json" stage=e2e outcome=none
  [ "$2" != chosen ] || { record="$1/chosen/e2e.json"; stage=chosen-tests; }
  if [ -f "$record" ]; then
    jq -e '.kept == null' "$record" >/dev/null 2>&1 || return 0
    [ "$(jq -r '.status' "$record")" != pass ] || outcome=pass
    [ "$4" -ne 2 ] || outcome=red
    stage_took "${1%/e2e-again/*}" "$TASK_ID" "$stage" "$3" "$outcome" \
      "$(jq -r '.waited // 0' "$record")"
  elif [ "$2" != chosen ] || ls "$1"/chosen/tests.* >/dev/null 2>&1; then
    stage_took "${1%/e2e-again/*}" "$TASK_ID" "$stage" "$3" none
  fi
}
# A test that failed and then passed on the same work is flaky: it is named here and kept in
# the project's list (flaky_noted, common.sh). A list that could not be written changes
# nothing of what the tests came to.
say_flaky() {
  local list="$REVIEW_DIR/decisions/flaky.jsonl" flaky
  flaky="$(flaky_noted "$1" "$TASK_ID" "$list")" || \
    echo "   the flaky tests of $1 could not be written into or read from $list" >&2
  [ -n "$flaky" ] || return 0
  echo "── flaky: failed, then passed on the same work — written into $list:"
  printf '%s\n' "$flaky" | jq -r "$JQ_FLAKY_TASK"'"   \(.platform): \(.test) — \(.times) in all — \(ownership)"'
}
# The last words of a run whose end is red end-to-end tests: what the list says of them, and,
# where each fails at times by itself, that this work is run once more before anybody changes
# it: say_red_again <run>.
say_red_again() {
  [ "$END" = e2e-red ] || return 0
  red_beside_list "$1" "$REVIEW_DIR/decisions/flaky.jsonl" || return 0
  [ -n "$TASK_ID" ] && [ "$E2E_TRIES" -gt 1 ] || return 0
  turn loop "run autotests.sh again on this work before anything is changed: every red test is "\
"one that fails at times by itself. Red again, the work goes back"
}
e2e_gate() {
  E2E_STARTED=("$1" "${3:-run}" "$(date +%s)")
  if stop_requested "$RUN_REGISTRATION"; then END=stopped; exit 143; fi
  E2E_RUN_OWNER="$RUN_REGISTRATION" E2E_AGAIN="${2:-$AGAIN}" "$LIB_DIR/e2e-gate.sh" "${3:-run}" "$1" "$TASK_ID" ${4:+"$4"} &
  GATE_PID=$!
  trap 'stop_e2e_gate 143' TERM
  trap 'stop_e2e_gate 130' INT
  wait "$GATE_PID"
  set -- $?
  trap 'END=stopped; exit 143' TERM
  trap 'END=stopped; exit 130' INT
  if stop_requested "$RUN_REGISTRATION"; then END=stopped; exit 143; fi
  e2e_took "${E2E_STARTED[@]}" "$1"
  return "$1"
}
# e2e_of_work <dir> [true]: the tests the work lands with, those of its area or the whole set
# (E2E_EXTENT, below), and what they came to, noted for times.sh. With AREA_SECOND=yes the cases
# that the last review of the task named are of the area too.
e2e_of_work() {
  local conf="$REVIEW_DIR/land.conf" mode=run added='[]' started status
  [ -n "$TASK_ID" ] || { e2e_gate "$@"; return; }
  E2E_AFFECTS="$(jq -c '.affects // []' "$TASK_FILE")" || return 1
  if [ "$(read_conf "$conf" AREA_SECOND no)" = yes ]; then
    added="$(jq -c --argjson affects "$E2E_AFFECTS" '[.affects[]? | strings] - $affects' \
      "$(jq -r '[.[] | select(.reviewed)] | last | .run // "/dev"' <<<"$RUNS")/findings.raw.json" \
      2>/dev/null)" && [ -n "$added" ] || added='[]'
    E2E_AFFECTS="$(jq -nc --argjson a "$E2E_AFFECTS" --argjson b "$added" '$a + $b')"
  fi
  export E2E_EXTENT E2E_AFFECTS
  if [ "$(jq -r '.extent' <<<"$E2E_EXTENT")" = area ]; then
    mode=area
    if batch_task "$TASK_FILE"; then
      echo "── e2e: changed behaviour, full regression after merge"
    else
    jq -r '"── e2e: the area alone — \(.lines) line(s) of the app changed since a whole set "
      + "passed, fewer than \(.after)"' <<<"$E2E_EXTENT"
    fi
  else
    jq -r '"── e2e: the whole set — \(.why)"' <<<"$E2E_EXTENT"
  fi
  started="$(date +%s)"
  e2e_gate "$1" "${2:-}" "$mode" "$DIFF_FROM"
  status=$?
  [ ! -f "$1/e2e.json" ] \
    || area_noted "$1" "$TASK_ID" "$(($(date +%s) - started))" "$E2E_AFFECTS" "$added"
  return "$status"
}
stop_e2e_gate() {
  END=stopped
  trap '' TERM INT
  kill -TERM "$GATE_PID" 2>/dev/null
  wait "$GATE_PID" 2>/dev/null
  e2e_took "${E2E_STARTED[@]}" "$1"
  exit "$1"
}

E2E_TRIES="$(read_conf "$REVIEW_DIR/land.conf" E2E_TRIES 3)"
case "$E2E_TRIES" in
  ''|*[!0-9]*|0*|??????????*)
    echo "E2E_TRIES in $REVIEW_DIR/land.conf must be a whole number from 1 to 999999999, "\
"not '$E2E_TRIES'" >&2
    exit 1 ;;
esac
# The extent of the tests, for a task: {extent: area | whole, why, …} (e2e_extent, common.sh).
E2E_EXTENT=null
if batch_task "$TASK_FILE" && harness_takes_tests; then
  E2E_EXTENT="$(jq -c '{extent:"area",why:"regression after merge",
    needs_test:(.category == "feature" or ((.affects // []) | length) > 0)}' "$TASK_FILE")" || exit 1
elif [ -n "$TASK_ID" ]; then
  E2E_EXTENT="$(e2e_extent "$REVIEW_DIR/land.conf" "$WORK_TREE")" || exit 1
fi

# ---------------------------------------------------------------------------
# 2. Tests that have not passed on this very work are repeated alone
# ---------------------------------------------------------------------------

# Where the newest run of the task is of the work as it is, with green checks and tests that ran
# and have not passed, this run repeats only the tests, in that run: no run folder, no checks,
# and none of the stops of task-run.sh. Each repeat goes into a folder of its own beside the
# run's files, <run>/e2e-again/<n>, and the run's own e2e.json stays as it was (run_e2e_record,
# common.sh). The run's meta.json takes the new end and exit.
#
# The repeats are bounded: E2E_TRIES tries in a row on the same work that end the same way
# — red, or with tests that could not run (the environment, no test that ran, no working
# harness), the run's own try counted — stop the next, exit 6. That stop is the loop's: a
# retry does not mend red tests, and a device or a tool that was not there is restored.
# --past-limit --because <why> tries once more, and the reason is kept with that try
# (past-limit.json beside its e2e.json), never in the run's meta.json, whose fields of a
# stop that was passed the reading of the runs takes for the run's. The row starts
# again at that try; E2E_TRIES more that end the same way show that the reason did not
# hold, and then another way is needed (stuck_words), or the device or the tool is the
# user's to bring back.
GATES_SCRIPT="$(git hash-object "$REVIEW_DIR/gates.sh")" || exit 1
PATHS="$(read_conf "$REVIEW_DIR/land.conf" E2E_PATHS "")"
REPEAT=""
if [ -n "$TASK_ID" ] && [ "$AGAIN" = false ]; then
  REPEAT="$(autotests_run_of "$TASK_ID")" || exit 1
  [ "$REPEAT" = "$(jq -r '.[-1].run // ""' <<<"$RUNS")" ] || REPEAT=""
fi
if [ -n "$REPEAT" ]; then
  json_holds --arg fingerprint "$FINGERPRINT" --arg task "$TASK_FILE" \
    --arg from "$DIFF_FROM_COMMIT" --arg script "$GATES_SCRIPT" --arg paths "$PATHS" '
    .tree_fingerprint == $fingerprint and .task_file == $task and .diff_from == $from
      and .gates == {script: $script, passed: true} and .paths == $paths' \
    "$REPEAT/meta.json" || REPEAT=""
fi
if [ -n "$REPEAT" ] && ! green_gate_report "$REPEAT/gates.json"; then
  echo "$REPEAT/gates.json is missing, damaged or not green; running fresh gates" >&2
  REPEAT=""
fi
if [ -n "$REPEAT" ]; then
  case "$(jq -r '.status // ""' "$(run_e2e_record "$REPEAT")" 2>/dev/null)" in
    pass | unreached | '') REPEAT="" ;;
  esac
fi

# The tries of the run's tests, newest first, as far as they end the same way: `kind` red,
# or absent for tests that could not run; `row`, how many; `passed`, the try that passed this
# stop, where the row starts at one. A try that ended only because another run held its
# platform past E2E_WAIT (`busy` of its e2e.json), or because no hold on it could be made
# (`unmade`), is passed over: it says nothing of the code, nor of a device, unless it passed
# a stop.
e2e_tries_read() {
  local record passed
  run_e2e_tries "$1" | while IFS= read -r record; do
    passed="$(dirname "$record")/past-limit.json"
    [ -f "$passed" ] || passed=/dev/null
    jq -c --slurpfile passed "$passed" \
      '{status: (.status // ""), reasons: [.reasons[]?], passed: ($passed[0] // null),
        busy: (.status == "environment" and (((.busy // []) + (.unmade // [])) | length) > 0
               and ([.results // {} | to_entries[] | select(.value.outcome == "environment")
                     | .key] - (.busy // []) - (.unmade // [])) == [])}' "$record" \
      || exit 1
  done | jq -sc '
    def kind_of: if .status == "red" then "red" elif .status == "pass" then "pass"
                 else "absent" end;
    map(select((.busy and .passed == null) | not))
    | reverse as $back
    | ($back[0] // {} | kind_of) as $kind
    | (reduce $back[] as $attempt ({row: 0, open: true, passed: null};
         if (.open | not) or ($attempt | kind_of) != $kind then .open = false
         else .row += 1
           | if ($attempt.passed.because // null) != null
                and $attempt.passed.stop == "e2e-" + $kind
             then .open = false | .passed = $attempt.passed else . end
         end)) as $read
    | {kind: $kind, row: $read.row, passed: $read.passed, reasons: ($back[0].reasons // [])}'
}
TRIES_STOP=-
TRIES_WHOSE=-
if [ -n "$REPEAT" ]; then
  TRIES="$(e2e_tries_read "$REPEAT")" && [ -n "$TRIES" ] || {
    echo "the end-to-end tests of $REPEAT could not be read; nothing ran" >&2
    exit 1
  }
  IFS=$'\t' read -r TRIES_KIND TRIES_ROW TRIES_WHOSE < <(printf '%s' "$TRIES" | jq -r '
    [.kind, .row, (if .passed == null then "loop" else "stuck" end)] | @tsv')
  if [ "$TRIES_KIND" != pass ] && [ "$TRIES_ROW" -ge "$E2E_TRIES" ]; then
    TRIES_STOP="e2e-$TRIES_KIND"
  fi
  # --past-limit on a repeat is for its own stop; with none in force it is for those of
  # task-run.sh, and the run is a whole one.
  [ "$PAST_LIMIT" = false ] || [ "$TRIES_STOP" != - ] || REPEAT=""
fi

# What the tests in <dir> came to, as the end of the run and its exit code: e2e_came_to <exit
# of e2e-gate.sh> <dir> sets END and CODE. With no e2e.json the gate ended in an error — the
# harness changed while it ran, or the run changed the tree — and nothing is known.
e2e_came_to() {
  CODE="$1"
  [ -f "$2/e2e.json" ] || {
    echo "   the end-to-end tests left no record in $2; nothing of them is known" >&2
    exit 1
  }
  case "$CODE" in
    0)  END=passed ;;
    2)  CODE=7; END=e2e-red ;;
    75) END=environment ;;
    *)  CODE=1; END=no-harness
        [ "$(jq -r '.status' "$2/e2e.json" 2>/dev/null)" != no-test ] || END=no-test ;;
  esac
}
# At the pull request levels what the checks and the tests came to is posted as statuses,
# whatever the end; a review alone is written there as a review. A post that fails is said, and
# a green run then exits 1. Offline, and where GitHub gives no answer (exit 75), it is owed.
post_statuses() {
  if [ -n "$OFFLINE" ]; then
    echo "   owed to GitHub: the statuses of $1 — publish.sh alone sends them" >&2
  elif [ -n "$PR_URL" ]; then
    "$LIB_DIR/pr-post.sh" statuses --task-file "$TASK_FILE"
    case $? in
      0 | 75) ;;
      *) echo "   the statuses are not posted on $PR_URL — run $LIB_DIR/pr-post.sh statuses "\
"alone" >&2
         [ "$CODE" -ne 0 ] || CODE=1 ;;
    esac
  fi
}
say_end() {
  echo
  echo "── autotests complete: $1"
  if [ "$END" = passed ]; then
    echo "GREEN — the work may be reviewed: review.sh."
  else
    echo "NOT GREEN — $(run_result "$1"). There is no review until they are green."
    turn loop "find why it is red, mend that, commit it with land.sh, and run this again"
  fi
}

# The stop of the repeats, said: what was read on stdout, then whose turn it is.
say_tries_stop() {
  local heading=STOPPED since="" what="could not run"
  [ "$TRIES_WHOSE" = loop ] || since=" after the loop's reason passed this stop"
  if [ "$TRIES_KIND" = red ]; then
    what="were red"
    [ "$TRIES_WHOSE" = loop ] || heading="NOT CONVERGING"
  fi
  echo "$heading — the end-to-end tests of $TASK_ID $what in $TRIES_ROW tries in a row on the "\
"same work ($(basename "$REPEAT"))$since; nothing ran."
  printf '%s' "$TRIES" | jq -r '.reasons[] | "   \(.)"'
  if [ "$TRIES_WHOSE" != loop ]; then
    printf '%s' "$TRIES" | jq -r '"   the loop'"'"'s reason then, which did not hold: "
      + (.passed.because | gsub("\\s+"; " "))'
  fi
  case "$TRIES_KIND:$TRIES_WHOSE" in
    red:loop)
      turn loop "a retry does not mend it: fix what fails, and the autotests run on the "\
"new work; --past-limit --because \"<why once more>\" tries once more on this work" ;;
    red:stuck)
      turn loop "run changed work normally. Only a retry on unchanged work passes this limit. "\
"$(stuck_words)" ;;
    *:loop)
      turn loop "restore it — boot the device, erase it, free the tool — then run again with "\
"--past-limit --because \"<what was restored>\"; a cause in the code or the harness is fixed, "\
"and the autotests run on the new work" ;;
    *)
      turn loop "identify what is missing, restore it or use an equivalent available device. "\
"Name a real external dependency if blocked. Once restored run --past-limit --because "\
"\"<what changed>\"" ;;
  esac
}

set_aside_report() {
  if [ -f "$1/e2e.json" ]; then
    mv "$1/e2e.json" "$1/interrupted-e2e.json" ||
      echo "Cannot set aside the interrupted test report" >&2
  fi
}

finish_retry() {
  local code=$?
  trap '' TERM INT
  trap - EXIT
  rm -f "$retry_record/running.json" "$retry_record/stop-requested"
  rmdir "$retry_record" 2>/dev/null
  if [ "$END" = stopped ]; then
    # Only the retry stopped. Keep the prior failure and its exit code as the run's result.
    set_aside_report "$TRY_DIR"
    jq -n --argjson exit "$code" '{end: "stopped", exit: $exit}' >"$TRY_DIR/interrupted.json"
    turn loop "retry stopped before verification. The previous result stands. Run autotests.sh again"
  fi
  say_next_step "$code"
  exit "$code"
}

if [ -n "$REPEAT" ]; then
  echo "── the checks of this work are green ($(basename "$REPEAT")): only its end-to-end "\
"tests run again"
  if [ "$TRIES_STOP" != - ] && [ "$PAST_LIMIT" = false ]; then
    say_tries_stop
    exit 6
  fi
  if [ "$PAST_LIMIT" = true ]; then
    [ -n "$BECAUSE" ] || {
      echo "--past-limit at this stop needs --because \"<what was restored or mended>\" — run "\
"without --past-limit to read the stop" >&2
      exit 1
    }
  fi
  TRY=$(( $(ls "$REPEAT/e2e-again" 2>/dev/null | grep -E '^[0-9]+$' | sort -n | tail -1) + 1 ))
  mkdir -p "$REPEAT/e2e-again" || exit 1
  while :; do
    TRY_DIR="$REPEAT/e2e-again/$TRY"
    mkdir "$TRY_DIR" 2>/dev/null && break
    [ -d "$TRY_DIR" ] || { echo "Cannot reserve $TRY_DIR" >&2; exit 1; }
    TRY=$((TRY + 1))
  done
  if [ "$PAST_LIMIT" = true ]; then
    jq -n --arg stop "$TRIES_STOP" --arg whose "$TRIES_WHOSE" --arg because "$BECAUSE" \
      '{time: now, stop: $stop, whose: $whose,
        because: (if $because == "" then null else $because end)}' \
      >"$TRY_DIR/past-limit.json" || exit 1
  fi
  # A retry has no new run directory. Give it its own stop record.
  retry_record="$REVIEW_DIR/runs/started-$$"
  mkdir "$retry_record" || exit 1
  trap finish_retry EXIT
  register_running autotests "$retry_record"
  e2e_of_work "$TRY_DIR" true
  result=$?
  if stop_requested "$retry_record"; then END=stopped; exit 143; fi
  e2e_came_to "$result" "$TRY_DIR"
  # The attempt is complete. A later interruption of reporting must not undo it.
  trap '' TERM INT
  in_meta "$REPEAT" --arg ending "$END" --argjson exit "$CODE" '.end = $ending | .exit = $exit'
  trap 'exit 143' TERM
  trap 'exit 130' INT
  post_statuses "$REPEAT"
  say_flaky "$REPEAT"
  say_end "$REPEAT"
  turn_unmade "$TRY_DIR/e2e.json"
  say_red_again "$REPEAT"
  exit "$CODE"
fi
act_on_stop

# ---------------------------------------------------------------------------
# 3. The run
# ---------------------------------------------------------------------------

# Whether the change reaches the app (change_reaches_app, common.sh): one that reaches none
# of E2E_PATHS of land.conf, nor the harness, runs no end-to-end test.
E2E_REACHED=true
change_reaches_app "$REVIEW_DIR/land.conf" "$DIFF_FROM" || E2E_REACHED=false
if [ "$E2E_REACHED" = true ] && [ -n "$TASK_ID" ]; then
  LACKS="$(area_lacks)"
  if [ -n "$LACKS" ]; then
    echo "NO AREA — the project cannot test a change on its area alone yet."
    turn loop "land a task of its own first, then run this again: ${LACKS//$'\n'/; }"
    exit 1
  fi
  ! harness_takes_tests || affects_named "$REVIEW_DIR/land.conf" "$TASK_FILE" || exit 1
fi

end_run() {
  CODE=$?
  trap '' TERM INT
  trap - EXIT
  if [ "$END" != stopped ] && stop_requested "${RUN_DIR:-}"; then
    END=stopped
    CODE=143
  fi
  if [ "$END" = stopped ]; then set_aside_report "$RUN_DIR"; fi
  if [ -n "${RUN_DIR:-}" ] && [ -s "$RUN_DIR/meta.json" ]; then record_end "$CODE"; fi
  if [ "$END" = stopped ]; then
    turn loop "autotests stopped before verification. Run autotests.sh again when ready"
  fi
  if [ "$END" = stopped ] || [ -z "$STAGE" ]; then
    say_next_step "$CODE"
    exit "$CODE"
  fi
  trap - TERM INT
  say_flaky "$RUN_DIR"
  say_what_repeats
  post_statuses "$RUN_DIR"
  say_end "$RUN_DIR"
  turn_unmade "$RUN_DIR/e2e.json"
  say_red_again "$RUN_DIR"
  say_next_step "$CODE"
  exit "$CODE"
}
trap end_run EXIT

# `paths` is E2E_PATHS the run was read against. `gates` is written when the checks end:
# {script, passed}, the gates.sh that ran, as git stores it (gates_passed_on, common.sh).
start_run autotests "$(jq -n --arg paths "$PATHS" '{paths: $paths, gates: null}')"

# The checks. Ground truth, and a hard stop. Those that were green on this very work, in a run
# of the autotests or at the landing that committed it, are taken as they were.
STAGE=gates
GREEN=""
[ "$AGAIN" = true ] || GREEN="$(gates_passed_on "$FINGERPRINT" "$DIFF_FROM_COMMIT")"
if [ -n "$GREEN" ]; then
  echo "── gates: green already on this work ($GREEN)"
  cp "$GREEN" "$RUN_DIR/gates.json" || exit 1
  GATES_EXIT=0
else
  # REVIEW_BASE: where the change starts, for a gate that looks at the change alone — on a pull
  # request whose work is all committed, HEAD would show none.
  GATES_SINCE="$(date +%s)"
  REVIEW_BASE="$DIFF_FROM" "$REVIEW_DIR/gates.sh" "$RUN_DIR/gates.json" >/dev/null
  GATES_EXIT=$?
  stage_took "$RUN_DIR" "$TASK_ID" gates "$GATES_SINCE" \
    "$(gates_outcome "$GATES_EXIT" "$RUN_DIR/gates.json")"
fi

# A gate runner that could not run is not a red gate. 126/127, or no usable
# gates.json, means there is no gate output to send anywhere — and "GATES RED"
# with an empty failure list would put the executor to work on nothing.
if [ "$GATES_EXIT" -ge 126 ] || \
  ! jq -e 'type == "object"' "$RUN_DIR/gates.json" >/dev/null 2>&1; then
  echo "$REVIEW_DIR/gates.sh did not run (exit $GATES_EXIT) or wrote no usable" >&2
  echo "   $RUN_DIR/gates.json — fix the gate runner; this is not a red gate" >&2
  exit 1
fi

# Gates check, they do not fix: a formatter in the `format` slot that rewrites
# files invalidates the fingerprint the run is bound to. Caught here, where the cause is obvious.
if [ "$(tree_fingerprint)" != "$FINGERPRINT" ]; then
  echo "   a gate modified the working tree — gates must check, not fix" >&2
  echo "   most likely one of two things:" >&2
  echo "     - a formatter running in write mode (use ktlintCheck, not ktlint" >&2
  echo "       --format; swiftformat --lint, not swiftformat)" >&2
  echo "     - build output that .gitignore does not cover, so the build gate" >&2
  echo "       leaves new untracked files behind" >&2
  exit 1
fi
in_meta "$RUN_DIR" --arg script "$GATES_SCRIPT" --argjson exit "$GATES_EXIT" \
  '.gates = {script: $script, passed: ($exit == 0)}' || exit 1

if [ "$GATES_EXIT" -ne 0 ]; then
  echo
  echo "GATES RED — the work goes back. Failing gates:"
  jq -r 'to_entries[] | select(.value.status == "fail")'\
' | "  \(.key): \(.value.command)\n\(.value.output)"' \
    "$RUN_DIR/gates.json"
  END=gates-red
  exit 2
fi

# The end-to-end tests, through the project's .review/e2e.sh. Green gates say nothing
# about the app as its user drives it, so every project's work has them, whatever its
# gates.sh holds — but for a change that reaches none of E2E_PATHS. Before the whole set, the
# few tests the work changed and those that failed last run apart, where the harness can run
# chosen ones (e2e-gate.sh chosen): red, the work goes back at once. The area holds them all.
STAGE=e2e
if [ "$E2E_REACHED" = false ]; then
  "$LIB_DIR/e2e-gate.sh" unreached "$RUN_DIR" "$TASK_ID"
  e2e_came_to $? "$RUN_DIR"
  exit "$CODE"
fi
if [ -n "$TASK_ID" ] && [ -x "$REVIEW_DIR/e2e.sh" ] \
   && [ "$(jq -r '.extent' <<<"$E2E_EXTENT")" = whole ]; then
  e2e_gate "$RUN_DIR" "$AGAIN" chosen "$DIFF_FROM"
  case $? in
    0) ;;
    2) END=e2e-red; exit 7 ;;
    *) exit 1 ;;
  esac
fi
e2e_of_work "$RUN_DIR"
e2e_came_to $? "$RUN_DIR"
exit "$CODE"
