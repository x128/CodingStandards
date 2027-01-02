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
  jq -n --arg id "$id" --arg prev "$prev" --arg head "$parent" --arg legacy "${1:-no}" '
    {id:$id,title:$id,scope:["common"],category:"feature",regression:"after-merge",
     exit_criteria:["works"],affects:[("case-"+$id)]}
    + (if $prev=="" then {} elif $legacy=="yes" then {stack_after:$prev} else {predecessor:{task:$prev,head:$head,number:(if $prev=="A" then 41 else 42 end)}} end)' >"$id/.review/current-task.json"
  git -C "$id" commit -qam "$id" -m "Task-Id: $id"
  parent=$(git -C "$id" rev-parse HEAD)
  prev=$id
done
git worktree add -q -b task/all all "$base"
git worktree add -q -b task/prefix prefix "$base"
git worktree add -q -b task/wrong wrong "$base"
(cd all && "$lib/batch.sh" combine ../A ../B ../C)
test "$(git -C all write-tree)" = "$(git -C C rev-parse HEAD^{tree})"
git -C all commit -qm group
git branch main-live "$base"
jq -n --arg base "$base" --arg a "$(git rev-parse task/A)" --arg b "$(git rev-parse task/B)" \
  --arg c "$(git rev-parse task/C)" '
  def part($ref;$sha): {$ref,$sha,repo:{id:1}};
  def pr($from;$to): {state:"open",base:$from,head:$to};
  {number:1,open:true,pull_requests:[
     pr(part("main-live";$base);part("task/A";$a)),
     pr(part("task/A";$base);part("task/B";$b)),
     pr(part("task/B";$b);part("task/C";$c))]} | .pull_requests[0].number=41 | .pull_requests[1].number=42 | .pull_requests[2].number=43' >stack
verify() { (cd all && python3 -B "$lib/shared_build.py" verify-stack 1 main-live "$tmp" <../stack); }
verify
if [ "${1:-no}" != yes ]; then
  cp stack correct
jq '.pull_requests[0].number=45' correct >stack
if verify; then echo "accepted mismatched previous PR"; exit 1;fi
  cp correct stack
fi
git branch -f main-live task/A
if verify; then exit 1;fi
git branch -f main-live "$base"
(cd prefix && "$lib/batch.sh" without ../all C)
test "$(git -C prefix write-tree)" = "$(git -C B rev-parse HEAD^{tree})"
if (cd wrong && "$lib/batch.sh" combine ../A ../C ../B); then exit 1;fi
if (cd wrong && "$lib/batch.sh" without ../all B); then exit 1;fi
test ! -e wrong/.review/current-task.json
test -z "$(git -C wrong status --porcelain)"
echo 'Published stack and ready prefix match their actual trees. Dependency gaps refused.'
[ "${1:-no}" != yes ] || exit 0
# A is integrated. Its successors still carry the original predecessor pins.
git worktree add -q -b task/remainder remainder task/A
(cd remainder && "$lib/batch.sh" combine ../B ../C)
test "$(git -C remainder write-tree)" = "$(git rev-parse task/C^{tree})"
verify_tail() {
  git -C "$1" commit -qm remaining
  git branch -f main-live "$2"
  jq -n --arg base "$2" --arg b "$(git rev-parse task/B)" --arg c "$(git rev-parse task/C)" '
    def part($ref;$sha): {$ref,$sha,repo:{id:1}};
    {number:1,open:true,pull_requests:[
      {number:42,state:"open",base:part("main-live";$base),head:part("task/B";$b)},
      {number:43,state:"open",base:part("task/B";$b),head:part("task/C";$c)}]}' >live
  (cd "$1" && python3 -B "$lib/shared_build.py" verify-stack 1 main-live "$tmp" <../live)
  jq '.members[0].task.predecessor.number=42' "$1/.review/current-task.json" >invalid
  mv invalid "$1/.review/current-task.json"
  if (cd "$1" && python3 -B "$lib/shared_build.py" verify-stack 1 main-live "$tmp" <../live); then
    echo "An active PR claimed to be its own integrated predecessor"
    exit 1
  fi
}
verify_tail remainder "$(git rev-parse task/A)"
squash=$(git commit-tree task/A^{tree} -p "$base" -m 'squash A')
git worktree add -q -b task/tail tail "$squash"
joined=$(git commit-tree task/B^{tree} -p task/B -p "$squash" -m 'integrate destination')
git -C B merge -q --ff-only "$joined"
upper=$(git commit-tree task/C^{tree} -p task/C -p "$joined" -m 'integrate B')
git -C C merge -q --ff-only "$upper"
jq --arg head "$joined" '.predecessor.head=$head' C/.review/current-task.json >update
mv update C/.review/current-task.json
if (cd tail && "$lib/batch.sh" combine ../B ../C); then exit 1;fi
mkdir -p B/.review/runs/.dependencies
evidence=B/.review/runs/.dependencies/B.json
echo '.review/runs/' >>.git/info/exclude
for rev in "$base" "$squash"; do
  jq --arg squash "$rev" '{parent:.predecessor,$squash}' B/.review/current-task.json >"$evidence"
  if [ "$rev" = "$base" ]; then
    if (cd tail && "$lib/batch.sh" combine ../B ../C); then exit 1;fi
  else
    (cd tail && "$lib/batch.sh" combine ../B ../C)
    test "$(git -C tail write-tree)" = "$(git rev-parse task/C^{tree})"
  fi
done
verify_tail tail "$squash"
