#!/usr/bin/env bash
set -e
export LIB_DIR="$(cd "$(dirname "$0")/../templates/review/lib" && pwd)"
export WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# A shared candidate takes only the staged work of the named branches. No source inherits a pass.
mkdir "$WORK/shared"
cd "$WORK/shared"
git init -q
mkdir .review
echo LANDING=merge >.review/land.conf
echo .review/current-task.json >.gitignore
git config user.name Tester
git config user.email test@example.org
printf 'one\ntwo\nthree\n' >shared
git add .review/land.conf .gitignore shared
git -c user.name=Tester -c user.email=test@example.org commit -qm base
for id in A B; do
  git worktree add -q -b "task/$id" "../$id" HEAD
  echo "$id" >"../$id/$id"
  git -C "../$id" add "$id"
  printf '{"id":"%s","title":"test","scope":["%s"],"category":"feature","regression":"after-merge",
    "exit_criteria":["works"],"affects":["TC-%s","TC-common"]}\n' "$id" "$id" "$id" \
    >"../$id/.review/current-task.json"
done
jq '.exit_criteria=[{text:"works too",verified_by:"old run"}]' ../B/.review/current-task.json >../b.json
cp ../b.json ../B/.review/current-task.json
git switch -qc task/pair
cp ../B/.review/current-task.json "$WORK/original.json"
jq '.scope=["A","B"]' "$WORK/original.json" >../B/.review/current-task.json
echo bad >../A/extra
git -C ../A add extra
jq '.scope+=["extra"]' ../B/.review/current-task.json >"$WORK/wider"
cp "$WORK/wider" ../B/.review/current-task.json
if "$LIB_DIR/batch.sh" combine ../A ../B; then exit 1; fi
test ! -e A && test ! -e B && test ! -e .review/current-task.json || exit 1
jq '.scope+=["extra"]' ../A/.review/current-task.json >"$WORK/wider"
cp "$WORK/wider" ../A/.review/current-task.json
cp "$WORK/original.json" ../B/.review/current-task.json
for id in A B; do
  jq '.scope+=["shared"]' "../$id/.review/current-task.json" >"$WORK/wider"
  cp "$WORK/wider" "../$id/.review/current-task.json"
  printf '%s\ntwo\nthree\n' "$id" >"../$id/shared"
  git -C "../$id" add shared
done
if "$LIB_DIR/batch.sh" combine ../A ../B; then exit 1; fi
test -z "$(git status --porcelain)" && test ! -e .review/current-task.json || exit 1
printf 'one\ntwo\nB\n' >../B/shared
git -C ../B add shared
jq '.category="fix"' ../B/.review/current-task.json >../b.json
cp ../b.json ../B/.review/current-task.json
"$LIB_DIR/batch.sh" combine ../A ../B
test "$(cat shared)" = "$(printf 'A\ntwo\nB')" || exit 1
test -s A && test -s B || exit 1
jq -e '(.exit_criteria|length)==2 and (.affects|length)==3' .review/current-task.json
test "$("$LIB_DIR/batch.sh" route TC-common | grep -c '^task/')" = 2
test "$("$LIB_DIR/batch.sh" route TC-A | grep '^task/' | cut -d' ' -f1)" = task/A
unknown="$("$LIB_DIR/batch.sh" route TC-unrelated)"
[[ "$unknown" == Unassigned.* && "$unknown" != *task/* ]]
source "$LIB_DIR/common.sh"
refuse() { exit "$1"; }
jq -c '.exit_criteria' .review/current-task.json
code=0
(criteria_verified .review/current-task.json) || code=$?
test "$code" = 7
jq -e '[.exit_criteria[]|[.text,.verified_by]]==[["A: works",""],["B: works too",""]]' .review/current-task.json
jq '.exit_criteria[].verified_by="checked on combined tree"' .review/current-task.json >../checked.json
criteria_verified ../checked.json
echo 'independent proof required; new evidence accepted'
test "$("$LIB_DIR/batch.sh" route shared | grep -c '^task/')" = 2
# The child may touch the parent's files, but an inherited file is not its own change.
git -C ../A -c commit.gpgsign=false commit -qm parent
git worktree add -q -b task/C ../C task/A
git worktree add -q -b task/stack ../stack HEAD
echo C >../C/C
git -C ../C add C
jq '.id="C" | .scope=["C"] | .affects=["TC-C"]' ../A/.review/current-task.json >../C/.review/current-task.json
cd ../stack
git -C ../C rm -q A
if "$LIB_DIR/batch.sh" combine ../C ../A; then exit 1; fi
if "$LIB_DIR/batch.sh" combine ../A ../C; then exit 1; fi
test -z "$(git status --porcelain)" && test ! -e .review/current-task.json || exit 1
git -C ../C restore --staged --worktree A
git worktree add -q -b task/D ../D HEAD
echo D >../D/D
git -C ../D add D
jq '.id="D" | .scope=["D"] | .affects=["TC-D"]' ../C/.review/current-task.json >../D/.review/current-task.json
"$LIB_DIR/batch.sh" combine ../C ../A ../D
git worktree add -q -b task/rest ../rest HEAD
cd ../rest
if "$LIB_DIR/batch.sh" without ../stack A; then exit 1; fi
echo drift >>../C/C
git -C ../C add C
if "$LIB_DIR/batch.sh" without ../stack D; then exit 1; fi
test -z "$(git status --porcelain)" && test ! -e .review/current-task.json || exit 1
echo C >../C/C
git -C ../C add C
"$LIB_DIR/batch.sh" without ../stack D
test ! -e D && test -s ../stack/D && test -s ../D/D || exit 1
jq -e '([.members[].task.id] == ["C","A"]) and (.affects | index("TC-D") == null)' .review/current-task.json
test -s A && test -s C || exit 1
test "$("$LIB_DIR/batch.sh" route A | awk '/^task\//{print $1}')" = task/A
test "$("$LIB_DIR/batch.sh" route C | awk '/^task\//{print $1}')" = task/C

jq '.category="fix" | .affects=[] | .members[].task |= (.category="fix" | .affects=[])' \
  .review/current-task.json >"$WORK/fixes.json"
batch_extent "$WORK/fixes.json" .review/land.conf HEAD |
  jq -e '.needs_test and ([.required[].id] == ["C","A"])' || exit 1
