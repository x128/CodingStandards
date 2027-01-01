#!/usr/bin/env bash
# A fresh clone has the squash, but no local QA records or review receipts.
set -eo pipefail
LIB_DIR="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
. "$LIB_DIR/common.sh"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"
git init -q source
cd source
mkdir -p .review/runs/merge-checks
key=$(printf 'https://example.test/pull/1\n%040d\n' 1 | sha256_stdin)
file=".review/runs/merge-checks/$key.json"
echo '{"url":"https://example.test/pull/1","task":"T-001","number":"1","base":"main",
 "head":"0000000000000000000000000000000000000001",
 "items":[{"id":"D1","task":"T-002","check":"scan card","when":"reader attached",
 "reason":"offline","from":"scan"},{"id":"QA","check":"unpublished QA log"}]}' >"$file"
digest=$(sha256_stdin <"$file")
trailers="$(merge_check_trailers "$file" "$key" "$digest")"
[[ "$trailers" != *"unpublished QA log"* ]]
echo '### T-002: check the scan' >TASK_TRACKER.md
git add TASK_TRACKER.md
git -c user.name=Tester -c user.email=test@example.invalid commit -q -m 'merge' -m "Task-Id: T-001
$trailers"
recover_merge_checks
list=.review/runs/after-merge-T-001/owed.json
jq -e '.items | length == 2' "$list"
cd ..
git clone -q --no-local source fresh
cd fresh
recover_merge_checks
jq -e '.items | length == 1 and .[0].task=="T-002" and .[0].check=="scan card"' "$list"
echo '[{"id":"D1","verdict":"pass","evidence":"scanned"}]' >"${list%/*}/results.json"
recover_merge_checks
test -z "$(after_merge_unsettled)"
cd ..
git clone -q --no-local source finished
cd finished
echo '**Status**: Done' >>TASK_TRACKER.md
recover_merge_checks
test ! -e "$list"
cd ../source
git -c user.name=Tester -c user.email=test@example.invalid commit -q --allow-empty -m 'wrong head' -m "Task-Id: T-001
${trailers/0000000000000000000000000000000000000001/0000000000000000000000000000000000000002}"
cd ..
git clone -q --no-local source mismatch
cd mismatch
if recover_merge_checks; then exit 1; fi
test ! -e "$list"
