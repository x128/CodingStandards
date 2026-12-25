#!/usr/bin/env bash
#
# device.sh — targeted simulator leases share iOS. Untargeted drivers need the whole platform.
#   device.sh take ios --simulator <device-type-id> <runtime-id> [--minutes <n>]
#       prints the leased UDID. Repeat to extend. Release shuts it down for reuse across worktrees.
#   device.sh take <platform>... [--minutes <n>]
#       waits, up to E2E_WAIT seconds, while another holds a platform, then holds each for
#       this copy for <n> minutes (30). Taken again, the hold is made longer. Several
#       platforms are taken in one order, android before ios; a take that cannot hold
#       them all gives back again those it took.
#   device.sh booted <platform> android <serial> | ios <udid>
#       records that a check of this copy booted that device: who boots one says so.
#   device.sh off ios <udid>     same as off ios ios <udid>
#   device.sh off <platform> [android <serial> | ios <udid>]
#       switches off now the devices this copy recorded as booted, or the one named among
#       them (adb -s <serial> emu kill, xcrun simctl shutdown <udid>), only while a check of
#       this copy holds the platform. A device this copy did not record is left as it is.
#   device.sh created ios <udid>
#       records that a check of this copy created that simulator.
#   device.sh delete ios
#       deletes the simulators this copy recorded as created (xcrun simctl delete <udid>),
#       only while a check of this copy holds the platform; never one found by a name.
#   device.sh release <platform>...
#       cancels pending targeted iOS takes here before returning their lease. Otherwise
#       gives the platform back where a check of this copy holds it, and leaves every take
#       that waits alone: the next tester gets the platform. Where this copy does not hold it
#       and a take of this copy still waits for it, ends that take: the process the take
#       recorded, never one found by a name.
#   device.sh status
#       one line for each platform that is held: who, of which copy, since when, until when.
# With E2E_LOCK=off in .review/land.conf each copy has devices of its own: nothing is
# held, and off asks no hold.
#
# Exit codes:
#   0  done
#   75 take: a platform is still held by another after E2E_WAIT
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
  echo "usage: device.sh take <platform>... [--minutes <n>] | booted <platform> android <serial>"\
" | booted <platform> ios <udid> | off ios <udid> | off <platform> [android <serial> | ios <udid>]"\
" | created ios <udid> | delete ios | release <platform>... | status" >&2
  exit 1
}

COMMAND="${1:-}"
[ $# -eq 0 ] || shift
case "$COMMAND" in
  take|booted|off|created|delete|release|status|check-attach) ;;
  *) usage ;;
esac

PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
  echo "device.sh: $(pwd) is not inside a git repository, so no copy of a project holds here" >&2
  exit 1
}
cd "$PROJECT_ROOT" || exit 1
CONF=".review/land.conf"
E2E_LOCK="$(hold_lock_setting "$CONF")" || exit 1
HOLD_PLACE="$(device_lock_dir "$CONF")"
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

# Gives <platform> back when a check of this copy holds it; 1 when another holds it.
give_back() {
  local lock holder
  lock="$(lock_of "$1")"
  [ -d "$lock" ] || { echo "── $1: was not held"; return 0; }
  holder="$(hold_holder "$lock")"
  if hold_is_this_copys_check "$holder"; then
    rm -rf "$lock" && echo "── $1: given back"
    return
  fi
  echo "$1 is held by $(hold_named "$holder"), not by a check of this copy: nothing is given"\
" back" >&2
  return 1
}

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
  jq -r '.devices[]? | strings' "$record"
}
# booted_set <platform> <jq filter of .devices, with $id> <id> [created]: changes the record
# of the devices booted, or of the simulators created.
booted_set() {
  local record devices
  record="$(record_of "$1" "${4:-booted}")"
  devices="$(booted_here "$1" "${4:-booted}" | jq -Rn --arg id "$3" "[inputs] | $2 | unique")" || return 1
  if [ "$devices" = "[]" ]; then
    rm -f "$record"
    return
  fi
  mkdir -p "$HOLD_PLACE" 2>/dev/null
  local owner
  owner="$(hold_holder "$(lock_of "$1")")"
  jq -n --arg root "$(pwd)" --argjson devices "$devices" --argjson lease "${owner:-null}" \
    '{root: $root, devices: $devices, lease: ($lease | {pid,pid_started,since})}' \
    >"$record.$$" 2>/dev/null && mv "$record.$$" "$record" || { rm -f "$record.$$"; return 1; }
}

# Ends each take of this copy that still waits for <platform>: the process the take recorded,
# while it is still that process. 1, none waited.
end_waiting_takes() {
  local record pid started ended=1 tenths
  for record in "$(record_of "$1" waiting)".*; do
    [ -f "$record" ] || continue
    is_this_copys "$record" || continue
    if [ "${2:-}" = targeted ]; then
      jq -e '.simulator == true' "$record" >/dev/null || continue
    fi
    pid="$(jq -r '.pid // "" | tostring' "$record" 2>/dev/null)"
    case "$pid" in ''|*[!0-9]*) rm -f "$record"; continue ;; esac
    [ "$pid" -gt 1 ] && [ "$pid" != "$$" ] && [ "${record##*.}" = "$pid" ] || continue
    started="$(process_started "$pid")"
    if [ -n "$started" ] && [ "$started" = "$(jq -r '.pid_started // ""' "$record")" ] \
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

# Claude's interactive attachment can park an unattended session on a consent dialog.
# An existing lease only selects the device. It never grants screen access.
if [ "$COMMAND" = check-attach ]; then
  input="$(cat)"
  jq -e '.tool_input.action == "attach"' <<<"$input" >/dev/null || exit 0
  id="$(jq -r '.tool_input.device // ""' <<<"$input")"
  if [ -f "$HOLD_PLACE/simulators.json" ] &&
     jq -e '.kind=="simulators"' "$(lock_of ios)/holder" >/dev/null 2>&1 &&
     jq -e --arg key "$id" --arg owner "$(pwd -P)" \
       '.[$key] | .owner == $owner and (.run | not) and .until > now and (.error | not)' \
       "$HOLD_PLACE/simulators.json" >/dev/null; then
    exit 0
  fi
  if held_here ios && booted_here ios | grep -Fxq -- "$id"; then exit 0; fi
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
  ios_ticket "$WAITING" true || exit 1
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

# Check old records too. simctl accepts group selectors in the same position as a UDID.
ios_udid() {
  [[ "$1" =~ ^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$ ]]
}
ios_state() {
  ios_udid "$1" && python3 "$LIB_DIR/device_time.py" "$1" xcrun simctl list devices -j | jq -er --arg id "$1" '.devices[][] | select(.udid==$id) | .state'
}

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
    echo "$line"
    any=yes
  done
  [ -n "$any" ] || echo "no platform is held (at $HOLD_PLACE)"
  exit 0
fi

ios_off_refused() {
  turn loop "leave the simulator alone. Check device.sh status and request another slot with"\
" device.sh take ios --simulator <device-type-id> <runtime-id>. Never claim a boot by another copy"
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

if [ "$COMMAND" = created ]; then
  [ $# -eq 2 ] && [ "$1" = ios ] || usage
  platforms_named ios
  ios_state "$2" >/dev/null || { echo "unknown simulator: $2" >&2; exit 1; }
  booted_set ios '. + [$id]' "$2" created \
    || halt 1 "ios: $2 cannot be recorded at $(record_of ios created)" loop \
      "go on: device.sh delete ios will not delete it, and it is left as it is"
  echo "── ios: $2 is recorded as created by this copy (device.sh delete ios deletes it)"
  exit 0
fi

if [ "$COMMAND" = delete ]; then
  [ $# -eq 1 ] && [ "$1" = ios ] || usage
  platforms_named ios
  held_for ios deleted
  ids="$(booted_here ios created)"
  [ -n "$ids" ] || { echo "── ios: this copy recorded no simulator as created: nothing is"\
" deleted"; exit 0; }
  command -v xcrun >/dev/null 2>&1 || {
    echo "xcrun is not on PATH: ${ids//$'\n'/, } is not deleted" >&2
    exit 1
  }
  left=""
  while IFS= read -r id; do
    if ios_state "$id" >/dev/null && python3 "$LIB_DIR/device_time.py" "$id" xcrun simctl delete "$id" </dev/null; then
      booted_set ios '. - [$id]' "$id" created
      booted_set ios '. - [$id]' "$id"
      echo "── ios: deleted $id"
    else
      echo "ios: $id was not deleted" >&2
      left=yes
    fi
  done <<<"$ids"
  [ -z "$left" ] || exit 1
  exit 0
fi

if [ "$COMMAND" = booted ]; then
  [ $# -eq 3 ] || usage
  platform="$1" device="$2" id="$3"
  platforms_named "$platform"
  [ "$device" = "$platform" ] || usage
  if [ "$device" = ios ]; then ios_state "$id" >/dev/null || exit 1; fi
  booted_set "$platform" '. + [$id]' "$id" \
    || halt 1 "$platform: $id cannot be recorded at $(record_of "$platform" booted)" loop \
      "go on: device.sh off $platform will not switch it off, and it is left as it is"
  if held_here "$platform"; then
    nohup python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" exclusive "$platform" \
      "$(record_of "$platform" booted)" watch </dev/null >/dev/null 2>&1 &
  fi
  echo "── $platform: $id is recorded as booted by this copy (device.sh off $platform switches"\
" it off)"
  exit 0
fi

if [ "$COMMAND" = off ]; then
  if [ $# -eq 2 ] && [ "$1" = ios ]; then set -- ios ios "$2"; fi
  [ $# -eq 3 ] || [ $# -eq 1 ] || usage
  platform="$1" device="${2:-$1}" id="${3:-}"
  platforms_named "$platform"
  if [ "$platform" = ios ] && [ $# -eq 3 ] && [ "$2" != ios ]; then
    echo "use device.sh off ios <udid> for one iOS simulator" >&2
    ios_off_refused
  fi
  [ "$device" = "$platform" ] || {
    echo "device.sh off $platform switches off a device of $platform: $platform <id>, not"\
" '$device'" >&2
    exit 1
  }
  if [ "$platform" = ios ] && [ $# -eq 3 ] && ! ios_udid "$id"; then
    echo "device.sh off ios <udid> needs one simulator UDID" >&2
    ios_off_refused
  fi
  if [ $# -eq 3 ] && [ -z "$id" ]; then usage; fi
  held_for "$platform" "switched off"
  ids="$(booted_here "$platform")"
  if [ -z "$id" ]; then
    [ -n "$ids" ] || { echo "── $platform: this copy recorded no device as booted: nothing is"\
" switched off"; exit 0; }
  elif printf '%s\n' "$ids" | awk -v id="$id" '$0 == id { found = 1 } END { exit !found }'; then
    ids="$id"
  else
    if [ "$platform" = ios ]; then
      echo "ios: $id is not a device this copy recorded as booted. Nothing was switched off." >&2
      ios_off_refused
    fi
    halt 1 "$platform: $id is not a device this copy recorded as booted (device.sh booted): it"\
" is not switched off" loop "go on: it is not this run's device and is left as it is — whoever"\
" booted it switches it off"
  fi
  case "$device" in
    android) tool=adb ;;
    ios)     tool=xcrun ;;
  esac
  command -v "$tool" >/dev/null 2>&1 || {
    echo "$tool is not on PATH: ${ids//$'\n'/, } is not switched off" >&2
    exit 1
  }
  left=""
  while IFS= read -r id; do
    case "$device" in
      android) python3 "$LIB_DIR/device_time.py" "$id" adb -s "$id" emu kill </dev/null ;;
      ios)     state="$(ios_state "$id")" && {
                 [ "$state" = Shutdown ] || python3 "$LIB_DIR/device_time.py" "$id" xcrun simctl shutdown "$id" </dev/null
               } ;;
    esac
    code=$?
    if [ "$code" -eq 0 ]; then
      booted_set "$platform" '. - [$id]' "$id"
      echo "── $platform: switched off $id"
    else
      echo "$platform: $id was not switched off: $tool exited $code" >&2
      left=yes
    fi
  done <<<"$ids"
  [ -z "$left" ] || exit 1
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

# Revoke a waiting take before synchronizing with any acquisition already in flight.
returned_ios=no
if [ "$COMMAND" = release ] && [[ " $PLATFORMS " = *" ios "* ]]; then
  if end_waiting_takes ios targeted; then returned_ios=yes; fi
  if [ "$returned_ios" = yes ] || [ -f "$HOLD_PLACE/simulators.json" ]; then
    simulators release
    case $? in 0) returned_ios=yes ;; 3) ;; *) exit 1 ;; esac
  fi
fi
if [ "$E2E_LOCK" = off ]; then
  if [ "$COMMAND" = release ]; then
    for platform in $PLATFORMS; do
      if [ -n "$(booted_here "$platform")" ]; then
        "$LIB_DIR/device.sh" off "$platform" || exit 1
      fi
    done
  fi
  echo "── E2E_LOCK=off in $CONF: each copy has devices of its own, and nothing is held"
  exit 0
fi

if [ "$COMMAND" = release ]; then
  refused=""
  for platform in $PLATFORMS; do
    if [ "$platform" = ios ] && [ "$returned_ios" = yes ] &&
       ! hold_is_this_copys_check "$(hold_holder "$(lock_of ios)")"; then continue; fi
    if hold_is_this_copys_check "$(hold_holder "$(lock_of "$platform")")" &&
       [ -n "$(booted_here "$platform")" ]; then
      simulators exclusive "$platform" "$(record_of "$platform" booted)" now ||
        { refused=yes; continue; }
    fi
    if ! hold_is_this_copys_check "$(hold_holder "$(lock_of "$platform")")" && \
       end_waiting_takes "$platform"; then
      continue
    fi
    give_back "$platform" || refused=yes
  done
  [ -z "$refused" ] || {
    turn loop "go on: this copy holds it no more — its hold ran out, or a run of this copy"\
" took it over"
    exit 1
  }
  exit 0
fi

E2E_WAIT="$(hold_seconds "$CONF" E2E_WAIT 1800)" || exit 1
taken=""
# While it waits, a take records its process, so that a release of this copy can end it; ended,
# it gives back again what it took.
WAITING=""
PID_STARTED="$(process_started "$$")"
end_take() {
  local given
  [ -z "$WAITING" ] || rm -f "$WAITING"
  for given in $taken; do give_back "$given" >/dev/null; done
  echo "── a release of this copy ended this take: nothing is held by it" >&2
  turn loop "go on: take the platform again when a check needs it"
  exit 143
}
trap end_take TERM
for platform in $PLATFORMS; do
  held_before=no
  hold_is_this_copys_check "$(hold_holder "$(lock_of "$platform")")" && held_before=yes
  WAITING="$(record_of "$platform" waiting "$$")"
  if [ "$platform" = ios ]; then
    ios_ticket "$WAITING" false || { for given in $taken; do give_back "$given"; done; exit 1; }
  else
    ! mkdir -p "$HOLD_PLACE" 2>/dev/null || \
      jq -n --argjson pid "$$" --arg started "$PID_STARTED" --arg root "$(pwd)" \
        '{pid: $pid, pid_started: $started, root: $root}' >"$WAITING"
  fi
  hold_take "$platform" "$WHO" agent $((MINUTES * 60)) "$E2E_WAIT"
  code=$?
  rm -f "$WAITING" 2>/dev/null
  if [ "$code" -ne 0 ]; then
    echo "$HOLD_SAID" >&2
    for given in $taken; do
      give_back "$given" >/dev/null && echo "── $given: given back again, since $platform is not held" >&2
    done
    if [ "$code" -eq 75 ]; then
      turn loop "take it again later: device.sh status says who holds it"
    else
      turn user:only-theirs "let the runs meet somewhere they can write: DEVICE_LOCK_DIR in "\
"$CONF, the same folder in every copy of the project, or E2E_LOCK=off where each copy has "\
"devices of its own — an edit of that file is theirs"
    fi
    exit "$code"
  fi
  [ "$held_before" = yes ] || taken="$taken $platform"
  echo "── $platform: held for this copy of the project until $(held_until "$platform")"\
" (device.sh release $platform gives it back)"
done
exit 0
