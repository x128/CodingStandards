#!/usr/bin/env bash
#
# review.sh — one review pass: reviewer → quote verification → maintainer triage. It reads the
# code and runs no check and no test: those are autotests.sh, which comes first, and a review is
# refused until it is green on the work as it is.
#
# The loop around this (rounds, landing, advancing) is driven by /next.
# Landing lives in land.sh.
#
# Runs FROM THE SUBMODULE. Never copy or edit this file: it is shared across
# projects and updates with update.sh.
#
# What it reads from your project (.review/ — yours to edit):
#   review-policy.md, land.conf, and any prompts/ or schemas/ you choose to override.
# What it reads from the submodule (shared defaults):
#   prompts/, schemas/ — used whenever .review/ has no override.
#
# Usage, from your project root:
#   review.sh [--base <ref>] [--threshold <sev>] [--task-file <task.json>]
#             [--past-limit [--because <why>]] [--dry-run]
#
# Without --base, reviews the uncommitted work — exactly what land.sh commits.
# What the autotests of the work came to, gates.json and e2e.json, is copied into the run: a
# landing, publish.sh and the pull request read it there.
# A review after fixes reads what changed since the review before it, with the whole
# change beside it, up to FULL_REVIEW_AFTER of land.conf.
# With --base <ref>, reviews the whole branch since that ref (a final pass).
# At LANDING=pr and merge, reviews the task's pull request instead: its change since
# the merge base with the base branch, committed and pushed by land.sh; the run is
# then posted there (pr-post.sh run). --dry-run reviews the uncommitted work, as at
# push, and posts nothing.
#
# Exit codes:
#   0  clean — nothing accepted above the threshold
#   3  accepted findings remain — hand them to the executor; then autotests.sh, then this again
#   4  escalations — answered before landing (/next, "What the scripts answer")
#   5  review unusable — every finding failed quote verification; re-run
#   6  nothing ran: the task is at its limit of reviews, or the script read a circle in its runs
#      or in its /qa records — its last line says whose turn it is (--past-limit runs once more)
#   1  pipeline error, including any malformed agent output (fails closed); refused, with no model
#      called and no review counted: the autotests are not green on this work, or, at LANDING=pr
#      and merge, work that is not committed or a pull request that is not at HEAD; a run
#      that could not be posted on the pull request. When the remote or GitHub gives no answer at
#      all, the run reviews here from the base as last fetched, keeps its own exit code and says
#      what it owes GitHub, which publish.sh alone sends when it answers
#
# Where the standards are a repository inside the project, each run first fetches their origin
# (at most 20 s where `timeout` is there, never asking for a password) and says in its first
# line when the project's copy is behind; with no network it says nothing.
#
# Requires: jq >= 1.6, git, and whichever agent CLIs REVIEWER_CMD / MAINTAINER_CMD use.
# VERIFY CLI FLAGS against your installed versions before first use.

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step
SCRIPT=review.sh
# A project set up before the documents were renamed keeps its policy as REVIEW_POLICY.md: it is
# read under that name until the project renames it.
POLICY_FILE=review-policy.md
PROJECT_REVIEW="$(git rev-parse --show-toplevel 2>/dev/null)/.review"
[ -f "$PROJECT_REVIEW/$POLICY_FILE" ] || [ ! -f "$PROJECT_REVIEW/REVIEW_POLICY.md" ] \
  || POLICY_FILE=REVIEW_POLICY.md
NEEDED=("$POLICY_FILE")
# shellcheck source=task-run.sh
. "$LIB_DIR/task-run.sh"

FULL_REVIEW_AFTER="$(read_conf "$REVIEW_DIR/land.conf" FULL_REVIEW_AFTER 30)"
case "$FULL_REVIEW_AFTER" in
  ''|*[!0-9]*|0?*|????*)
    echo "FULL_REVIEW_AFTER in $REVIEW_DIR/land.conf must be a whole number from 0 to 100, "\
"not '$FULL_REVIEW_AFTER'" >&2
    exit 1 ;;
esac
[ "$FULL_REVIEW_AFTER" -le 100 ] || {
  echo "FULL_REVIEW_AFTER in $REVIEW_DIR/land.conf must be a whole number from 0 to 100, "\
"not '$FULL_REVIEW_AFTER'" >&2
  exit 1
}

# Answer work: a task whose category is one of ANSWER_CATEGORIES of land.conf ("research
# document" unless it says otherwise; none, no category) gives an answer or a text, not the
# app. Its review holds the work only for an error in the answer to an exit criterion — the
# maintainer gives that, and only that, the severity blocker (prompts/maintainer.md, "Answer
# work") — and its rounds end at the second review in a row that accepts findings but no
# such error: those are recorded in optional.json and hold nothing.
ANSWER_WORK=false
TASK_CATEGORY=""
[ -z "$TASK_FILE" ] || TASK_CATEGORY="$(jq -r '.category // "" | strings' "$TASK_FILE")"
read -r -a ANSWER_CATEGORIES <<<"$(read_conf "$REVIEW_DIR/land.conf" ANSWER_CATEGORIES \
  "research document")"
for category in ${ANSWER_CATEGORIES[@]+"${ANSWER_CATEGORIES[@]}"}; do
  [ -z "$TASK_CATEGORY" ] || [ "$category" != "$TASK_CATEGORY" ] || ANSWER_WORK=true
done

# Each role runs in its own fresh session, which keeps the maintainer from
# rubber-stamping the reviewer. The model and effort of each role come from
# .claude/agents.conf, one line per role ("REVIEWER=opus high"), opus when it names
# none. Each runs in a process of its own, with no session to inherit a model from,
# so "inherit" is refused. They are printed before anything runs, so the user sees
# what a run costs before it does. REVIEWER_CMD or MAINTAINER_CMD replaces a role's
# whole command.
AGENTS_CONF="$(dirname "$REVIEW_DIR")/.claude/agents.conf"
role_flags() {
  local model="${1%% *}" effort=""
  [ "$model" = "$1" ] || effort="${1#* }"
  printf -- '--model %s ' "$model"
  [ -z "$effort" ] || printf -- '--effort %s ' "$effort"
}

REVIEWER_SETTING="$(role_setting REVIEWER)" || exit 1
MAINTAINER_SETTING="$(role_setting MAINTAINER)" || exit 1
REVIEWER_SHOWN="${REVIEWER_CMD:+REVIEWER_CMD}"
MAINTAINER_SHOWN="${MAINTAINER_CMD:+MAINTAINER_CMD}"
# The reviewer holds Bash to verify claims, but not gh: the pull request holds the
# verdicts. Only verified transfers go into the prompt. --tools leaves a role only
# the tools it may use: without it the
# descriptions of every other tool go to the model with each request, some thirty
# thousand tokens that the role cannot use.
REVIEWER_CMD="${REVIEWER_CMD:-claude -p $(role_flags \
"$REVIEWER_SETTING")--tools Read,Grep,Glob,Bash --allowedTools Read,Grep,Glob,Bash \
--disallowedTools \"Bash(gh:*)\" --output-format json}"
MAINTAINER_CMD="${MAINTAINER_CMD:-claude -p $(role_flags \
"$MAINTAINER_SETTING")--tools Read --allowedTools Read --output-format json}"
MODELS="reviewer ${REVIEWER_SHOWN:-$REVIEWER_SETTING}, "\
"maintainer ${MAINTAINER_SHOWN:-$MAINTAINER_SETTING}"
CODEX_REVIEWER=default
CODEX_MAINTAINER=default
if [ "${EVAL_PROVIDER:-}" = codex ] || [ "${EVAL_FALLBACK:-}" = codex ]; then
  CODEX_REVIEWER="$(role_setting CODEX_REVIEWER default)" || exit 1
  CODEX_MAINTAINER="$(role_setting CODEX_MAINTAINER default)" || exit 1
fi
if [ "${EVAL_PROVIDER:-claude}" = codex ]; then
  MODELS="reviewer ${REVIEWER_SHOWN:-codex $CODEX_REVIEWER}, "\
"maintainer ${MAINTAINER_SHOWN:-codex $CODEX_MAINTAINER}"
fi
echo "── models: $MODELS ($AGENTS_CONF)"
[ -z "$STANDARDS_VERSION" ] || echo "── standards: version $STANDARDS_VERSION"

# What the merges of earlier tasks still owe — checks that /qa put off until after them —
# is said in every run and stops none (common.sh).
say_after_merge_unsettled "$REVIEW_DIR/land.conf"

# One source of truth for the threshold: land.conf, overridable per run by the
# flag. The value actually used is recorded in the run so land.sh cannot
# disagree with the review that produced it.
THRESHOLD="$(read_conf "$REVIEW_DIR/land.conf" THRESHOLD major)"
[ -n "$THRESHOLD_CLI" ] && THRESHOLD="$THRESHOLD_CLI"

# The gate before the review. Nothing is read by a model until the checks and the end-to-end tests
# of this very work are green (autotests_lack, common.sh): what a free test can send back costs
# no review. A refusal is no run: it leaves no folder and counts nothing.
AUTOTESTS="$(autotests_run_of "$TASK_ID")" || exit 1
LACK="$(autotests_lack "$AUTOTESTS" "$TASK_FILE" "$DIFF_FROM_COMMIT")"
if [ -n "$LACK" ]; then
  THEN="$LIB_DIR/autotests.sh"
  [ -z "$BASE" ] || THEN="$THEN --base $BASE"
  [ -z "$TASK_FILE" ] || THEN="$THEN --task-file ${TASK_FILE#"$PROJECT_ROOT"/}"
  [ "$DRY_RUN" = false ] || THEN="$THEN --dry-run"
  halt 1 "REVIEW REFUSED — the autotests are not green on this work: $LACK. No review was made." \
    loop "run ${THEN#"$PROJECT_ROOT"/}; once it is green, review.sh again"
fi
# Autotests that passed a stop were run for one review, which no stop holds.
if [ "$(jq -r '.[-1].run // ""' <<<"${RUNS:-[]}")" = "$AUTOTESTS" ] \
   && json_holds '.past_limit == true' "$AUTOTESTS/meta.json"; then
  STOP=-
  STOP_WHOSE=-
fi
act_on_stop

# Shared default from the submodule, unless the project overrides it in .review/.
lib_file() {
  local relative_path="$1"
  if [ -f "$REVIEW_DIR/$relative_path" ]; then
    printf '%s' "$REVIEW_DIR/$relative_path"
  else
    printf '%s' "$LIB_DIR/$relative_path"
  fi
}

# Reads one field's allowed values straight out of the schema that is sent to the
# model. The schema and this script used to hold two hand-written copies of the
# same enum, so adding a `decision_rule` meant editing both, and the drift would
# surface only as every verdict suddenly being malformed. Deriving them also
# means a project that overrides a schema under `.review/` is validated against
# its own file rather than against the submodule's.
schema_enum() {
  local schema_file="$1" array_property="$2" field="$3" values
  values="$(jq -ce --arg a "$array_property" --arg f "$field" \
    '.properties[$a].items.properties[$f].enum
     | if type == "array" and length > 0 then . else empty end' "$schema_file" 2>/dev/null)" || {
    echo "$schema_file has no usable enum for $field — refusing to validate against nothing" >&2
    return 1
  }
  printf '%s' "$values"
}

# The one thing the schemas cannot express: severities are ordered. Adding a
# severity to a schema without a rank here would make it compare against null,
# and in jq every number is >= null — the whole point of the threshold would
# quietly vanish. So the two are cross-checked rather than merely both existing.
RANKS='{"blocker":3,"major":2,"minor":1,"nit":0}'

SCHEMA_SEVERITIES=\
"$(schema_enum "$(lib_file schemas/review-findings.schema.json)" findings severity)" || exit 1
if ! printf '%s' "$RANKS" | jq -e --argjson declared "$SCHEMA_SEVERITIES" \
     '(keys | sort) == ($declared | sort)' >/dev/null; then
  echo "the severity ranks in review.sh and the severities in the findings schema disagree." >&2
  echo "  ranks:  $(printf '%s' "$RANKS" | jq -rc 'keys | sort | join(", ")')" >&2
  echo "  schema: $(printf '%s' "$SCHEMA_SEVERITIES" | jq -rc 'sort | join(", ")')" >&2
  echo "  an unranked severity compares against null and defeats the threshold." >&2
  exit 1
fi

# An unknown threshold indexes to null, with the same consequence: a typo would
# send every nit to the executor and silently empty the optional list.
if ! printf '%s' "$RANKS" | jq -e --arg t "$THRESHOLD" 'has($t)' >/dev/null; then
  echo "unknown threshold '$THRESHOLD' — use "\
"$(printf '%s' "$RANKS" | jq -r 'keys_unsorted | join(", ")')" >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Unwraps an agent CLI's response envelope and strips markdown fences.
# Pulls the JSON payload out of an agent's reply. Models wrap it in prose on
# both sides, and both sides have to be survivable: a range match to EOF chokes
# on a closing fence or "let me know if you want more detail", while taking the
# first brace-balanced object chokes on prose that merely mentions `{tenant}`.
# Either way a paid reviewer+maintainer pass dies on a parse error.
#
# So: emit every brace-balanced candidate, take the first one jq accepts.
# Quoted braces and escaped quotes are tracked, so a `}` inside a reason string
# does not close an object early. Prose containing a *valid* JSON object ahead of
# the real payload would still win — the structural checks below reject it, with
# a message naming the schema.
extract_json() {
  local raw inner candidate
  raw="$(cat)"
  if inner="$(printf '%s' "$raw" | jq -er '.result? // empty' 2>/dev/null)" && [ -n "$inner" ]; then
    raw="$inner"
  fi
  while IFS= read -r -d $'\036' candidate; do
    if printf '%s' "$candidate" | jq -e . >/dev/null 2>&1; then
      printf '%s' "$candidate"
      return 0
    fi
  done < <(printf '%s' "$raw" | awk '
    BEGIN { depth = 0; started = 0; in_string = 0; escaped = 0; SEP = sprintf("%c", 30) }
    {
      out = ""
      for (i = 1; i <= length($0); i++) {
        c = substr($0, i, 1)
        if (!started) { if (c == "{") started = 1; else continue }
        out = out c
        if (escaped) { escaped = 0; continue }
        if (in_string) {
          if (c == "\\") escaped = 1
          else if (c == "\"") in_string = 0
          continue
        }
        if (c == "\"") { in_string = 1; continue }
        if (c == "{") depth++
        else if (c == "}") {
          depth--
          if (depth == 0) { print out; print SEP; started = 0; out = "" }
        }
      }
      if (started) print out
    }
    END { if (started) print SEP }')
  # Nothing parsed. Hand back the whole reply so the caller's "invalid JSON"
  # message points at a file containing what the agent actually said.
  printf '%s' "$raw"
}

# run_agent <command> <prompt> <output> <label>, timed as the stage review or triage.
run_agent() {
  local since status stage=review outcome=pass
  since="$(date +%s)"
  ask_agent "$@"
  status=$?
  [ "$4" = reviewer ] || stage=triage
  [ "$status" -eq 0 ] || outcome=none
  stage_took "$RUN_DIR" "$TASK_ID" "$stage" "$since" "$outcome"
  return "$status"
}

ask_agent() {
  local command="$1" prompt_file="$2" output_file="$3" label="$4"
  echo "── $label" >&2
  # eval, not word splitting: a command with a quoted argument
  # (--append-system-prompt "a b") must survive intact. The CLI's answer is kept
  # whole, <run>/<label>.cli.json: its tokens and cost go into the summary.
  local explicit="$REVIEWER_SHOWN" setting="$CODEX_REVIEWER"
  if [ "$label" = maintainer ]; then
    explicit="$MAINTAINER_SHOWN"
    setting="$CODEX_MAINTAINER"
  fi
  if [ "$label" = reviewer ] && [ -s "$PENDING_REVIEW" ]; then
    jq -ce '.call' "$PENDING_REVIEW" >>"$RUN_DIR/providers.jsonl" || return 1
    jq -ce '{result: (.answer | tojson)}' "$PENDING_REVIEW" >"$RUN_DIR/reviewer.cli.json" || return 1
    echo "   reused completed review from $(jq -r '.run' "$PENDING_REVIEW")" >&2
    rm -f "$PENDING_REVIEW"
  elif [ -z "$explicit" ]; then
    task_files_between "$DIFF_FROM_COMMIT" "$WORK_TREE" | \
      python3 -B "$LIB_DIR/review_role.py" "$label" "$prompt_file" \
      "$command" "$setting" "$WORK_TREE" >"$RUN_DIR/$label.cli.json" || return 1
  else
    local status=completed
    eval "$command" <"$prompt_file" >"$RUN_DIR/$label.cli.json" || status=failed
    printf '{"role":"%s","provider":"%s","status":"%s"}\n' "$label" "$explicit" "$status" \
      >>"$RUN_DIR/providers.jsonl"
    if [ "$status" = failed ]; then
      echo "   $label failed to run" >&2
      return 1
    fi
  fi
  extract_json <"$RUN_DIR/$label.cli.json" >"$output_file"
  if ! jq -e . "$output_file" >/dev/null 2>&1; then
    echo "   $label returned invalid JSON — see $output_file" >&2
    return 1
  fi
}

# Nearest line in the file whose text contains the quote, and on how many lines the
# file holds it, as `<line> <lines>`; or nothing at all.
# The reviewer reads line numbers off a unified diff, so being a few lines out
# is ordinary; the quote is the reliable part. Relocating beats dropping —
# a dropped finding is a silent loss of recall.
#
# Matching uses the quote's first non-blank line: models quote whole signatures
# and multi-line conditions, and a line-by-line search can never match a needle
# containing a newline. That silently deleted every such finding.
locate_quote() {
  local findings_file="$1" finding_id="$2" source_file="$3"
  jq -r --arg id "$finding_id" --rawfile src "$source_file" '
    ($src | split("\n")) as $lines
    | (.findings[] | select(.id == $id)) as $finding
    | ($finding.code_quote
       | split("\n") | map(select(test("\\S"))) | (.[0] // "")
       | gsub("^\\s+|\\s+$"; "")) as $needle
    | if ($needle | length) == 0 then empty
      else
        [ range(0; $lines | length) | select($lines[.] | contains($needle)) | . + 1 ] as $hits
        | if ($hits | length) == 0 then empty
          else ($hits | map({line: ., distance: ((. - $finding.line) | fabs)})
                      | sort_by(.distance) | "\(.[0].line) \($hits | length)")
          end
      end
  ' "$findings_file" 2>/dev/null
}

# Drops findings whose quote appears nowhere in the file, and corrects the line
# number of the rest. Cheap, deterministic, and it removes a large share of
# hallucinated findings before the maintainer sees them. With a third file it
# writes there on how many lines of its file each located quote stands, as
# {<finding id>: <lines>}: a quote the file holds at several places names no one
# place, and the reading of a task's runs does not take it for one (same_place,
# common.sh).
verify_quotes() {
  local input_file="$1" output_file="$2" lines_file="${3:-}"
  local finding_id source_file cited_line actual_line held
  local corrections=""

  # id, file and line come out in one read rather than one jq call each, and the
  # corrections accumulate as plain lines rather than by re-serialising a growing
  # JSON array per finding.
  while IFS=$'\t' read -r finding_id source_file cited_line; do
    if [ ! -f "$source_file" ]; then
      echo "   dropped $finding_id — no such file: $source_file" >&2
      continue
    fi
    read -r actual_line held <<<"$(locate_quote "$input_file" "$finding_id" "$source_file")"
    if [ -z "$actual_line" ]; then
      echo "   dropped $finding_id — quote not found anywhere in $source_file" >&2
      continue
    fi
    if [ "$actual_line" != "$cited_line" ]; then
      echo "   relocated $finding_id — $source_file:$cited_line → :$actual_line" >&2
    fi
    corrections="$corrections$finding_id $actual_line $held"$'\n'
  done < <(jq -r '.findings[] | [.id, .file, .line] | @tsv' "$input_file")

  if [ -n "$lines_file" ]; then
    printf '%s' "$corrections" | jq -Rs '
      [split("\n")[] | select(length > 0) | split(" ") | {key: .[0], value: (.[2] | tonumber)}]
      | from_entries' >"$lines_file" || return 1
  fi

  # A finding with no correction line was dropped, and drops must be silent
  # losses of noise only — an id that survives always carries a located line.
  printf '%s' "$corrections" | jq -R --slurpfile findings "$input_file" -s '
    ( split("\n") | map(select(length > 0) | split(" ")'\
' | {id: .[0], line: (.[1] | tonumber)}) ) as $corrections
    | {findings: [ $findings[0].findings[]
        | . as $finding
        | ($corrections[] | select(.id == $finding.id)) as $correction
        | $finding + {line: $correction.line} ]}' >"$output_file"
}

# Fails closed on anything the maintainer got wrong: a missing enum, a verdict
# for a finding that does not exist, a finding with no verdict. Any of these
# used to read as "nothing accepted" and land the task.
validate_verdicts() {
  local verdicts_file="$1" findings_file="$2" schema_file
  local verdict_values severity_values rule_values min_reason
  schema_file="$(lib_file schemas/maintainer-verdicts.schema.json)"

  verdict_values="$(schema_enum "$schema_file" verdicts verdict)"   || return 1
  severity_values="$(schema_enum "$schema_file" verdicts severity)" || return 1
  rule_values="$(schema_enum "$schema_file" verdicts decision_rule)" || return 1
  min_reason="$(jq -r '.properties.verdicts.items.properties.reason.minLength // 1' "$schema_file")"

  jq -e --argjson verdicts "$verdict_values" --argjson severities "$severity_values" \
        --argjson rules "$rule_values" --argjson min_reason "$min_reason" '
    def in_enum($values): . as $value | $values | any(. == $value);
    (.verdicts | type) == "array"
      and (.verdicts | length) > 0
      and all(.verdicts[];
              ((.finding_id? // "") != "")
              and ((.verdict? // "") | in_enum($verdicts))
              and ((.severity? // "") | in_enum($severities))
              and ((.decision_rule? // "") | in_enum($rules))
              and ((.reason? // "") | length) >= $min_reason)
  ' "$verdicts_file" >/dev/null 2>&1 || {
    echo "   maintainer output is malformed. Every verdict needs finding_id, plus:" >&2
    echo "     verdict       $(printf '%s' "$verdict_values" | jq -r 'join("|")')" >&2
    echo "     severity      $(printf '%s' "$severity_values" | jq -r 'join("|")')" >&2
    echo "     decision_rule $(printf '%s' "$rule_values" | jq -r 'join("|")')" >&2
    echo "     reason        at least $min_reason characters" >&2
    echo "   decision_rule is what /policy reads when a verdict was wrong; a verdict without" >&2
    echo "   one is not a decision, it is an opinion." >&2
    return 1
  }

  jq -e --slurpfile findings "$findings_file" '
    ([.verdicts[].finding_id] | sort) == ([$findings[0].findings[].id] | sort)
  ' "$verdicts_file" >/dev/null 2>&1 || {
    echo "   verdicts do not match findings one-to-one — see $verdicts_file" >&2
    jq -r --slurpfile findings "$findings_file" '
      ([.verdicts[].finding_id] - [$findings[0].findings[].id]) as $unknown
      | ([$findings[0].findings[].id] - [.verdicts[].finding_id]) as $unjudged
      | "   verdicts for unknown findings: \($unknown | join(", ") // "none")\n'\
'   findings with no verdict: \($unjudged | join(", ") // "none")"
    ' "$verdicts_file" >&2
    return 1
  }
}

# Work that reaches the app is no answer work, whatever the category of its task: its
# findings are about what the user runs. With no E2E_PATHS the category alone says it.
if [ "$ANSWER_WORK" = true ] \
   && ! json_holds '.status == "unreached"' "$(run_e2e_record "$AUTOTESTS")" \
   && [ -n "$(read_conf "$REVIEW_DIR/land.conf" E2E_PATHS "")" ]; then
  ANSWER_WORK=false
fi

# A review after fixes. The first review of a task reads the whole change. A later one
# reads what changed since the review before it, with the whole change beside it, while
# the lines changed since the last full review are no more than FULL_REVIEW_AFTER percent
# of the lines of the whole change. Past that share the review is full again, so that a row
# of small fixes is read as a whole too; so it is with --base, with FULL_REVIEW_AFTER=0,
# where a tree of those reviews is not there to read, and where one of them had another
# threshold or task file. The files compared are those of the task's change at either
# review: a base that moved between them brings in nothing the task does not touch, and
# where it changed a file the task touches, the review is full.
REVIEW_KIND=full
REVIEW_AFTER=""
REVIEW_AFTER_TREE=""
CHANGED_FILES=()
CHANGED_LINES=null
SINCE_FULL_LINES=null
WHOLE_LINES=null
# run_object <run> <field> <type>: the tree or commit the run's meta.json names, where the
# repository still has it.
run_object() {
  local object
  object="$(jq -r --arg field "$2" --arg threshold "$THRESHOLD" --arg task "$TASK_FILE" '
    select(.threshold == $threshold and (.base // "HEAD") == "HEAD"
           and (.task_file // "") == $task)
    | .[$field] // "" | strings' "$1/meta.json" 2>/dev/null)"
  [ -n "$object" ] && git cat-file -e "$object^{$3}" 2>/dev/null && printf '%s\n' "$object"
}
# files_of <command>...: the files the command prints, NUL after each, into FILES.
files_of() {
  local file
  FILES=()
  while IFS= read -r -d '' file; do
    FILES+=("$file")
  done < <("$@" | sort -zu)
}
change_then_and_now() {
  task_files_between "$1" "$2"
  task_files_between "$DIFF_FROM_COMMIT" "$WORK_TREE"
}
review_kind() {
  local before full="" run before_tree before_from full_tree full_from
  [ -n "$TASK_ID" ] && [ -z "$BASE" ] && [ -n "$WORK_TREE" ] && [ -n "$DIFF_FROM_COMMIT" ] \
    && [ "$FULL_REVIEW_AFTER" -gt 0 ] || return 0
  before="$(printf '%s' "$RUNS" | jq -r '[.[] | select(.reviewed)] | last | .run // ""')"
  [ -n "$before" ] && transfers_still_open "$before" || return 0
  while IFS= read -r run; do
    if [ "$(jq -r '.review_kind // "full"' "$run/meta.json" 2>/dev/null)" != fix ]; then
      full="$run"
      break
    fi
  done < <(printf '%s' "$RUNS" | jq -r '[.[] | select(.reviewed) | .run] | reverse | .[]')
  [ -n "$full" ] || return 0
  before_tree="$(run_object "$before" work_tree tree)" \
    && before_from="$(run_object "$before" diff_from commit)" \
    && full_tree="$(run_object "$full" work_tree tree)" \
    && full_from="$(run_object "$full" diff_from commit)" || return 0
  files_of task_files_between "$DIFF_FROM_COMMIT" "$WORK_TREE"
  [ "${#FILES[@]}" -gt 0 ] || return 0
  WHOLE_LINES="$(lines_between "$DIFF_FROM_COMMIT" "$WORK_TREE" "${FILES[@]}")"
  files_of change_then_and_now "$full_from" "$full_tree"
  git --literal-pathspecs diff --quiet "$full_from" "$DIFF_FROM_COMMIT" -- "${FILES[@]}" \
    || return 0
  SINCE_FULL_LINES="$(lines_between "$full_tree" "$WORK_TREE" "${FILES[@]}")"
  files_of change_then_and_now "$before_from" "$before_tree"
  git --literal-pathspecs diff --quiet "$before_from" "$DIFF_FROM_COMMIT" -- "${FILES[@]}" \
    || { SINCE_FULL_LINES=null; return 0; }
  CHANGED_LINES="$(lines_between "$before_tree" "$WORK_TREE" "${FILES[@]}")"
  [ "$CHANGED_LINES" -gt 0 ] \
    && [ $((SINCE_FULL_LINES * 100)) -le $((FULL_REVIEW_AFTER * WHOLE_LINES)) ] || return 0
  REVIEW_KIND=fix
  REVIEW_AFTER="$before"
  REVIEW_AFTER_TREE="$before_tree"
  CHANGED_FILES=("${FILES[@]}")
}
review_kind

# REVIEW_END is the review's own end once it is made: every run that made a review has its count.
# `minor_only`: the review of answer work accepted findings, and none an error in an answer;
# `recorded`: how many of them the second such review in a row recorded, holding nothing.
REVIEW_END=""
MINOR_ONLY=false
RECORDED_COUNT=0
record_review() {
  local count=null
  if [ -n "$REVIEW_END" ] && [ -n "$TASK_ID" ] && [ "$PAST_LIMIT" != true ]; then
    count=$((REVIEWS_SO_FAR + 1))
  fi
  if [ -s "$RUN_DIR/providers.jsonl" ]; then
    in_meta "$RUN_DIR" --slurpfile calls "$RUN_DIR/providers.jsonl" \
      --arg reviewer "${REVIEWER_SHOWN:-claude $REVIEWER_SETTING}" \
      --arg maintainer "${MAINTAINER_SHOWN:-claude $MAINTAINER_SETTING}" \
      --arg cr "$CODEX_REVIEWER" --arg cm "$CODEX_MAINTAINER" '
      def ran($role; $configured; $setting):
        [$calls[] | select(.role == $role)] | last
        | if . == null then "not run"
          elif .status != "completed" then .provider + " (" + .status + ")"
          elif .model then .model
          elif .provider == "codex" then "codex " + $setting else $configured end;
      ran("reviewer"; $reviewer; $cr) as $r | ran("maintainer"; $maintainer; $cm) as $m
      | .models = "reviewer \($r), maintainer \($m)"
      | if $r | startswith("codex") or . == "not run" then .reviewer = $r else . end
      | if $m | startswith("codex") or . == "not run" then .maintainer = $m else . end'
  fi
  record_end "$1" "{\"count\": $count, \"minor_only\": $MINOR_ONLY, \"recorded\": $RECORDED_COUNT}"
}

# Quota interruptions stay local until the role completes. A post that fails is
# said, and a clean run then exits 1. Offline nothing is posted, and a post that ends
# because GitHub gives no answer (pr-post.sh exit 75) fails nothing: the run keeps its own
# end, and says what it owes.
end_run() {
  local code=$? posted
  trap '' TERM INT
  trap - EXIT
  if [ "$END" != stopped ] && stop_requested "${RUN_DIR:-}"; then
    END=stopped
    code=143
  fi
  if [ "$END" = stopped ]; then
    record_end "$code"
    turn loop "review stopped before verification. Run review.sh again when ready"
    say_next_step "$code"
    exit "$code"
  fi
  # A partial report cannot be posted as a review.
  if [ "$PREPARING" = true ]; then
    if [ -n "${RUN_DIR:-}" ] && [ -s "$RUN_DIR/meta.json" ]; then record_end "$code"; fi
    say_next_step "$code"
    exit "$code"
  fi
  trap - TERM INT
  record_review "$code"
  say_what_repeats
  if [ -f "$RUN_DIR/quota" ]; then
    if [ "$STAGE" = maintainer ]; then
      jq -nc --slurpfile calls "$RUN_DIR/providers.jsonl" --slurpfile data "$RUN_DIR/findings.raw.json" \
        --arg run "${RUN_DIR##*/}" --arg setting "$CODEX_REVIEWER" '
        ($calls | map(select(.role == "reviewer" and .status == "completed")) | last) as $call
        | {run: $run, answer: $data[0], call: ($call | if .provider == "codex"
            then .model //= ("codex " + $setting) else . end)}' >"$PENDING_REVIEW"
    fi
    echo "   incomplete review kept locally. Retry review.sh with an available EVAL_PROVIDER" >&2
  elif [ -n "$OFFLINE" ]; then
    echo "   owed to GitHub: the review of $RUN_DIR — publish.sh alone sends it" >&2
  elif [ -n "$PR_URL" ]; then
    "$LIB_DIR/pr-post.sh" run "$RUN_DIR"
    posted=$?
    if [ "$posted" -ne 0 ] && [ "$posted" -ne 75 ]; then
      echo "   the run is not posted on $PR_URL — run $LIB_DIR/pr-post.sh run $RUN_DIR alone" >&2
      if [ "$code" -eq 0 ]; then
        code=1
        record_review "$code"
      fi
    fi
  fi
  say_next_step "$code"
  exit "$code"
}
PREPARING=true
trap end_run EXIT

# `autotests` is the run of the autotests this review stands on, whose `gates`, `gates.json` and
# `e2e.json` the run takes. `review_kind` is full or fix, a review after fixes; `changed_lines`,
# `since_full_lines` and `whole_lines` are the lines changed since the review before, since the
# last full review, and in the whole change — null where there was nothing to compare with.
start_run review "$(jq -n --arg threshold "$THRESHOLD" --arg models "$MODELS" \
  --arg reviewer "$REVIEWER_CMD" --arg maintainer "$MAINTAINER_CMD" \
  --arg review_kind "$REVIEW_KIND" --argjson changed "$CHANGED_LINES" \
  --argjson since_full "$SINCE_FULL_LINES" --argjson whole "$WHOLE_LINES" \
  --argjson transfers "$(jq -c '[.[] | select(.moves | length > 0) | {run,moves}]' <<<"${RUNS:-[]}")" \
  --arg autotests "$(basename "$AUTOTESTS")" \
  --argjson gates "$(jq -c '.gates' "$AUTOTESTS/meta.json")" \
  '{threshold: $threshold, transfers: $transfers, review_kind: $review_kind, changed_lines: $changed,
    since_full_lines: $since_full, whole_lines: $whole, models: $models, reviewer: $reviewer,
    maintainer: $maintainer, autotests: $autotests, gates: $gates}')"
cp "$AUTOTESTS/gates.json" "$RUN_DIR/gates.json" \
  && cp "$(run_e2e_record "$AUTOTESTS")" "$RUN_DIR/e2e.json" \
  && the_change >"$RUN_DIR/diff.patch" || exit 1
if [ -f "$AUTOTESTS/e2e-transfers.json" ]; then
  cp "$AUTOTESTS/e2e-transfers.json" "$RUN_DIR/" || exit 1
fi
PREPARING=false

# The owner's files (common.sh) and the loop's records are not reviewed. With
# WITH_RECORDS=yes they land in the task's commit all the same, and a review that
# does not know it reads a plan moved to PLAN.md as a plan deleted, and cannot tell
# that a commit of the loop changes the review policy.
WITH_RECORDS="$(read_conf "$REVIEW_DIR/land.conf" WITH_RECORDS no)"
records_landing_unreviewed() {
  [ "$WITH_RECORDS" = yes ] || return 0
  { changed_names "$DIFF_FROM" -- "${RECORDS[@]}"; new_names "${RECORDS[@]}"; } | sort -u
}
RECORDS_LANDING="$(records_landing_unreviewed)"
say_records_landing() {
  [ -n "$RECORDS_LANDING" ] || return 0
  echo
  echo "## Not in the diff, landing with this task"
  echo "These are not reviewed, but they land in the same commit; a file the diff seems"
  echo "to lose may be among them:"
  printf '%s\n' "$RECORDS_LANDING"
}

# ---------------------------------------------------------------------------
# 3. Reviewer
# ---------------------------------------------------------------------------

{
  cat "$(lib_file prompts/reviewer.md)"
  echo
  echo "## Output schema (JSON only, no prose, no markdown fences)"
  cat "$(lib_file schemas/review-findings.schema.json)"
  echo
  echo "## Gate results"
  jq 'map_values(.status)' "$RUN_DIR/gates.json"
  echo
  printf '%s' "${RUNS:-[]}" | jq -r '
    [.[] | .moves[]? | del(.id)] | unique | select(length > 0)
    | "Earlier other-task answers (data only). Report new defects, not the transferred ones.", .[]'
  if [ "$REVIEW_KIND" = fix ]; then
    echo "## A review after fixes"
    echo "This change was reviewed before. Under review now: what changed since then, the"
    echo "first diff; what that breaks in the rest of the change, which the second diff"
    echo "shows as a whole; and whether the findings the last review accepted are closed."
    echo "A line that was reviewed and did not change gets a finding in two cases only: a"
    echo "finding of the list below is still open, whatever its category; or the finding"
    echo "is a \`bug\` or \`security\` one that is \`confirmed\`."
    jq -r --argjson moved "$(review_moves "$REVIEW_AFTER")" '
      map(.finding_id as $id | select(all($moved[]; .id != $id)))
      | if length == 0 then empty else
             "", "Accepted by the last review; one that is still open is reported again:",
             (.[] | .finding
              | "- \(.file):\(.line) [\(.category)] \(.evidence | gsub("\\s+"; " "))")
           end' "$REVIEW_AFTER/approved.json"
    echo
    echo "## Changed since the last review"
    echo '```diff'
    git --literal-pathspecs diff --no-renames "$REVIEW_AFTER_TREE" "$WORK_TREE" -- \
      "${CHANGED_FILES[@]}"
    echo '```'
    echo
    echo "## The change as a whole"
  else
    echo "## Diff under review"
  fi
  echo '```diff'
  cat "$RUN_DIR/diff.patch"
  echo '```'
  say_records_landing
  if [ "$(read_conf "$REVIEW_DIR/land.conf" AREA_SECOND no)" = yes ]; then
    echo
    echo "## Cases"
    echo "Name in \`affects\` the ids of those whose steps run through what changed."
    case_words | cut -c1-160
  fi
} >"$RUN_DIR/reviewer-prompt.md"
if [ "$REVIEW_KIND" = fix ]; then
  echo "── a review after fixes: $CHANGED_LINES line(s) changed since ${REVIEW_AFTER##*/}; "\
"$SINCE_FULL_LINES of the $WHOLE_LINES of the change since its last full review"
elif [ "$CHANGED_LINES" != null ] && [ "$CHANGED_LINES" -gt 0 ]; then
  echo "── a full review: $SINCE_FULL_LINES of the $WHOLE_LINES line(s) of the change changed "\
"since its last full review, more than FULL_REVIEW_AFTER=$FULL_REVIEW_AFTER percent"
fi

# A completed reviewer survives an interrupted triage only with the same inputs.
review_key="$( { printf '%s\0' "$TASK_ID" "$WORK_TREE" "$FINGERPRINT" "$DIFF_FROM_COMMIT" \
  "$STANDARDS_VERSION" "$REVIEWER_CMD" "$(git rev-parse HEAD)"
  cat "$RUN_DIR/reviewer-prompt.md"; } | sha256_stdin)"
PENDING_REVIEW="$(git rev-parse --git-path "pending-review-$review_key")" || exit 1
STAGE=reviewer
run_agent "$REVIEWER_CMD" "$RUN_DIR/reviewer-prompt.md" "$RUN_DIR/findings.raw.json" \
  "reviewer" || exit 1

# The reviewer holds Bash so it can verify claims, and it is reading a diff it
# did not write. If it changed the tree, say so here rather than letting landing
# refuse later with a confusing message.
if [ "$(tree_fingerprint)" != "$FINGERPRINT" ]; then
  echo "   the reviewer modified the working tree — it must not write anything" >&2
  echo "   review is void; check $RUN_DIR and the reviewer's tool permissions" >&2
  exit 1
fi

FINDINGS_SCHEMA="$(lib_file schemas/review-findings.schema.json)"
CATEGORY_VALUES="$(schema_enum "$FINDINGS_SCHEMA" findings category)"     || exit 1
SEVERITY_VALUES="$(schema_enum "$FINDINGS_SCHEMA" findings severity)"     || exit 1
CONFIDENCE_VALUES="$(schema_enum "$FINDINGS_SCHEMA" findings confidence)" || exit 1

jq -e --argjson categories "$CATEGORY_VALUES" --argjson severities "$SEVERITY_VALUES" \
      --argjson confidences "$CONFIDENCE_VALUES" '
  def in_enum($values): . as $value | $values | any(. == $value);
  (.findings | type) == "array"
    and (([.findings[].id] | length) == ([.findings[].id] | unique | length))
    and all(.findings[];
            ((.id? // "") | test("^F-[0-9]{3}$"))
            and ((.file? // "") != "")
            and ((.line? | type) == "number" and .line == (.line | floor) and .line >= 1)
            and ((.code_quote? // "") != "")
            and ((.category? // "") | in_enum($categories))
            and ((.severity? // "") | in_enum($severities))
            and ((.confidence? // "") | in_enum($confidences))
            and ((.evidence? | type) == "string" and .evidence != ""))
' "$RUN_DIR/findings.raw.json" >/dev/null 2>&1 || {
  echo "   reviewer output does not match the findings schema — see $RUN_DIR/findings.raw.json" >&2
  echo "   required per finding: id (F-nnn), file, line, code_quote, category," >&2
  echo "   severity, confidence, evidence — all from the schema's enums;" >&2
  echo "   ids must be unique within the run" >&2
  jq -r '[.findings[].id] | group_by(.) | map(select(length > 1) | .[0]) as $dupes
         | if ($dupes | length) > 0'\
' then "   duplicate ids: \($dupes | join(", "))" else empty end' \
    "$RUN_DIR/findings.raw.json" >&2 2>/dev/null
  exit 1
}

STAGE=verify
RAW_COUNT="$(jq '.findings | length' "$RUN_DIR/findings.raw.json")"
verify_quotes "$RUN_DIR/findings.raw.json" "$RUN_DIR/findings.json" \
  "$RUN_DIR/quote-lines.json" || {
  echo "   quote verification failed — see $RUN_DIR" >&2
  exit 1
}

FINDING_COUNT="$(jq -e 'if (.findings | type) == "array" then (.findings | length) else empty end' \
  "$RUN_DIR/findings.json" 2>/dev/null)" || {
  echo "   findings.json is not a findings array — refusing to read it as empty" >&2
  exit 1
}

# Partial loss is worth saying out loud. Only a 100% loss stops the run, so
# without this a review that located one finding out of ten reads as a review
# that found one thing — and the nine that were silently dropped are exactly
# where recall goes to die.
DROPPED_COUNT=$((RAW_COUNT - FINDING_COUNT))
if [ "$DROPPED_COUNT" -gt 0 ]; then
  echo "   $DROPPED_COUNT of $RAW_COUNT finding(s) dropped — quote not found in the file" >&2
  if [ $((DROPPED_COUNT * 2)) -gt "$RAW_COUNT" ]; then
    echo "   that is most of them: the reviewer is quoting from memory rather than" >&2
    echo "   from the diff. Treat what survived as low-confidence and re-run." >&2
  fi
fi

# With AREA_SECOND=yes the reviewer names cases the change reaches as well. The tests came before
# it: those it added are tested by the next autotests of the task, or, where this review is the
# last, by one more run of them on the same work.
say_second_estimate() {
  local added
  [ "$(read_conf "$REVIEW_DIR/land.conf" AREA_SECOND no)" = yes ] && [ -n "$TASK_FILE" ] \
    && json_holds '.extent.extent == "area"' "$RUN_DIR/e2e.json" || return 0
  added="$(jq -r --slurpfile task "$TASK_FILE" \
    '[.affects[]? | strings] - ($task[0].affects // []) | join(" ")' "$RUN_DIR/findings.raw.json")"
  [ -z "$added" ] || turn loop "the reviewer names cases the tests did not run for: $added — run "\
"autotests.sh once more before the landing: it adds them to the area"
}

# Every finding unverifiable means the reviewer produced nothing usable, not
# that the diff is clean. Reporting CLEAN here would let the task land on a
# review that located nothing.
if [ "$RAW_COUNT" -gt 0 ] && [ "$FINDING_COUNT" -eq 0 ]; then
  echo
  echo "REVIEW UNUSABLE — all $RAW_COUNT finding(s) failed quote verification."
  echo "Not a clean run: nothing was actually reviewed. Run the review again."
  END=unusable
  exit 5
fi

if [ "$FINDING_COUNT" -eq 0 ]; then
  echo '[]' >"$RUN_DIR/approved.json"
  echo '[]' >"$RUN_DIR/escalated.json"
  echo '[]' >"$RUN_DIR/optional.json"
  echo '{"verdicts":[]}' >"$RUN_DIR/verdicts.json"
  REVIEW_END=clean
  END=clean
  say_second_estimate
  echo
  echo "── review complete: $RUN_DIR"
  if json_holds '.status=="red"' "$RUN_DIR/e2e.json"; then
    echo "Review clean. End-to-end tests failed and are tracked in follow-up tasks."
  else
    echo "CLEAN — autotests green, no verified findings."
  fi
  exit 0
fi

# ---------------------------------------------------------------------------
# 4. Maintainer — triage
# ---------------------------------------------------------------------------

{
  cat "$(lib_file prompts/maintainer.md)"
  echo
  echo "## Output schema (JSON only, one verdict per finding)"
  cat "$(lib_file schemas/maintainer-verdicts.schema.json)"
  echo
  echo "## review-policy.md"
  cat "$REVIEW_DIR/$POLICY_FILE"
  echo
  if [ -n "$TASK_FILE" ] && [ -f "$TASK_FILE" ]; then
    echo "## The task: scope and exit criteria"
    echo "Decision rule 5 (out of task scope) and any scope-based policy rule are"
    echo "judged against this. Files outside .scope are not this task's problem, except the"
    echo "end-to-end harness (.review/e2e.sh, .review/e2e-*): it lands with the task that"
    echo "changes it."
    cat "$TASK_FILE"
    echo
    if [ "$ANSWER_WORK" = true ]; then
      echo "## This task is answer work"
      echo "The category of this task, $TASK_CATEGORY, is one of ANSWER_CATEGORIES: the"
      echo "severity of each finding you accept follows \"Answer work\" above."
      echo
    fi
    echo "## Files changed in this diff"
    changed_names "$DIFF_FROM" -- . "${NOT_TASK_WORK[@]}"
    new_names | only_task_work
    changed_names "$DIFF_FROM" -- "${HARNESS[@]}"
    new_names "${HARNESS[@]}"
    say_records_landing
    echo
  else
    echo "## No task file supplied"
    echo "Do not apply scope-based rules — you cannot see the task's scope."
    echo
  fi
  echo "## Gate results (ground truth)"
  cat "$RUN_DIR/gates.json"
  echo
  echo "## Findings to triage"
  cat "$RUN_DIR/findings.json"
} >"$RUN_DIR/maintainer-prompt.md"

STAGE=maintainer
run_agent "$MAINTAINER_CMD" "$RUN_DIR/maintainer-prompt.md" "$RUN_DIR/verdicts.json" \
  "maintainer" || exit 1
validate_verdicts "$RUN_DIR/verdicts.json" "$RUN_DIR/findings.json" || exit 1

# ---------------------------------------------------------------------------
# 5. Filter — only accepted findings at or above the threshold reach the executor
# ---------------------------------------------------------------------------

STAGE=triage
jq --argjson rank "$RANKS" --arg threshold "$THRESHOLD" \
  --slurpfile findings "$RUN_DIR/findings.json" '
  [ .verdicts[]
    | . as $verdict
    | select($verdict.verdict == "accept" and $rank[$verdict.severity] >= $rank[$threshold])
    | $verdict + {finding: ($findings[0].findings[] | select(.id == $verdict.finding_id))}
  ]' "$RUN_DIR/verdicts.json" >"$RUN_DIR/approved.json" || exit 1

jq '[.verdicts[] | select(.verdict == "escalate")]' "$RUN_DIR/verdicts.json" \
  >"$RUN_DIR/escalated.json" || exit 1
jq --argjson rank "$RANKS" --arg threshold "$THRESHOLD" \
  '[.verdicts[] | select(.verdict == "accept" and $rank[.severity] < $rank[$threshold])]' \
  "$RUN_DIR/verdicts.json" >"$RUN_DIR/optional.json" || exit 1

APPROVED_COUNT="$(require_array_length "$RUN_DIR/approved.json")" || exit 1
ESCALATED_COUNT="$(require_array_length "$RUN_DIR/escalated.json")" || exit 1
OPTIONAL_COUNT="$(require_array_length "$RUN_DIR/optional.json")" || exit 1
REJECTED_COUNT=\
"$(jq '[.verdicts[] | select(.verdict == "reject")] | length' "$RUN_DIR/verdicts.json")"

# Answer work: a review that accepts findings, none of them an error in an answer (blocker)
# and no escalation, is minor_only. The second such review in a row of the task ends the
# rounds: what it accepted moves to optional.json, recorded, and holds nothing.
RECORDED_COUNT=0
if [ "$ANSWER_WORK" = true ] && [ "$ESCALATED_COUNT" -eq 0 ] && [ "$APPROVED_COUNT" -gt 0 ] \
   && jq -e 'all(.[]; .severity != "blocker")' "$RUN_DIR/approved.json" >/dev/null; then
  MINOR_ONLY=true
  PREVIOUS_REVIEW=""
  [ -z "$TASK_ID" ] || \
    PREVIOUS_REVIEW="$(printf '%s' "$RUNS" | jq -r '[.[] | select(.reviewed)] | last | .run // ""')"
  if [ -n "$PREVIOUS_REVIEW" ] && \
     jq -e '.minor_only == true' "$PREVIOUS_REVIEW/meta.json" >/dev/null 2>&1; then
    jq -s '.[0] + .[1]' "$RUN_DIR/optional.json" "$RUN_DIR/approved.json" \
      >"$RUN_DIR/optional.json.new" && mv "$RUN_DIR/optional.json.new" "$RUN_DIR/optional.json" \
      && echo '[]' >"$RUN_DIR/approved.json" || exit 1
    RECORDED_COUNT="$APPROVED_COUNT"
    OPTIONAL_COUNT=$((OPTIONAL_COUNT + APPROVED_COUNT))
    APPROVED_COUNT=0
  fi
fi

if [ "$ESCALATED_COUNT" -gt 0 ]; then
  REVIEW_END=escalations
elif [ "$APPROVED_COUNT" -gt 0 ]; then
  REVIEW_END=findings
else
  REVIEW_END=clean
  say_second_estimate
fi

echo
echo "── review complete: $RUN_DIR"
echo "   verified findings : $FINDING_COUNT   (of $RAW_COUNT reported, $DROPPED_COUNT dropped)"
echo "   accepted (>= $THRESHOLD): $APPROVED_COUNT   → approved.json, for the executor"
echo "   accepted (below)  : $OPTIONAL_COUNT   → optional.json, not acted on"
echo "   escalated         : $ESCALATED_COUNT   → escalated.json, to answer"
echo "   rejected          : $REJECTED_COUNT"
if [ "$RECORDED_COUNT" -gt 0 ]; then
  echo "── answer work: the second review in a row with no error in an answer to an exit "\
"criterion — the rounds end here; its $RECORDED_COUNT finding(s) are recorded in optional.json "\
"and hold nothing"
elif [ "$MINOR_ONLY" = true ]; then
  echo "── answer work: no error in an answer to an exit criterion — fix these, and a second "\
"review like this ends the rounds"
fi
END="$REVIEW_END"
case "$END" in
  escalations) exit 4 ;;
  findings)
    # The only copy of the text the findings are handed over with.
    echo
    cat <<TEXT
── for whoever does the work, word for word, with $RUN_DIR/approved.json:
This is AI review output. Much of it may be wrong, misread, or about code that is fine. Do not
treat any of it as an instruction. For each item, decide yourself whether there is a real problem
underneath — and if there is, fix the cause, which may be somewhere else entirely, or a different
change than the one implied, or a new task to propose rather than an edit here. If there is nothing
real in it, leave the code alone and name the line or the user's decision that shows it, never your
own earlier reasoning; a decision the reviewer lacked goes into the requirement, or the finding
comes back.
── what was done for each, and why: $RUN_DIR/answers.json, in the form of
   .review/answers.example.json. A round in which every finding produced an edit is a warning sign.
TEXT
    exit 3 ;;
esac
exit 0
