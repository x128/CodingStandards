#!/usr/bin/env bash
# Real Git worktrees and a synthetic response from the stack endpoint.
set -euo pipefail
export LIB_DIR="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
export WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/shared"
cd "$WORK/shared"
git init -q
mkdir .review
echo LANDING=merge >.review/land.conf
echo BASE_BRANCH=main >>.review/land.conf
printf ".review/current-task.json\n.review/runs/\n" >.gitignore
git config commit.gpgsign false
git config user.name Tester
git config user.email test@example.org
git add .review/land.conf .gitignore
git -c user.name=Tester -c user.email=test@example.org commit -qm base
for id in A B C; do
  git worktree add -q -b "task/$id" "../$id" HEAD
  echo "$id" >"../$id/$id"
  git -C "../$id" add "$id"
  printf '{"id":"%s","title":"test","scope":["%s"],"category":"feature","regression":"after-merge",
    "exit_criteria":["works"],"affects":["TC-%s","TC-common"]}\n' "$id" "$id" "$id" \
    >"../$id/.review/current-task.json"
done

git switch -qc task/trio
"$LIB_DIR/batch.sh" combine ../A ../B ../C
git commit -qm group
base=$(git rev-parse HEAD^)
first=$(git commit-tree "$(git -C ../A write-tree)" -p "$base" -m A)
middle=$(git -C ../B write-tree)
wrong=$(git commit-tree "$middle" -p "$first" -m wrong)
git worktree add -q -b task/prefix ../prefix "$base"
(cd ../prefix && "$LIB_DIR/batch.sh" combine ../A ../B)
second=$(git commit-tree "$(git -C ../prefix write-tree)" -p "$first" -m B)
last=$(git commit-tree HEAD^{tree} -p "$second" -m C)
bad=$(git commit-tree HEAD^{tree} -p "$wrong" -m C)
git remote add origin https://github.com/example/example.git
mkdir -p "$WORK/bin"
cat > "$WORK/bin/gh" <<'STUB'
#!/bin/bash
test "$*" = "api repos/example/example/stacks/1" || exit 1
cat "$WORK/stack"
STUB
chmod +x "$WORK/bin/gh"
export PATH="$WORK/bin:$PATH"
jq -n --arg base "$base" --arg a "$first" --arg b "$second" --arg c "$last" '
def part($ref;$sha): {$ref,$sha,repo:{id:1}};
def pr($from;$to): {state:"open",base:$from,head:$to};
{number:1,open:true,pull_requests:[
pr(part("main";$base);part("A";$a)),pr(part("A";$a);part("B";$b)),pr(part("B";$b);part("C";$c))]}' >"$WORK/expected"
for change in '.open=false' '.pull_requests[1].base.ref="main"' '.pull_requests[2].head.repo.id=2' 'del(.pull_requests[2])'; do
  jq "$change" "$WORK/expected" >"$WORK/stack"
  if "$LIB_DIR/batch.sh" verify-stack 1;then exit 1;fi
done
jq --arg b "$wrong" --arg c "$bad" '.pull_requests[1].head.sha=$b | .pull_requests[2].base.sha=$b | .pull_requests[2].head.sha=$c' "$WORK/expected" >"$WORK/stack"
if "$LIB_DIR/batch.sh" verify-stack 1; then exit 1;fi
cp "$WORK/expected" "$WORK/stack"
"$LIB_DIR/batch.sh" verify-stack 1
# Membership is outside the Git tree. The same bytes must not cover other tasks.
. "$LIB_DIR/common.sh"
task="$PWD/.review/current-task.json"
cp "$task" "$WORK/original"
jq -n --arg task "$task" --argjson shared "$(shared_selection "$task")" \
  '{task_file:$task,tree_fingerprint:"same",shared:$shared}' >"$WORK/meta.json"
refuse() { exit "$1"; }
run_reviewed_this_tree "$WORK" "$task" same
for edit in '.members[1].task.id="other"' 'del(.members)' '.affects=[]' '.base="moved"'; do
  jq "$edit" "$WORK/original" >"$task"
  if (run_reviewed_this_tree "$WORK" "$task" same); then exit 1;fi
done
cp "$WORK/original" "$task"
echo drift >>C
if "$LIB_DIR/batch.sh" verify-stack 1; then exit 1;fi
echo passed
