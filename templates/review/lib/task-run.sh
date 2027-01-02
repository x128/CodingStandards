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
AGAIN=false
DRY_RUN=false
SHARED_ROOT=""
SHARED_STACK=""

while [ $# -gt 0 ]; do
  case "$SCRIPT:$1" in
    *:--base) require_value "--base" $#; BASE="$2"; shift 2 ;;
    review.sh:--threshold) require_value "--threshold" $#; THRESHOLD_CLI="$2"; shift 2 ;;
    *:--task-file) require_value "--task-file" $#; TASK_FILE="$2"; shift 2 ;;
    *:--past-limit) PAST_LIMIT=true; shift ;;
    *:--because) require_value "--because" $#; BECAUSE_GIVEN=true; BECAUSE="$2"; shift 2 ;;
    autotests.sh:--shared-stack)
      [[ $# -ge 3 && ( $2 == local || $2 =~ ^[1-9][0-9]*$ ) && -d $3 ]] || {
        echo "Use --shared-stack <number|local> <group-worktree>" >&2; exit 1
      }
      SHARED_STACK=$2
      SHARED_ROOT=$(abspath "$3") || exit 1
      shift 3 ;;
    autotests.sh:--again) AGAIN=true; shift ;;
    *:--dry-run) DRY_RUN=true; shift ;;
    *) echo "unknown argument: $1" >&2; exit 1 ;;
  esac
done

# What passes a stop goes with --past-limit alone: the reason to go on. It is read without
# the blanks around it, so one made of blanks is none.
BECAUSE="${BECAUSE#"${BECAUSE%%[![:space:]]*}"}"
BECAUSE="${BECAUSE%"${BECAUSE##*[![:space:]]}"}"
if [ -n "$SHARED_STACK" ] && [ "$AGAIN" = true ]; then
  echo "To repeat device tests, run --again on the group before sharing its new result." >&2
  exit 1
fi
if [ "$PAST_LIMIT" = false ]; then
  [ "$BECAUSE_GIVEN" = false ] || { echo "--because goes with --past-limit" >&2; exit 1; }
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
if [[ "$PWD" == */review-copy-*/work ]]; then
  REVIEW_OUTPUTS="$(python3 -B "$LIB_DIR/copies.py" scratch)" || exit 1
  if [ -n "$REVIEW_OUTPUTS" ]; then export REVIEW_OUTPUTS; else unset REVIEW_OUTPUTS; fi
fi

# Whether the project's copy of the standards is behind their origin, so that the loop learns it
# is time for the update (/next, "What goes to the user"; update.sh). Only where
# the standards are a repository inside the project. With no network, or nothing new, nothing is
# said. No stop: the run goes on, so the line is no turn line (turn, common.sh) and comes
# before the run's own. The fetch never asks for a password, and where `timeout` is there it is
# given 20 s.
say_whether_standards_behind() {
  local standards behind changed bound="" here commits="commits"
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
  } >&2
}
[ "$SCRIPT" != autotests.sh ] || say_whether_standards_behind

if uses_claude_delivery && [ "$(landing_level .review/land.conf)" = merge ]; then
  python3 "$LIB_DIR/permissions.py" >&2 ||
    echo "Incomplete Claude delivery update. Reapply it with device.sh allowed and direct shutdown denied." >&2
fi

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
#                          place in three changed reviews in the current series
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
# (turn). No stop here is the user's: whether to try again, and how, is no choice about
# the product. Where the fixes do not close a thing the work is `stuck`, and the way on is
# another one, found by an agent that did not make the fixes, with a new assessment
# (stuck_words). So is a finding in a circle. A case in a circle is at its first stop
# only to be looked into — one case names several things the user sees, and three
# failures may be three defects, each fixed — and stuck after three more works on
# which it fails. Gates or end-to-end tests that stayed red the same way while the work
# changed each time are looked into the first time as well: the script cannot tell fixes
# that do not close a failure from a device that went away each time, a stale build or a
# service that was down, and the loop has the logs. It passes that stop with the
# cause it found, --past-limit --because <why>. Three more runs in a row with that end
# after such a pass, each after a change, show that the reason did not hold. Where the script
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
     (if .stop == "finding" then ([.came_back[].current] | max) else .same_end_changed end),
     (.came_back | length), (.accepted | add // 0)] | @tsv')
  case "$STOP" in
    reviews)
      printf '%s' "$READING" | jq -r --arg id "$TASK_ID" --arg limit "$ASK_AFTER_RUNS" '
        "LIMIT OF REVIEWS — \($id) has had \(.reviews) reviews since the count started, "
          + "\(.runs_in_all) runs in all (ASK_AFTER_RUNS=\($limit)); nothing ran.",
        "   accepted by each review, oldest first: \(.accepted | map(tostring) | join(", "))",
        (.came_back[]
         | "   nearby findings: \(.file):\(.line) (\(.category)), in \(.row) reviews "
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
        turn loop "compare nearby findings: check whether a fix failed "\
"— the cause may be elsewhere than the finding points — then run again with --past-limit --because \"<why it came back, and what "\
"is different now>\""
      else
        turn loop "the findings differ and do not get fewer: judge whether the work moves "\
"toward the goal — each was a defect of its own and is fixed: run again "\
"with --past-limit --because \"<what moves>\"; each fix brings the next, or you cannot tell: "\
"$(stuck_words)"
      fi ;;
    finding)
      # Every row ends at the newest review, which need not be the newest run. A run's
      # diff.patch is the whole change that review saw, not one fix.
      printf '%s' "$READING" | jq -r --arg id "$TASK_ID" '
        "CHECK REPEATS — nearby findings in three reviews of \($id); nothing ran.",
        (.came_back[] | select(.current >= 3) | .history[]
         | "   series \(.epoch) \(.run) \(.id) \(.file):\(.line) (\(.category)) `\(.quote)`"),
        "   Read each approved.json and compare successive whole changes (diff.patch). Proximity alone "
          + "does not establish the same defect."'
      turn loop "compare each scenario before deciding. $(stuck_words)"
      ;;
    case)
      if [ "$STOP_WHOSE" = stuck ]; then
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
        # Where the work is stuck, a case no run passed the stop for is at its first stop.
        if [ "$STOP_WHOSE" = stuck ] && [ "$passed" = - ]; then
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
      if [ "$STOP_WHOSE" = stuck ]; then
        printf '%s' "$READING" | jq -r '"   since \(.case_passed.run | split("/") | last) passed "
          + (if .case_passed.user_decided then "this stop by a prior user decision"
             else "this stop, with the loop'"'"'s reason: "
               + (.case_passed.because // "none is recorded" | gsub("\\s+"; " ")) end)'
        turn loop "$cases failed again after each of $fixes fixes$more "\
"since that run${first:+, and $first on three works for the first time}. $(stuck_words)"
      else
        turn loop "read in those reports what /qa saw each time, and what each fix changed. "\
"Where each failure had another cause and no cause came back after its fix, run again with "\
"--past-limit --because \"<each cause, and its fix>\". Where a cause came back after its "\
"fix: $(stuck_words)"
      fi
      ;;
    same-end-after-changes)
      what="$(what_failed "$newest" "$failed")"
      if [ "$STOP_WHOSE" = stuck ]; then
        echo "NOT CONVERGING — $TASK_ID ended the same way in $row more runs in a row, each "\
"after a change of the work, since "\
"$(printf '%s' "$READING" | jq -r '.passed.run | split("/") | last') passed this stop; nothing ran."
        echo "   $what ($(basename "$newest"))"
        printf '%s' "$READING" | jq -r '"   the loop'"'"'s reason then, which did not hold: "
          + (.passed.because // "none is recorded" | gsub("\\s+"; " "))'
        turn loop "the same check stayed red through the cause the loop found and $row more "\
"fixes. $(stuck_words)"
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
"{task, failures: [{case: TC-id}]}, or its items do not hold; the line before this one says "\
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
      stuck)
        [ -n "$BECAUSE" ] || {
          echo "--past-limit at this stop needs --because \"<the cause found anew, and what is "\
"done another way>\" — run without --past-limit to read the stop" >&2
          exit 1
        } ;;
      loop)
        if [ "$STOP" = same-end-after-changes ]; then
          [ -n "$BECAUSE" ] || {
            echo "--past-limit at this stop needs --because \"<what the cause was, and what "\
"was done about it>\" — run without --past-limit to read the stop" >&2
            exit 1
          }
        fi
        [ -n "$BECAUSE" ] || {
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
# MIN_FREE_GB free, retry cleanup of finished work and measure again before stopping.
MIN_FREE_GB="$(read_conf "$REVIEW_DIR/land.conf" MIN_FREE_GB 15)"
case "$MIN_FREE_GB" in
  ''|*[!0-9]*|??????*)
    echo "MIN_FREE_GB in $REVIEW_DIR/land.conf must be a whole number of gigabytes, "\
"not '$MIN_FREE_GB'" >&2
    exit 1 ;;
esac
FREE_GB=$(( $(df -Pk . | awk 'NR == 2 { print $4 }') / 1048576 ))
if [ "$FREE_GB" -lt "$MIN_FREE_GB" ] && [ "$DRY_RUN" = false ]; then
  python3 -B "$LIB_DIR/copies.py" "$(device_lock_dir "$REVIEW_DIR/land.conf")" retry >&2 ||
    echo "Cleanup incomplete, checking free space again" >&2
  FREE_GB=$(( $(df -Pk . | awk 'NR == 2 { print $4 }') / 1048576 ))
fi
if [ "$FREE_GB" -lt "$MIN_FREE_GB" ]; then
  echo "DISK LOW — $FREE_GB GB free, $MIN_FREE_GB needed (MIN_FREE_GB); nothing ran." >&2
  MISSING_GB=$((MIN_FREE_GB - FREE_GB))
  python3 -I -B "$LIB_DIR/session_outputs.py" "$REVIEW_DIR/runs" >&2 || echo "Session inventory incomplete." >&2
  turn loop "review space used by completed tasks under $REVIEW_DIR/runs. "\
"Check recordings, frames, copies and builds of landed tasks before cleanup. "\
"Identify large session outputs by task ID, never by newest log. "\
"Never read a running command’s own output to diagnose its growth. "\
"Compare allocated sizes from metadata and confirm which command owns it before acting. "\
"Preserve active work and evidence. If safe cleanup cannot free $MISSING_GB GB, continue "\
"independent work and report what remains."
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
# A temporary group has no PR. Its run is usable only through verify-stack on every member.
if landing_opens_pull_request "$LANDING" && [ "$SCRIPT" = autotests.sh ] && [ -n "$BASE" ] && [ -z "$SHARED_STACK" ] &&
   [ "$TASK_FILE" = "$PROJECT_ROOT/.review/current-task.json" ] &&
   jq -e --arg base "$BASE" '.base == $base and (.members | type == "array" and length > 1)' \
     "$TASK_FILE" >/dev/null 2>&1; then
  [ "$(current_branch)" = "task/$TASK_ID" ] && [ -z "$(git status --porcelain)" ] &&
    [ "$(git rev-parse --verify HEAD^)" = "$BASE" ] ||
    pr_refuse "check the clean, committed group on its recorded base"
elif landing_opens_pull_request "$LANDING" && [ "$DRY_RUN" = false ]; then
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
  dependency_target "$BASE_BRANCH" "$BRANCH" review || pr_refuse "verify the predecessor PR"
  BASE_BRANCH="$PR_TARGET"
  if [ -n "$SHARED_STACK" ] || [ "$SCRIPT" = review.sh ]; then
    BASE_BRANCH=$(member_target "$TASK_ID" "$BASE_BRANCH" "$SHARED_ROOT" "$SHARED_STACK") ||
      pr_refuse "the shared run no longer identifies this PR and its base"
  fi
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
  [ -z "$TARGET_TIP" ] || [ "$TARGET_TIP" = "$(git rev-parse "refs/remotes/$REMOTE/$BASE_BRANCH")" ] ||
    pr_refuse "PR target changed during fetch. Recheck the dependency."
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
  MERGE_BASE="$(git merge-base "${TARGET_TIP:-refs/remotes/$REMOTE/$BASE_BRANCH}" HEAD)" || \
    pr_refuse "HEAD has no commit in common with $BASE_BRANCH of $REMOTE"
  echo "── $OFFLINE gives no answer: going on here, from $BASE_BRANCH as last fetched "\
"($(git rev-parse --short "refs/remotes/$REMOTE/$BASE_BRANCH")); the run is posted when it "\
"answers (publish.sh alone)"
elif [ -z "$BASE" ] && landing_opens_pull_request "$LANDING" && [ "$DRY_RUN" = false ]; then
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
  MERGE_BASE="$(git merge-base "${TARGET_TIP:-refs/remotes/$REMOTE/$BASE_BRANCH}" HEAD)" || \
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
# is committed first. Review this task alone from its verified PR target.
if [ -n "$BASE" ]; then
  DIFF_FROM="$(git merge-base "$BASE" HEAD)" || exit 1
elif [ -n "$MERGE_BASE" ]; then
  DIFF_FROM="$MERGE_BASE"
else
  DIFF_FROM="HEAD"
fi
DIFF_FROM_COMMIT="$(git rev-parse --verify -q "$DIFF_FROM^{commit}")" || DIFF_FROM_COMMIT=""
SNAPSHOT="$(tree_fingerprint --with-tree)" || {
  echo "Could not read the work for this run. Resolve the Git error above and retry." >&2
  exit 1
}
read -r WORK_TREE FINGERPRINT <<<"$SNAPSHOT"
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
# names the stop, `past_limit_kind` its kind — loop, stuck, or converging where the script read
# that the work converges — and `because` is the reason given.
# All three are null on a plain run. `offline` is true when the remote
# or GitHub gave no answer and the run was made here, on the pull request last heard.
start_run() {
  # Second precision alone collides when two passes run back to back.
  RUN_DIR="$REVIEW_DIR/runs/$(date +%Y%m%dT%H%M%S)-$$"
  mkdir -p "$RUN_DIR" || exit 1
  jq -n --arg kind "$1" --argjson more "$2" --arg base "${BASE:-HEAD}" \
        --arg fingerprint "$FINGERPRINT" --arg task "$TASK_FILE" \
        --argjson delivery "$(if batch_task "$TASK_FILE"; then
          jq -c --argjson group "$(shared_selection "$TASK_FILE")" '
            {batch:true, task_scope:.scope} + (if $group then {shared:$group} else {} end)' "$TASK_FILE"; else echo '{}'; fi)" \
        --arg task_id "$TASK_ID" --argjson past_limit "$PAST_LIMIT" \
        --argjson epoch "$EPOCH" --arg limit_kind "$PAST_LIMIT_KIND" --arg stop "$STOP" \
        --arg because "$BECAUSE" \
        --arg standards "$STANDARDS_VERSION" \
        --argjson cases "$(if [ "$PAST_LIMIT" = true ] && [ "$STOP" = case ]; then
            printf '%s' "$READING" | jq -c '[.qa_back[] | select(.times >= 3) | .case]'
          else echo null; fi)" \
        --arg head "$(git rev-parse HEAD)" --arg pr_url "$PR_URL" --arg merge_base "$MERGE_BASE" \
        --argjson offline "$([ -n "$OFFLINE" ] && echo true || echo false)" \
        --arg work_tree "$WORK_TREE" --arg diff_from "$DIFF_FROM_COMMIT" \
        'def or_null: if . == "" then null else . end;
         $delivery + {kind: $kind, base: $base, tree_fingerprint: $fingerprint,
          work_tree: ($work_tree | or_null), diff_from: ($diff_from | or_null),
          task_file: ($task | or_null), task: ($task_id | or_null),
          past_limit: $past_limit, epoch: $epoch, count: null, time: now, head: $head,
          pr_url: ($pr_url | or_null), merge_base: ($merge_base | or_null),
          offline: $offline, standards: ($standards | or_null),
          end: null, exit: null, stage: null,
          past_limit_kind: ($limit_kind | or_null),
          stop: (if $past_limit then $stop else null end),
          because: ($because | or_null), cases: $cases} + $more' \
    >"$RUN_DIR/meta.json" || exit 1
  # Bind the running process to the same checkout and session as its devices.
  local run_owner
  # A missing identity must not block device-free work. stop.sh cannot claim this run.
  run_owner="$(manual_owner)" || run_owner=null
  jq -n --argjson pid "$$" --arg started "$(process_started "$$")" \
    --arg root "$(git rev-parse --show-toplevel)" \
    --argjson owner "$run_owner" '{pid: $pid, pid_started: $started, root: $root, owner: $owner}' \
    >"$RUN_DIR/running.json" || exit 1
  if [ -f ../retiring ] && [[ "$PWD" == */review-copy-*/work ]]; then
    rm -f "$RUN_DIR/running.json"
    echo "This copy is retiring. Use another worktree." >&2
    exit 1
  fi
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
        (.prior_series[] | "   compare across series (possible regression): "
           + ([.before,.now] | map("\(.run) \(.id) \(.file):\(.line) `\(.quote)`") | join(" -> "))),
        (.came_back[] | "   again after a change: \(.id) \(.file):\(.line) — near findings in "
           + (.runs[:-1] | map(split("/") | last) | join(", "))),
        (if any(.came_back[]; .current >= 3)
         then "   that is \([.came_back[].current] | max) reviews in a row: the next run "
              + "stops and says whose turn it is"
         elif any(.came_back[]; .current == 2)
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
