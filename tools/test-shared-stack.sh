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
# Repeat with --pr to exercise the temporary build in a project requiring PRs.
case ${1:-} in
  --pr) echo LANDING=pr ;;
  --push|--missing) echo LANDING=push ;;
  "") echo LANDING=off ;;
  *) exit 2 ;;
esac >.review/land.conf
# The fixture writes only a tiny XML report and uses no SDK or device.
echo MIN_FREE_GB=1 >>.review/land.conf
if [ "${1:-}" = --missing ]; then echo E2E_PATHS=A >>.review/land.conf; fi
export DEVICE_LOCK_DIR="$WORK/locks"
cat >.review/gates.sh <<'GATES'
#!/bin/bash
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
GATES
cat >.review/e2e.sh <<'DRIVER'
#!/bin/bash
# E2E_TESTS cannot: this fixture runs a single fixed suite.
echo '<testsuite><testcase classname="A" name="opens"/><testcase classname="B" name="opens"/><testcase classname="C" name="opens"/></testsuite>' >"$2/test.xml"
DRIVER
chmod +x .review/{gates,e2e}.sh
echo BASE_BRANCH=main >>.review/land.conf
printf ".review/current-task.json\n.review/runs/\n" >.gitignore
git config commit.gpgsign false
git config user.name Tester
git config user.email test@example.org
if [ "${1:-}" = --push ]; then
  git init -q --bare ../offline.git
  git remote add origin "$WORK/offline.git"
  cp "$LIB_DIR/../project/review-policy.md" .review/
fi
git add .review .gitignore
git -c user.name=Tester -c user.email=test@example.org commit -qm base
for id in A B C; do
  git worktree add -q -b "task/$id" "../$id" HEAD
  echo "$id" >"../$id/$id"
  git -C "../$id" add "$id"
  printf '{"id":"%s","title":"test","scope":["%s"],"category":"feature","regression":"after-merge",
    "exit_criteria":[{"text":"opens","verified_by":"test: opens in the combined report"}],"affects":["TC-%s","TC-common"]}\n' "$id" "$id" "$id" \
    >"../$id/.review/current-task.json"
done

git switch -qc task/trio
"$LIB_DIR/batch.sh" combine ../A ../B ../C
git commit -qm group
base=$(git rev-parse HEAD^)
if [ "${1:-}" = --missing ]; then
  "$LIB_DIR/autotests.sh" --base "$base" --task-file .review/current-task.json
  if "$LIB_DIR/batch.sh" verify-stack local --member ../B >"$WORK/log" 2>&1; then exit 1; fi
  grep -F 'Missing device coverage' "$WORK/log"
  exit 0
fi
if [ "${1:-}" = --push ]; then
  "$LIB_DIR/autotests.sh" --base "$base" --task-file .review/current-task.json
  (cd ../B && "$LIB_DIR/autotests.sh" --base "$base" --task-file .review/current-task.json \
    --shared-stack local ../shared)
  jq -e '.status == "shared" and .shared_build.stack == "local"' ../B/.review/runs/*/e2e.json
  git -C ../A commit -qm A
  "$LIB_DIR/batch.sh" verify-stack local --member ../B >/dev/null
  git push -q origin "$base:refs/heads/main"
  (
    cd ../B
    printf '{"findings":[]}' >"$WORK/reviewer.json"
    printf '{"verdicts":[]}' >"$WORK/maintainer.json"
    REVIEWER_CMD="cat $WORK/reviewer.json #" MAINTAINER_CMD="cat $WORK/maintainer.json #" \
      "$LIB_DIR/review.sh" --task-file .review/current-task.json
    run=$(dirname "$(grep -l '"shared"' .review/runs/*/e2e.json | tail -1)")
    hook=../offline.git/hooks/pre-receive
    printf '#!/bin/sh\nexit 1\n' >"$hook"
    chmod +x "$hook"
    if "$LIB_DIR/land.sh" --task-file .review/current-task.json --run "$run"; then exit 1; fi
    test "$(git rev-parse HEAD^)" = "$base"
    mv "$hook" "$WORK/rejected"
    echo changed >../C/C
    git -C ../C add C
    if "$LIB_DIR/publish.sh" --task-file .review/current-task.json; then exit 1; fi
    if git --git-dir=../offline.git show-ref --verify --quiet refs/heads/task/B; then exit 1; fi
    echo C >../C/C
    git -C ../C add C
    "$LIB_DIR/publish.sh" --task-file .review/current-task.json
    test "$(git rev-parse HEAD)" = "$(git --git-dir=../offline.git rev-parse refs/heads/task/B)"
  )
  # A merge on top of the reviewed task has no device trailer of its own.
  (
    cd ../B
    task=$(git rev-parse HEAD)
    other=$(git commit-tree "$base^{tree}" -p "$base" -m independent)
    merged=$(git commit-tree HEAD^{tree} -p "$task" -p "$other" -m merge)
    git update-ref refs/heads/task/B "$merged" "$task"
    if "$LIB_DIR/publish.sh" --task-file .review/current-task.json >"$WORK/merged" 2>&1; then exit 1; fi
    cat "$WORK/merged"; grep -F "commit changed after shared review" "$WORK/merged"
    test "$task" = "$(git --git-dir=../offline.git rev-parse refs/heads/task/B)"
    git update-ref refs/heads/task/B "$task" "$merged"
  )
  echo changed >../C/C
  git -C ../C add C
  if "$LIB_DIR/batch.sh" verify-stack local --member ../B; then exit 1; fi
  echo 'A changed sibling invalidates the combined proof'
  exit 0
fi
first=$(git commit-tree "$(git -C ../A write-tree)" -p "$base" -m A)
middle=$(git -C ../B write-tree)
wrong=$(git commit-tree "$middle" -p "$first" -m wrong)
git worktree add -q -b task/prefix ../prefix "$base"
(cd ../prefix && "$LIB_DIR/batch.sh" combine ../A ../B)
second=$(git commit-tree "$(git -C ../prefix write-tree)" -p "$first" -m B)
last=$(git commit-tree HEAD^{tree} -p "$second" -m C)
bad=$(git commit-tree HEAD^{tree} -p "$wrong" -m C)
if [ "${1:-}" = --pr ]; then
  # The exception for the temporary group must never apply to a single task.
  if (cd ../A && "$LIB_DIR/autotests.sh" --base "$base" --task-file .review/current-task.json) \
      >"$WORK/refusal" 2>&1; then exit 1;fi
  grep -Fq 'at LANDING=pr' "$WORK/refusal" || { cat "$WORK/refusal" >&2; exit 1; }
fi
"$LIB_DIR/autotests.sh" --base "$base" --task-file .review/current-task.json
if [ "${1:-}" = --pr ]; then
  jq -e '.end=="passed" and .pr_url==null' .review/runs/*/meta.json
  exit 0
fi
if E2E_EXTENT='{"extent":"whole","required":[{"id":"A"}]}' \
  "$LIB_DIR/e2e-gate.sh" run .review/runs/no-base trio >"$WORK/no-base" 2>&1; then exit 1;fi
grep -Fq 'comparison base' "$WORK/no-base"
git init -q --bare "$WORK/example/example.git"
git remote add origin "$WORK/example/example.git"
git push -q origin "$base:refs/heads/main" "$first:refs/heads/A" "$second:refs/heads/B" \
  "$last:refs/heads/C" "$first:refs/heads/task/A" "$second:refs/heads/task/B" "$last:refs/heads/task/C"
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
for change in '.open=false' '.pull_requests[1].base.ref="main"' '.pull_requests[2].head.repo.id=2' \
  '.pull_requests[1] |= (.base.repo.id=3 | .head.repo.id=3)' 'del(.pull_requests[2])'; do
  jq "$change" "$WORK/expected" >"$WORK/stack"
  if "$LIB_DIR/batch.sh" verify-stack 1;then exit 1;fi
done
jq --arg b "$wrong" --arg c "$bad" '.pull_requests[1].head.sha=$b | .pull_requests[2].base.sha=$b | .pull_requests[2].head.sha=$c' "$WORK/expected" >"$WORK/stack"
if "$LIB_DIR/batch.sh" verify-stack 1; then exit 1;fi
cp "$WORK/expected" "$WORK/stack"
meta=(.review/runs/*/meta.json)
test "${#meta[@]}" = 1
jq -e '.task=="trio" and .kind=="autotests" and .end=="passed" and .shared!=null' "${meta[0]}"
mv "${meta[0]}" "$WORK/hidden"
if "$LIB_DIR/batch.sh" verify-stack 1; then echo "accepted an untested stack";exit 1;fi
mv "$WORK/hidden" "${meta[0]}"
"$LIB_DIR/batch.sh" verify-stack 1
# The middle PR runs its own fast gates and refers to the tested stack for device results.
for id in A B C; do
  git -C "../$id" branch -m "source/$id"
done
git worktree add -q -b task/B ../memberB "$second"
cp ../B/.review/current-task.json ../memberB/.review/
jq '.pull_requests |= (to_entries | map(.key as $k | .value | .number=($k+1)
    | .head.ref=("task/"+.head.ref) | if $k>0 then .base.ref=("task/"+.base.ref) else . end))' \
  "$WORK/expected" >"$WORK/numbered"
cp "$WORK/numbered" "$WORK/stack"
(
  cd -P ../memberB
  "$LIB_DIR/autotests.sh" --base "$first" --task-file .review/current-task.json \
    --shared-stack 1 "$WORK/shared"
  . "$LIB_DIR/common.sh"
  # An old base field is harmless only if the actual predecessor is still current.
  jq --arg old "$base" '.pull_requests[1].base.sha=$old' "$WORK/numbered" >"$WORK/stack"
  test "$(stack_target B main)" = task/A
  git -C "$WORK/example/example.git" update-ref refs/heads/task/A "$second"
  if stack_target B main; then exit 1;fi
  git -C "$WORK/example/example.git" update-ref refs/heads/task/A "$first"
  git -C "$WORK/example/example.git" update-ref refs/heads/main "$first"
  if stack_target B main; then exit 1;fi
  git -C "$WORK/example/example.git" update-ref refs/heads/main "$base"
  cp "$WORK/numbered" "$WORK/stack"
  test "$(stack_target A main)" = main
  runs=(.review/runs/*)
  test "${#runs[@]}" = 1
  jq -e '.status=="shared" and .task=="B" and .shared_build.index==1' "${runs[0]}/e2e.json"
  check_member() { autotests_lack "${runs[0]}" "$PWD/.review/current-task.json" "$first"; }
  test -z "$(check_member)"
  jq '.pull_requests[1].number=42' "$WORK/numbered" >"$WORK/stack"
  [[ "$(check_member)" == *"shared run or stack changed"* ]]
  if stack_target B main; then exit 1;fi
  cp "$WORK/numbered" "$WORK/stack"
  test -z "$(check_member)"
)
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
jq 'del(.members)' "$WORK/original" >"$task"
echo '{"batch":true}' >"$WORK/meta.json"
for required in '[]' '[{"id":"A"}]'; do
  jq -n --argjson list "$required" '{extent:{required:$list}}' >"$WORK/e2e.json"
  if same_selection "$WORK" "$task"; then exit 1;fi
done
echo '{"extent":{"extent":"area"}}' >"$WORK/e2e.json"
same_selection "$WORK" "$task"
cp "$WORK/original" "$task"
echo drift >>C
if "$LIB_DIR/batch.sh" verify-stack 1; then exit 1;fi
echo passed
