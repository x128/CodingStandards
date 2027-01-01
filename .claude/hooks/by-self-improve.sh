#!/usr/bin/env bash
#
# by-self-improve.sh — a PreToolUse hook of this repository (.claude/settings.json): these
# standards are changed only in a session that runs /self-improve, with the private repository for
# their issues set. Without it a change was measured by nothing, and its author forgot the rest of
# the skill: 1.23.0 acted in none of the projects.
#
# It looks at the files an agent reads and the loop's scripts, whatever checkout of the standards
# they are in, and at the commands that publish. That the skill runs is read from the session's
# record, since its last compaction; an agent started by a session changes files by what it was given, and
# is held like the session where it merges, files an issue or reads the cases of a change.
#
# Reads the tool call as JSON on stdin. Exit 2 refuses the call, with the reason on stderr;
# anything else lets it through.

command -v jq >/dev/null 2>&1 || exit 0
call="$(cat)"
field() { jq -r "$1 // \"\"" <<<"$call" 2>/dev/null; }
# The cases a change is judged on are written by another model and read by nobody who makes it.
if jq -r '.tool_input | .file_path, .path, .pattern, .glob, .command | strings' <<<"$call" \
  | grep -qE 'evals/unseen(/|\b[^.])|evals/unseen$'; then
  echo "These are the cases the change is judged on: whoever read them would fit the text to"\
" them. tools/evals/unseen.py alone opens them." >&2
  exit 2
fi

of_standards() {
  local top
  top="$(git -C "${1:-.}" rev-parse --show-toplevel 2>/dev/null)" \
    && [ -f "$top/templates/review/lib/review.sh" ]
}
path="$(field .tool_input.file_path)"
if [ -n "$path" ]; then
  folder="$(dirname "$path")"
  while [ ! -d "$folder" ] && [ "$folder" != . ]; do folder="$(dirname "$folder")"; done
  of_standards "$folder" || exit 0
else
  command="$(field .tool_input.command | tr '\n' ';')"
  if grep -qE '\bgh issue (create|edit|comment|close)\b.*CodingStandards|\bgh api [^;]*CodingStandards[^;]*/issues[^;]* (-[fFX]|--(raw-)?field|--input|--method)' <<<"$command" \
    && ! grep -qE -- '--(add|remove)-label' <<<"$command"; then
    echo "Use /reflect and ./create-issue. It submits through templates/review/lib/standards-issue.sh"\
" alone: it asks whether the issue names a cause or fits one case, and closes one with its"\
" result and the version (--close)." >&2
    exit 2
  fi
  if grep -qE '\bgh issue reopen\b.*CodingStandards' <<<"$command"; then
    echo "A merged issue is not opened again: what is left or comes back is a new one, filed by ./create-issue via"\
" templates/review/lib/standards-issue.sh." >&2
    exit 2
  fi
  by_script='(^|[;&|(]) *((ba|z)?sh )?[^ ;&|]*tools/merge\.sh'
  merges='\bgh pr merge\b|\bgh api [^;]*pulls/[0-9]+/merge|\bgit( -C [^ ]+)? push [^;&|]*\b(master|main)\b'
  if grep -qE "\\bgh pr create\\b|$by_script|$merges" <<<"$command"; then
    if grep -qE 'gh pr .*(-R|--repo)[ =]' <<<"$command"; then
      grep -qE 'gh pr .*(-R|--repo)[ =]["'\'']?[^ ]*CodingStandards(["'\'' ;]|$)' <<<"$command"
    else
      of_standards "$(field .cwd)"
    fi || exit 0
  else
    grep -qE '(^|[;&|(]) *((ba|z)?sh )?[^ ;&|]*tools/release\.sh' <<<"$command" || exit 0
  fi
fi

agent="$(field .agent_id)"
is_merge() { [ -n "${merges:-}" ] && grep -qE "$by_script|$merges" <<<"${command:-}"; }
[ -z "$agent" ] || is_merge || exit 0
record="$(field .transcript_path)"
[ -n "$agent" ] || [ -f "$record" ] || exit 0
runs="$(jq -rR 'fromjson? | select(.isSidechain != true)
  | if .subtype == "compact_boundary" then "compacted"
    elif .attachment.type == "invoked_skills" then
      .attachment.skills[]? | select(.name == "self-improve") | "runs"
    else (.message.content? | if type == "string" then
          select(test("<command-name>/?self-improve<")) | "runs"
        elif type == "array" then .[] | select(.type == "tool_use" and .name == "Skill"
          and .input.skill == "self-improve") | "runs"
        else empty end)
    end' "$record" 2>/dev/null | tail -n 1)"
if [ -z "$agent" ] && [ "$runs" != runs ]; then
  echo "These standards are changed by /self-improve: it has not been started in this session."\
" Start it with what the user asked, then go on as it says." >&2
  exit 2
fi
if [ -n "$(git config --get standards.issues)" ]; then
  # What is merged has passed the gate against a change that fits one case, as it is now.
  is_merge || exit 0
  if grep -qE "$merges" <<<"$command"; then
    echo "A change of these standards is merged by tools/merge.sh <pull request> <issue>"\
" <result.md> alone: it closes the issue with the version." >&2
    exit 2
  fi
  # The copy of merge.sh that judges is the one this hook stands beside: a change that brings its
  # own would be judged by itself.
  own="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)/tools/merge.sh"
  while IFS= read -r called; do
    [ "${called#/}" != "$called" ] || called="$(field .cwd)/$called"
    called="$(cd "$(dirname "$called")" 2>/dev/null && pwd -P)/merge.sh"
    [ "$called" = "$own" ] || {
      echo "A change is merged by $own, by its full name, and by no other copy: the checks that"\
" were there before the change judge it." >&2
      exit 2
    }
  done <<<"$(grep -oE "$by_script" <<<"$command" | grep -oE '[^ ;&|(]*tools/merge\.sh')"
  exit 0
fi
echo "/self-improve works only with the private repository for the issues about the standards."\
" Ask the user which it is, then: git config --global standards.issues <owner>/<repository>" >&2
exit 2
