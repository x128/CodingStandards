#!/usr/bin/env bash
#
# device.sh — targeted simulator leases share iOS. Untargeted drivers need the whole platform.
#   device.sh register-worker   # called by the worker before detaching from a targeted test
#   device.sh take ios --simulator <device-type-id> <runtime-id> [--minutes <n>]
#       prints the leased UDID. Repeat in this session to extend. Release shuts it down for reuse across worktrees.
#   device.sh take <platform>... [--minutes <n>]
#       waits, up to E2E_WAIT seconds, while another holds a platform, then holds each for
#       this session in this copy for <n> minutes (30). Repeat to extend. Several
#       platforms are taken in one order, android before ios; a take that cannot hold
#       them all gives back again those it took.
#   device.sh booted <platform> android <serial> | ios <udid>
#       verifies a launch. An identifier alone grants no control.
#   device.sh boot ios <udid> | boot android <avd> <port>
#       starts a stopped device and records the launch for this exclusive check.
#   device.sh off ios <udid>     same as off ios ios <udid>
#   device.sh off <platform> [android <serial> | ios <udid>]
#       stops one or all verified launches of this session in this checkout, under the
#       current lease where locking is enabled. Never adopts an already running device.
#   device.sh create ios <model> <runtime>
#       creates a temporary simulator and prints its UDID.
#   device.sh created ios <udid>
#       checks creation by this session in this copy without granting deletion rights.
#   device.sh delete ios
#       deletes only idle temporary devices this session created here, under its platform
#       hold where required. A matching name alone grants no control.
#   device.sh release <platform>...
#       cancels pending targeted iOS takes of this session before returning its lease. Otherwise
#       gives the platform back where a check of this copy holds it, and leaves every take
#       that waits alone: the next tester gets the platform. Where this copy does not hold it
#       and a take of this session still waits for it, ends that take: the process the take
#       recorded, never one found by a name.
#   device.sh status
#       one line for each platform that is held: who, of which copy, since when, until when.
# With E2E_LOCK=off in .review/land.conf each copy has devices of its own: nothing is
# held. Only the launching run, client session or interactive shell can switch it off.
#
# Exit codes:
#   0  done
#   75 take: process identity is unavailable or another holder remains after E2E_WAIT
#   1  the hold cannot be made; off or release: no check of this copy holds the platform,
#      and nothing is switched off or given back; off: a device this copy did not record; a
#      device that was not switched off; usage or environment error
#
# Requires: jq >= 1.6, git; adb or xcrun for off

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

usage() {
  echo "usage: device.sh take <platform>... [--minutes <n>] | boot ios <udid>"\
" | boot android <avd> <port> | booted <platform> android <serial>"\
" | booted <platform> ios <udid> | off ios <udid> | off <platform> [android <serial> | ios <udid>]"\
" | create ios <model> <runtime> | created ios <udid> | delete ios | release <platform>... | status" >&2
  exit 1
}

COMMAND="${1:-}"
[ $# -eq 0 ] || shift
case "$COMMAND" in
  take|register-worker|boot|booted|off|create|created|delete|release|status|check-attach) ;;
  *) usage ;;
esac

locations="$(git rev-parse --show-toplevel --absolute-git-dir 2>/dev/null)" || {
  echo "device.sh: $(pwd) is not inside a git repository, so no copy of a project holds here" >&2
  exit 1
}
PROJECT_ROOT="${locations%%$'\n'*}"
git_dir="${locations#*$'\n'}"
[[ "$git_dir" = /* && "$git_dir" != *$'\n'* && "$PROJECT_ROOT" != "$locations" ]] || exit 1
cd "$PROJECT_ROOT" || exit 1
CONF=".review/land.conf"
E2E_LOCK="$(hold_lock_setting "$CONF")" || exit 1
HOLD_PLACE="$(device_lock_dir "$CONF")"
if [ "$COMMAND" = register-worker ]; then
  [ "$#" = 0 ] || usage
  exec python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" register-worker
fi
WHO="a check by hand"

# The platforms named, android before ios, each once; sets PLATFORMS.
platforms_named() {
  local platform named=" "
  for platform in "$@"; do
    case "$platform" in
      android|ios) named="$named$platform " ;;
      *) echo "device.sh holds android and ios, not '$platform'" >&2; exit 1 ;;
    esac
  done
  PLATFORMS=""
  for platform in android ios; do
    case "$named" in *" $platform "*) PLATFORMS="$PLATFORMS $platform" ;; esac
  done
  PLATFORMS="${PLATFORMS# }"
  [ -n "$PLATFORMS" ] || usage
}

lock_of() { printf '%s/%s.lock' "$HOLD_PLACE" "$1"; }

# Until when the hold on <platform> holds, as a time.
held_until() {
  jq -r 'if (.until | type) == "number" then .until | floor | todate else "?" end' \
    "$(lock_of "$1")/holder" 2>/dev/null
}

# Whether a check of this copy holds <platform>, and its lease has not run out.
held_here() {
  local holder
  holder="$(hold_holder "$(lock_of "$1")")"
  hold_is_this_copys_check "$holder" && \
    json_holds --argjson now "$(date +%s)" '(.until // 0) >= $now' <<<"$holder"
}

# Renewals preserve the original holder. Only a fresh acquisition records
# this request's process and start time, including after a lost renewal race.
taken_by_request() {
  [ -n "$HOLD_PROCESS_START" ] &&
    json_holds --argjson pid "$$" --arg began "$HOLD_PROCESS_START" \
      '.pid == $pid and .pid_started == $began' <<<"$1"
}

# Gives <platform> back when a check of this copy holds it; 1 when another holds it.
give_back() {
  local platform="$1"
  local lock holder result=1
  lock="$(lock_of "$1")"
  [ -d "$lock" ] || { echo "── $1: was not held"; return 0; }
  # A launch holds this same lock until its record is visible.
  hold_guard "$lock.taking" || { echo "$1 is busy, retry release" >&2; return 1; }
  holder="$(hold_holder "$lock")"
  if [ "${2:-}" = request ] && ! taken_by_request "$holder"; then
    result=0
  elif ! hold_is_this_copys_check "$holder" ||
     ! json_holds --argjson original "$request_checkout" '.checkout == $original[:3]' <<<"$holder" ||
     [ "$(ticket_identity)" != "$request_checkout" ]; then
    echo "$1 is held by $(hold_named "$holder"), not by a check of this copy: nothing is given back" >&2
  elif json_holds '.watched | length > 0' <<<"$holder"; then
    echo "$1: unresolved device launch, retry release" >&2
  elif [ -n "$(booted_here "$1")" ] && ! jq -e --argjson held "$holder" \
       --slurpfile prior "$(record_of "$1" pending)" '
       .lease != null and .lease == $prior[0].inherited and
       .lease != ($held | {pid,pid_started,since,session}) and
       .checkout == $held.checkout and .root == $held.root' "$(record_of "$1" booted)" >/dev/null 2>&1; then
    echo "$1 started a device during release, retry release" >&2
  elif rm -rf "$lock"; then
    echo "── $1: given back"
    result=0
  fi
  rmdir "$lock.taking" || return 1
  return "$result"
} 8</dev/null

# What this copy alone wrote beside the holds, by the name of its folder: the devices it booted
# on <platform> (`booted`), and the take of process <pid> that waits for it (`waiting`). Each
# names the copy inside too, and is read only where that is this one.
COPY_KEY="$(printf '%s' "$PROJECT_ROOT" | cksum | cut -d ' ' -f 1)"
record_of() { printf '%s/%s.%s.%s%s' "$HOLD_PLACE" "$1" "$2" "$COPY_KEY" "${3:+.$3}"; }
is_this_copys() { json_holds --arg root "$(pwd)" '.root == $root' "$1" 2>/dev/null; }

# The devices this copy recorded as booted on <platform>, one per line.
booted_here() {
  local record
  record="$(record_of "$1" "${2:-booted}")"
  is_this_copys "$record" || return 0
  # A displaced watcher's launch belongs to the expired lease, even if
  # the next session uses this very checkout. Leave that proof untouched.
  local pending holder
  pending="$(record_of "$1" pending)"
  if [ -f "$pending" ] && [ ! -L "$pending" ] && [ ! -L "$record" ] &&
     holder="$(hold_holder "$(lock_of "$1")")" && [ -n "$holder" ] &&
     jq -e --argjson active "$holder" --slurpfile displaced "$pending" '
       def lease: .inherited // {pid,pid_started,since,session};
       .lease.pid and .lease == ($displaced[0] | lease) and .lease != ($active | lease)
       and .root == $displaced[0].root and .checkout == $displaced[0].checkout
       and $displaced[0].until < now' "$record" >/dev/null; then
    return 0
  fi
  # A list from before launch proofs was never started under this hold.
  jq -r 'select(keys != ["devices","root"]) | .devices[]? | strings' "$record"
}
# Ends each take of this session in this copy that still waits for <platform>: the process the take recorded,
# while it is still that process. 1, none waited.
ticket_identity() {
  python3 -c 'import json, os, sys
p=sys.argv[1]
g=os.stat(p)
w=os.stat(".")
print(json.dumps([p,g.st_dev,g.st_ino,w.st_dev,w.st_ino]))' "$git_dir"
}
manual_ticket() {
  ios_ticket "$1" "$2" "$request_checkout" "$request_session"
}

case "$COMMAND" in
  release|take)
    request_checkout="$(ticket_identity)" || exit 1
    request_session=null
    if [ -z "${REVIEW_RUN_LEASE:-}" ]; then
      identity="$(manual_owner)" || halt 75 "cannot verify the session or process start time" \
        loop "continue other work and retry when process inspection is available"
      request_session="$(jq -ce '.session' <<<"$identity")" || exit 1
    fi
    ;;
esac
end_waiting_takes() {
  local record pid started ended=1 tenths checkout
  for record in "$(record_of "$1" waiting)".*; do
    [ -f "$record" ] || continue
    is_this_copys "$record" || continue
    checkout="$(ticket_identity)" && [ "$checkout" = "$request_checkout" ] || continue
    jq -e --argjson checkout "$checkout" --argjson session "$request_session" \
      '.checkout == $checkout and $session != null and .session == $session' "$record" >/dev/null || continue
    pid="$(jq -r '.pid // "" | tostring' "$record" 2>/dev/null)"
    case "$pid" in ''|*[!0-9]*) rm -f "$record"; continue ;; esac
    [ "$pid" -gt 1 ] && [ "$pid" != "$$" ] && [ "${record##*.}" = "$pid" ] || continue
    started="$(process_started "$pid")"
    # The session may withdraw its own ticket even when ps cannot verify a signal target.
    if [ -z "$started" ]; then
      rm -f "$record" && ended=0
      continue
    fi
    if [ "$started" = "$(jq -r '.pid_started // ""' "$record")" ] \
       && rm -f "$record" && kill -TERM "$pid" 2>/dev/null; then
      tenths=0
      while kill -0 "$pid" 2>/dev/null && [ "$tenths" -lt 50 ]; do
        sleep 0.1
        tenths=$((tenths + 1))
      done
      echo "── $1: the take of this copy that waited for it is ended (process $pid)"
      ended=0
    fi
    rm -f "$record"
  done
  return "$ended"
}

simulators() { python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" "$@"; }

# Resume only an expired watcher job from this same session. A busy
# platform or missing inventory stays pending without blocking another take.
resume_expiry() {
  local record pending holder pid start=$SECONDS
  local -a resume
  [ "$request_session" != null ] && [ "$2" -gt 0 ] || return 0
  record="$(record_of "$1" booted)"
  [ -f "$record" ] || return 0
  pending="$(record_of "$1" pending)"
  if [ -f "$pending" ]; then
    holder="$(cat "$pending")" || return 0
    resume=(restore "$1" "$record" "$pending" "$holder")
  else
    holder="$(hold_holder "$(lock_of "$1")")"
    resume=(exclusive "$1" "$record" recover "$holder")
  fi
  json_holds --argjson session "$request_session" \
    '.session == $session and (.deferred_watch | type == "string" and length > 0)
     and (.shutdown_until | type == "number") and (.until | type == "number")
     and ([.until, .shutdown_until] | min <= now)' <<<"$holder" || return 0
  if [ "$#" -eq 5 ]; then simulators validate-target "$3" "$4" "$5" || return 1; fi
  REVIEW_RELEASING_COPY="$request_checkout" simulators "${resume[@]}" </dev/null >/dev/null 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null && [ $((SECONDS-start)) -lt "$2" ]; do sleep 0.1; done
  if kill -0 "$pid" 2>/dev/null; then
    echo "── earlier cleanup continues independently" >&2
  else
    wait "$pid" || echo "── earlier cleanup still pending" >&2
  fi
}

# Claude's interactive attachment can park an unattended session on a consent dialog.
# An existing lease only selects the device. It never grants screen access.
if [ "$COMMAND" = check-attach ]; then
  input="$(cat)"
  jq -e '.tool_input.action == "attach"' <<<"$input" >/dev/null || exit 0
  id="$(jq -r '.tool_input.device // ""' <<<"$input")"
  if [ -n "$id" ] && [ -z "${REVIEW_RUN_LEASE:-}" ] &&
     simulators manual booted ios "$(record_of ios booted)" "$id" "" "$E2E_LOCK" >/dev/null 2>&1; then
    exit 0
  fi
  echo "No lease for that simulator here. Use CodingStandards/templates/review/lib/device.sh" \
    "take ios --simulator <device-type-id> <runtime-id>. Use the returned UDID locally with" \
    "xcodebuild, XCUITest and simctl. Release with device.sh release ios. Continue other work" \
    "while busy. Do not retry interactive attachment." >&2
  exit 2
fi

if [ "$COMMAND" = take ] && [ "${1:-}" = ios ] && [ "${2:-}" = --simulator ]; then
  [ $# -eq 4 ] || { [ $# -eq 6 ] && [ "$5" = --minutes ]; } || usage
  wait_for="$(hold_seconds "$CONF" E2E_WAIT 1800)" || exit 1
  # Zero allows one immediate attempt. Positive waits share one monotonic deadline.
  deadline="$(python3 -c 'import sys,time
wait = int(sys.argv[1])
print(time.monotonic_ns() + wait * 10**9 if wait else 0)' "$wait_for")" || exit 1
  WAITING="$(record_of ios waiting "$$")"
  if [ -n "${REVIEW_RUN_LEASE:-}" ]; then WAITING="$HOLD_PLACE/ios.run-waiting.$$"; fi
  mkdir -p "$HOLD_PLACE" || exit 1
  trap 'code=$?; rm -f "$WAITING"; say_next_step "$code"' EXIT
  trap 'exit 143' TERM
  manual_ticket "$WAITING" true || {
    [ "$?" = 75 ] || exit 1
    halt 75 "$HOLD_SAID" loop "continue other work and retry when ps is available"
  }
  resume_expiry ios "$wait_for" "$3" "$4" "${6:-30}" || exit 1
  while :; do
    lock="$(lock_of ios)"
    holder="$(hold_holder "$lock")"
    if [ -d "$lock" ] && hold_ran_out "$lock" "$holder" &&
       ! jq -e '.kind=="simulators"' <<<"$holder" >/dev/null; then
      hold_take_over ios "$lock" "$holder"
    fi
    simulators take "$3" "$4" "${6:-30}" "$deadline" "$WAITING"
    code=$?
    [ "$code" = 75 ] || exit "$code"
    [ "$deadline" != 0 ] || break
    if [ -z "${reported_wait:-}" ]; then
      echo "ios: waiting for a simulator slot or exclusive check (up to $wait_for seconds)" >&2
      reported_wait=yes
    fi
    python3 -c 'import sys,time
deadline = int(sys.argv[1])
remaining = (deadline - time.monotonic_ns()) / 10**9
if remaining > 0:
    time.sleep(min(1, remaining))
sys.exit(75 if time.monotonic_ns() >= deadline else 0)' "$deadline"
    case $? in 0) ;; 75) break ;; *) exit 1 ;; esac
  done
  echo "ios: scheduler, simulator slots or exclusive check busy after $wait_for seconds" >&2
  exit 75
fi

if [ "$COMMAND" = status ]; then
  [ $# -eq 0 ] || usage
  if [ -f "$HOLD_PLACE/simulators.json" ] || compgen -G "$HOLD_PLACE/ios.waiting.*" >/dev/null ||
     compgen -G "$HOLD_PLACE/ios.run-waiting.*" >/dev/null; then
    simulators status || exit 1
  elif [ "$E2E_LOCK" = off ]; then
    echo "── E2E_LOCK=off in $CONF: each copy has devices of its own, and nothing is held"
    exit 0
  fi
  any=""
  for lock in "$HOLD_PLACE"/*.lock; do
    [ -d "$lock" ] || continue
    platform="$(basename "$lock" .lock)"
    holder="$(hold_holder "$lock")"
    line="$platform: held by $(hold_named "$holder")"
    [ -z "$holder" ] || line="$line, until $(held_until "$platform")"
    if [ -n "$holder" ] && \
       json_holds --argjson now "$(date +%s)" '(.until // 0) < $now' <<<"$holder"; then
      line="$line — its lease has run out"
    fi
    if json_holds '.kind == "run" and .inherited != null and (.pid | type == "number")' \
       <<<"$holder" && hold_runner_gone "$holder"; then
      line="$line — cleanup pending for the original session"
    fi
    echo "$line"
    any=yes
  done
  for pending in "$HOLD_PLACE"/*.pending.*; do
    [ -f "$pending" ] || continue
    echo "$(basename "$pending" | cut -d . -f 1): cleanup pending for $(hold_named "$(cat "$pending")")"
  done
  [ -n "$any" ] || echo "no platform is held (at $HOLD_PLACE)"
  exit 0
fi

ios_off_refused() {
  turn loop "leave the simulator alone. Check device.sh status. If the launch changed,"\
" finish this copy's checks and run device.sh release ios before taking another slot"
  exit 1
}

# held_for <platform> <what is not done without the hold>: stops where no check of this copy
# holds the platform.
held_for() {
  local platform="$1" holder
  if [ "$E2E_LOCK" = platform ] && ! held_here "$platform"; then
    holder="$(hold_holder "$(lock_of "$platform")")"
    if [ -d "$(lock_of "$platform")" ] && ! hold_is_this_copys_check "$holder"; then
      echo "$platform is held by $(hold_named "$holder"): nothing is $2" >&2
    elif [ -n "$holder" ]; then
      echo "$platform: the hold of this copy ran out at $(held_until "$platform"): nothing is"\
" $2" >&2
    else
      echo "$platform is not held by this copy: nothing is $2" >&2
    fi
    if [ "$COMMAND" = off ] && [ "$platform" = ios ]; then ios_off_refused; fi
    turn loop "take the platform first: device.sh take $platform waits while a run or a check"\
" of another copy is on it"
    exit 1
  fi
}

case "$COMMAND" in
  create|created|delete)
    case "$COMMAND:$#:${1:-}" in
      create:3:ios|created:2:ios|delete:1:ios) ;;
      *) usage ;;
    esac
    platforms_named ios
    held_for ios deleted
    simulators manual "$COMMAND" ios "$(record_of ios created)" "" "" "$E2E_LOCK" "${@:2}"
    exit $?
    ;;
esac

if [ "$COMMAND" = boot ] || [ "$COMMAND" = booted ] || [ "$COMMAND" = off ]; then
  platform="${1:-}"
  platforms_named "$platform"
  avd=""
  case "$COMMAND:$platform:$#" in
    boot:ios:2|off:ios:2) id="$2" ;;
    boot:android:3) avd="$2"; id="emulator-$3" ;;
    off:*:1) id="" ;;
    off:*:3|booted:*:3) [ "$2" = "$platform" ] || usage; id="$3" ;;
    *) usage ;;
  esac
  if [ $# -gt 1 ] && [ -z "$id" ]; then
    echo "device.sh off ios <udid> needs one simulator UDID" >&2
    exit 1
  fi
  if [ "$platform" != ios ] || [ "$COMMAND" = boot ]; then
    held_for "$platform" "controlled"
  fi
  record="$(record_of "$platform" booted)"
  if [ "$COMMAND" = off ] && [ -z "$id" ] && [ ! -s "$record" ] &&
      { [ "$platform" != ios ] || [ ! -f "$HOLD_PLACE/simulators.json" ]; }; then
    held_for "$platform" "switched off"
    echo "── $platform: this copy recorded no device as booted: nothing is switched off"
    exit 0
  fi
  if [ "$COMMAND" = boot ]; then
    # Keep the caller PID visible to the detached worker until the launch is recorded.
    exec python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" manual boot "$platform" "$record" "$id" "$avd" "$E2E_LOCK"
  fi
  if ! simulators manual "$COMMAND" "$platform" "$record" "$id" "$avd" "$E2E_LOCK"; then
    if [ "$platform" = ios ]; then ios_off_refused; fi
    turn loop "go on: it is not this run's device and is left as it is — whoever booted it switches it off"
    exit 1
  fi
  if [ "$COMMAND" != off ]; then echo "── $platform: $id is recorded as booted by this copy"; fi
  exit 0
fi

MINUTES=30
named=""
while [ $# -gt 0 ]; do
  case "$1" in
    --minutes) [ "$COMMAND" = take ] || usage
               require_value --minutes $#
               MINUTES="$2"; shift 2 ;;
    -*)        usage ;;
    *)         named="$named $1"; shift ;;
  esac
done
# shellcheck disable=SC2086 # the platforms are words of the command line, and each is checked
platforms_named $named
case "$MINUTES" in
  ''|*[!0-9]*|0|??????*)
    echo "--minutes must be a whole number of minutes from 1, not '$MINUTES'" >&2
    exit 1 ;;
esac

MINUTES=$((10#$MINUTES))
[ "$MINUTES" -gt 0 ] || { echo "--minutes must be positive" >&2; exit 1; }

# Revoke a waiting take before synchronizing with any acquisition already in flight.
if [ "$COMMAND" = release ]; then export REVIEW_RELEASING_COPY="$request_checkout"; fi
cancelled_ios=no
refused=""
returned_ios=no
if [ "$COMMAND" = release ] && [[ " $PLATFORMS " = *" ios "* ]]; then
  if end_waiting_takes ios; then cancelled_ios=yes; fi
  if [ "$cancelled_ios" = yes ] || [ -f "$HOLD_PLACE/simulators.json" ]; then
    simulators release
    case $? in 0) returned_ios=yes ;; 3) ;; *) refused=yes ;; esac
  fi
fi
if [ "$E2E_LOCK" = off ]; then
  if [ "$COMMAND" = release ]; then
    for platform in $PLATFORMS; do
      if [ -n "$(booted_here "$platform")" ]; then
        simulators manual off "$platform" "$(record_of "$platform" booted)" "" "" off || refused=yes
      fi
    done
  fi
  [ -z "$refused" ] || {
    turn loop "release incomplete: check status and retry the affected devices"
    exit 1
  }
  echo "── E2E_LOCK=off in $CONF: each copy has devices of its own, and nothing is held"
  exit 0
fi

if [ "$COMMAND" = release ]; then
  for platform in $PLATFORMS; do
    holder="$(hold_holder "$(lock_of "$platform")")"
    # A targeted return must not claim an older platform receipt in this checkout.
    if [ "$platform" = ios ] && [ "$returned_ios" = yes ] &&
       ! hold_is_this_copys_check "$holder"; then continue; fi
    # A previous release may still be running while this ticket waits.
    if ! hold_is_this_copys_check "$holder" &&
       { [ "$platform:$cancelled_ios" = ios:yes ] || end_waiting_takes "$platform"; }; then
      # Revoking a ticket does not return a boot inherited by an earlier test.
      # Re-read after cancellation. A different owner only loses our waiter.
      holder="$(hold_holder "$(lock_of "$platform")")"
      json_holds --argjson session "$request_session" --argjson copy "$request_checkout" \
        '.kind == "run" and .inherited != null and $session != null and
         .session == $session and .checkout == $copy[:3]' <<<"$holder" || continue
      simulators exclusive "$platform" "$(record_of "$platform" booted)" recover "$holder" || refused=yes
      continue
    fi
    pending="$(record_of "$platform" pending)"
    if [ -f "$pending" ]; then
      if hold_is_this_copys_check "$holder"; then
        # A verified replacement may still have the prior receipt after a crash.
        if [ "$platform" = android ] && jq -e --argjson held "$holder" \
          '.replaced_receipt and .lease == ($held | {pid,pid_started,since,session})' \
          "$(record_of "$platform" booted)" >/dev/null 2>&1; then
          simulators exclusive "$platform" "$(record_of "$platform" booted)" now ||
            { refused=yes; continue; }
        fi
        # A newer empty check can return its own slot without claiming the older boot.
        give_back "$platform" || refused=yes
      else
        receipt="$(cat "$pending")" &&
          simulators restore "$platform" "$(record_of "$platform" booted)" "$pending" "$receipt" || refused=yes
      fi
      continue
    fi
    if json_holds '.kind == "run" and .inherited != null' <<<"$holder"; then
      simulators exclusive "$platform" "$(record_of "$platform" booted)" recover "$holder" || refused=yes
      continue
    fi
    if hold_is_this_copys_check "$(hold_holder "$(lock_of "$platform")")" &&
       { [ -n "$(booted_here "$platform")" ] || json_holds '.watched | length > 0' <<<"$holder"; }; then
      simulators exclusive "$platform" "$(record_of "$platform" booted)" now ||
        { refused=yes; continue; }
    fi
    give_back "$platform" || refused=yes
  done
  [ -z "$refused" ] || {
    turn loop "release incomplete: check status and retry any busy platform after launch"
    exit 1
  }
  exit 0
fi

E2E_WAIT="$(hold_seconds "$CONF" E2E_WAIT 1800)" || exit 1
taken=""
# While it waits, a take records its process, so that a release of this copy can end it; ended,
# it gives back again what it took.
WAITING=""
end_take() {
  local given
  [ -z "$WAITING" ] || rm -f "$WAITING"
  for given in $PLATFORMS; do give_back "$given" request >/dev/null; done
  echo "── a release of this copy ended this take: nothing is held by it" >&2
  turn loop "go on: take the platform again when a check needs it"
  exit 143
}
trap end_take TERM
deadline=$((SECONDS + 10#$E2E_WAIT))
order="$PLATFORMS"
renew=now
case "$order" in *" "*) renew=defer ;; esac
while :; do
  for platform in $order; do
    WAITING="$(record_of "$platform" waiting "$$")"
    retry="take it again later: device.sh status says who holds it"
    if manual_ticket "$WAITING" false; then
      remaining=$((deadline - SECONDS))
      # Wait only for the first platform. Never queue while holding another
      # newly acquired slot. Existing reservations belong to their caller.
      if [ -n "$taken" ] || [ "$remaining" -lt 0 ]; then remaining=0; fi
      if [ "$remaining" -gt 0 ]; then
        resume_expiry "$platform" "$remaining"
        remaining=$((deadline - SECONDS))
        [ "$remaining" -ge 0 ] || remaining=0
      fi
      hold_take "$platform" "$WHO" agent $((MINUTES * 60)) "$remaining" "$WAITING" "$renew"
      code=$?
      renew=now
      if [ "$HOLD_DEFERRED" = yes ]; then
        rm -f "$WAITING"
        order="${order#* } $platform"
        continue 2
      fi
    else
      code=$?
      if [ "$code" = 75 ]; then
        retry="continue other work and retry when ps is available"
      else
        HOLD_SAID="$platform: the hold cannot be made at $(lock_of "$platform")"
      fi
    fi
    rm -f "$WAITING" 2>/dev/null
    if [ "$code" -ne 0 ]; then
      if [ "$code" = 75 ] && [ -n "$taken" ] && [ "$SECONDS" -lt "$deadline" ]; then
        # There are only two platforms. Wait on the busy one first next time.
        give_back "$taken" request >/dev/null || {
          turn loop "cannot return $taken while waiting for $platform, check device.sh status"
          exit 1
        }
        order="$platform $taken"
        taken=""
        continue 2
      fi
      echo "$HOLD_SAID" >&2
      for given in $taken; do
        give_back "$given" request >/dev/null && echo "── $given: given back again, since $platform is not held" >&2
      done
      if [ "$code" -eq 75 ]; then
        turn loop "$retry"
      else
        turn user:only-theirs "let the runs meet somewhere they can write: DEVICE_LOCK_DIR in "\
  "$CONF, the same folder in every copy of the project, or E2E_LOCK=off where each copy has "\
  "devices of its own — an edit of that file is theirs"
      fi
      exit "$code"
    fi
    [ "$HOLD_ACQUIRED" = yes ] && taken="${taken:+$taken }$platform"
  done
  break
done
for platform in $PLATFORMS; do
  echo "── $platform: held for this copy of the project until $(held_until "$platform")"\
" (device.sh release $platform gives it back)"
done
exit 0
