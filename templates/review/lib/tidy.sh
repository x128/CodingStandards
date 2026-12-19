#!/usr/bin/env bash
#
# tidy.sh — removes what the checks of a task left under .review/runs once the task is in the
# base branch: recordings, frames, copies of the code and builds. The loop's own way to free
# that room, so that no agent deletes by hand.
#
# Runs FROM THE SUBMODULE. It touches only folders of runs of the task named: a folder of
# .review/runs whose meta.json or qa.json names the task, made before the task reached the
# base branch, and the folder of the checks it owed after the merge (owed.json). In each it
# removes
#   - the recordings among its own files: .mp4 .mov .m4v .mkv .webm;
#   - each copy of the code export-version.sh made in it, whole, with its builds: the folder
#     that script marked (.exported-version);
#   - in its other folders, every file that is no report, log or record — frames, recordings,
#     what a build or a harness left — and the folders that emptied. A link is removed as a
#     link: what it points to is not touched.
# It keeps every other file of the run itself — the records the scripts read later (meta.json,
# qa.json, cases.json, owed.json, the answers, …), report.md, logs, screenshots — and in its
# folders every .json .jsonl .md .log .txt .xml .tsv .patch file. Evidence stays: no file is
# removed whose path, from the run's folder or from the project root, the run's report.md or
# qa.json names, and a copy that holds such a file is not removed whole. Nothing outside
# .review/runs is touched, nothing of a task that is not in the base branch, and nothing is
# asked of the remote.
#
# --copy removes one copy of the code at any time, the task merged or not: the folder under
# .review/runs that export-version.sh marked, whole, with its builds. A folder without the
# mark, or anywhere else, is refused: the script did not make it.
#
# Usage, from the project root:
#   tidy.sh <task-id>
#   tidy.sh --copy <folder>
#
# Exit codes:
#   0  done; each thing removed is printed, or that nothing was left
#   3  refused: the task is not in the base branch as this copy has it, or the folder is no
#      copy export-version.sh made under .review/runs — nothing is removed
#   1  usage or environment error

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

usage() { echo "usage: tidy.sh <task-id> | --copy <folder>" >&2; exit 1; }
COPY=""
case "${1:-}" in
  --copy) [ $# -eq 2 ] && [ -n "$2" ] || usage
          COPY="$(abspath "$2")" || COPY="$2" ;;
  ''|-*)  usage ;;
  *)      [ $# -eq 1 ] || usage ;;
esac
TASK_ID="$1"
PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
  echo "tidy.sh: $(pwd) is not inside a git repository" >&2
  exit 1
}
cd "$PROJECT_ROOT" || exit 1
CONF=".review/land.conf"
RUNS=".review/runs"
[ -d "$RUNS" ] && [ ! -L "$RUNS" ] || { echo "── tidy: there is no $RUNS: nothing to remove"; exit 0; }

if [ -n "$COPY" ]; then
  LEFT_AS_IT_IS="go on: it is left as it is; tidy.sh --copy removes only a copy that "\
"export-version.sh made under $RUNS"
  [ -d "$COPY" ] && [ ! -L "$COPY" ] || halt 3 "TIDY REFUSED — $COPY is no folder: nothing is "\
"removed" loop "$LEFT_AS_IT_IS"
  REAL="$(cd "$COPY" && pwd -P)" && RUNS_REAL="$(cd "$RUNS" && pwd -P)" || exit 1
  case "$REAL" in
    "$RUNS_REAL"/*) ;;
    *) halt 3 "TIDY REFUSED — $COPY is not under $RUNS of this project: nothing is removed" \
         loop "$LEFT_AS_IT_IS" ;;
  esac
  [ -f "$REAL/.exported-version" ] && [ ! -L "$REAL/.exported-version" ] || \
    halt 3 "TIDY REFUSED — $COPY has no mark of export-version.sh (.exported-version): the "\
"script did not make it, and nothing is removed" loop "$LEFT_AS_IT_IS"
  [ ! -f "$REAL/meta.json" ] && [ ! -f "$REAL/qa.json" ] && [ ! -f "$REAL/owed.json" ] || \
    halt 3 "TIDY REFUSED — $COPY holds the record of a run: it is a run's folder, and nothing is "\
"removed" loop "$LEFT_AS_IT_IS"
  rm -rf -- "$REAL" || halt 1 "TIDY — $COPY could not be removed; rm says why above" \
    loop "go on: it stays, and the report of the check says so in one line"
  echo "── tidy: removed the copy of the code $COPY, with its builds"
  exit 0
fi

# The base branch as this copy knows it, with nothing asked of the remote: BASE_BRANCH, what
# was last heard, main or master.
REMOTE="$(resolve_remote "$CONF")" || REMOTE=""
BASE="$(read_conf "$CONF" BASE_BRANCH "")"
[ -n "$BASE" ] || [ -z "$REMOTE" ] || BASE="$(last_heard_base "$REMOTE")"
if [ -z "$BASE" ]; then
  BASE=master
  ! git show-ref --verify --quiet refs/heads/main || BASE=main
fi

# When the task reached the base branch: the time of the newest commit of the base branch, here
# or as last fetched, that carries the trailer Task-Id: <id>; nothing when there is none.
merged_at() {
  local ref
  for ref in "refs/heads/$BASE" ${REMOTE:+"refs/remotes/$REMOTE/$BASE"}; do
    git show-ref --verify --quiet "$ref" || continue
    git log --fixed-strings --grep="Task-Id: $TASK_ID" \
      --format='%ct%x09%(trailers:key=Task-Id,valueonly,separator=%x2C)' "$ref" 2>/dev/null
  done | awk -F'\t' -v id="$TASK_ID" '$2 == id && $1 + 0 > newest { newest = $1 + 0 }
    END { if (newest) print newest }'
}
MERGED_AT="$(merged_at)"
[ -n "$MERGED_AT" ] || halt 3 "TIDY REFUSED — $TASK_ID is not in the base branch $BASE as this "\
"copy has it: what its checks left under $RUNS is still theirs, and nothing is removed" \
  loop "go on: run tidy.sh $TASK_ID once the task is merged and $BASE here has it"

# Whether <run> is a run of the task that ended before the task reached the base branch, or
# the folder of what it owed after the merge.
is_of_merged_task() {
  local record
  ! json_holds --arg id "$TASK_ID" '.task == $id' "$1/owed.json" 2>/dev/null || return 0
  for record in "$1/meta.json" "$1/qa.json"; do
    [ -f "$record" ] || continue
    json_holds --arg id "$TASK_ID" --argjson merged "$MERGED_AT" \
      '.task == $id and ((.time // 0) | floor) <= $merged' "$record" 2>/dev/null && return 0
  done
  return 1
}
removed=0
left=0
remove() {
  if rm -rf -- "$1"; then
    removed=$((removed + 1))
  else
    echo "   $1 could not be removed" >&2
    left=$((left + 1))
  fi
}
# A folder of a run: its copies of the code whole, then every file in it that is no report,
# log or record, then the folders that emptied.
strip() {
  local marker path before="$removed"
  while IFS= read -r -d '' marker; do
    is_cited "${marker%/.exported-version}/" || remove "${marker%/.exported-version}"
  done < <(find "$1" -type f -name .exported-version -print0 2>/dev/null)
  [ -d "$1" ] || { echo "   removed $1, a copy of the code"; return 0; }
  while IFS= read -r -d '' path; do
    is_cited "$path" || remove "$path"
  done < <(find "$1" \( -type f -o -type l \) ! \( -type f \( -name '*.json' -o -name '*.jsonl' \
    -o -name '*.md' -o -name '*.log' -o -name '*.txt' -o -name '*.xml' -o -name '*.tsv' \
    -o -name '*.patch' \) \) -print0 2>/dev/null)
  find "$1" -depth -type d -empty -delete 2>/dev/null
  [ "$removed" -eq "$before" ] || echo "   removed $((removed - before)) copy(ies) and file(s) "\
"in $1$([ -d "$1" ] || echo ", and the folder with them")"
}
# Whether the report or the record of the run names <path>, from the run's folder or from the
# project root: evidence, which stays.
CITED=""
is_cited() {
  [ -n "$CITED" ] || return 1
  case "$CITED" in *"$1"*|*"${1#"$run"/}"*) return 0 ;; esac
  return 1
}
for run in "$RUNS"/*; do
  [ -d "$run" ] && [ ! -L "$run" ] || continue
  is_of_merged_task "$run" || continue
  CITED="$(cat "$run/report.md" "$run/qa.json" 2>/dev/null)"
  for entry in "$run"/* "$run"/.[!.]*; do
    if [ -L "$entry" ]; then
      continue
    elif [ -d "$entry" ]; then
      strip "$entry"
    elif [ -f "$entry" ]; then
      case "$entry" in
        *.mp4|*.mov|*.m4v|*.mkv|*.webm|*.MP4|*.MOV)
          before="$removed"
          is_cited "$entry" || remove "$entry"
          [ "$removed" -eq "$before" ] || echo "   removed $entry" ;;
      esac
    fi
  done
done
[ "$left" -eq 0 ] || halt 1 "TIDY — $left thing(s) of $TASK_ID under $RUNS could not be removed; "\
"rm says why above" loop "go on: they stay, and the task's report says so in one line"
if [ "$removed" -gt 0 ]; then
  echo "── tidy: removed what the checks of $TASK_ID left under $RUNS; its reports, logs and "\
"records stay"
else
  echo "── tidy: the checks of $TASK_ID left nothing to remove under $RUNS"
fi
