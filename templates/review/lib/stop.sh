#!/usr/bin/env bash
#
# stop.sh — ends the runs of the autotests and of the review that this copy of the project
# started and that still go on, and the processes its checks recorded as started. The loop's own way to stop its run, so that no agent looks for
# a process by its name.
#
# Runs FROM THE SUBMODULE. A run records itself when it starts and takes the record away when
# it ends (start_run and record_end, task-run.sh): <run>/running.json, with its process, when
# that process started, its checkout and its session. This script ends the process of each matching
# record and the processes that descend from it, found from parent to child and never by a name:
# first with INT for simctl video recorders, then TERM for other processes, so that the run ends by its own way out — it records its end, gives back the
# platform it holds and says its next step — and after 10 seconds with KILL what is still
# there. A record of another copy, of a process that is gone, or of a number another process
# has now, ends nothing: it is only taken away where it is this copy's.
#
# --started records a process that a check of this copy started in the background and may have
# to end — a recorder, a server, a build: who starts one says so, with its number, and stop.sh
# ends it like a run.
#
# Usage, from the project root:
#   stop.sh
#   stop.sh --started <pid>
#
# Exit codes:
#   0  done: each run it ended is printed, or that none went on
#   1  usage or environment error; a process that is still there after KILL

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

usage() { echo "usage: stop.sh [--started <pid>]" >&2; exit 1; }
[ $# -eq 0 ] || { [ $# -eq 2 ] && [ "$1" = --started ]; } || usage
PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
  echo "stop.sh: $(pwd) is not inside a git repository" >&2
  exit 1
}
cd "$PROJECT_ROOT" || exit 1
run_owner="$(manual_owner)" || exit 1

if [ $# -eq 2 ]; then
  case "$2" in ''|*[!0-9]*) usage ;; esac
  began="$(process_started "$2")"
  [ -n "$began" ] || halt 1 "STOP — no process $2 goes on: nothing is recorded" loop \
    "go on: there is nothing of it to end"
  # Record in the launching shell. A matching working directory alone is not ownership.
  parent="$(ps -p "$2" -o ppid= | tr -d ' ')"
  [ "$2" -gt 1 ] && [ "$parent" = "$PPID" ] && [ "$2" != "$$" ] &&
    [ "$(process_started "$2")" = "$began" ] ||
    halt 1 "STOP — $2 is not a child of the launching shell" loop \
      "record the background process in the same shell that started it"
  mkdir -p ".review/runs/started-$2" && jq -n --argjson pid "$2" --arg started "$began" \
    --arg root "$PROJECT_ROOT" --argjson owner "$run_owner" \
    '{pid: $pid, pid_started: $started, root: $root, owner: $owner}' \
    >".review/runs/started-$2/running.json" || exit 1
  echo "── process $2 is recorded as started by this copy (stop.sh ends it)"
  exit 0
fi

# The processes that descend from <pid>, one a line, each with when it started.
descendants() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do
    printf '%s\t%s\n' "$child" "$(process_started "$child")"
    descendants "$child"
  done
}
# Whether <pid> is still the process that started at <started>.
is_still() { [ -n "$2" ] && [ "$(process_started "$1")" = "$2" ]; }
# signal <TERM|KILL> <lines of pid and start>: to each that is still that process.
signal() {
  local pid started
  while IFS=$'\t' read -r pid started; do
    [ -n "$pid" ] || continue
    ! is_still "$pid" "$started" || kill "-$1" "$pid" 2>/dev/null
  done <<<"$2"
}
any_left() {
  local pid started
  while IFS=$'\t' read -r pid started; do
    [ -n "$pid" ] || continue
    ! is_still "$pid" "$started" || return 0
  done <<<"$1"
  return 1
}

stopped=0
left=0
recorders=""
count=0
skipped=0
for record in .review/runs/*/running.json; do
  [ -f "$record" ] && [ ! -L "$record" ] || continue
  json_holds --arg root "$PROJECT_ROOT" '.root == $root' "$record" 2>/dev/null || continue
  # A failed process lookup cannot authorize removal of a peer's record.
  if ! json_holds --argjson owner "$run_owner" '.owner == null or .owner == $owner' "$record" 2>/dev/null; then
    skipped=$((skipped + 1))
    continue
  fi
  pid="$(jq -r '.pid // "" | tostring' "$record" 2>/dev/null)"
  started="$(jq -r '.pid_started // ""' "$record" 2>/dev/null)"
  case "$pid" in ''|*[!0-9]*) rm -f "$record"; continue ;; esac
  if [ "$pid" -le 1 ] || [ "$pid" = "$$" ] || ! is_still "$pid" "$started"; then
    rm -f "$record"
    rmdir "${record%/running.json}" 2>/dev/null
    continue
  fi
  # Legacy records cannot establish ownership of a live process.
  if ! json_holds --argjson owner "$run_owner" '.owner == $owner' "$record" 2>/dev/null; then
    skipped=$((skipped + 1))
    continue
  fi
  family="$(printf '%s\t%s\n' "$pid" "$started"; descendants "$pid")"
  # TERM may leave CoreSimulator recording, preventing every later capture.
  paths[count]="$record"
  families[count]="$family"
  owners[count]="$pid"
  count=$((count + 1))
  while IFS=$'\t' read -r member born; do
    command_line="$(ps -p "$member" -o command= 2>/dev/null)"
    if [[ "$command_line" =~ (^|/)simctl[[:space:]]+io[[:space:]]+[^[:space:]]+[[:space:]]+recordVideo([[:space:]]|$) ]]; then
      recorders+="$member"$'\t'"$born"$'\n'
    fi
  done <<<"$family"
done
if [ -n "$recorders" ]; then
  signal INT "$recorders"
  tenths=0
  while any_left "$recorders" && [ "$tenths" -lt 100 ]; do
    sleep 0.1
    tenths=$((tenths + 1))
  done
  if any_left "$recorders"; then
    halt 1 "Recorder still finishing" loop "wait for the recording, then run stop.sh again"
  fi
fi
for ((i=0; i<count; i++)); do
  record="${paths[i]}"
  family="${families[i]}"
  pid="${owners[i]}"
  signal TERM "$family"
  tenths=0
  while any_left "$family" && [ "$tenths" -lt 100 ]; do
    sleep 0.1
    tenths=$((tenths + 1))
  done
  if any_left "$family"; then
    signal KILL "$family"
    sleep 0.5
  fi
  run="${record%/running.json}"
  if any_left "$family"; then
    echo "$run: process $pid or one that descends from it is still there after KILL" >&2
    left=$((left + 1))
    continue
  fi
  rm -f "$record"
  case "$run" in .review/runs/started-*) rmdir "$run" 2>/dev/null ;; esac
  echo "── stopped $run: process $pid and $(( $(printf '%s\n' "$family" | wc -l) - 1 )) that"\
" descended from it"
  stopped=$((stopped + 1))
done
[ "$left" -eq 0 ] || halt 1 "STOP — $left run(s) of this copy could not be ended" loop \
  "go on: what is left is named above, and the report says so in one line"
if [ "$skipped" -gt 0 ]; then
  echo "── left $skipped record(s) with a different or unknown owner"
  [ "$stopped" -gt 0 ] || exit 0
fi
if [ "$stopped" -eq 0 ]; then
  echo "── no run of the autotests or the review that this copy started goes on: nothing is stopped"
  exit 0
fi
turn loop "go on: a run of the autotests or the review that was stopped is run again when the "\
"work is ready for it"
exit 0
