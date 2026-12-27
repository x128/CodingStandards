#!/usr/bin/env bash
# A published stack has cumulative trees. Later tasks may edit earlier files.
set -euo pipefail
lib=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
git init -q
git config user.name Tester
git config user.email test@example.org
git config commit.gpgsign false
mkdir .review
echo '.review/current-task.json' >.gitignore
echo 'LANDING=pr' >.review/land.conf
echo first >common
git add . && git commit -qm base
base=$(git rev-parse HEAD)
parent=$base
prev=''
for id in A B C; do
  git worktree add -q -b "task/$id" "$id" "$parent"
  echo "$id" >"$id/common"
  jq -n --arg id "$id" --arg prev "$prev" '
    {id:$id,title:$id,scope:["common"],category:"feature",regression:"after-merge",
     exit_criteria:["works"],affects:[("case-"+$id)]}
    + (if $prev=="" then {} else {stack_after:$prev} end)' >"$id/.review/current-task.json"
  git -C "$id" commit -qam "$id" -m "Task-Id: $id"
  parent=$(git -C "$id" rev-parse HEAD)
  prev=$id
done
git worktree add -q -b task/all all "$base"
git worktree add -q -b task/prefix prefix "$base"
git worktree add -q -b task/wrong wrong "$base"
(cd all && "$lib/batch.sh" combine ../A ../B ../C)
test "$(git -C all write-tree)" = "$(git -C C rev-parse HEAD^{tree})"
(cd prefix && "$lib/batch.sh" without ../all C)
test "$(git -C prefix write-tree)" = "$(git -C B rev-parse HEAD^{tree})"
if (cd wrong && "$lib/batch.sh" combine ../A ../C ../B); then exit 1;fi
if (cd wrong && "$lib/batch.sh" without ../all B); then exit 1;fi
test ! -e wrong/.review/current-task.json
test -z "$(git -C wrong status --porcelain)"
echo 'Published stack and ready prefix match their actual trees. Dependency gaps refused.'
