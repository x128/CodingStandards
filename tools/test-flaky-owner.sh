#!/usr/bin/env bash
# Exercise real observations and retry advice in a disposable project.
set -eo pipefail
lib="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
project="$(mktemp -d)"
trap 'rm -rf "$project"' EXIT
cd "$project"
git init -q
. "$lib/common.sh"
mkdir -p .review/runs/{failed,passed,latest} .review/decisions qa
history=.review/decisions/flaky.jsonl
printf '### T-001: Active\n### T-002: Repair\n### T-003: Old\n**Status** Done\n' >TASK_TRACKER.md
result() {
  jq -n --arg status "$3" --argjson time "$2" --arg work "$4" --arg platform "$5" '
    {task:"T-001", fingerprint:$work, time:$time, status:$status,
     results:{($platform):{failed:[],passed:[]}}}
    | .results[$platform][if $status=="red" then "failed" else "passed" end]=["pkg.Suite.open"]' \
    >".review/runs/$1/e2e.json"
}
result failed 1 red before ios
result passed 2 pass before ios
result latest 3 red now ios
flaky_noted .review/runs/passed "" "$history" >observed
jq -e '.owners==[] and .task==null and .times==1' observed >/dev/null
cp "$history" original
expect() {
  local code=0
  red_beside_list .review/runs/latest "$history" >message || code=$?
  if [ "$code" != "$1" ] || { [ -n "$2" ] && ! grep -Fq "$2" message; }; then
    cat message >&2
    echo "failed: $3" >&2
    exit 1
  fi
  echo "ok    $3"
}
link() {
  printf '%s\n' "- **TC-555 Open.** Check — e2e: \`$1\` — task: $2" >qa/test-cases.md
}
expect 1 'no verified open task' unassigned
link Suite.open T-002
expect 0 'open: T-002' linked
flaky_noted .review/runs/passed T-001 linked.jsonl >reported
jq -e '.owners==["T-002"] and .task=="T-001"' reported >/dev/null
jq -e 'has("owners") | not' linked.jsonl >/dev/null
mv TASK_TRACKER.md tracker
expect 1 'no verified open task' tracker-unavailable
mv tracker TASK_TRACKER.md
jq '.reasons=["ios: failed: pkg.Suite.openOther"]' .review/runs/latest/e2e.json >other
cp other .review/runs/latest/e2e.json
expect 1 'open: T-002' unrelated-failure
result latest 3 red now ios
jq '.reasons=["ios: failed: pkg.Suite.open","ios: .review/e2e.sh exited 7"]' .review/runs/latest/e2e.json >other
cp other .review/runs/latest/e2e.json
expect 0 'open: T-002' reported-exit
result latest 3 red now ios
cp TASK_TRACKER.md before
awk '{print} /^### T-002:/{print "**Status** Done"}' before >TASK_TRACKER.md
expect 1 'no verified open task' task-closed-while-link-remains
cp before TASK_TRACKER.md
expect 0 'open: T-002' reopened
printf '%s\n' '- **TC-555 Open.** Check — e2e: `Suite.open`' '  - Previous — task: T-002' >qa/test-cases.md
expect 1 'no verified open task' historical-task-link
cmp original "$history"
link Suite.open T-003
expect 1 'no verified open task' closed
link Suite.open T-999
expect 1 'no verified open task' missing
link New.open T-002
echo '  - Previous e2e: `Suite.open`' >>qa/test-cases.md
expect 1 'no verified open task' history
link Suite.open T-002
echo '- **TC-556 Other.** Check — e2e: `pkg.Suite.open` — task: T-003' >>qa/test-cases.md
expect 1 'no verified open task' specific
link Suite.open T-002
result latest 3 red now android
expect 1 '' platform
cmp original "$history"
mkdir -p "$(shared_records)"
echo '{"extent":"whole","seconds":60,"missed":["pkg.Suite.open"]}' >"$(shared_records)/area.jsonl"
"$lib/times.sh" >times
grep -F 'outside the area: pkg.Suite.open' times
mkdir -p .review/runs/failed/area
echo 'Other.test' >.review/runs/failed/area/tests.ios
jq '.extent={extent:"whole"}' .review/runs/failed/e2e.json >record
cp record .review/runs/failed/e2e.json
: >"$(shared_records)/area.jsonl"
area_noted .review/runs/failed T-001 60 '[]' '[]'
"$lib/times.sh" >times
grep -F 'outside the area: nothing' times
grep -F 'tracked intermittent failures: ios: pkg.Suite.open (T-002)' times
jq '.results.android=.results.ios' record >.review/runs/failed/e2e.json
area_noted .review/runs/failed T-001 60 '[]' '[]'
"$lib/times.sh" >times
grep -F 'outside the area: pkg.Suite.open' times
grep -F 'tracked intermittent failures: ios: pkg.Suite.open (T-002)' times
link Suite.open T-003
"$lib/times.sh" >times
grep -F 'outside the area: pkg.Suite.open' times
if grep -Fq 'tracked intermittent' times; then exit 1; fi
