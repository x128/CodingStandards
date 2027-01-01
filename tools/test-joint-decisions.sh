#!/usr/bin/env bash
# Run in the disposable project after whole-way's failed end-to-end run.
set -euo pipefail
LIB_DIR="$1"
WORK="$2"
last_run="$3"
# Route each failure without making a joint result a merge authorization.
(
  source "$LIB_DIR/common.sh"
  wanted='["loop/transfer-ios"]'
  for time in 01 02 03 ""; do
    seen="$(jq -nc --arg at "$time" '[{name:"loop/transfer-ios",bucket:"pass",completedAt:"02"},
      {name:"loop/e2e-ios",bucket:"fail",completedAt:$at}]')"
    reason="$(pending_loop_status "$wanted" "$seen")"
    if [ "$time" = 01 ]; then [ -z "$reason" ]; else [ -n "$reason" ]; fi || exit 1
  done
dir="$WORK/joint"
mkdir "$dir" || exit 1
cat >"$dir/report" <<'JSON'
{"tasks":{"A":{"checked":true,"head":"a","tested":"a"},"B":{"checked":true,"head":"b","tested":"b","links":["D"]},"C":{"checked":true,"head":"c","tested":"c"},"X":{"checked":true,"head":"x","tested":"x","depends":["A"]}},
"failures":[{"task":"A","head":"a","test":"one","critical":true,"reason":"supplied"},
{"task":"B","head":"b","test":"two","critical":false,"reason":"supplied","fix":"correct badge","followup":"D"},
{"task":"B","head":"b","test":"three","critical":false,"reason":"supplied","fix":"correct title","followup":"D"}],
"followups":{"D":{"open":true,"acceptance":["two","three"]}}}
JSON
decide() {
 jq '.tasks[].rechecked=["one","two","three"]' "$dir/report" >"$dir/fresh"
 jq "$1" "$dir/fresh" >"$dir/input"
 bash "$LIB_DIR/batch.sh" decide "$dir/input" >"$dir/output"
 jq -e --slurpfile src "$dir/input" --arg want "$2" '.failures==$src[0].failures and ([.decisions[].action]|join(" "))==$want' "$dir/output" >/dev/null || {
   echo "Wrong joint decision for $1, expected $2" >&2
   exit 1
 }
 echo "PASS $1 -> $2"
}
decide . 'repair review review hold'
decide '.failures[0]={test:"one",candidates:["A","omitted"]}' 'hold review review hold'
decide '.failures[0]={test:"one",candidates:["unknown"]}' 'hold hold hold hold'
decide '.failures[0]={test:"one",candidates:["A","B"]}' 'hold hold review hold'
decide '.tasks.B.rechecked=[]' 'repair review review hold'
decide '.failures[0]={test:"one",candidates:["A","B"]}' 'hold hold review hold'
decide '.tasks.B.rechecked=[] | .tasks.A.head="new" | .tasks.A.tested="new" | .failures[0].head="new"' 'repair hold review hold'
decide '.tasks.B.rechecked=[] | .tasks.A.head="new" | .tasks.A.tested="new" | .failures[0].head="new"' 'repair hold review hold'
decide '.tasks.B.checked=false' 'repair hold review hold'
decide '.failures[0].critical=null' 'hold review review hold'
decide '.tasks.C.depends="BB"' 'repair review hold hold'
decide . 'repair review hold hold'
decide '.tasks.C.depends=[]' 'repair review review hold'
decide '.tasks.B.links="DD"' 'repair hold review hold'
decide '.followups.D.acceptance="twothree"' 'repair hold review hold'
decide '.tasks.A.rechecked="one-more" | .failures=[]' 'hold review review hold'
decide '.followups.D.open=false' 'repair hold review hold'
decide '.followups.D.acceptance=["two"]' 'repair hold review hold'
decide '.tasks.B.links=[]' 'repair hold review hold'
decide '.tasks.C.tested="old"' 'repair review hold hold'
decide '.tasks.A.rechecked=[] | .failures=[]' 'hold review review hold'
decide '.failures=[]' 'review review review review'
decide 'del(.failures[0].reason)' 'hold review review hold'
decide '.failures=[] | .tasks.A.depends=["X"]' 'hold review review hold'
decide '.failures=[] | .tasks.A.depends=[]' 'review review review review'
decide '.tasks={A:.tasks.A} | .failures=[.failures[0]]' 'repair'
joint_result X | jq -e '.action=="hold"'
joint_result C | jq -e '.action=="review"'
decide '.tasks={A:.tasks.A} | .failures=[] | .tasks.A.head="new" | .tasks.A.tested="new"' 'review'
joint_result X | jq -e '.action=="hold"'
)
# Exercise the transfer decision on a real failed test record without altering the project.
(
  record="$(cd "$last_run" && pwd)"
  mkdir -p "$WORK/transfer/.review" && cd "$WORK/transfer" || exit 1
  source "$LIB_DIR/common.sh"
  cp "$record/meta.json" "$record/e2e.json" .
  echo LANDING=merge >.review/land.conf
  printf '%s\n' '### T-903: repair' '- **Status**: open' \
    '- Acceptance: app A.closes' >TASK_TRACKER.md
  jq '[{task, fingerprint, platform:"app", test:"A.closes", critical:false,
        reason:"supplied assessment", fix:"correct the label", followup:"T-903"}]' \
    e2e.json >e2e-transfers.json
  link="- Follow-up: T-903 app A.closes"
  e2e_transfers . "$link" | grep -F T-903 || exit 1
  if e2e_transfers . ""; then exit 2; fi
  for change in '.chosen=true' '.task="T-904"' '.results.app.failed+=["other"]'; do
    jq "$change" "$record/e2e.json" >e2e.json
    if e2e_transfers . "$link"; then exit 3; fi
  done
  cp "$record/e2e.json" .
  for change in '.critical=true' '.critical=null' '.fix=""' '.followup="T-999"'; do
    jq ".[0] |= ($change)" e2e-transfers.json >changed && mv changed e2e-transfers.json
    if e2e_transfers . "$link"; then exit 4; fi
    jq ".[0] |= (.critical=false | .fix=\"correct the label\")" e2e-transfers.json >changed
    mv changed e2e-transfers.json
  done
)
