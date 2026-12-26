#!/usr/bin/env bash
#
# stop.sh — ends the runs of the autotests and of the review that this copy of the project
# started and that still go on, and the processes its checks recorded as started. The loop's own way to stop its run, so that no agent looks for
# a process by its name.
#
# Runs FROM THE SUBMODULE. A run records itself when it starts and takes the record away when
# it ends (start_run and record_end, task-run.sh): <run>/running.json, with its process, when
# that process started, and the copy of the project. This script ends the process of each such
# record and the processes that descend from it, found from parent to child and never by a name:
# INT lets simctl io recordVideo finish writing. TERM lets the rest record the result,
# release the platform and tell the loop what to do next. After 10 seconds, KILL ends
# survivors except a family still saving video. Check each start time separately.
# A wrapper can already be gone while a recorded helper remains. Never touch another copy.
#
# --started records a process that a check of this copy started in the background and may have
# to end — a recorder, a server, a build: who starts one says so, with its number, and stop.sh
# ends it like a run. Record the actual worker. A wrapper can only identify children already
# present at registration or still under it at stop time.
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

# The processes that descend from <pid>, one a line, each with when it started.
descendants() {
  local child born
  for child in $(pgrep -P "$1" 2>/dev/null); do
    born="$(process_started "$child")"
    [ -n "$born" ] && [ "$(ps -p "$child" -o ppid= | tr -d ' ')" = "$1" ] || continue
    [ "$(process_started "$1")" = "$2" ] || break
    printf '%s\t%s\n' "$child" "$born"
    descendants "$child" "$born"
  done
}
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
  # Once a wrapper exits, the process table loses the link to its helpers.
  helpers="$(descendants "$2" "$began")"
  [ -n "$helpers" ] || [ "$(process_started "$2")" = "$began" ] ||
    halt 1 "STOP — no process $2 remains to register" loop "register the worker itself at startup"
  mkdir -p ".review/runs/started-$2" && jq -n --argjson pid "$2" --arg started "$began" \
    --arg root "$PROJECT_ROOT" --arg helpers "$helpers" \
    '{pid: $pid, pid_started: $started, root: $root,
      helpers: ($helpers | split("\n") | map(split("\t") | {pid: .[0], pid_started: .[1]}))}' \
    >".review/runs/started-$2/running.json" || exit 1
  echo "── process $2 is recorded as started by this copy (stop.sh ends it)"
  exit 0
fi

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

# Match the command, never an example embedded in a shell command or log argument.
is_recorder() {
  local -a words
  local index=0
  read -r -a words <<<"$1"
  local program="${words[0]-}"
  case "${program##*/}" in
    [Pp]ython|[Pp]ython[0-9]*|bash|sh) index=1 ;;
  esac
  case "${words[index]-}" in xcrun|*/xcrun) index=$((index + 1)) ;; esac
  case "${words[index]-}" in simctl|*/simctl) ;; *) return 1 ;; esac
  [ "${words[index+1]-}" = io ] && [ -n "${words[index+2]-}" ] &&
    [ "${words[index+3]-}" = recordVideo ]
}

stopped=0
left=0
recorders=""
count=0
for record in .review/runs/*/running.json; do
  [ -f "$record" ] && [ ! -L "$record" ] || continue
  json_holds --arg root "$PROJECT_ROOT" '.root == $root' "$record" 2>/dev/null || continue
  pid="$(jq -r '.pid // "" | tostring' "$record" 2>/dev/null)"
  case "$pid" in ''|*[!0-9]*) rm -f "$record"; continue ;; esac
  family="$(
    while IFS=$'\t' read -r member born; do
      [[ "$member" =~ ^[1-9][0-9]*$ ]] || continue
      [ "$member" -gt 1 ] && [ "$member" != "$$" ] && is_still "$member" "$born" || continue
      printf '%s\t%s\n' "$member" "$born"
      descendants "$member" "$born"
    done < <(jq -r --arg dir "${record%/running.json}" '
      (., (select($dir == (".review/runs/started-" + (.pid | tostring)))
           | .helpers | arrays | .[] | objects))
      | [.pid, .pid_started] | @tsv' "$record") |
      awk '!seen[$1]++'
  )"
  if [ -z "$family" ]; then
    rm -f "$record"
    rmdir "${record%/running.json}" 2>/dev/null
    continue
  fi
  # TERM may leave CoreSimulator recording, preventing every later capture.
  videos[count]=""
  paths[count]="$record"
  families[count]="$family"
  owners[count]="$pid"
  count=$((count + 1))
  while IFS=$'\t' read -r member born; do
    command_line="$(ps -ww -p "$member" -o command= 2>/dev/null)"
    if is_recorder "$command_line"; then
      videos[count-1]+="$member"$'\t'"$born"$'\n'
      recorders+="$member"$'\t'"$born"$'\n'
    fi
  done <<<"$family"
done
if [ -n "$recorders" ]; then
  signal INT "$(awk '!seen[$1]++' <<<"$recorders")"
  tenths=0
  while any_left "$recorders" && [ "$tenths" -lt 100 ]; do
    sleep 0.1
    tenths=$((tenths + 1))
  done
fi
for ((i=0; i<count; i++)); do
  record="${paths[i]}"
  family="${families[i]}"
  pid="${owners[i]}"
  if any_left "${videos[i]}"; then
    echo "$record: recorder still finishing. Run stop.sh again when ready" >&2
    left=$((left + 1))
    continue
  fi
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
  members="$(wc -l <<<"$family")"
  if [[ "$family" == "$pid"$'\t'* ]]; then
    echo "── stopped $run: process $pid and $((members - 1)) descendants"
  else
    echo "── stopped $run: process $pid had exited. Helpers stopped: $((members))"
  fi
  stopped=$((stopped + 1))
done
[ "$left" -eq 0 ] || halt 1 "STOP — $left run(s) of this copy could not be ended" loop \
  "wait for any recording to finish, retry stop.sh and report what remains in one line"
if [ "$stopped" -eq 0 ]; then
  echo "── no run of the autotests or the review that this copy started goes on: nothing is stopped"
  exit 0
fi
turn loop "go on: a run of the autotests or the review that was stopped is run again when the "\
"work is ready for it"
exit 0
