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
[ $# -eq 0 ] || { [ $# -eq 2 ] && [[ "$1" = --started || "$1" = --session ]]; } || usage
PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
  echo "stop.sh: $(pwd) is not inside a git repository" >&2
  exit 1
}
cd "$PROJECT_ROOT" || exit 1
run_owner="$(manual_owner)" || exit 1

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
  session=false
  if [ "$1" = --session ]; then
    python3 -c 'import os, sys; pid = int(sys.argv[1]); sys.exit(os.getsid(pid) != pid)' "$2" || exit 1
    session=true
  fi
  # Once a wrapper exits, the process table loses the link to its helpers.
  helpers="$(descendants "$2" "$began")"
  [ -n "$helpers" ] || [ "$(process_started "$2")" = "$began" ] ||
    halt 1 "STOP — no process $2 remains to register" loop "register the worker itself at startup"
  mkdir -p ".review/runs/started-$2" && jq -n --argjson pid "$2" --arg started "$began" \
    --arg root "$PROJECT_ROOT" --argjson owner "$run_owner" --arg helpers "$helpers" --argjson session "$session" \
    '{pid: $pid, pid_started: $started, root: $root, owner: $owner, session: $session,
      helpers: ($helpers | split("\n") | map(split("\t") | {pid: .[0], pid_started: .[1]}))}' \
    >".review/runs/started-$2/running.json" || exit 1
  echo "── process $2 is recorded as started by this copy (stop.sh ends it)"
  [ "$session" = false ] || exit 0
  echo 'Before exiting, a launcher must register each new worker with stop.sh --started "$!" or exec its only worker.'
  exit 0
fi

# Whether <pid> is still the process that started at <started>.
is_still() {
  # A child awaiting wait() retains its PID and start time, but has already closed its files.
  local state born
  read -r state born < <(LC_ALL=C ps -o stat= -o lstart= -p "$1" 2>/dev/null) || return 1
  [[ "$state" != Z* && -n "$2" && "$born" = "$2" ]]
}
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
  # ps joins arguments with spaces. A path with spaces and a quoted example need real argv.
  [[ "$2" == *recordVideo* ]] || return 1
  python3 - "$1" <<'PYTHON'
import os
import re
import sys

pid = int(sys.argv[1])
if sys.platform == "darwin":
    import ctypes
    # Darwin sys/sysctl.h: CTL_KERN, KERN_PROCARGS2. argc, executable, padding, argv.
    query = (ctypes.c_int * 3)(1, 49, pid)
    data = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
    size = ctypes.c_size_t(len(data))
    if ctypes.CDLL(None).sysctl(query, 3, data, ctypes.byref(size), None, 0):
        sys.exit(1)
    raw = data[:size.value]
    argc = int.from_bytes(raw[:4], sys.byteorder)
    program, _, payload = raw[4:].partition(b"\0")
    args = payload.lstrip(b"\0").split(b"\0", argc)[:argc]
    # Padding can hide an empty argv[0]. Never promote a different program in argv[1].
    if not args or os.path.basename(program) != os.path.basename(args[0]):
        sys.exit(1)
else:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as source:
            args = source.read().split(b"\0")
    except OSError:
        sys.exit(1)

if args and re.fullmatch(rb"[Pp]ython[0-9.]*|bash|sh", os.path.basename(args[0])):
    args.pop(0)
if args and os.path.basename(args[0]) == b"xcrun":
    args.pop(0)
    if len(args) >= 2 and args[0] in (b"--sdk", b"-sdk") and args[1] and not args[1].startswith(b"-"):
        del args[:2]
sys.exit(not (len(args) >= 4 and os.path.basename(args[0]) == b"simctl"
              and args[1] == b"io" and args[2] and args[3] == b"recordVideo"))
PYTHON
}

forget_record() {
  local request="${1%/*}/stop-requested"
  if [ "$1" -ef "$request" ]; then rm -f "$request"; fi
  rm -f "$1"
}

stopped=0
left=0
recorders=""
count=0
skipped=0
protected=" "
for record in .review/runs/*/running.json; do
  [ -f "$record" ] && [ ! -L "$record" ] || continue
  json_holds --arg root "$PROJECT_ROOT" '.root == $root' "$record" 2>/dev/null || continue
  pid="$(jq -r '.pid // "" | tostring' "$record" 2>/dev/null)"
  case "$pid" in ''|*[!0-9]*) forget_record "$record"; continue ;; esac
  # Only run-owned.py registers a private session. A group number alone may be reused.
  workers=""
  if [ "${record%/*}" = ".review/runs/started-$pid" ] && [ "$pid" -gt 1 ] &&
     jq -e --argjson owner "$run_owner" '.owner == $owner and .session == true' "$record" >/dev/null; then
    began="$(jq -r '.pid_started' "$record")"
    if is_still "$pid" "$began"; then
      workers="$(LC_ALL=C ps -axo pid=,pgid=,lstart= |
        awk -v group="$pid" '$2 == group {
          pid=$1
          sub(/[[:space:]]+$/, "")
          sub(/^[[:space:]]*[0-9]+[[:space:]]+[0-9]+[[:space:]]+/, "")
          print pid "\t" $0
          if (pid == group) found=1
        } END {exit !found}')" &&
        is_still "$pid" "$began" &&
        python3 -c 'import os, sys; pid = int(sys.argv[1]); sys.exit(os.getsid(pid) != pid)' "$pid" ||
        { echo "Cannot verify session $pid. Retry stop.sh." >&2; exit 1; }
      # Its supervisor exits only after the group drains, including any late forks.
      protected+="$pid "
    fi
  fi
  family="$(
    { printf '%s\n' "$workers"
    while IFS=$'\t' read -r member born; do
      [[ "$member" =~ ^[1-9][0-9]*$ ]] || continue
      [ "$member" -gt 1 ] && [ "$member" != "$$" ] && is_still "$member" "$born" || continue
      printf '%s\t%s\n' "$member" "$born"
      descendants "$member" "$born"
    done < <(jq -r --arg dir "${record%/running.json}" '
      (., (select($dir == (".review/runs/started-" + (.pid | tostring)))
           | .helpers | arrays | .[] | objects))
      | [.pid, .pid_started] | @tsv' "$record"); } |
      awk 'NF && !seen[$1]++'
  )"
  if [ -z "$family" ]; then
    forget_record "$record"
    rmdir "${record%/running.json}" 2>/dev/null
    continue
  fi
  # Legacy records cannot establish ownership of a live process.
  if ! json_holds --argjson owner "$run_owner" '.owner == $owner' "$record" 2>/dev/null; then
    skipped=$((skipped + 1))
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
    if is_recorder "$member" "$command_line"; then
      videos[count-1]+="$member"$'\t'"$born"$'\n'
      recorders+="$member"$'\t'"$born"$'\n'
    fi
  done <<<"$family"
done
if [ -n "$recorders" ]; then
  # Mark all live run owners before releasing any wait on a video writer.
  for record in "${paths[@]}"; do
    jq -e '.kind == "review" or .kind == "autotests"' "$record" >/dev/null 2>&1 || continue
    request="${record%/*}/stop-requested"
    [ "$record" -ef "$request" ] && continue
    ln "$record" "$request" 2>/dev/null || [ ! -f "$record" ] || {
      echo "Could not mark $record interrupted. Retry stop.sh." >&2
      exit 1
    }
  done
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
  targets="$family"
  if [ "$protected" != " " ]; then
    # A registered parent may have captured the same leader among its descendants.
    targets="$(awk -v leaders="$protected" '!index(leaders, " " $1 " ")' <<<"$family")"
  fi
  pending="$targets"
  [[ "$protected" != *" $pid "* ]] || pending="$family"
  signal TERM "$targets"
  tenths=0
  while any_left "$pending" && [ "$tenths" -lt 100 ]; do
    sleep 0.1
    tenths=$((tenths + 1))
  done
  if any_left "$targets"; then
    signal KILL "$targets"
    sleep 0.5
  fi
  run="${record%/running.json}"
  if any_left "$pending"; then
    echo "$run: process $pid or a worker is still running. Retry stop.sh." >&2
    left=$((left + 1))
    continue
  fi
  forget_record "$record"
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
if [ "$skipped" -gt 0 ]; then
  echo "── left $skipped live record(s) with a different or unknown owner"
  [ "$stopped" -gt 0 ] || exit 0
fi
if [ "$stopped" -eq 0 ]; then
  echo "── no run of the autotests or the review that this copy started goes on: nothing is stopped"
  exit 0
fi
turn loop "go on: a run of the autotests or the review that was stopped is run again when the "\
"work is ready for it"
exit 0
