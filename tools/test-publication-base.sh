#!/usr/bin/env bash
# Real task trailers and history. No network or publication.
set -euo pipefail
LIB_DIR=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
. "$LIB_DIR/common.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
git init -q
git config user.name Tester
git config user.email test@example.org
git remote add origin https://github.com/example/example.git
git commit -q --allow-empty -m first -m 'Task-Id: A'
first=$(git rev-parse HEAD)
other=$(git commit-tree HEAD^{tree} -p HEAD -m unrelated -m 'Task-Id: A')
git switch -qc task/B
git commit -q --allow-empty -m next -m 'Task-Id: B'
mkdir .review
task=.review/current-task.json
REMOTE=origin
gh() {
  test "$*" = "pr list --repo example/example --head task/A --state open --json headRefName,headRefOid,isCrossRepository" || return 1
  echo "$reply"
}
echo '{"id":"B"}' >"$task"
test "$(publication_base "$task" main origin)" = main
echo '{"id":"B","stack_after":"A"}' >"$task"
good=$(jq -cn --arg sha "$first" '[{headRefName:"task/A",headRefOid:$sha,isCrossRepository:false}]')
reply=$good
test "$(publication_base "$task" main origin)" = task/A
test "$(stack_target B main)" = task/A
for reply in '[]' "$(jq '. + .' <<<"$good")" "$(jq '.[0].isCrossRepository=true' <<<"$good")" \
    "$(jq --arg sha "$other" '.[0].headRefOid=$sha' <<<"$good")" \
    "$(jq --arg sha "$(git rev-parse HEAD)" '.[0].headRefOid=$sha' <<<"$good")"; do
  if publication_base "$task" main origin; then exit 1; fi
done
reply=$good
for prior in B 'A/B' '' 'A..B';do
  jq -n --arg id "$prior" '{id:"B",stack_after:$id}' >"$task"
  if publication_base "$task" main origin;then exit 1;fi
done
echo "Only a published predecessor present in this history selects a different PR target."
