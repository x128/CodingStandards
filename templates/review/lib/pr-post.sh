#!/usr/bin/env bash
#
# pr-post.sh — the loop's posts on the pull request of a task, at LANDING=pr and merge;
# its command qa says at every level what a /qa left, and whose turn it is, and its
# command work which work is there to check.
#
# Runs FROM THE SUBMODULE and is deliberately NOT overridable, for the reason
# publish.sh is not. It is the only script that writes to the pull request apart from
# its creation and its merge, which are publish.sh's. It has no code path for push,
# commit or merge, and writes no file of the tree: only its records under .review/runs.
# Every gh call names the repository of REMOTE. Every post starts with a hidden marker,
# <!-- loop:<what> -->: gh is logged in as the person, so the marker is how the loop
# and publish.sh tell the loop's posts from what people wrote. It counts only at the
# start of a post: a person's text that quotes it is still the person's. A report of
# /qa over 60 000 characters goes in several comments; any other text over 65 000
# characters is cut, with a line naming the local file that holds it whole.
#
# Commands:
#   run <run-dir>        one review of the run at the commit it reviewed, then the
#                        statuses: in its body the summary — which review of
#                        ASK_AFTER_RUNS it made, or that it made none, or what passed the
#                        stop of a run with --past-limit,
#                        the models, each gate with its result, seconds, summary line and
#                        the end of its output, the end-to-end tests of each platform, the
#                        findings by what became of them, those dropped with why, the
#                        tokens and the cost — and one comment on the line of each verified
#                        finding, with its triage. A finding off the pull request's diff
#                        goes into the body. pr-review.json and pr-comments.json in the run
#                        record it: run again, it finds the review it posted, and posts no
#                        second one. review.sh calls it after every run at these levels.
#   answers <run-dir>    each answer of <run>/answers.json and escalations-answered.json
#                        as a reply to its finding's comment, recorded in
#                        answers-posted.json and never posted twice; then the statuses
#                        and the description
#   reply <comment-id> <answer> <text-file>
#                        the loop's answer to what a person wrote on the pull request — a
#                        comment, a review or a comment on a line, by its id: fixed,
#                        not-a-problem, other-task, unsettled, or user, the user's own
#                        decision in their words. Only fixed and user settle it for the
#                        merge (common.sh, people_comments_open). Never posted twice.
#                        Without GitHub it is kept, for publish.sh alone to send (owed),
#                        when pr-post.sh comments showed that comment here: which comment,
#                        as it was read, the answer and the text file — never their words
#   comments             reads what people wrote that is not settled and shows it whole,
#                        with its id, author and place — the line of a file, a review, or
#                        the pull request — and whose turn it is: the loop's while it is
#                        not answered or answered unsettled; reply answers it in its
#                        thread. It keeps a digest of each comment it showed, and nothing
#                        else (common.sh, COMMENTS_SEEN)
#   work                 reads only, at every level: {work, head} — the fingerprint of
#                        the work now and HEAD, for /qa to record in qa.json; below the
#                        pull request levels that is all, and nothing is asked of the
#                        remote. At pr and merge: merge_base too, the merge base, which a
#                        /qa of the whole pull request records as since; it asks for no
#                        pull request, and when the remote gives no answer the merge base
#                        is of the base branch as last fetched
#   qa <qa-dir>          at every level, before anything is asked of the remote: checks
#                        <qa-dir>/qa.json (common.sh, qa_record_fault), keeps beside it,
#                        once, a digest of the words of each case it failed (cases.json:
#                        the landing compares the words with it) and prints what the
#                        /qa left and whose turn each thing is (qa_left) — a failing case
#                        with its words, its test and the loop's next step, what is
#                        unproven or not checked, what is put off until after the
#                        merge, with the check that is made then — it holds no merge —
#                        and what the app does that nothing written describes, the one
#                        question that holds nothing. Below the pull request levels
#                        that is all. At pr and merge: <qa-dir>/report.md as a comment,
#                        once; then the statuses and the description
#   after-merge <folder> the report of the checks a merged task owed,
#                        <folder>/report.md, as one comment on the pull request that
#                        was merged, which <folder>/owed.json names (publish.sh writes
#                        it after the merge); recorded in <folder>/pr-comment.json and
#                        never posted twice. It asks neither for the task of HEAD nor
#                        for an open pull request: HEAD is on the base branch by then.
#                        publish.sh calls it before a later merge (M10)
#   statuses             at HEAD: loop/<gate>, loop/e2e-<platform>, loop/review and
#                        loop/qa, from the newest review run and /qa of the task if they
#                        checked the work as it is now — by the same checks as the merge
#                        (common.sh) — and pending otherwise
#   body [--to <file>]   the description: the task, its exit criteria and scope, its
#                        review runs and /qa runs, and the trailers of the squash; with
#                        --to, into the file only, for publish.sh to open the pull
#                        request with
#   owed                 what the records show is not on GitHub, in this order
#                        (common.sh, owed_to_github): each review run that is not posted,
#                        oldest first, at the commit it reviewed — a run made offline
#                        where no pull request was heard is taken in, and the pull request
#                        is written into its meta.json; a run whose commit is not on the
#                        remote branch is refused, its push is owed first, and one whose
#                        commit is no commit of the branch any more is passed over, with a
#                        line — then the answers, the reports of /qa and of the checks
#                        after a merge, the replies kept — each only while the comment it
#                        answers and its text file are as they were when it was kept; else
#                        it is not sent, and the loop answers again — and the statuses and
#                        the description, made now. publish.sh calls it after the push and
#                        the pull request
#
# Usage, from the project root:
#   pr-post.sh <command> [arguments] [--task-file <task.json>]
# The task is the one HEAD's Task-Id trailer names. Its file is --task-file, else the one
# the run, or the newest review run of the task, was made with.
#
# When the host of the remote, or GitHub, gives no answer at all (exit 75 of
# resolve_base_branch, or a question about the pull request that failed for it), nothing is
# posted: each command but work says what it owes and exits 75, and publish.sh alone sends
# it when GitHub answers. comments cannot read what people wrote then, and reply keeps
# only a reply to a comment that comments showed here. A request that fails on the way
# while GitHub gives no answer ends the same way, with exit 75.
#
# Exit codes:
#   0  posted, or nothing was left to post; qa below the pull request levels, once it
#      has said what /qa left; work, once it has printed it
#   3  refused, with the reason on stderr
#   75 the remote or GitHub gives no answer at all: nothing more was posted, and the
#      output says what is owed
#   1  usage or environment error, or gh failed; qa: a qa.json that is missing or does
#      not hold
#
# Requires: jq >= 1.6, git, gh

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

COMMAND=""
ARGUMENTS=()
TASK_FILE=""
TO=""

while [ $# -gt 0 ]; do
  case "$1" in
    --task-file) require_value "--task-file" $#; TASK_FILE="$2"; shift 2 ;;
    --to)        require_value "--to" $#; TO="$2"; shift 2 ;;
    -*) echo "unknown argument: $1" >&2; exit 1 ;;
    *) if [ -z "$COMMAND" ]; then COMMAND="$1"; else ARGUMENTS+=("$1"); fi; shift ;;
  esac
done

usage() {
  echo "usage: pr-post.sh run|answers <run-dir> | reply <comment-id> <answer> <text-file> | "\
"qa <qa-dir> | after-merge <folder> | statuses | comments | work | body [--to <file>] | owed "\
"— [--task-file <task.json>]" >&2
  exit 1
}

case "$COMMAND:${#ARGUMENTS[@]}" in
  run:1 | answers:1 | qa:1 | after-merge:1 | reply:3) ;;
  statuses:0 | comments:0 | work:0 | body:0 | owed:0) ;;
  *) usage ;;
esac
[ -z "$TO" ] || [ "$COMMAND" = body ] || usage

# Resolved before the cd below, as land.sh resolves its own arguments.
ARGUMENT=""
case "$COMMAND" in
  run | answers | qa | after-merge)
    [ -d "${ARGUMENTS[0]}" ] || { echo "no such folder: ${ARGUMENTS[0]}" >&2; exit 1; }
    ARGUMENT="$(abspath "${ARGUMENTS[0]}")" || exit 1 ;;
  reply)
    case "${ARGUMENTS[1]}" in fixed | not-a-problem | other-task | unsettled | user) ;;
      *) echo "the answer is fixed, not-a-problem, other-task, unsettled or user, "\
"not ${ARGUMENTS[1]}" >&2; exit 1 ;; esac
    [ -f "${ARGUMENTS[2]}" ] || { echo "no such file: ${ARGUMENTS[2]}" >&2; exit 1; }
    ARGUMENT="$(abspath "${ARGUMENTS[2]}")" || exit 1 ;;
esac
if [ -n "$TASK_FILE" ]; then
  [ -f "$TASK_FILE" ] || { echo "no such task file: $TASK_FILE" >&2; exit 1; }
  TASK_FILE="$(abspath "$TASK_FILE")" || exit 1
fi
if [ -n "$TO" ]; then
  TO="$(abspath "$TO")" || { echo "no folder for $TO" >&2; exit 1; }
fi

PROJECT_ROOT="$(git rev-parse --show-toplevel)" || exit 1
cd "$PROJECT_ROOT" || exit 1

CONFIG=".review/land.conf"

# Each takes <reason> [<whose> <what>]: with the last two, the last line says whose turn
# it is (turn, common.sh). A failure while the remote or GitHub gives no answer at all is
# no error: what is still owed is said, and it ends with 75.
refuse() {
  halt 3 "POSTING REFUSED — $1" "${2:-}" "${3:-}"
}
fail() {
  if [ -n "${REPOSITORY:-}" ] && \
     { github_lost "$REPOSITORY" || connection_lost "${REMOTE:-}"; }; then
    [ "$COMMAND" != reply ] || keep_reply
    owed_by_command
    halt 75 "POSTING WAITS FOR GITHUB — $1: GitHub gives no answer, and nothing more was posted" \
      loop "go on with what needs no GitHub; when it answers, publish.sh alone sends what is owed"
  fi
  halt 1 "POSTING FAILED — $1" "${2:-}" "${3:-}"
}

SCRATCH="$(mktemp -d)" || exit 1
trap 'CODE=$?; rm -rf "$SCRATCH"; say_next_step "$CODE"' EXIT

# ---------------------------------------------------------------------------
# The pull request and the task.
# ---------------------------------------------------------------------------

# The config is read as data, never sourced, as in land.sh.
LANDING="$(landing_level "$CONFIG")" || refuse "$LANDING"

# What /qa left is said at every level, and first: it needs neither the remote nor gh.
if [ "$COMMAND" = qa ]; then
  [ -f "$ARGUMENT/qa.json" ] || fail "$ARGUMENT has no qa.json — /qa writes it (section 4)"
  FAULT="$(qa_record_fault "$ARGUMENT/qa.json")"
  [ -z "$FAULT" ] || fail "$ARGUMENT/qa.json does not hold: $FAULT"
  qa_keeps_words "$ARGUMENT" || \
    fail "the words of the cases /qa failed could not be kept in $ARGUMENT/cases.json"
  qa_left "$(jq -r '.task' "$ARGUMENT/qa.json")" "$ARGUMENT" "$LANDING" || \
    fail "the records of /qa could not be read"
  if ! landing_opens_pull_request "$LANDING"; then
    echo "LANDING=$LANDING opens no pull request: the report stays in $ARGUMENT/report.md"
    exit 0
  fi
fi
# So is the work there to check: a record of /qa says which work it checked at every level.
if [ "$COMMAND" = work ] && ! landing_opens_pull_request "$LANDING"; then
  jq -n --arg work "$(tree_fingerprint)" --arg head "$(git rev-parse -q --verify HEAD)" \
    '{work: $work, head: $head}'
  exit 0
fi
landing_opens_pull_request "$LANDING" || \
  refuse "LANDING=$LANDING in $CONFIG opens no pull request — only pr and merge do"
REMOTE="$(resolve_remote "$CONFIG")" || refuse "$REMOTE"
OFFLINE=""
BASE="$(resolve_base_branch "$CONFIG" "$REMOTE")"
case $? in
  0) ;;
  75) OFFLINE="the remote $REMOTE" ;;
  *) refuse "$BASE" ;;
esac
REPOSITORY="$(remote_repository "$REMOTE")" || refuse "the remote $REMOTE has no URL"
# The report of the checks a merged task owed goes on the pull request that was merged,
# which the list names: HEAD is on the base branch by then and that pull request is closed,
# so neither the branch, nor the task of HEAD, nor an open pull request is asked for.
BRANCH=""
HEAD_COMMIT=""
TASK_ID=""
PR_URL=""
PR_NUMBER=""
if [ "$COMMAND" != after-merge ]; then
  BRANCH="$(current_branch)"
  [ -n "$BRANCH" ] || refuse "HEAD is detached — there is no pull request of it"
  HEAD_COMMIT="$(git rev-parse HEAD)"

  # The task is the one land.sh committed HEAD for, as publish.sh reads it.
  TASK_ID="$(task_id_of "$(git rev-list -1 --no-merges --first-parent HEAD)")"
  [ -n "$TASK_ID" ] || \
    refuse "HEAD carries no Task-Id trailer — land.sh has committed no task on $BRANCH" \
      loop "land the task: land.sh commits it, on top of a commit made by hand too"

  if [ "$COMMAND" != reply ] && [ "$COMMAND" != comments ] && [ "$COMMAND" != work ]; then
    if [ -z "$TASK_FILE" ]; then
      case "$COMMAND" in
        run | answers)
          TASK_FILE="$(jq -r '.task_file // ""' "$ARGUMENT/meta.json" 2>/dev/null)" ;;
      esac
    fi
    if [ -z "$TASK_FILE" ]; then
      NEWEST_RUN="$(review_runs_of "$TASK_ID" | tail -1)"
      [ -z "$NEWEST_RUN" ] || TASK_FILE="$(jq -r '.task_file // ""' "$NEWEST_RUN/meta.json")"
    fi
    [ -n "$TASK_FILE" ] && [ -f "$TASK_FILE" ] || \
      refuse "no task file of $TASK_ID is known yet — name it with --task-file"
    [ "$(jq -r '.id' "$TASK_FILE")" = "$TASK_ID" ] || \
      refuse "$TASK_FILE is not the task HEAD was committed for, $TASK_ID"
  fi

  dependency_target "$BASE" "$BRANCH" "$COMMAND" || refuse "verify the predecessor PR"
  BASE="$PR_TARGET"
  if [ -z "$TO" ] && [ "$COMMAND" != work ] && [ -z "$OFFLINE" ]; then
    if OPEN="$(pull_request_of "$REPOSITORY" "$BRANCH" "$BASE")"; then
      PR_URL="$(printf '%s' "$OPEN" | jq -r '.url // ""')"
      PR_NUMBER="$(printf '%s' "$OPEN" | jq -r '.number // ""')"
      [ -n "$PR_URL" ] || \
        refuse "$BRANCH has no open pull request into $BASE — publish.sh opens it"
      heard pull "$BRANCH" "$PR_URL"
    else
      github_lost "$REPOSITORY" || \
        fail "gh could not say whether $BRANCH has a pull request into $BASE"
      OFFLINE=GitHub
    fi
  fi
  [ -z "$OFFLINE" ] || PR_URL="$(last_heard_pull "$TASK_ID" "$BRANCH")"
fi

# Without GitHub nothing is posted: what the command owes is said, and publish.sh alone
# sends it when GitHub answers (owed). owed <what> [them]. A folder is named from the
# project root, as review.sh names its runs.
owed() {
  echo "owed to GitHub: $1 — publish.sh alone sends ${2:-it}" >&2
}
FOLDER="${ARGUMENT#"$PROJECT_ROOT"/}"
owed_by_command() {
  case "$COMMAND" in
    run) owed "the review of $FOLDER" ;;
    answers) owed "the answers of $FOLDER" them ;;
    qa) owed "the report of $FOLDER" ;;
    after-merge) owed "the report of the checks after the merge in $FOLDER" ;;
    statuses) owed "the statuses at HEAD" them ;;
    body) [ -n "$TO" ] || owed "the description of the pull request of $BRANCH" ;;
    reply) owed "the reply to ${ARGUMENTS[0]} (${ARGUMENTS[1]})" ;;
    owed)
      echo "owed to GitHub, and sent in this order by publish.sh alone when it answers:" >&2
      owed_to_github "$TASK_ID" "$REMOTE" "$BASE" "$BRANCH" "$PR_URL" "$LANDING" \
        | sed 's/^/   /' >&2 ;;
    comments)
      echo "what people wrote on ${PR_URL:-the pull request of $BRANCH} cannot be read without "\
"GitHub: ${OFFLINE:-GitHub} gives no answer" >&2 ;;
  esac
}
# The digest of the text of comment <id> in <comments>, a JSON array of {id, text}.
comment_digest() {
  printf '%s' "$1" | jq -j --arg id "$2" 'first(.[] | select(.id == $id) | .text) // ""' \
    | sha256_stdin
}

# A reply made without GitHub is kept (common.sh, REPLIES_OWED), in the place of one kept
# for the same comment before: only to a comment that pr-post.sh comments showed here, so
# that it is sent only while that comment is as it was read.
keep_reply() {
  local id="${ARGUMENTS[0]}" seen record
  seen="$(jq -r --arg id "$id" '.[$id] // empty | strings' "$COMMENTS_SEEN" 2>/dev/null)"
  [ -n "$seen" ] || refuse "$id was never read here: pr-post.sh comments shows what people "\
"wrote, when GitHub answers"
  record="$REPLIES_OWED/$id.json"
  if ! { mkdir -p "$REPLIES_OWED" &&
         jq -n --arg id "$id" --arg answer "${ARGUMENTS[1]}" --arg seen "$seen" \
           --arg file "$ARGUMENT" --arg written "$(sha256_stdin <"$ARGUMENT")" \
           '{id: $id, answer: $answer, seen: $seen, file: $file, written: $written,
             time: (now | floor)}' >"$record.new" && mv "$record.new" "$record"; }; then
    rm -f "$record.new"
    halt 1 "POSTING FAILED — the reply to $id could not be kept in $record"
  fi
}

if [ -n "$OFFLINE" ] && [ "$COMMAND" != work ] && [ -n "$(owed_by_command 2>&1)" ]; then
  [ "$COMMAND" != reply ] || keep_reply
  owed_by_command
  turn loop "go on with what needs no GitHub"
  exit 75
fi

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# A JSON file as compact JSON, or the fallback when it is not there or not JSON: the
# summary says what a run has, and a run that ended early has less.
json_or() {
  jq -sc 'if length == 1 then .[0] else error("not one value") end' "$1" 2>/dev/null \
    || printf '%s' "$2"
}

# GitHub takes up to 65 536 characters in a body.
JQ_CUT='def cut($source):
  if length > 65000
  then .[0:64000] + "\n\n…\n\nCut here; the whole text is in \($source)."
  else . end;
'

# A finding and its triage, as a comment says it.
JQ_FINDING='def finding_text($verdict):
  "**\(.id)** \(.severity) \(.category), \(.confidence)"
    + (if (.rule_violated // "") != "" then " — rule: \(.rule_violated)" else "" end),
  "",
  (.evidence | if type == "string" then . else tojson end | split("\n") | map("> " + .)
   | join("\n")),
  "",
  (if $verdict == null then "Triage: none — the run ended before it."
   else "Triage: **\($verdict.verdict)**, \($verdict.severity), by \($verdict.decision_rule)"
        + (if ($verdict.policy_rule // "") != "" then " (\($verdict.policy_rule))" else "" end)
        + ": \($verdict.reason)" end);
'

api_post() {
  gh_repo_api "$REPOSITORY" "$1" --method POST --input "$2"
}

# A comment on the pull request itself, its marker first; prints its id.
post_comment() {
  local marker="$1" text_file="$2" source="$3"
  jq -n --arg marker "$marker" --rawfile text "$text_file" --arg source "$source" "$JQ_CUT"'
    {body: ("<!-- loop:\($marker) -->\n" + $text | cut($source))}' >"$SCRATCH/comment.json"
  api_post "issues/$PR_NUMBER/comments" "$SCRATCH/comment.json" | jq -r '.id'
}

# A reply in the thread of a comment on a line; prints its id.
post_reply() {
  local comment_id="$1" marker="$2" text_file="$3" source="$4"
  jq -n --arg marker "$marker" --rawfile text "$text_file" --arg source "$source" "$JQ_CUT"'
    {body: ("<!-- loop:\($marker) -->\n" + $text | cut($source))}' >"$SCRATCH/reply.json"
  api_post "pulls/$PR_NUMBER/comments/$comment_id/replies" "$SCRATCH/reply.json" | jq -r '.id'
}

post_status() {
  jq -n --arg context "$2" --arg state "$3" --arg description "$4" \
    '{context: $context, state: $state, description: ($description | .[0:140])}' \
    >"$SCRATCH/status.json"
  api_post "statuses/$1" "$SCRATCH/status.json" >/dev/null
}

# ---------------------------------------------------------------------------
# statuses
# ---------------------------------------------------------------------------

# At HEAD, for people to see; publish.sh merges by the same checks, made again. The
# newest review run made on this pull request and the newest /qa count only if they
# checked the work as it is now, so a commit of the loop's files alone keeps them, and
# new work shows pending. A run of --dry-run, or of another level, is no review here. The checks
# and the end-to-end tests are those of the newest run on this work, of the autotests or a review.
post_review_result() {
  local state="$2" text="$3"
  if [ "$state" = success ] && [ "${DEPENDENT:-no}" = yes ] && [ "$PARENT_REVIEW" != success ]; then
    text="Child passed. Parent review $PARENT_REVIEW. Rechecked before merge."
  fi
  post_status "$HEAD_COMMIT" "$1" "$state" "$text"
}

post_statuses() {
  local fingerprint merge_base run checked reason state text platform result later waiting
  local base_ref="refs/remotes/$REMOTE/$BASE"
  git fetch -q "$REMOTE" "+refs/heads/$BASE:$base_ref" || \
    fail "could not read $BASE from $REMOTE; git says why above"
  [ -z "${TARGET_TIP:-}" ] || [ "$TARGET_TIP" = "$(git rev-parse "$base_ref")" ] ||
    fail "PR target changed during fetch. Recheck the dependency."
  merge_base="$(git merge-base "$base_ref" HEAD)" || \
    fail "HEAD has no commit in common with $BASE of $REMOTE"
  fingerprint="$(tree_fingerprint)"
  run="$(review_runs_on "$TASK_ID" "$PR_URL" | tail -1)"
  if [ -n "$run" ] && batch_repair "$run" "$TASK_FILE" "$fingerprint" "$merge_base"; then
    post_review_result loop/repair success "Focused tests failed before and passed after the repair" || return 1
    post_qa_status
    return $?
  fi
  if [ -n "$run" ] && \
     { [ "$(jq -r '.tree_fingerprint // ""' "$run/meta.json")" != "$fingerprint" ] || \
       [ "$(jq -r '.merge_base // ""' "$run/meta.json")" != "$merge_base" ]; }; then
    run=""
  fi
  checked="$(latest_checked_run "$TASK_ID" "$fingerprint" "$merge_base")"

  # A failed gate that does not block is no failure of the change.
  if [ -n "$checked" ] && [ -f "$checked/gates.json" ]; then
    jq -r 'to_entries[] | [.key, .value.status, (.value.blocking != false | tostring),
                           (.value.summary // "")] | @tsv' "$checked/gates.json" \
      | while IFS=$'\t' read -r gate result blocking text; do
          case "$result:$blocking" in
            pass:*)     post_status "$HEAD_COMMIT" "loop/$gate" success "pass${text:+ — $text}" ;;
            fail:false) post_status "$HEAD_COMMIT" "loop/$gate" success \
                          "fail (not blocking)${text:+ — $text}" ;;
            *)          post_status "$HEAD_COMMIT" "loop/$gate" failure \
                          "$result${text:+ — $text}" ;;
          esac || exit 1
        done || return 1
  fi

  # What the tests came to is the newest try of them, a repeat on the same work included,
  # each platform by its own outcome. A platform whose device or tool was not there is
  # pending: nothing is known of the code, and the next run on the same work repeats the
  # tests. A platform that passed fails while the harness is not as it ran or a mark of
  # qa/test-cases.md names a test the run was not checked against. A record with no outcome
  # of its platforms is read by the status of the whole run. A change that reached none of
  # E2E_PATHS ran no test, and holds nothing.
  if [ -n "$checked" ] && [ -f "$(run_e2e_record "$checked")" ]; then
    reason="$(why_not run_e2e_checked_now "$checked")"
    if [ -z "$reason" ] && jq -e --arg paths "$(read_conf "$CONFIG" E2E_PATHS "")" \
        '(.status == "unreached" or .kept != null) and (.paths // "") != $paths' \
        "$(run_e2e_record "$checked")" \
        >/dev/null 2>&1; then
      reason="the paths the tests depend on have changed since — run the autotests again"
    fi
    local moved="" body=""
    if [ -z "$reason" ] && [ -f "$checked/e2e-transfers.json" ] &&
       [ -n "$run" ] && [ "$run" = "$checked" ] &&
       [ -z "$(why_not run_e2e_passed "$checked" "$fingerprint")" ]; then
      body="$(gh pr view "$PR_URL" --repo "$REPOSITORY" --json body --jq .body)" || return 1
      moved="$(e2e_transfers "$checked" "$body" | jq -er 'join(", ")')" || moved=""
    fi
    for platform in $(platforms); do
      result="$(jq -r --arg platform "$platform" --arg stale "$reason" '
        .results[$platform] as $tests | (.kept != null) as $kept
        | if .status == "unreached" then
            (if $stale == "" then "success\tnot run: the change does not reach the app"
             else "failure\tnot run — " + $stale end)
          elif .chosen == true and .status == "pass" and $tests == null then
            "success\tno test of it is in the area of this work"
          elif .chosen == true and .status != "pass"
               and ($tests.outcome != "red" and $tests.outcome != "environment") then
            "pending\tnot run yet: a test the work changed, or that failed last, is red elsewhere"
          elif $tests == null then "failure\tdid not run"
          else ($tests.outcome // (if .status == "pass" then "pass" else "red" end)) as $outcome
          | if $outcome == "environment" then
              "pending\tcould not run: "
              + ([.environment[]? | select(startswith($platform + ": "))
                  | ltrimstr($platform + ": ")][0]
                 // "the device or a tool was not there")
              + " — to be repeated"
            else
              (if $outcome == "pass" and $stale == "" then "success" else "failure" end) + "\t"
              + "\($tests.passed | length) of "
              + "\($tests.passed + $tests.failed + $tests.skipped | length) passed"
              + (if $outcome != "pass" then
                   " — " + ([.reasons[]? | select(startswith($platform + ": ")
                                                  or (test("^[a-z]+: ") | not))][0]
                            // .status)
                 elif $stale != "" then " — " + $stale
                 elif $kept then " — only documents have changed since"
                 elif .chosen == true then ", the area of this work"
                 else "" end) end end' "$(run_e2e_record "$checked")")" || return 1
      if [ -n "$moved" ] && jq -e --arg p "$platform" '.results[$p].outcome=="red"' \
          "$(run_e2e_record "$checked")" >/dev/null; then
        post_status "$HEAD_COMMIT" "loop/transfer-$platform" success \
          "Failed tests tracked in $moved" || return 1
        continue
      fi
      post_status "$HEAD_COMMIT" "loop/e2e-$platform" "${result%%$'\t'*}" "${result#*$'\t'}" \
        || return 1
    done
  fi

  # loop/review: the review's part of M1 to M4 of the merge, its own whatever the end-to-end
  # tests came to; they have their statuses above, and the merge asks for them too (M1, M2).
  if [ -z "$run" ]; then
    state=pending; text="not reviewed by the loop yet"
  elif [ "$(run_result "$run")" = "gates red" ]; then
    state=failure; text="checks were red: gates red"
  else
    reason="$(why_not run_review_is_complete "$run")"
    [ -n "$reason" ] || \
      reason="$(why_not run_reviewed_this_tree "$run" "$TASK_FILE" "$fingerprint")"
    [ -n "$reason" ] || reason="$(why_not run_has_no_findings "$run")"
    if [ -n "$reason" ]; then
      state=failure; text="$reason"
    else
      reason="$(why_not run_escalations_answered "$run")"
      if ! jq -e --arg url "$PR_URL" '.pr_url == $url' "$run/pr-review.json" >/dev/null 2>&1
      then
        reason="the review of $(basename "$run") is not posted on the pull request yet"
      fi
      if [ -n "$reason" ]; then
        state=pending; text="$reason"
      else
        state=success
        text="reviewed: nothing outstanding at $(jq -r '.threshold // "major"' "$run/meta.json")+"
      fi
    fi
  fi
  post_review_result loop/review "$state" "$text" || return 1

  post_qa_status
}

# Uses the checked head and review of post_statuses, also after a focused repair.
post_qa_status() {
  if batch_task "$TASK_FILE" && { [ -z "$run" ] || batch_qa_due "$run" "$TASK_FILE" "$TASK_ID"; }; then
    echo "Full regression and /qa follow the merged batch"
    return 0
  fi
  # loop/qa: the /qa part of M5. Pending until /qa checked this work and, once, the whole
  # pull request, and while what it left unproven or not checked stands, with whose turn
  # that is in the refusal the loop reads (qa_left_nothing_open); failing
  # while a failure it found is not proven as condition 7 asks (qa_failures_proven), or a
  # test is still skipped for the task. What the task puts off until after the merge holds
  # nothing, and the green text counts it.
  reason="$(why_not qa_checked_this_work "$TASK_ID" "$fingerprint" "$merge_base" "$base_ref")"
  [ -n "$reason" ] || reason="$(why_not qa_left_nothing_open "$TASK_ID" "$base_ref")"
  [ -n "$reason" ] || reason="$(why_not qa_reports_posted "$TASK_ID" "$base_ref" "$PR_URL")"
  if [ -n "$reason" ]; then
    state=pending; text="$reason"
  else
    reason="$(why_not qa_failures_proven "${run:-.review/runs/no-review-of-this-work}" \
      "$TASK_ID")"
    if [ -n "$reason" ]; then
      state=failure; text="$reason"
    elif ! later="$(qa_after_merge_items "$TASK_ID" | jq 'length')" ||
         ! waiting="$(qa_regression_items "$TASK_ID" | jq 'length')"; then
      state=pending
      text="Refresh /qa for this work before reporting outstanding checks"
    else
      state=success
      text="$(qa_records_of "$TASK_ID" | jq -r --argjson later "${later:-0}" \
        --argjson waiting "${waiting:-0}" "$JQ_NOT_CHECKED"'
        last
        | "\(.extent): \(.counts.pass) passed, \(.failures | length) failure(s) proven or "
          + "answered, \(.counts.unproven) unproven, \(not_checked) not checked"
          + (if $later > 0 then ", \($later) after the merge" else "" end)
          + (if $waiting > 0 then ", \($waiting) left to regression testing" else "" end)')"
    fi
  fi
  post_status "$HEAD_COMMIT" loop/qa "$state" "$text" || return 1
  echo "statuses posted at $HEAD_COMMIT: $PR_URL"
}

# ---------------------------------------------------------------------------
# body
# ---------------------------------------------------------------------------

write_body() {
  local stale=false reviewed=false
  local joint links runs qa_records qa_asks later waiting times run moves='[]'
  joint="$(joint_result "$TASK_ID")" || return 1
  links="$(joint_links "$joint")" || return 1
  if [ -n "$PR_URL" ]; then
    run="$(review_runs_on "$TASK_ID" "$PR_URL" | tail -1)"
    if [ -n "$run" ] && e2e_transfers "$run" >/dev/null; then
      moves="$(cat "$run/e2e-transfers.json")" || return 1
    fi
  fi
  runs="$( { if [ -n "$PR_URL" ]; then review_runs_on "$TASK_ID" "$PR_URL"
             else review_runs_of "$TASK_ID"; fi; } | while IFS= read -r run; do
      jq -c --arg run "$(basename "$run")" --arg result "$(run_result "$run")" \
        --argjson findings "$(json_or "$run/findings.json" '{"findings": []}')" \
        --argjson verdicts "$(json_or "$run/verdicts.json" '{"verdicts": []}')" '
        {run: $run, head: (.head // ""), result: $result,
         verified: ($findings.findings | length),
         accepted: ([$verdicts.verdicts[] | select(.verdict == "accept")] | length),
         escalated: ([$verdicts.verdicts[] | select(.verdict == "escalate")] | length),
         rejected: ([$verdicts.verdicts[] | select(.verdict == "reject")] | length)}' \
        "$run/meta.json"
    done | jq -sc .)" || return 1
  qa_records="$(qa_records_of "$TASK_ID")" || \
    fail "a qa.json of $TASK_ID is unreadable or not {task, failures: [{case: TC-id}]}, or its "\
"items do not hold; the line before this one says what"
  # Before M5 a new head may still have the previous report. Do not publish
  # its evidence or approvals for this work.
  if [ "$qa_records" != '[]' ]; then
    local work
    work="$(tree_fingerprint)" || return 1
    if ! qa_work_matches "$work" <<<"$qa_records"; then
      [ -z "${CHECKED_KEY:-}" ] || return 1
      stale=true
    fi
  fi
  times="$(stage_times "$TASK_ID" "$(task_landed_at "$TASK_ID")")" || return 1
  times="$(times_table "$times")" || return 1
  if [ "$stale" = true ]; then
    links='' moves='[]'
    qa_asks='[]' later='[]' waiting='[]'
    printf 'Task-Id: %s\n' "$TASK_ID" >"$SCRATCH/trailers" || return 1
    cp "$TASK_FILE" "$SCRATCH/criteria.json" || return 1
  else
    qa_asks="$(qa_questions "$TASK_ID")" || return 1
    later="$(qa_after_merge_items "$TASK_ID")" || return 1
    waiting="$(qa_regression_items "$TASK_ID")" || return 1
    squash_trailers "$TASK_FILE" "$PR_URL" reported >"$SCRATCH/trailers" || return 1
    if checked_trailer >>"$SCRATCH/trailers"; then
      reviewed=true
    else
      [ -z "${CHECKED_KEY:-}" ] || fail "the checked pull request or task changed; run --check again"
    fi
    task_for_review "$TASK_FILE" >"$SCRATCH/criteria.json" || return 1
  fi
  jq -nr --slurpfile task "$SCRATCH/criteria.json" --arg links "$links" --argjson moves "$moves" \
         --argjson runs "$runs" --argjson qa "$qa_records" \
         --argjson asks "$qa_asks" --arg asked "$(turn_words user:what-should-be)" \
         --arg times "$times" --argjson stale "$stale" --argjson reviewed "$reviewed" \
         --argjson later "$later" --argjson waiting "$waiting" \
         --rawfile trailers "$SCRATCH/trailers" "$JQ_CRITERION"'
    def short: if . == "" then "—" else "`\(.[0:7])`" end;
    $task[0] as $task
    | "<!-- loop:body -->",
      "## \($task.id): \($task.title // "")",
      "",
      (if $stale then "Pending /qa for this work. Previous results do not apply.", "" else empty end),
      (if $reviewed and any($task.exit_criteria[]?; criterion == "deferred") then
         "### Independent review of external checks",
         ($task.exit_criteria[] | select(criterion == "deferred") | .deferred
          | "- Independent review accepted deferral of \(.id) because \(.reason). "
            + "Still due in \(.task) when \(.when) — \(.check)." | gsub("\\s+"; " ")),
         ""
       else empty end),
      "### Exit criteria",
      (if ($task.exit_criteria // []) == [] then "None."
       else ($task.exit_criteria[] | criterion as $kind
         | if $stale then "- [ ] \(.text)"
           elif $kind == "claim" then "- Evidence reported for \(.text) — \(.verified_by)"
           elif $kind == "deferred" then "- [ ] \(.text) — \(.deferred | .id): "
             + (.deferred | "\(.reason) — \(.check) — \(.when) — \(.task)")
           elif $kind == "invalid" then "- [ ] \(.text)"
           elif $kind == "regression" and (. | regression_id as $id | any($waiting[]; .id == $id and (.earlier | not))) then empty
           else "- [ ] \(.text) — \(.verified_by)" end | gsub("\\s+"; " ")) end),
      ($waiting[] | .id as $id
       | (if .earlier then "- [ ] Still open from earlier work: " else "- Regression testing: " end)
         + "\(.id) — \(.check)" ,
         (select(.earlier | not) | $task.exit_criteria[]? | select(criterion == "regression" and regression_id == $id)
          | "  - \(.text)") | gsub("[\\r\\n]+"; " ")),
      "",
      "### Scope",
      ([$task.scope[]? | "`\(.)`"] | join(", ")),
      "",
      (if $links!="" then $links else empty end),
      ($moves[] | "- Follow-up: \(.followup) \(.platform) \(.test)"),
      "### Review runs",
      (if $runs == [] then "None yet."
       else "| Run | Head | Result | Verified | Accepted | Escalated | Rejected |",
            "|---|---|---|---|---|---|---|",
            ($runs[] | "| \(.run) | \(.head | short) | \(.result) | \(.verified) "
                       + "| \(.accepted) | \(.escalated) | \(.rejected) |") end),
      "",
      "### /qa runs",
      (if $qa == [] then "None yet."
       else "| Run | Head | Extent | Failures |",
            "|---|---|---|---|",
            ($qa[] | "| \(.run | split("/") | last) | \((.head // "") | short) "
                     + "| \(.extent // "—") | \(.failures | length) |") end),
      (if $later == [] and $asks == [] then empty
       else "", ($later[] | "- After the merge: \(.id) — \(.check)" | gsub("\\s+"; " ")),
            ($asks[] | "- \($asked): \(.what) (\(.where))" | gsub("\\s+"; " ")) end),
      "",
      "### Time",
      $times,
      "",
      ($trailers | rtrimstr("\n"))'
}

post_body() {
  write_body >"$SCRATCH/body.md" || fail "the description of $TASK_ID could not be written"
  # Preserve the complete final trailer block for a manual squash. Reserve its
  # length before shortening the prose, even when the criteria fill the page.
  jq -Rsj --rawfile trailers "$SCRATCH/trailers" '
    if length <= 65000 then .
    else ("\n\n… Description shortened. Full task and review records are local.\n\n" + $trailers) as $tail
      | if ($tail | length) > 65000 then error("squash trailers exceed the description limit")
        else .[:65000 - ($tail | length)] + $tail end
    end' <"$SCRATCH/body.md" >"$SCRATCH/body.cut.md" ||
    fail "cannot fit the squash trailers in the description of $TASK_ID"
  if [ -n "$TO" ]; then
    cp "$SCRATCH/body.cut.md" "$TO" || fail "could not write $TO"
    return 0
  fi
  gh pr edit "$PR_URL" --repo "$REPOSITORY" --body-file "$SCRATCH/body.cut.md" >/dev/null || \
    fail "gh could not write the description of $PR_URL"
  echo "description written: $PR_URL"
}

# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

# Whether a line of a file is on the pull request's diff, where GitHub takes a comment:
# inside a hunk of the new side, three lines of context included.
# The whole diff, with renames found as GitHub finds them: a renamed file has its real
# hunks, not every line as added.
on_diff() {
  local file="$1" line="$2" merge_base="$3" head="$4"
  git -c core.quotePath=false diff -U3 -M --no-color "$merge_base" "$head" 2>/dev/null \
    | awk -v file="$file" -v line="$line" '
    /^diff --git / { current = 0; next }
    /^\+\+\+ / { name = substr($0, 5); sub(/\t$/, "", name); current = (name == "b/" file); next }
    current && /^@@ / { split($3, plus, ","); start = substr(plus[1], 2) + 0
                        count = (plus[2] == "" ? 1 : plus[2] + 0)
                        if (line >= start && line < start + count) found = 1 }
    END { exit !found }'
}

# The runs of the autotests that passed a stop since the review before <run>, as a JSON array of
# their meta.json: what passed it is shown with the review they led to.
passes_before() {
  local before
  before="$(review_runs_of "$TASK_ID" | grep -Fx -B 1 -- "$1" | grep -vFx -- "$1")"
  grep -l '"past_limit": *true' .review/runs/*/meta.json 2>/dev/null | while IFS= read -r meta; do
      jq -c 'select(.kind == "autotests")' "$meta" 2>/dev/null
    done | jq -sc --argjson run "$(json_or "$1/meta.json" '{}')" \
      --argjson before "$(json_or "${before:-/dev}/meta.json" '{}')" '
      map(select(.task == $run.task and .time < $run.time and .time > ($before.time // 0)))
      | sort_by(.time)'
}

# The summary of a run, the body of its review; with the findings named in $2 (a JSON
# array of ids), each in full: those off the diff, or all of them after a 422.
review_summary() {
  local run="$1" in_body="$2" usage passes
  usage="$(for role in reviewer maintainer; do
      jq -c --arg role "$role" 'select(type == "object" and (has("usage") or has("total_cost_usd")))
        | {role: $role, cost: .total_cost_usd,
        tokens: ((.usage // {}) | [.input_tokens, .output_tokens, .cache_creation_input_tokens,
                                   .cache_read_input_tokens] | map(. // 0) | add)}' \
        "$run/$role.cli.json" 2>/dev/null
    done | jq -sc .)"
  passes="$(passes_before "$run")"
  jq -nr --arg run "$(basename "$run")" --argjson passes "${passes:-[]}" \
    --arg ask "$(read_conf "$CONFIG" ASK_AFTER_RUNS 5)" \
    --arg result "$(run_result "$run")" --argjson in_body "$in_body" --argjson usage "$usage" \
    --argjson meta "$(json_or "$run/meta.json" '{}')" \
    --argjson gates "$(json_or "$run/gates.json" 'null')" \
    --argjson e2e "$(json_or "$run/e2e.json" 'null')" \
    --argjson raw "$(json_or "$run/findings.raw.json" '{"findings": []}')" \
    --argjson findings "$(json_or "$run/findings.json" '{"findings": []}')" \
    --argjson verdicts "$(json_or "$run/verdicts.json" '{"verdicts": []}')" \
    --argjson approved "$(json_or "$run/approved.json" '[]')" \
    --argjson optional "$(json_or "$run/optional.json" '[]')" \
    --argjson escalated "$(json_or "$run/escalated.json" '[]')" \
    "$JQ_FINDING"'
    def findings_of: if type == "object" and (.findings | type) == "array"
                     then [.findings[] | objects] else [] end;
    # Which review of the count the run made, or what passed its stop, and above it what passed
    # one at the autotests since the review before. A run made before
    # review.sh recorded how a run ends counted every run, and says so.
    def counted($ask):
      (if .stop == "reviews" or .stop == "runs" then "The limit" else "The stop" end) as $stop
      | if has("end") | not then
          (if .past_limit == true then "A run past the limit (--past-limit)."
           elif .count != null then "Run \(.count) of \($ask) (ASK_AFTER_RUNS)."
           else "" end)
        elif .past_limit == true and .user_decided == true
          then "\($stop) was passed on the user'"'"'s decision."
        elif .past_limit == true and .because != null
          then "\($stop) was passed on the loop'"'"'s judgement: \(.because | sub("\\.$"; ""))."
        elif .past_limit == true
          then "\($stop) was passed: no finding came back after its fix."
        elif (.count | type) == "number" then "Review \(.count) of \($ask) (ASK_AFTER_RUNS)."
        else "No review was made in this run." end;
    ($raw | findings_of) as $raw_findings | ($findings | findings_of) as $kept_findings
    | ($raw | .findings = $raw_findings) as $raw | ($findings | .findings = $kept_findings) as $findings
    | "<!-- loop:review \($run) -->",
    "**The loop'"'"'s review**, run `\($run)` of \($meta.task // "no task") at "
      + "`\(($meta.head // "")[0:7])`: \($result). "
      + ([($passes[], $meta) | counted($ask)] | join(" ")),
    "",
    "Models: \($meta.models // "not recorded").",
    "",
    (if $gates == null then "The gates did not run."
     else "| Gate | Result | Seconds | Summary |", "|---|---|---|---|",
          ($gates | to_entries[] | "| \(.key) | \(.value.status)"
             + (if .value.status == "fail" and .value.blocking == false then " (not blocking)"
                else "" end)
             + " | \(.value.seconds // "—") | \(.value.summary // "") |"),
          "", "<details><summary>What each gate printed, its end</summary>", "",
          ($gates | to_entries[] | "**\(.key)**: `\(.value.command // "")`", "", "````",
             ((.value.output // "") | rtrimstr("\n")), "````", ""),
          "</details>" end),
    "",
    (if $e2e == null then "The end-to-end tests did not run."
     elif $e2e.status == "unreached"
       then "The end-to-end tests did not run: the change reaches none of the paths they depend "
            + "on, so not the app."
     else "| End-to-end | Passed | Of |", "|---|---|---|",
          ($e2e.results | to_entries[] | "| \(.key) | \(.value.passed | length) "
             + "| \(.value.passed + .value.failed + .value.skipped | length) |"),
          (if $e2e.status != "pass" then "", ($e2e.reasons[]? | "- \(.)")
           elif $e2e.kept != null
             then "", "Kept from an earlier run of this task: only documents have changed since "
                  + "the tests passed."
           elif $e2e.chosen == true then "", "The tests of the area of this work alone."
           else empty end) end),
    "",
    "Findings: \($raw.findings | length) reported, "
      + "\(($raw.findings | length) - ($findings.findings | length)) dropped, "
      + "\($findings.findings | length) verified; \($approved | length) accepted at "
      + "\($meta.threshold // "major")+, \($optional | length) below, "
      + "\([$verdicts.verdicts[] | select(.verdict == "reject")] | length) rejected, "
      + "\($escalated | length) escalated."
      + (if ($meta.recorded // 0) > 0
         then " Of those below, \($meta.recorded) are recorded and hold nothing: the second "
              + "review in a row of this answer work with no error in an answer."
         else "" end),
    ([$findings.findings[].id] as $kept
     | [$raw.findings[] | select(.id as $id | $kept | index($id) == null)] as $dropped
     | if $dropped == [] then empty
       else "", "<details><summary>Dropped: the file, or the quote in it, was not found"
                + "</summary>", "",
            ($dropped[] | "- `\(.file):\(.line)` **\(.id)** \(.severity // "") "
               + "\(.category // "") — \((.evidence // "") | if type == "string" then .
                                                                else tojson end | split("\n")[0])"),
            "", "</details>" end),
    "",
    (if $usage == [] then "Tokens and cost: not recorded."
     else "Tokens: \([$usage[].tokens] | add)"
          + " (\([$usage[] | "\(.role) \(.tokens)"] | join(", "))); cost: "
          + (if any($usage[]; .cost == null) then "not recorded"
             else "$\([$usage[].cost] | add * 100 | round / 100)" end) + "." end),
    (if $in_body == [] then empty
     else "", "### Findings off the diff",
          ($findings.findings[] | select(.id as $id | $in_body | index($id) != null)
           | . as $finding
           | "", "`\(.file):\(.line)`",
             ($finding | finding_text([$verdicts.verdicts[]
                                       | select(.finding_id == $finding.id)][0]))) end)'
}

# The ids of the comments the review of a run made, by the marker of each finding, into
# pr-comments.json; read only when some are missing there.
read_comment_ids() {
  local run="$1" review_id="$2" name wanted have
  name="$(basename "$run")"
  wanted="$(jq -c '[.findings[].id] - (input.in_body // [])' "$run/findings.json" \
    "$run/pr-review.json" 2>/dev/null || echo '[]')"
  have="$(json_or "$run/pr-comments.json" '{}')"
  if printf '%s' "$have" | jq -e --argjson wanted "$wanted" '($wanted - keys) == []' >/dev/null
  then
    return 0
  fi
  gh_repo_api_list "$REPOSITORY" "pulls/$PR_NUMBER/reviews/$review_id/comments" \
    | jq --arg name "$name" '
      [.[] | (.body // "") as $body
       | ($body | capture("<!-- loop:finding (?<run>[^ ]+) (?<id>F-[0-9]+) -->")?) as $marker
       | select($marker != null and $marker.run == $name) | {key: $marker.id, value: .id}]
      | from_entries' >"$SCRATCH/comments.json" || \
    fail "gh could not read the comments of the review of $name on $PR_URL"
  mv "$SCRATCH/comments.json" "$run/pr-comments.json"
}

# post_run <run> [without-statuses]: owed posts the statuses once, after everything else.
post_run() {
  local run="$1" name head merge_base pr_url findings verdicts inline in_body review_id
  name="$(basename "$run")"
  [ -f "$run/meta.json" ] || refuse "$run has no meta.json — this is not a review run"
  quota_interrupted "$run" && refuse "incomplete review: retry review.sh with an available client"
  pr_url="$(jq -r '.pr_url // ""' "$run/meta.json")"
  [ -n "$pr_url" ] || \
    refuse "$name was not made on a pull request — review.sh --dry-run, or another level"
  [ "$pr_url" = "$PR_URL" ] || refuse "$name was made on $pr_url, not on the open $PR_URL"
  [ "$(jq -r '.task // ""' "$run/meta.json")" = "$TASK_ID" ] || \
    refuse "$name is not a run of $TASK_ID"

  if [ -f "$run/pr-review.json" ]; then
    review_id="$(jq -r '.id' "$run/pr-review.json")"
    echo "the review of $name is on $PR_URL already: no second one"
  else
    # A review GitHub took, whose record was not written — gh failed after the post, or
    # this script stopped — is found by its marker, not posted twice.
    review_id="$(gh_repo_api_list "$REPOSITORY" "pulls/$PR_NUMBER/reviews" \
      | jq -r --arg marker "<!-- loop:review $name -->" \
        'first(.[] | select((.body // "") | startswith($marker)) | .id) // empty')" || \
      fail "gh could not read the reviews of $PR_URL"
    head="$(jq -r '.head' "$run/meta.json")"
    if [ -n "$review_id" ]; then
      echo "the review of $name is on $PR_URL already, unrecorded: recorded now"
      in_body="null"
    else
      merge_base="$(jq -r '.merge_base' "$run/meta.json")"
      findings="$(json_or "$run/findings.json" '{"findings": []}')"
      verdicts="$(json_or "$run/verdicts.json" '{"verdicts": []}')"
      inline="[]"
      in_body="[]"
      while IFS=$'\t' read -r id file line; do
        [ -n "$id" ] || continue
        if on_diff "$file" "$line" "$merge_base" "$head"; then
          inline="$(printf '%s' "$inline" | jq -c --arg id "$id" '. + [$id]')"
        else
          in_body="$(printf '%s' "$in_body" | jq -c --arg id "$id" '. + [$id]')"
        fi
      done < <(printf '%s' "$findings" | jq -r '.findings[] | [.id, .file, .line] | @tsv')

      # Posted again with every finding in the body when GitHub takes none of the comments
      # (422): a line it does not count as on the diff.
      for attempt in comments body; do
        if [ "$attempt" = body ]; then
          in_body="$(printf '%s' "$findings" | jq -c '[.findings[].id]')"
          inline="[]"
        fi
        review_summary "$run" "$in_body" >"$run/pr-review.md" || \
          fail "the summary of $name could not be written"
        jq -n --arg head "$head" --rawfile summary "$run/pr-review.md" --arg run "$name" \
          --argjson findings "$findings" --argjson verdicts "$verdicts" \
          --argjson inline "$inline" --arg source "$run/pr-review.md" "$JQ_CUT$JQ_FINDING"'
          {commit_id: $head, event: "COMMENT", body: ($summary | cut($source)),
           comments: [$findings.findings[] | select(.id as $id | $inline | index($id) != null)
                      | . as $finding
                      | {path: .file, line: .line, side: "RIGHT",
                         body: (["<!-- loop:finding \($run) \(.id) -->",
                                 finding_text([$verdicts.verdicts[]
                                               | select(.finding_id == $finding.id)][0])]
                                | join("\n"))}]}' >"$SCRATCH/review.json" || \
          fail "the review of $name could not be put together"
        if api_post "pulls/$PR_NUMBER/reviews" "$SCRATCH/review.json" >"$SCRATCH/posted.json" \
             2>"$SCRATCH/posted.err"; then
          break
        fi
        cat "$SCRATCH/posted.err" >&2
        if [ "$attempt" = body ] || ! grep -q 'HTTP 422' "$SCRATCH/posted.err"; then
          fail "gh could not post the review of $name on $PR_URL — pr-post.sh run $run again "\
"finds it if GitHub took it"
        fi
        echo "GitHub took no comment on a line (422): posting the review with every finding "\
"in its body" >&2
      done
      review_id="$(jq -r '.id' "$SCRATCH/posted.json")"
      echo "review of $name posted: $PR_URL"
    fi
    # Written at once: whatever fails after this, a rerun posts no second review.
    jq -n --argjson id "$review_id" --arg url "$PR_URL" --arg head "$head" \
      --argjson in_body "$in_body" \
      '{id: $id, pr_url: $url, commit_id: $head} + (if $in_body == null then {}
                                                    else {in_body: $in_body} end)' \
      >"$run/pr-review.json"
  fi
  read_comment_ids "$run" "$review_id"
  [ "${2:-}" = without-statuses ] || \
    post_statuses || fail "the statuses could not be posted on $PR_URL"
}

# ---------------------------------------------------------------------------
# answers
# ---------------------------------------------------------------------------

post_answers() {
  local run="$1" name answers="" escalations posted head key id kind text comment_id loose=""
  name="$(basename "$run")"
  jq -e --arg url "$PR_URL" '.pr_url == $url' "$run/pr-review.json" >/dev/null 2>&1 || \
    refuse "the review of $name is not on $PR_URL — pr-post.sh run $run posts it first, if "\
"it was made on this pull request"
  head="$HEAD_COMMIT"
  # The four answers to a finding, and the answers to
  # escalations; a file that is there must be read whole. Whether it was is told by the
  # exit code of its own read, never by a word in what was read: an answer may say what
  # failed.
  if [ -f "$run/answers.json" ]; then
    answers="$(jq -c '.[] | {finding_id, kind: "answer", answer, text: (.text // ""),
                             commit: (.commit // "")}' "$run/answers.json")" || \
      fail "the answers of $name are not readable: $run/answers.json"
  fi
  if [ -f "$run/escalations-answered.json" ]; then
    escalations="$(jq -c '.[] | select((.resolution // "") != "")
                          | {finding_id, kind: "escalation", answer: .resolution,
                             text: (.note // ""), by: (.by // "")}' \
                     "$run/escalations-answered.json")" || \
      fail "the answers of $name are not readable: $run/escalations-answered.json"
    answers="$answers"$'\n'"$escalations"
  fi
  printf '%s\n' "$answers" | jq -se 'all(.[]; (.finding_id | type) == "string"
    and (.kind == "escalation" or (.answer as $answer
      | ["fixed", "not-a-problem", "other-task", "unsettled"] | index($answer)) != null))' \
    >/dev/null || \
    fail "$run/answers.json holds an answer that is not fixed, not-a-problem, other-task or "\
"unsettled, or one with no finding_id"
  [ -f "$run/answers-posted.json" ] || printf '[]' >"$run/answers-posted.json"

  while IFS= read -r answer; do
    [ -n "$answer" ] || continue
    id="$(printf '%s' "$answer" | jq -r '.finding_id')"
    kind="$(printf '%s' "$answer" | jq -r '.kind')"
    jq -e --arg id "$id" --arg kind "$kind" \
      'any(.[]; .finding_id == $id and .kind == $kind)' "$run/answers-posted.json" >/dev/null \
      && continue
    # A fix without its commit was made in HEAD.
    answer="$(printf '%s' "$answer" | jq -c --arg head "$head" '
      if .answer == "fixed" and (.commit // "") == "" and .kind == "answer"
      then .commit = $head else . end')"
    printf '%s' "$answer" | jq -r '
      "**\(.answer)**"
      + (if (.commit // "") != "" then " in `\(.commit[0:7])`" else "" end)
      + (if (.by // "") != "" then ", by \(.by)" else "" end)
      + (if .text != "" then " — \(.text)" else "" end)' >"$SCRATCH/answer.md"
    comment_id="$(jq -r --arg id "$id" '.[$id] // empty' "$run/pr-comments.json" 2>/dev/null)"
    if [ -n "$comment_id" ]; then
      comment_id="$(post_reply "$comment_id" "answer $name $id" "$SCRATCH/answer.md" \
        "$run/answers.json")" || fail "gh could not post the answer to $id on $PR_URL"
    else
      # Those with no comment of their own — off the diff, or a /qa failure answered —
      # go together into one comment, posted after the loop.
      loose="$loose$(printf '%s' "$answer" | jq -c --arg text "$(cat "$SCRATCH/answer.md")" \
        '. + {shown: $text}')"$'\n'
      continue
    fi
    jq --argjson answer "$answer" --arg comment "$comment_id" \
      '. + [$answer + {comment_id: $comment}]' "$run/answers-posted.json" \
      >"$SCRATCH/posted.json" && mv "$SCRATCH/posted.json" "$run/answers-posted.json"
  done <<<"$answers"

  if [ -n "$loose" ]; then
    printf '%s' "$loose" | jq -sr '.[] | "**\(.finding_id)**: \(.shown)\n"' \
      >"$SCRATCH/answers.md"
    comment_id="$(post_comment "answers $name" "$SCRATCH/answers.md" "$run/answers.json")" || \
      fail "gh could not post the answers of $name on $PR_URL"
    printf '%s' "$loose" | jq -s --slurpfile posted "$run/answers-posted.json" \
      --arg comment "$comment_id" '$posted[0] + map(del(.shown) + {comment_id: $comment})' \
      >"$SCRATCH/posted.json" && mv "$SCRATCH/posted.json" "$run/answers-posted.json"
  fi
  echo "answers of $name posted: $PR_URL"
}

# ---------------------------------------------------------------------------
# reply, qa
# ---------------------------------------------------------------------------

# In the thread of a comment on a line, or else on the pull request. GitHub takes a reply
# only to the first comment of a thread, so a person's comment inside a thread is answered
# in it, at its root. The marker names the comment answered, by the id given, which
# publish.sh matches with the id or the node id of what the person wrote, and the answer.
post_person_reply() {
  local comment_id="$1" answer="$2" text_file="$3" lines issue_comments thread marker
  marker="reply $comment_id $answer"
  lines="$(gh_repo_api_list "$REPOSITORY" "pulls/$PR_NUMBER/comments")" || \
    fail "gh could not read the comments of $PR_URL"
  if printf '%s' "$lines" | jq -e --arg marker "<!-- loop:$marker -->" \
       'any(.[]; (.body // "") | startswith($marker))' >/dev/null; then
    echo "the reply to $comment_id ($answer) is on $PR_URL already: no second one"
    return 0
  fi
  thread="$(printf '%s' "$lines" | jq -r --arg id "$comment_id" \
    'first(.[] | select((.id | tostring) == $id or .node_id == $id)
           | (.in_reply_to_id // .id)) // empty')"
  if [ -n "$thread" ]; then
    post_reply "$thread" "$marker" "$text_file" "$text_file" >/dev/null || \
      fail "gh could not post the reply to $comment_id on $PR_URL"
  else
    # A read that failed says nothing of whether the reply is there: it is not posted on it.
    issue_comments="$(gh_repo_api_list "$REPOSITORY" "issues/$PR_NUMBER/comments")" || \
      fail "gh could not read the comments of $PR_URL"
    if printf '%s' "$issue_comments" | jq -e --arg marker "<!-- loop:$marker -->" \
         'any(.[]; (.body // "") | startswith($marker))' >/dev/null; then
      echo "the reply to $comment_id ($answer) is on $PR_URL already: no second one"
      return 0
    fi
    post_comment "$marker" "$text_file" "$text_file" >/dev/null || \
      fail "gh could not post the reply to $comment_id on $PR_URL"
  fi
  echo "reply to $comment_id ($answer) posted: $PR_URL"
}

# The digest of each comment in <comments>, kept with those of comments shown before; a copy
# that cannot write it has seen nothing, and a reply without GitHub is refused then.
keep_seen() {
  local id seen
  seen="$(jq -c 'if type == "object" then . else {} end' "$COMMENTS_SEEN" 2>/dev/null)"
  [ -n "$seen" ] || seen='{}'
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    seen="$(printf '%s' "$seen" | jq -c --arg id "$id" --arg digest "$(comment_digest "$1" "$id")" \
      '.[$id] = $digest')" || return 0
  done < <(printf '%s' "$1" | jq -r '.[].id')
  mkdir -p "${COMMENTS_SEEN%/*}" 2>/dev/null && printf '%s' "$seen" >"$COMMENTS_SEEN.new" \
    2>/dev/null && mv "$COMMENTS_SEEN.new" "$COMMENTS_SEEN" 2>/dev/null
  rm -f "$COMMENTS_SEEN.new"
  return 0
}

# What people wrote that is not settled, whole, for the loop to read before it answers,
# each with whose turn it is, as publish.sh says it (M8).
show_comments() {
  local open
  open="$(people_comments_open "$REPOSITORY" "$PR_NUMBER")" || \
    fail "gh could not read the comments of $PR_URL"
  keep_seen "$open"
  printf '%s' "$open" | jq -r --arg url "$PR_URL" \
    --arg theirs "$(turn_words user:a-person-said)" '
    if length == 0 then "nothing people wrote on \($url) waits for the loop"
    else .[] | "── \(.id) by \(.author) on \(.where), \(.at)"
                + (if .answered == null then " — not answered: the loop'"'"'s"
                   elif .answered == "unsettled"
                   then " — answered unsettled: the loop'"'"'s to settle"
                   else " — answered \(.answered): \($theirs)" end),
               .text, "" end'
}

post_qa() {
  local qa_dir="$1" comment_id
  [ -f "$qa_dir/report.md" ] || refuse "$qa_dir has no report.md — /qa writes it (step 4)"
  if jq -e --arg url "$PR_URL" '.pr_url == $url' "$qa_dir/pr-comment.json" >/dev/null 2>&1; then
    echo "the report of $(basename "$qa_dir") is on $PR_URL already: no second one"
    return 0
  fi
  # Whole, in as many comments as it takes, parts after the first marked as such: the
  # report stays on the pull request when the folder of the run is gone.
  local parts count part ids="[]"
  parts="$(jq -Rsc '[range(0; length; 60000) as $at | .[$at:$at + 60000]]' "$qa_dir/report.md")"
  count="$(printf '%s' "$parts" | jq 'length')"
  for part in $(seq 0 $((count - 1))); do
    printf '%s' "$parts" | jq -r --argjson part "$part" --argjson count "$count" '
      (if $count > 1 then "*Part \($part + 1) of \($count).*\n\n" else "" end) + .[$part]' \
      >"$SCRATCH/part.md"
    comment_id="$(post_comment "qa $(basename "$qa_dir")$([ "$part" -eq 0 ] || echo " part $((part + 1))")" \
      "$SCRATCH/part.md" "$qa_dir/report.md")" || \
      fail "gh could not post the report of /qa on $PR_URL"
    ids="$(printf '%s' "$ids" | jq -c --arg id "$comment_id" '. + [$id]')"
  done
  jq -n --argjson ids "$ids" --arg url "$PR_URL" '{id: $ids[0], ids: $ids, pr_url: $url}' \
    >"$qa_dir/pr-comment.json"
  echo "report of $(basename "$qa_dir") posted: $PR_URL"
}

# The report of the checks a merged task owed, as one comment on the pull request that was
# merged, which the list in the folder names.
post_after_merge() {
  local folder="$1" owing comment_id
  [ -f "$folder/owed.json" ] && [ -s "$folder/report.md" ] || \
    refuse "$folder holds no checks owed after a merge, or no report.md yet"
  owing="$(jq -r '.task // ""' "$folder/owed.json")"
  PR_URL="$(jq -r '.pr_url // ""' "$folder/owed.json")"
  PR_NUMBER="$(jq -r '.pr_number // ""' "$folder/owed.json")"
  [ -n "$owing" ] && [ -n "$PR_URL" ] && [ -n "$PR_NUMBER" ] || \
    refuse "$folder/owed.json does not name the task and its pull request"
  if json_holds --arg url "$PR_URL" '.pr_url == $url' "$folder/pr-comment.json"; then
    echo "the report of the checks after the merge of $owing is on $PR_URL already: no second one"
    return 0
  fi
  comment_id="$(post_comment "after-merge $owing" "$folder/report.md" "$folder/report.md")" || \
    fail "gh could not post the report of the checks after the merge of $owing on $PR_URL"
  jq -n --arg id "$comment_id" --arg url "$PR_URL" '{id: $id, pr_url: $url}' \
    >"$folder/pr-comment.json"
  echo "report of the checks after the merge of $owing posted: $PR_URL"
}

# ---------------------------------------------------------------------------
# owed
# ---------------------------------------------------------------------------

# Everything on the pull request as it is now, as [{id, text}]: what people wrote, and the
# loop's own posts, which a comment id kept here never names.
comments_now() {
  local issue_comments reviews line_comments
  issue_comments="$(gh_repo_api_list "$REPOSITORY" "issues/$PR_NUMBER/comments")" || return 1
  reviews="$(gh_repo_api_list "$REPOSITORY" "pulls/$PR_NUMBER/reviews")" || return 1
  line_comments="$(gh_repo_api_list "$REPOSITORY" "pulls/$PR_NUMBER/comments")" || return 1
  printf '%s\n' "$issue_comments" "$reviews" "$line_comments" \
    | jq -sc 'add | map({id: (.id | tostring), text: (.body // "")})'
}

# send_reply <record> <comments>: the reply kept, sent only while the comment it answers is
# as it was read and its text file holds what it held then. Otherwise it is not sent, it is
# kept no longer, and the line says what the loop does: read the comment again and answer.
send_reply() {
  local record="$1" id answer seen file written
  id="$(jq -r '.id // ""' "$record")"
  answer="$(jq -r '.answer // ""' "$record")"
  seen="$(jq -r '.seen // ""' "$record")"
  file="$(jq -r '.file // ""' "$record")"
  written="$(jq -r '.written // ""' "$record")"
  if [ "$(printf '%s' "$2" | jq -r --arg id "$id" 'any(.[]; .id == $id)')" != true ]; then
    echo "the reply to $id is not sent: the comment is no longer on $PR_URL — read what is "\
"there with pr-post.sh comments, and answer what it says now" >&2
  elif [ "$(comment_digest "$2" "$id")" != "$seen" ]; then
    echo "the reply to $id is not sent: the comment changed since it was read — read it again "\
"with pr-post.sh comments, and answer what it says now" >&2
  elif [ ! -f "$file" ]; then
    echo "the reply to $id is not sent: its text file $file is gone — answer it again with "\
"pr-post.sh reply" >&2
  elif [ "$(sha256_stdin <"$file")" != "$written" ]; then
    echo "the reply to $id is not sent: its text file $file changed since the reply was kept "\
"— answer it again with pr-post.sh reply" >&2
  else
    post_person_reply "$id" "$answer" "$file"
    rm -f "$record"
    echo "sent: the reply to $id ($answer)"
    return 0
  fi
  rm -f "$record"
}

# Everything the records show is not on GitHub, in the order of owed_to_github, each part
# as its own command posts it; a step that fails ends the command. Nothing that was computed
# while GitHub gave no answer is sent: the statuses and the description are made now.
send_owed() {
  local run head folder count record comments=""
  while IFS= read -r run; do
    run_passed_over "$run" || continue
    echo "the review of $run is not sent: $(jq -r '.head // ""' "$run/meta.json"), the commit "\
"it reviewed, is no commit of $BRANCH any more, and nothing is posted for it" >&2
  done < <(review_runs_on "$TASK_ID" "$PR_URL")
  while IFS= read -r run; do
    [ -n "$run" ] || continue
    head="$(jq -r '.head // ""' "$run/meta.json")"
    git merge-base --is-ancestor "$head" "refs/remotes/$REMOTE/$BRANCH" 2>/dev/null || \
      refuse "$run reviewed $head, which is not on $REMOTE yet: the push of $head is owed "\
"first: publish.sh alone sends it, then the review"
    if [ -z "$(jq -r '.pr_url // empty | strings' "$run/meta.json")" ]; then
      jq --arg url "$PR_URL" '.pr_url = $url' "$run/meta.json" >"$SCRATCH/meta.json" && \
        mv "$SCRATCH/meta.json" "$run/meta.json" || \
        fail "$PR_URL could not be written into $run/meta.json"
    fi
    post_run "$run" without-statuses
    echo "sent: the review of $run"
  done < <(owed_runs "$TASK_ID" "$PR_URL")
  while IFS= read -r run; do
    [ -n "$run" ] || continue
    ! run_passed_over "$run" || continue
    count="$(owed_answers "$run")"
    [ "${count:-0}" -gt 0 ] || continue
    post_answers "$run"
    echo "sent: $count answer(s) of $run"
  done < <(review_runs_on "$TASK_ID" "$PR_URL")
  while IFS= read -r folder; do
    [ -n "$folder" ] || continue
    post_qa "$folder"
    echo "sent: the report of $folder"
  done < <(owed_reports "$TASK_ID")
  while IFS= read -r folder; do
    [ -n "$folder" ] || continue
    ( post_after_merge "$folder" ) || exit $?
    echo "sent: the report of the checks after the merge in $folder"
  done < <(owed_after_merge_reports)
  while IFS= read -r record; do
    [ -n "$record" ] || continue
    [ -n "$comments" ] || comments="$(comments_now)" || \
      fail "gh could not read the comments of $PR_URL"
    send_reply "$record" "$comments"
  done < <(owed_replies)
  post_statuses || fail "the statuses could not be posted on $PR_URL"
  post_body
  echo "sent: the statuses and the description, made now"
  echo "nothing more is owed to $PR_URL"
}

case "$COMMAND" in
  owed)     send_owed ;;
  run)      post_run "$ARGUMENT" ;;
  after-merge) post_after_merge "$ARGUMENT" ;;
  comments) show_comments ;;
  work)     if [ -n "$OFFLINE" ] || \
               ! git fetch -q "$REMOTE" "+refs/heads/$BASE:refs/remotes/$REMOTE/$BASE"; then
              [ -n "$OFFLINE" ] || connection_lost "$REMOTE" || \
                fail "could not read $BASE from $REMOTE; git says why above"
              OFFLINE="the remote $REMOTE"
              git show-ref --verify --quiet "refs/remotes/$REMOTE/$BASE" || {
                halt 75 "POSTING WAITS — $(remote_gives_no_answer "$REMOTE"), and its $BASE was "\
"never fetched here" loop "go on with what needs no GitHub, and run this again when it answers"
              }
              echo "── $OFFLINE gives no answer: the merge base is of $BASE as last fetched" >&2
            fi
            [ -z "$TARGET_TIP" ] || [ "$TARGET_TIP" = "$(git rev-parse "refs/remotes/$REMOTE/$BASE")" ] ||
              refuse "PR target changed during fetch. Recheck the dependency."
            jq -n --arg work "$(tree_fingerprint)" --arg head "$HEAD_COMMIT" \
              --arg merge_base "$(git merge-base "${TARGET_TIP:-refs/remotes/$REMOTE/$BASE}" HEAD)" \
              '{work: $work, head: $head, merge_base: $merge_base}' ;;
  answers)  post_answers "$ARGUMENT"
            post_statuses || fail "the statuses could not be posted on $PR_URL"
            post_body ;;
  reply)    post_person_reply "${ARGUMENTS[0]}" "${ARGUMENTS[1]}" "$ARGUMENT"
            # A reply posted now takes the place of one kept for the same comment.
            rm -f "$REPLIES_OWED/${ARGUMENTS[0]}.json" ;;
  qa)       post_qa "$ARGUMENT"
            post_statuses || fail "the statuses could not be posted on $PR_URL"
            post_body ;;
  statuses) post_statuses || fail "the statuses could not be posted on $PR_URL" ;;
  body)     post_body ;;
esac
