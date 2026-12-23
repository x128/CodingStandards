#!/usr/bin/env bash
#
# task-run.sh — what autotests.sh and review.sh, the two steps of the loop that run on a task's
# work, share: their arguments, the task, the stops, the disk, the pull request, the change they
# look at and the record of the run. Sourced by the two, never executed; not overridable.
#
# The caller sets SCRIPT, its own name, and NEEDED, the files of .review/ it cannot run without.
# Sourced, this reads and checks all of the above and may end the script: with 1, or with 0 where
# there is no change to look at. It makes no run folder; what it leaves behind is functions and
# the variables they read.

BASE=""
# --threshold is review.sh's alone, and --again autotests.sh's.
THRESHOLD_CLI=""
TASK_FILE=""
PAST_LIMIT=false
BECAUSE=""
BECAUSE_GIVEN=false
USER_DECIDED=false
AGAIN=false
DRY_RUN=false

while [ $# -gt 0 ]; do
  case "$SCRIPT:$1" in
    *:--base) require_value "--base" $#; BASE="$2"; shift 2 ;;
    review.sh:--threshold) require_value "--threshold" $#; THRESHOLD_CLI="$2"; shift 2 ;;
    *:--task-file) require_value "--task-file" $#; TASK_FILE="$2"; shift 2 ;;
    *:--past-limit) PAST_LIMIT=true; shift ;;
    *:--because) require_value "--because" $#; BECAUSE_GIVEN=true; BECAUSE="$2"; shift 2 ;;
    *:--user-decided) USER_DECIDED=true; shift ;;
    autotests.sh:--again) AGAIN=true; shift ;;
    *:--dry-run) DRY_RUN=true; shift ;;
    *) echo "unknown argument: $1" >&2; exit 1 ;;
  esac
done

# What passes a stop goes with --past-limit alone: the loop's own reason, or that the user
# decided to go on. --user-decided takes no words: nothing keeps what a person said. The
# reason is read without the blanks around it, so one made of blanks is none.
BECAUSE="${BECAUSE#"${BECAUSE%%[![:space:]]*}"}"
BECAUSE="${BECAUSE%"${BECAUSE##*[![:space:]]}"}"
if [ "$PAST_LIMIT" = false ]; then
  [ "$BECAUSE_GIVEN" = false ] || { echo "--because goes with --past-limit" >&2; exit 1; }
  [ "$USER_DECIDED" = false ] || { echo "--user-decided goes with --past-limit" >&2; exit 1; }
fi

# A task file that does not exist must be a usage error, never a silent
# downgrade. Without this the maintainer is told "no task file supplied" and
# triages with no scope at all, while meta.json still records the path — so the
# run looks scoped to landing and never was.
if [ -n "$TASK_FILE" ]; then
  [ -f "$TASK_FILE" ] || { echo "no such task file: $TASK_FILE" >&2; exit 1; }
  # Resolved before the cd below, so the path means the same thing here, in
  # meta.json, and later in land.sh.
  TASK_FILE="$(abspath "$TASK_FILE")" || exit 1
fi

PROJECT_ROOT="$(git rev-parse --show-toplevel)" || exit 1

# Running from inside the CodingStandards checkout resolves PROJECT_ROOT to the
# standards repo itself, which has no .review/ and no diff worth reviewing.
if [ -f "$PROJECT_ROOT/standards/clean-code.md" ] && \
  [ -f "$PROJECT_ROOT/templates/review/lib/review.sh" ]; then
  echo "run this from your project root, not from inside the CodingStandards checkout" >&2
  exit 1
fi

cd "$PROJECT_ROOT" || exit 1

# Whether the project's copy of the standards is behind their origin, so that the loop learns it
# is time for the update (/next, "What goes to the user"; update.sh), and what it does about it:
# at LANDING=merge it makes the update itself, once for all the sessions of the project, which the
# branch of that update tells them; below, the report says it. Never a question. An update to an
# older revision that goes on holds a newer one back; one that failed holds back only itself. Only
# where the standards are a repository inside the project. With no network, or nothing new, nothing is
# said. No stop: the run goes on, so the line is no turn line (turn, common.sh) and comes
# before the run's own. The fetch never asks for a password, and where `timeout` is there it is
# given 20 s.
# The branch of an update of the standards that goes on, or of one to <id> that failed; nothing
# where there is none. One whose revision the copy already has is done, whatever became of it. The
# remote is asked too: a session in another clone pushed its branch there.
standards_update_branch() { # <folder of the standards> <id>
  local name revision remote
  remote="$(resolve_remote .review/land.conf 2>/dev/null)" || remote=""
  while IFS= read -r name; do
    name="task/standards-${name##*task/standards-}"
    revision="${name#task/standards-}"
    case "$revision" in
      *-failed) [ "$name" = "task/$2-failed" ] || continue ;;
      *) ! git -C "$1" merge-base --is-ancestor "$revision" HEAD 2>/dev/null || continue ;;
    esac
    printf '%s\n' "$name"
    return
  done < <(git for-each-ref --format='%(refname)' "refs/heads/task/standards-*"
    [ -z "$remote" ] || GIT_TERMINAL_PROMPT=0 $bound git ls-remote --heads "$remote" \
      "refs/heads/task/standards-*" 2>/dev/null)
}

say_whether_standards_behind() {
  local standards behind changed bound="" here commits="commits" id begun
  standards="$(git -C "$LIB_DIR" rev-parse --show-toplevel 2>/dev/null)" || return 0
  case "$standards" in "$PROJECT_ROOT"/*) ;; *) return 0 ;; esac
  command -v timeout >/dev/null 2>&1 && bound="timeout 20"
  GIT_TERMINAL_PROMPT=0 $bound git -C "$standards" fetch -q >/dev/null 2>&1 || return 0
  behind="$(git -C "$standards" rev-list --count HEAD..origin/HEAD 2>/dev/null)" || return 0
  [ "${behind:-0}" -gt 0 ] 2>/dev/null || return 0
  changed="$(cd "$standards" && changed_names HEAD...origin/HEAD -- \
    templates/agents templates/review/project 2>/dev/null)"
  here="${standards#"$PROJECT_ROOT"/}"
  [ "$behind" -ne 1 ] || commits="commit"
  {
    echo "   The standards in $here/ are $behind $commits behind their origin: the update is"\
" $here/update.sh; the run goes on."
    [ -z "$changed" ] || { echo "   changed there among the files copied into the project:"
      printf '%s\n' "$changed" | sed 's/^/     /'; }
    id="standards-$(git -C "$standards" rev-parse --short=7 origin/HEAD)"
    if [ "$(landing_level .review/land.conf 2>/dev/null)" != merge ]; then
      echo "   Say it in one line of the report; it is no question."
    elif begun="$(standards_update_branch "$standards" "$id")" && [ -n "$begun" ]; then
      case "$begun" in
        *-failed) echo "   This update was tried and failed: its branch is $begun."\
" The old version stays." ;;
        *) echo "   Another session makes an update, in the branch $begun: leave it to that one." ;;
      esac
    else
      echo "   Make it yourself once this task is finished, never inside it, as the task $id:"\
" git worktree add -b task/$id <folder> from the base branch, git submodule update --init"\
" $here there, push the branch, $here/update.sh there, then the loop as for any task, by itself:"\
" it is never joined with others (--ready). Where the branch is there already, another session"\
" makes it."
      echo "   If the checks fail because of it, the old version stays: rename the branch to"\
" task/$id-failed, on the remote too, and file the reason."
      echo "   It is no question; the report names the new version in one line. Where the user said to"\
" keep the version, leave it."
    fi
  } >&2
}
[ "$SCRIPT" != autotests.sh ] || say_whether_standards_behind

REVIEW_DIR=".review"

# Project-owned. No sensible default exists — these encode the stack and the taste.
for required in "${NEEDED[@]}"; do
  if [ ! -f "$REVIEW_DIR/$required" ]; then
    echo "missing $REVIEW_DIR/$required — run /next --init, or copy" >&2
    echo "  $(cd "$LIB_DIR/../project" 2>/dev/null && pwd)/. into $REVIEW_DIR/" >&2
    exit 1
  fi
done

# The task file has to live under `.review/`. That directory, the end-to-end harness
# apart, is the one place excluded from the tree fingerprint, and the loop writes
# `verified_by` into the task file AFTER the review has run. Anywhere else, that write changes
# the fingerprint and landing refuses with "the tree changed after this review" —
# on every task, with nothing in the message pointing at the real cause.
if [ -n "$TASK_FILE" ]; then
  case "$TASK_FILE" in
    "$PROJECT_ROOT/$REVIEW_DIR"/*) ;;
    *) echo "the task file must live under $REVIEW_DIR/ — it is the only path" >&2
       echo "  outside the tree fingerprint, and filling in verified_by after the" >&2
       echo "  review would otherwise make landing refuse every time" >&2
       exit 1 ;;
  esac
fi

# Every repetition of the loop is another run of these scripts: a new round, a re-run after red
# autotests or an unusable review, a review again after /qa or a landing refusal. Nothing else
# counts them, and none of those paths has a limit of its own, so a session nobody watches could
# repeat one of them for as long as the account pays. So each script reads the runs of the task
# and its /qa records before it makes a new run (task_runs_json, qa_records_of and JQ_READING,
# common.sh) and stops, with exit 6 and nothing run, in five cases:
#   a finding in a circle  a finding of the newest review was accepted at the same
#                          place in three reviews in a row, each of other work than
#                          the one before; once the user decided to go on, the stop
#                          is lifted until the next review
#   a case in a circle     a case the newest /qa failed has failed on three works of
#                          the task since a run last passed this stop for it,
#                          counted as pr-post.sh qa counts them
#   the same end           three runs in a row ended the same way: the same gates
#                          red with the same output, the same end-to-end tests red,
#                          the same missing harness, an unusable review; after a run
#                          that passed it where the work had changed each time,
#                          three more
#   the limit of reviews   ASK_AFTER_RUNS reviews since the count started: the runs
#                          that made a review, not those that ended before one
#   the limit of runs      ASK_AFTER_RUNS runs in a row with neither a review nor
#                          green autotests, whatever ended them
# Each stop prints what was read and ends with one line that says whose turn it is
# (turn). A finding in a circle is the user's: --past-limit --user-decided runs once
# more when they decided to go on, and takes no reason beside it. A case in a circle is
# the loop's the first time — one case names several things the user sees, and three
# failures may be three defects, each fixed — and the user's after three more works on
# which it fails. Gates or end-to-end tests that stayed red the same way while the work
# changed each time are the loop's the first time: the script cannot tell fixes that
# do not close a failure from a device that went away each time, a stale build or a
# service that was down, and the loop has the logs. It passes that stop with the
# cause it found, --past-limit --because <why>, and --user-decided is refused
# there. Three more runs in a row with that end after such a pass, each after a
# change, show that the reason did not hold: then it is the user's. Every other
# stop is the loop's, since a count alone is never a question. Where the script
# reads that the work converges — no finding came back and the reviews do not accept
# as many as before or more — --past-limit alone runs once more; where it cannot
# read that, --past-limit takes the loop's own reason, --because <why>. What passed
# a stop is kept in the run and shown on the pull request. A run with --past-limit
# starts the count of reviews again from zero, and the flag is accepted only at a
# stop, so one left in the command fails on the next run instead of switching the
# count off. autotests.sh comes first in a round and meets them first; a stop it passed
# stands for the review after it. Its repeats of the end-to-end tests alone ask none of
# these stops and have two of their own (E2E_TRIES, autotests.sh).
ASK_AFTER_RUNS="$(read_conf "$REVIEW_DIR/land.conf" ASK_AFTER_RUNS 5)"
case "$ASK_AFTER_RUNS" in
  ''|*[!0-9]*|0*|??????????*)
    echo "ASK_AFTER_RUNS in $REVIEW_DIR/land.conf must be a whole number from 1 to 999999999, "\
"not '$ASK_AFTER_RUNS'" >&2
    exit 1 ;;
esac

TASK_ID=""
if [ -n "$TASK_FILE" ]; then
  TASK_ID="$(jq -er '.id // empty' "$TASK_FILE" 2>/dev/null)" && [ -n "$TASK_ID" ] || {
    echo "$TASK_FILE is not JSON or has no .id — runs are counted per task" >&2
    exit 1
  }
fi

# What a run's check that was not green came to, in words: what_failed <run> <failed>,
# <failed> as task_runs_json names it.
what_failed() {
  local record
  record="$(run_e2e_record "$1")"
  case "$2" in
    gates)
      printf 'gates red: %s, the same output each time but for its numbers' \
        "$(jq -r '[to_entries[] | select(.value.status == "fail" and .value.blocking != false)
                   | .key] | join(", ")' "$1/gates.json" 2>/dev/null)" ;;
    e2e)
      printf 'end-to-end tests red: %s' \
        "$(jq -r '[.reasons[]?] | join("; ")' "$record" 2>/dev/null)" ;;
    harness)
      if [ "$(jq -r '.status' "$record" 2>/dev/null)" = no-test ]; then
        printf 'no end-to-end test ran: %s' \
          "$(jq -r '[.reasons[]?] | join("; ")' "$record" 2>/dev/null)"
      else
        printf 'no working end-to-end harness: %s' \
          "$(jq -r '[.reasons[]?] | join("; ")' "$record" 2>/dev/null)"
      fi ;;
    unusable) printf 'the review was unusable' ;;
  esac
}

# The stop in force, as $READING has it: what was read, on stdout, then whose turn it is.
say_stop() {
  local newest failed row came_back accepted what case_id times qa_runs line passed
  local cases="" fixes=0 more="" first=""
  IFS=$'\t' read -r newest failed row came_back accepted < <(printf '%s' "$READING" | jq -r '
    [.newest.run // "-", .newest.failed // "-",
     (if .stop == "finding" then ([.came_back[].row] | max) else .same_end_changed end),
     (.came_back | length), (.accepted | add // 0)] | @tsv')
  case "$STOP" in
    reviews)
      printf '%s' "$READING" | jq -r --arg id "$TASK_ID" --arg limit "$ASK_AFTER_RUNS" '
        "LIMIT OF REVIEWS — \($id) has had \(.reviews) reviews since the count started, "
          + "\(.runs_in_all) runs in all (ASK_AFTER_RUNS=\($limit)); nothing ran.",
        "   accepted by each review, oldest first: \(.accepted | map(tostring) | join(", "))",
        (.came_back[]
         | "   came back after its fix: \(.file):\(.line) (\(.category)), in \(.row) reviews "
           + "in a row (\(.runs | map(split("/") | last) | join(", ")))"),
        (if .not_fewer then "   they do not get fewer" else empty end)'
      if [ "$STOP_WHOSE" = converging ] && [ "$accepted" -eq 0 ]; then
        turn loop "no review accepted a finding, so the reviews are not what repeats: if a "\
"landing or /qa sends the task back each time, find that cause first — then run again with "\
"--past-limit, which runs once more and starts the count again"
      elif [ "$STOP_WHOSE" = converging ]; then
        turn loop "no finding came back after its fix: the reviews found different things, "\
"and each was fixed — run again with --past-limit, which runs once more and starts the count "\
"again"
      elif [ "$came_back" -gt 0 ]; then
        turn loop "a finding came back after its fix: find why the fix did not hold "\
"— the cause may be elsewhere than the finding points — then run again with --past-limit --because \"<why it came back, and what "\
"is different now>\""
      else
        turn loop "the findings differ and do not get fewer: judge whether the work moves "\
"toward the goal — each was a defect of its own and is fixed: run again "\
"with --past-limit --because \"<what moves>\"; each fix brings the next, or you cannot tell: "\
"the work does not converge, and that is a question, asked with the lines above"
      fi ;;
    finding)
      # Every row ends at the newest review, which need not be the newest run. A run's
      # diff.patch is the whole change that review saw, not one fix.
      printf '%s' "$READING" | jq -r --arg id "$TASK_ID" '
        "NOT CONVERGING — the fixes of \($id) do not close a finding of the review; nothing ran.",
        (.came_back[] | select(.row >= 3)
         | "   \(.file):\(.line) (\(.category)) `\(.quote)` was accepted in \(.row) reviews in "
           + "a row, each after a change of the work: "
           + (.runs | map(split("/") | last) | join(", "))),
        "   what it says: \([.came_back[] | select(.row >= 3) | .runs | last] | first)"
          + "/approved.json; the whole change as each review saw it: the diff.patch of each of "
          + "those runs — what a fix changed is what differs between two"'
      turn user:not-converging "the same finding came back after each of $((row - 1)) fixes "\
"— whether to go on trying, to stop the task here, or to rule that it is no problem (/policy); "\
"--past-limit --user-decided then runs once more"
      ;;
    case)
      if [ "$STOP_WHOSE" = user ]; then
        echo "NOT CONVERGING — the fixes of $TASK_ID do not close a case of /qa; nothing ran."
      else
        echo "STOPPED — a case of /qa failed on three works of $TASK_ID, each after a fix; "\
"nothing ran."
      fi
      while IFS=$'\t' read -r case_id times qa_runs passed; do
        [ -n "$case_id" ] || continue
        echo "   $case_id failed in $times /qa of this task, each on other work: $qa_runs"
        line="$(case_line "$case_id")"
        if [ -n "$line" ]; then
          echo "   what it expects: qa/test-cases.md:$line; what /qa saw each time: the "\
"report.md of each"
        else
          echo "   qa/test-cases.md has no $case_id; what /qa saw each time: the report.md "\
"of each"
        fi
        # At the user's stop a case no run passed the stop for is at its first stop.
        if [ "$STOP_WHOSE" = user ] && [ "$passed" = - ]; then
          first="${first:+$first, }$case_id"
          continue
        fi
        if [ -z "$cases" ]; then
          fixes=$((times - 1))
        else
          [ "$((times - 1))" -eq "$fixes" ] || more=" or more"
          [ "$((times - 1))" -ge "$fixes" ] || fixes=$((times - 1))
        fi
        cases="${cases:+$cases, }$case_id"
      done < <(printf '%s' "$READING" | jq -r '.qa_back[] | select(.times >= 3)
        | [.case, .times, (.runs | map(split("/") | last) | join(", ")),
           (.passed.run // "-")] | @tsv')
      if [ "$STOP_WHOSE" = user ]; then
        printf '%s' "$READING" | jq -r '"   since \(.case_passed.run | split("/") | last) passed "
          + "this stop" + (if .case_passed.user_decided == true then " with --user-decided"
              else ", with the loop'"'"'s reason: "
                + (.case_passed.because // "none is recorded" | gsub("\\s+"; " ")) end)'
        turn user:not-converging "$cases failed again after each of $fixes fixes$more "\
"since that run${first:+, and $first on three works for the first time} — whether to go on "\
"trying, to stop the task here, or to change what the case expects; --past-limit "\
"--user-decided then runs once more"
      else
        turn loop "read in those reports what /qa saw each time, and what each fix changed. "\
"Where each failure had another cause and no cause came back after its fix, run again with "\
"--past-limit --because \"<each cause, and its fix>\". Where a cause came back after its "\
"fix, the work does not converge: that is a question, asked with the lines above, and "\
"--past-limit --user-decided runs once more when they decided to go on. Three more works on "\
"which the case fails after this stop take --user-decided"
      fi
      ;;
    same-end-after-changes)
      what="$(what_failed "$newest" "$failed")"
      if [ "$STOP_WHOSE" = user ]; then
        echo "NOT CONVERGING — $TASK_ID ended the same way in $row more runs in a row, each "\
"after a change of the work, since "\
"$(printf '%s' "$READING" | jq -r '.passed.run | split("/") | last') passed this stop; nothing ran."
        echo "   $what ($(basename "$newest"))"
        printf '%s' "$READING" | jq -r '"   the loop'"'"'s reason then, which did not hold: "
          + (.passed.because // "none is recorded" | gsub("\\s+"; " "))'
        turn user:not-converging "the same check stayed red through the cause the loop found "\
"and $row more fixes — whether to go on trying, to stop the task here, or to change what is "\
"asked of it; --past-limit --user-decided then runs once more"
      else
        echo "STOPPED — $TASK_ID ended the same way in $row runs in a row, each after a "\
"change of the work; nothing ran."
        echo "   $what ($(basename "$newest"))"
        turn loop "the changes between those runs did not move it, and the script cannot tell "\
"fixes that do not close a failure from a machine that failed each time — a device that went "\
"away, a stale build, a service that was down: find the cause in the output of those runs and "\
"mend it, then run again with --past-limit --because \"<what the cause was, and what was done "\
"about it>\"; three more runs in a row that end this way after it, each after a change, show "\
"that the reason did not hold"
      fi ;;
    same-end)
      what="$(what_failed "$newest" "$failed")"
      echo "STOPPED — $TASK_ID ended the same way in "\
"$(printf '%s' "$READING" | jq -r '.same_end_row') runs in a row; nothing ran."
      echo "   $what ($(basename "$newest"))"
      turn loop "a retry does not mend it — find the cause in that output: in the code, "\
"fix it; in the machine, restore the tool or the device; then run again with --past-limit "\
"--because \"<what was mended>\""
      ;;
    runs)
      printf '%s' "$READING" | jq -r --arg id "$TASK_ID" --arg limit "$ASK_AFTER_RUNS" '
        {"gates-red": "gates red", "e2e-red": "end-to-end tests red",
         "no-harness": "no working end-to-end harness", "unusable": "an unusable review",
         "error": "an error"} as $words
        | "LIMIT OF RUNS — the last \(.no_review_row) runs of \($id) made no review "
          + "(ASK_AFTER_RUNS=\($limit)); nothing ran.",
        "   how they ended, oldest first: \(.ends | map($words[.] // .) | join("; "))"'
      turn loop "find what they share before another run, then run again with --past-limit "\
"--because \"<what was mended>\""
      ;;
  esac
}

# EPOCH is the count number: the highest one among the task's runs, one more for a
# --past-limit run. The reviews counted are the plain ones of the highest epoch, so the
# count depends neither on the order of the run directories — their names come from the
# local clock and the process id, and neither sorts by time reliably — nor on old run
# directories having been deleted.
EPOCH=null
REVIEWS_SO_FAR=0
STOP=-
STOP_WHOSE=-
PAST_LIMIT_KIND=""
if [ -n "$TASK_ID" ]; then
  # Runs of a task that landed are not the runs of a new task under its id: where the tree
  # records that a landing of the id committed with its review, the runs and the /qa
  # records made after it are read (task_landed_at, common.sh).
  LANDED_AT="$(task_landed_at "$TASK_ID")"
  RUNS="$(task_runs_json "$TASK_ID" "$LANDED_AT")" || {
    echo "the runs of $TASK_ID could not be read; nothing ran" >&2
    exit 1
  }
  # A /qa record that cannot be read, or one of the task that does not hold, is never read
  # as no failure: qa_records_of says which and what, and nothing runs.
  QA="$(qa_records_of "$TASK_ID" | qa_cases_of "$LANDED_AT")" && [ -n "$QA" ] || {
    echo "the /qa records of $TASK_ID could not be read: a qa.json is unreadable or not "\
"{task, failures: [{case: TC-nnn}]}, or its items do not hold; the line before this one says "\
"what; nothing ran" >&2
    exit 1
  }
  READING="$(task_reading "$RUNS" "$QA" "$ASK_AFTER_RUNS" "$(cases_moved "$TASK_ID")")" \
    && [ -n "$READING" ] || {
    echo "the runs of $TASK_ID could not be read; nothing ran" >&2
    exit 1
  }
  IFS=$'\t' read -r STOP STOP_WHOSE REVIEWS_SO_FAR EPOCH < <(printf '%s' "$READING" \
    | jq -r '[.stop // "-", .whose // "-", .reviews, .epoch] | @tsv')
elif [ "$PAST_LIMIT" = true ]; then
  echo "--past-limit needs --task-file: runs are counted per task" >&2
  exit 1
fi

# The act of the stop read above: --past-limit is held against the stop in force, or the stop
# is said and nothing runs. The caller asks it before it makes its run folder.
act_on_stop() {
  [ -n "$TASK_ID" ] || return 0
  if [ "$PAST_LIMIT" = true ]; then
    case "$STOP_WHOSE" in
      -)
        echo "--past-limit is only for a task at its limit: $TASK_ID has had "\
"$REVIEWS_SO_FAR of $ASK_AFTER_RUNS reviews, and $SCRIPT reads no circle — run without it" >&2
        exit 1 ;;
      user)
        [ "$USER_DECIDED" = true ] || {
          echo "this stop takes --user-decided: the work does not converge, and that is no "\
"decision of the loop — run without --past-limit to read it; --past-limit --user-decided "\
"runs once more" >&2
          exit 1
        }
        [ -z "$BECAUSE" ] || {
          echo "this stop takes --user-decided alone: --because is the loop's reason at a "\
"stop of its own, and nothing keeps words where the user decided — run again without it" >&2
          exit 1
        } ;;
      loop)
        if [ "$STOP" = same-end-after-changes ]; then
          [ "$USER_DECIDED" = false ] || {
            echo "this stop is the loop's: --user-decided is for a stop that is the user's, "\
"and nothing is theirs to decide here — find the cause and run again with --past-limit "\
"--because \"<what the cause was, and what was done about it>\"" >&2
            exit 1
          }
          [ -n "$BECAUSE" ] || {
            echo "--past-limit at this stop needs --because \"<what the cause was, and what "\
"was done about it>\" — run without --past-limit to read the stop" >&2
            exit 1
          }
        fi
        [ -n "$BECAUSE" ] || [ "$USER_DECIDED" = true ] || {
          if [ "$STOP" = case ]; then
            echo "--past-limit at this stop needs --because \"<each cause, and its fix>\" "\
"— run without --past-limit to read the stop" >&2
          else
            echo "--past-limit at this stop needs --because \"<what moves toward the "\
"goal>\" — run without --past-limit to read the stop" >&2
          fi
          exit 1
        } ;;
    esac
    EPOCH=$((EPOCH + 1))
    PAST_LIMIT_KIND="$STOP_WHOSE"
  elif [ "$STOP" != - ]; then
    # A circle, or the third stop of one task, is also a fault of the standards that led
    # there: it is filed while the loop goes on. One or two limits are an ordinary task.
    case "$STOP:$EPOCH" in
      reviews:[01] | runs:[01]) ;;
      *) echo "── this task goes in circles, or stops again and again: start an agent that runs"\
" /reflect on why, beside what the last line says" >&2 ;;
    esac
    say_stop
    exit 6
  fi
}

# The disk. Builds, simulators and recordings take gigabytes, and a disk that fills
# up stops the user's own work too, which they learn only when they come back. Below
# MIN_FREE_GB free, nothing runs; the run is not counted. Whose turn it is is read from
# what the loop left under runs: where that is as much as is missing, the loop deletes
# it; where it is less, only the user can free the disk. The measure is of all that is
# under runs, and the loop may delete only a part of it: the script
# cannot tell that part, so the loop's line ends with whose the stop is once nothing of it
# is left — the user's, in the words of that kind (turn_words).
MIN_FREE_GB="$(read_conf "$REVIEW_DIR/land.conf" MIN_FREE_GB 15)"
case "$MIN_FREE_GB" in
  ''|*[!0-9]*|??????*)
    echo "MIN_FREE_GB in $REVIEW_DIR/land.conf must be a whole number of gigabytes, "\
"not '$MIN_FREE_GB'" >&2
    exit 1 ;;
esac
FREE_GB=$(( $(df -Pk . | awk 'NR == 2 { print $4 }') / 1048576 ))
if [ "$FREE_GB" -lt "$MIN_FREE_GB" ]; then
  echo "DISK LOW — $FREE_GB GB free, $MIN_FREE_GB needed (MIN_FREE_GB); nothing ran." >&2
  MISSING_GB=$((MIN_FREE_GB - FREE_GB))
  LEFT_KB="$(du -sk "$REVIEW_DIR/runs" 2>/dev/null | awk 'NR == 1 { print $1 }')"
  case "$LEFT_KB" in ''|*[!0-9]*) LEFT_KB=0 ;; esac
  if [ "$LEFT_KB" -ge $((MISSING_GB * 1048576)) ]; then
    turn loop "delete what the loop left behind — recordings, frames, "\
"copies of the code and builds under $REVIEW_DIR/runs of tasks that landed — and run again. "\
"With nothing of that left to delete: $(turn_words user:only-theirs): free $MISSING_GB GB on "\
"this disk"
  else
    turn user:only-theirs "free $MISSING_GB GB on this disk: what the loop left under "\
"$REVIEW_DIR/runs takes only $((LEFT_KB / 1024)) MB"
  fi
  exit 1
fi

STANDARDS_VERSION="$(standards_version)"

# At LANDING=pr and merge the work is committed and its pull request open before the autotests and
# the review, and both are of the pull request: the task's work committed, the pull request open
# at HEAD. Each refusal says whose turn it is. Its URL goes into no prompt and into meta.json
# alone: the pull request holds what neither the reviewer nor the executor may see. --dry-run
# looks at the uncommitted work, as at push.
#
# When the host of the remote, or GitHub, gives no answer at all (exit 75, common.sh), the
# run is offline: it looks at the work here, from the base branch as last fetched and on the pull
# request this copy last heard (last_heard_pull), or none; the state and the head of the
# pull request are not asked. That HEAD is a commit of the task and that its work is
# committed are checked as ever. Nothing is posted then, and the run says what it owes:
# publish.sh alone sends it when GitHub answers (pr-post.sh owed).
case "$SCRIPT" in
  review.sh) REFUSED="REVIEW REFUSED"; ACT="review"; TO_DO="review" ;;
  *)         REFUSED="AUTOTESTS REFUSED"; ACT="run the autotests"; TO_DO="test" ;;
esac
pr_refuse() {
  halt 1 "$REFUSED — $1" "${2:-}" "${3:-}"
}
LANDING="$(landing_level "$REVIEW_DIR/land.conf")" || pr_refuse "$LANDING"
PR_URL=""
MERGE_BASE=""
OFFLINE=""
REMOTE_SILENT=0
if landing_opens_pull_request "$LANDING" && [ "$DRY_RUN" = false ]; then
  [ -n "$TASK_ID" ] || \
    pr_refuse "at LANDING=$LANDING the run is of the task's pull request: --task-file"
  [ -z "$BASE" ] || \
    pr_refuse "at LANDING=$LANDING the run is of the pull request, from its merge base: "\
"--base is for the levels below"
  REMOTE="$(resolve_remote "$REVIEW_DIR/land.conf")" || pr_refuse "$REMOTE"
  BASE_BRANCH="$(resolve_base_branch "$REVIEW_DIR/land.conf" "$REMOTE")"
  case $? in
    0) ;;
    75) OFFLINE="the remote $REMOTE"; REMOTE_SILENT=1 ;;
    *) pr_refuse "$BASE_BRANCH" ;;
  esac
  if [ "$REMOTE_SILENT" -eq 0 ]; then
    PROBLEM="$(publishing_problem "$REVIEW_DIR/land.conf" "$LANDING" "$REMOTE" "$BASE_BRANCH")"
    case $? in
      0) ;;
      75) if [ "$PROBLEM" = "$(remote_gives_no_answer "$REMOTE")" ]; then
            OFFLINE="the remote $REMOTE"; REMOTE_SILENT=1
          else
            OFFLINE=GitHub
          fi ;;
      *) pr_refuse "$PROBLEM" ;;
    esac
  fi
  BRANCH="$(current_branch)"
  [ -n "$BRANCH" ] || pr_refuse "HEAD is detached — there is no pull request to look at"
  UNCOMMITTED="$(uncommitted_task_work)"
  [ -z "$UNCOMMITTED" ] || \
    pr_refuse "the task's work is not committed: $(printf '%s\n' "$UNCOMMITTED" | tr '\n' ' ')"\
"— commit it with land.sh first, which also publishes it"
  [ "$(task_id_of "$(git rev-list -1 --no-merges --first-parent HEAD)")" = "$TASK_ID" ] || \
    pr_refuse "HEAD is no commit of $TASK_ID — commit it with land.sh first"
  if [ "$REMOTE_SILENT" -eq 1 ] || \
     ! git fetch -q "$REMOTE" "+refs/heads/$BASE_BRANCH:refs/remotes/$REMOTE/$BASE_BRANCH"; then
    [ "$REMOTE_SILENT" -eq 1 ] || connection_lost "$REMOTE" || \
      pr_refuse "could not read $BASE_BRANCH from $REMOTE; git says why above"
    OFFLINE="the remote $REMOTE"; REMOTE_SILENT=1
    git show-ref --verify --quiet "refs/remotes/$REMOTE/$BASE_BRANCH" || \
      pr_refuse "$(remote_gives_no_answer "$REMOTE"), and its $BASE_BRANCH was never fetched here"
  fi
  if [ -z "$OFFLINE" ]; then
    PULL_REQUEST="$(pull_request_of "$(remote_repository "$REMOTE")" "$BRANCH" "$BASE_BRANCH" all)"
    if [ $? -ne 0 ]; then
      github_lost "$(remote_repository "$REMOTE")" || \
        pr_refuse "gh could not say whether $BRANCH has a pull request into $BASE_BRANCH"
      OFFLINE=GitHub
    fi
  fi
fi
if [ -n "$OFFLINE" ]; then
  PR_URL="$(last_heard_pull "$TASK_ID" "$BRANCH")"
  MERGE_BASE="$(git merge-base "refs/remotes/$REMOTE/$BASE_BRANCH" HEAD)" || \
    pr_refuse "HEAD has no commit in common with $BASE_BRANCH of $REMOTE"
  echo "── $OFFLINE gives no answer: going on here, from $BASE_BRANCH as last fetched "\
"($(git rev-parse --short "refs/remotes/$REMOTE/$BASE_BRANCH")); the run is posted when it "\
"answers (publish.sh alone)"
elif landing_opens_pull_request "$LANDING" && [ "$DRY_RUN" = false ]; then
  PR_URL="$(printf '%s' "$PULL_REQUEST" | jq -r '.url // ""')"
  PR_HEAD="$(printf '%s' "$PULL_REQUEST" | jq -r '.headRefOid // ""')"
  case "$(printf '%s' "$PULL_REQUEST" | jq -r '.state // ""')" in
    OPEN) heard pull "$BRANCH" "$PR_URL" ;;
    CLOSED) pr_refuse "$PR_URL was closed without a merge" \
              user:only-theirs "reopen it, or say that the task ends here" ;;
    *) pr_refuse "$BRANCH has no open pull request into $BASE_BRANCH" \
         loop "run publish.sh alone: it opens the pull request, or says what stops it; then "\
"$ACT again" ;;
  esac
  if [ "$PR_HEAD" != "$(git rev-parse HEAD)" ]; then
    git merge-base --is-ancestor "$PR_HEAD" HEAD 2>/dev/null && \
      pr_refuse "the head of $PR_URL is behind HEAD — run publish.sh alone, then $ACT again"
    pr_refuse "the head of $PR_URL is $PR_HEAD, which HEAD does not contain" \
      user:only-theirs "bring the two together: that commit was pushed to $BRANCH from elsewhere"
  fi
  MERGE_BASE="$(git merge-base "refs/remotes/$REMOTE/$BASE_BRANCH" HEAD)" || \
    pr_refuse "HEAD has no commit in common with $BASE_BRANCH of $REMOTE"
fi

# ---------------------------------------------------------------------------
# The change both look at
# ---------------------------------------------------------------------------
# By default the change is exactly what landing would commit: the
# uncommitted work. Reviewing from a merge base instead would re-review tasks
# that already landed on this branch, and their findings could never be resolved
# — land.sh does not see those files as changed, so it would refuse forever.
# --base <ref> widens the review to a whole branch for a final pass; landing
# still only ever commits the uncommitted work. At the pull request levels the work
# is committed first, and the branch holds this task alone — land.sh refuses another
# task's commits on it — so the review is of the pull request, from its merge base.
if [ -n "$BASE" ]; then
  DIFF_FROM="$(git merge-base "$BASE" HEAD)" || exit 1
elif [ -n "$MERGE_BASE" ]; then
  DIFF_FROM="$MERGE_BASE"
else
  DIFF_FROM="HEAD"
fi
DIFF_FROM_COMMIT="$(git rev-parse --verify -q "$DIFF_FROM^{commit}")" || DIFF_FROM_COMMIT=""
WORK_TREE="$(work_tree_id)" || WORK_TREE=""
FINGERPRINT="$(tree_fingerprint)"
# `.review/` is pipeline bookkeeping, not task code: land.sh never stages it as task
# work, so the reviewer must not spend findings on it either. The same goes for the
# tracker, which lands with the task but is not its code, and for the owner's files
# (common.sh), the decision logs and the policy, which land beside it only with
# WITH_RECORDS=yes and are then named to the reviewer (review.sh). The end-to-end harness
# is the exception: it lands with the task that changes it, so it is reviewed.
# Untracked files are invisible to `git diff` but land.sh will commit them, so
# a whole new source file would otherwise be committed with no review at all.
the_change() {
  local untracked
  git -c core.quotePath=false diff "$DIFF_FROM" -- . "${NOT_TASK_WORK[@]}"
  git -c core.quotePath=false diff "$DIFF_FROM" -- "${HARNESS[@]}"
  while IFS= read -r untracked; do
    [ -n "$untracked" ] || continue
    git -c core.quotePath=false diff --no-index -- /dev/null "$untracked" 2>/dev/null
  done < <(new_names | only_task_work; new_names "${HARNESS[@]}")
  # A diff of an untracked file against nothing exits 1.
  return 0
}
if [ "$(the_change | wc -c)" -eq 0 ]; then
  echo "no changes against ${BASE:-${MERGE_BASE:-HEAD}} — nothing to $TO_DO"
  exit 0
fi

# ---------------------------------------------------------------------------
# The record of the run
# ---------------------------------------------------------------------------

# start_run <kind> <json>: makes the folder of the run, RUN_DIR, and its meta.json, with the
# fields of <json> beside the common ones. `kind` is autotests or review; a run made before the
# two were apart has none. `time` orders the runs of a task (M1 of the merge takes the newest),
# and `head`, `pr_url` and `merge_base` say what it looked at, at the pull request levels.
# `work_tree` and `diff_from` are the work and what it is compared with, as git objects. `end`,
# `exit` and `stage` say how the run ended, and `count` which review of the ASK_AFTER_RUNS it
# made: they are written when it ends (record_end). What a run with --past-limit passed: `stop`
# names the stop, `past_limit_kind` whose it was — user, loop, or converging where the script read
# that the work converges — `because` is the loop's reason, and `user_decided` is true when the
# user decided to go on. All four are null on a plain run. `offline` is true when the remote
# or GitHub gave no answer and the run was made here, on the pull request last heard.
start_run() {
  # Second precision alone collides when two passes run back to back.
  RUN_DIR="$REVIEW_DIR/runs/$(date +%Y%m%dT%H%M%S)-$$"
  mkdir -p "$RUN_DIR" || exit 1
  jq -n --arg kind "$1" --argjson more "$2" --arg base "${BASE:-HEAD}" \
        --arg fingerprint "$FINGERPRINT" --arg task "$TASK_FILE" \
        --arg task_id "$TASK_ID" --argjson past_limit "$PAST_LIMIT" \
        --argjson epoch "$EPOCH" --arg limit_kind "$PAST_LIMIT_KIND" --arg stop "$STOP" \
        --arg because "$BECAUSE" --argjson user_decided "$USER_DECIDED" \
        --arg standards "$STANDARDS_VERSION" \
        --argjson cases "$(if [ "$PAST_LIMIT" = true ] && [ "$STOP" = case ]; then
            printf '%s' "$READING" | jq -c '[.qa_back[] | select(.times >= 3) | .case]'
          else echo null; fi)" \
        --arg head "$(git rev-parse HEAD)" --arg pr_url "$PR_URL" --arg merge_base "$MERGE_BASE" \
        --argjson offline "$([ -n "$OFFLINE" ] && echo true || echo false)" \
        --arg work_tree "$WORK_TREE" --arg diff_from "$DIFF_FROM_COMMIT" \
        'def or_null: if . == "" then null else . end;
         {kind: $kind, base: $base, tree_fingerprint: $fingerprint,
          work_tree: ($work_tree | or_null), diff_from: ($diff_from | or_null),
          task_file: ($task | or_null), task: ($task_id | or_null),
          past_limit: $past_limit, epoch: $epoch, count: null, time: now, head: $head,
          pr_url: ($pr_url | or_null), merge_base: ($merge_base | or_null),
          offline: $offline, standards: ($standards | or_null),
          end: null, exit: null, stage: null,
          past_limit_kind: ($limit_kind | or_null),
          stop: (if $past_limit then $stop else null end),
          because: ($because | or_null), cases: $cases,
          user_decided: (if $user_decided then true else null end)} + $more' \
    >"$RUN_DIR/meta.json" || exit 1
  # While the run goes on, which process it is, of which copy: stop.sh ends that one alone.
  jq -n --argjson pid "$$" --arg started "$(process_started "$$")" \
    --arg root "$(git rev-parse --show-toplevel)" \
    '{pid: $pid, pid_started: $started, root: $root}' >"$RUN_DIR/running.json" || exit 1
  # A run that is stopped ends by its own way out, as stopped: its end is recorded so.
  trap 'exit 143' TERM
}

# in_meta <run> <options of jq> <filter>: changes the record of a run.
in_meta() {
  local meta="$1/meta.json"
  shift
  jq "$@" "$meta" >"$meta.new" 2>/dev/null && mv "$meta.new" "$meta" && return 0
  rm -f "$meta.new"
  echo "   how the run ended could not be written into $meta" >&2
}

# How the run ended, written into its meta.json whatever ends it: the next run of the task
# reads there what repeats (task_runs_json). STAGE is how far the run came — gates and e2e of the
# autotests; reviewer, verify, maintainer and triage of a review — and END what it came to, set
# where the script knows it: passed, gates-red, e2e-red, environment, no-test or no-harness of the
# autotests; clean, findings, escalations or unusable of a review. A run that ends anywhere
# else — an agent's answer that does not hold, a gate runner that did not run, end-to-end
# tests that changed the tree, a signal — ended in an error. record_end <exit> [<json>], with
# more fields to write.
STAGE=""
END=""
record_end() {
  local more="${2:-}"
  rm -f "$RUN_DIR/running.json"
  in_meta "$RUN_DIR" --arg ending "${END:-error}" --argjson exit "$1" --arg stage "$STAGE" \
    --argjson more "${more:-null}" \
    '.end = $ending | .exit = $exit | .stage = (if $stage == "" then null else $stage end) | . + $more'
}

# What repeats, said at the end of a run, with this run among those read: a finding its
# review accepted again after a change of the work, and an end that is the same as that of
# the run before. A third time in a row the next run stops.
say_what_repeats() {
  local this runs reading row before failed passed
  [ -n "$TASK_ID" ] || return 0
  this="$(task_run_json "$RUN_DIR" 2>/dev/null)" || return 0
  runs="$(printf '[%s, [%s]]' "$RUNS" "$this" | jq -c 'add' 2>/dev/null)" || return 0
  reading="$(task_reading "$runs" "$QA" "$ASK_AFTER_RUNS" "$(cases_moved "$TASK_ID")" \
    2>/dev/null)" || return 0
  case "$END" in
    findings | escalations)
      printf '%s' "$reading" | jq -r '
        (.came_back[] | "   again after a change: \(.id) \(.file):\(.line) — also accepted in "
           + (.runs[:-1] | map(split("/") | last) | join(", "))),
        (if any(.came_back[]; .row >= 3)
         then "   that is \([.came_back[].row] | max) reviews in a row: the next run "
              + "stops and says whose turn it is"
         elif (.came_back | length) > 0
         then "   a third time in a row the next run stops"
         else empty end)' ;;
  esac
  IFS=$'\t' read -r row before failed passed < <(printf '%s' "$reading" | jq -r '
    [.same_end_row, (.same_end_runs[-2] // "-" | split("/") | last), .newest.failed // "-",
     (.passed.run // "-")] | @tsv')
  # This run passed the stop of the same end after changes, and ended that way again.
  if [ "${row:-0}" -eq 0 ] && [ "$passed" = "$RUN_DIR" ]; then
    echo "── the same end as before this stop was passed: "\
"$(what_failed "$RUN_DIR" "$failed"); three more times in a row and the next run stops again"
    return 0
  fi
  [ "${row:-0}" -ge 2 ] || return 0
  if [ "$row" -eq 2 ]; then
    echo "── the same end as the run before ($before): $(what_failed "$RUN_DIR" "$failed"); "\
"a third time in a row the next run stops"
  else
    echo "── the same end as the $((row - 1)) runs before: "\
"$(what_failed "$RUN_DIR" "$failed"); the next run stops and says whose turn it is"
  fi
}
