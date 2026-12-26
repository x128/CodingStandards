#!/usr/bin/env bash
#
# setup-check.sh — says whether the task loop is set up in this project, over the whole
# set it needs to run, and names each part that is missing. One file is not a set-up
# loop: a project with `.review/gates.sh` alone and nothing else has none, and work done
# there by hand is not a run of the loop.
#
# Runs FROM THE SUBMODULE, from anywhere inside the project's repository. Reads only.
#
# Where something is missing it prints the steps of the setup, setup.md beside it: whoever is to
# make the setup has them in front of them.
#
# The set:
#   - the answer to "Who writes to git" in AGENTS.md;
#   - `.review/gates.sh`, executable, with no slot left as its template's TODO stub, and
#     `.review/e2e.sh`, executable and no longer the template's stub, which never passes;
#   - `.review/land.conf` with a LANDING line of a known level — setup step 5 writes one,
#     so a file without it was not filled; `.review/review-policy.md`, the decision logs
#     and the golden set;
#   - the two subagents and `.claude/agents.conf`; the selected client’s skills;
#   - `.gitignore` keeping out the runs and the task file;
#   - for Claude, `.claude/settings.json`: below LANDING=merge the deny list on git, at merge the
#     grants for delivery, no blocking prompts and working guards;
#   - at push and up, what another copy of the project needs to run the loop committed:
#     a task's branch starts from a commit that holds the setup. The decision logs and the
#     policy are not among it: they land with tasks, or stay for the user, by WITH_RECORDS.
# The requirements, the plan and the tracker are not in it: the loop runs without them.
# Whether the level is the one the answer on git names is not in it either: the answer is
# in the user's words and language, and the agent compares the two.
#
# It says the level by what the agent does with a finished task, never by its key: the
# agent passes those words on to the user.
#
# Usage:   setup-check.sh [--link-skills]
# Exit:    0 — the loop is set up
#          3 — it is not; each missing part is named, and the last line says what follows
#          1 — not inside a git repository, or an error
#
# Requires: git, jq >= 1.6

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

case "$#:${1:-}" in
  0:|1:--link-skills) ;;
  *) echo "usage: setup-check.sh [--link-skills]" >&2; exit 1 ;;
esac
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" \
  || { echo "setup-check.sh: not inside a git repository" >&2; exit 1; }
cd "$ROOT" || exit 1
command -v jq >/dev/null || { echo "setup-check.sh: jq is not installed" >&2; exit 1; }

HERE="$(standards_here)" || HERE=CodingStandards
if [ "$#" = 1 ]; then link_skills "$HERE"; exit $?; fi
SKILLS="$(skill_folder)"
MISSING=()
missing() { MISSING+=("$1"); }

need_file() {
  [ -f "$1" ] || missing "$1"
}

# AGENTS.md holds the answer as the line "- Who writes to git: <answer>" (/new-project,
# setup.md); its sample's "[the answer]" is no answer.
answer="$(grep -iE '^[[:space:]]*[-*]?[[:space:]]*(Who writes to git|Кто пишет в git):' AGENTS.md 2>/dev/null \
  | head -1 | sed -E 's/^[^:]*:[[:space:]]*//')"
case "$answer" in
  ""|"[the answer]") missing "the answer to \"Who writes to git\" in AGENTS.md" ;;
esac

if [ ! -f .review/gates.sh ]; then
  missing ".review/gates.sh"
elif [ ! -x .review/gates.sh ]; then
  missing ".review/gates.sh is not executable"
else
  stubs="$(grep -E '^[[:space:]]*run_gate[[:space:]].*TODO:' .review/gates.sh \
    | awk '{ print $2 }' | paste -sd ' ' -)"
  [ -z "$stubs" ] || missing ".review/gates.sh: the checks $stubs are still the template's stubs"
fi

if [ ! -f .review/e2e.sh ]; then
  missing ".review/e2e.sh"
elif [ ! -x .review/e2e.sh ]; then
  missing ".review/e2e.sh is not executable"
elif grep -qxF 'echo "TODO: end-to-end tests of $PLATFORM" >&2' .review/e2e.sh ||
     { grep -q "^android_runner='' " .review/e2e.sh && grep -q "^ios_app='' " .review/e2e.sh; }; then
  missing ".review/e2e.sh is still the template's stub, which never passes"
fi

LEVEL=""
if [ ! -f .review/land.conf ]; then
  missing ".review/land.conf"
elif ! grep -qE '^[[:space:]]*(export[[:space:]]+)?LANDING[[:space:]]*=' .review/land.conf; then
  missing ".review/land.conf says nothing of how far the agent takes a finished task"
elif ! LEVEL="$(landing_level .review/land.conf)"; then
  missing "$LEVEL"
  LEVEL=""
fi

for file in .review/review-policy.md .review/decisions/findings.jsonl \
  .review/decisions/tasks.jsonl .review/decisions/escalations.jsonl .review/eval/golden.jsonl \
  .claude/agents/reviewer.md .claude/agents/maintainer.md .claude/agents.conf; do
  need_file "$file"
done

AGENTS_CONF=.claude/agents.conf
roles=(REVIEWER MAINTAINER)
if [ "$SKILLS" = .agents/skills ] || [ "${EVAL_FALLBACK:-}" = codex ]; then
  roles+=(CODEX_REVIEWER CODEX_MAINTAINER)
fi
for role in "${roles[@]}"; do
  reason="$(role_setting "$role" 2>&1)" || missing "$reason"
done

# A directory link is itself the tracked entry. Otherwise check each link or local skill.
# Keep paths intact even when they contain line breaks. An empty path signals a failed read.
entries=("") changed=("")
if landing_publishes "$LEVEL"; then
  while IFS= read -r -d '' path; do
    [ -n "$path" ] && entries+=("$path") || missing "cannot read tracked files at HEAD"
  done < <(git ls-tree -rz --name-only HEAD -- "$SKILLS" .review .claude AGENTS.md .gitignore \
    || printf '\0')
  while IFS= read -r -d '' path; do
    [ -n "$path" ] && changed+=("$path") || missing "cannot check changes to $SKILLS"
  done < <(
    # A staged edit can be hidden by restoring only the working copy.
    changed_names_z --cached HEAD -- "$SKILLS" && changed_names_z -- "$SKILLS" || printf '\0'
  )
fi
contains_path() {
  local wanted="$1" path
  shift
  for path in "$@"; do [ "$path" != "$wanted" ] || return 0; done
  return 1
}
check_skill() {
  local entry="$1" file="$1/SKILL.md"
  [ -f "$file" ] || { missing "$file"; return; }
  landing_publishes "$LEVEL" || return 0
  if [ -L "$SKILLS" ]; then entry="$SKILLS"
  elif [ ! -L "$entry" ]; then entry="$file"; fi
  if ! contains_path "$entry" "${entries[@]}" || contains_path "$entry" "${changed[@]}"; then
    missing "$entry is not committed"
  elif [ -L "$entry" ]; then
    case "$(readlink "$entry")" in /*) missing "$entry needs a relative link"; return ;; esac
    [ "$file" -ef "$HERE/.agents/skills/${1##*/}/SKILL.md" ] || missing "$entry points outside the standards"
  fi
}
if [ ! -d "$SKILLS" ] || [ ! -f "$HERE/.agents/skills/next/SKILL.md" ]; then
  check_skill "$SKILLS/next"
else
  for source in "$HERE"/.agents/skills/*/SKILL.md; do
    name="${source%/*}"
    check_skill "$SKILLS/${name##*/}"
  done
fi

for line in .review/runs/ .review/current-task.json; do
  grep -qxF "$line" .gitignore 2>/dev/null || missing ".gitignore: the line $line"
done

# A deny line on the command $1: one of its subcommands (`Bash(git add:*)`) or the whole of
# it (`Bash(git:*)`, `Bash(git)`).
denied() {
  jq -e --arg command "$1" \
    '[.permissions.deny[]? | select(test("^Bash\\(" + $command + "([ :)]|$)"))] | length > 0' \
    .claude/settings.json >/dev/null 2>&1
}
if [ "$SKILLS" = .claude/skills ]; then
  if [ ! -f .claude/settings.json ]; then
    missing ".claude/settings.json"
  elif ! jq -e . .claude/settings.json >/dev/null 2>&1; then
    missing ".claude/settings.json is not JSON"
  elif [ "$LEVEL" = "merge" ]; then
    if ! detail="$(python3 "$LIB_DIR/permissions.py" 2>&1)"; then
      missing "$detail"
    fi
  elif [ -n "$LEVEL" ] && ! denied "git commit"; then
    missing ".claude/settings.json: the deny list on git (setup step 6)"
  fi
fi

if landing_publishes "$LEVEL"; then
  settings=""
  if [ "$SKILLS" = .claude/skills ]; then
    settings=.claude/settings.json
    [ "$LEVEL" != merge ] || settings+=" .review/command-guard.py"
  fi
  for file in AGENTS.md .gitignore .review/gates.sh .review/e2e.sh .review/land.conf \
    $settings .claude/agents/reviewer.md .claude/agents/maintainer.md .claude/agents.conf; do
    [ ! -e "$file" ] || contains_path "$file" "${entries[@]}" \
      || missing "$file is not committed"
  done
fi

what_the_agent_does() {
  case "$1" in
    off) printf 'the agent does not touch git: you commit each finished task' ;;
    on) printf 'the agent commits each finished task on its branch and publishes nothing' ;;
    push) printf 'the agent commits each finished task and pushes its branch; you merge it' ;;
    pr) printf 'the agent opens a pull request for each finished task; you merge it' ;;
    merge) printf 'the agent merges each finished task into the main branch once its checks pass' ;;
  esac
}

if [ "${#MISSING[@]}" -eq 0 ]; then
  if [ "$LEVEL" = merge ]; then
    if [ "$SKILLS" = .agents/skills ]; then
      echo "── project files checked. Claude permissions do not establish Codex delivery access."
      exit 0
    fi
    echo "── local Claude permissions checked. Host policies still apply."
  fi
  echo "── the loop is set up: $(what_the_agent_does "$LEVEL")"
  exit 0
fi
echo "── the loop is not set up: ${#MISSING[@]} missing"
printf '   - %s\n' "${MISSING[@]}"
echo
cat "$LIB_DIR/setup.md" || exit 1
echo
turn loop "set the loop up by the steps above, before any" \
  "task work"
exit 3
