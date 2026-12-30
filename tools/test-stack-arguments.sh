#!/usr/bin/env bash
# Exercise the published member command through the actual argument and PR-base logic.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
LIB_DIR="$root/templates/review/lib"
. "$LIB_DIR/common.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
mkdir .review group
touch .review/current-task.json
sed -n '/^BASE=""/,/^done$/p; /^OFFLINE=""/,/^DIFF_FROM_COMMIT=/p' "$LIB_DIR/task-run.sh" > run.sh
git init -q
git -c user.name=Tester -c user.email=test@example.org commit -qm base --allow-empty
first=$(git rev-parse HEAD)
git update-ref refs/remotes/origin/task/A "$first"
git switch -qc task/B
git -c user.name=Tester -c user.email=test@example.org commit -qm B --allow-empty -m 'Task-Id: B'
head=$(git rev-parse HEAD)
# Keep fetch entirely local and replace the remote service with fixed answers.
git remote add origin .
git update-ref refs/heads/task/A "$first"
SCRIPT=autotests.sh TASK_ID=B REVIEW_DIR="$work/.review" PROJECT_ROOT="$work"
pr_refuse() { echo "$1" >&2; exit 1; }
resolve_remote() { echo origin; }
resolve_base_branch() { echo main; }
publishing_problem() { :; }
uncommitted_task_work() { :; }
remote_repository() { echo example/project; }
shared_result() {
  test "$2" = 1 && printf '{"task":"B","shared_build":{"target":"task/A"}}'
}
pull_request_of() {
  test "$2" = task/B && test "$3" = task/A || exit 1
  printf '{"state":"OPEN","headRefOid":"%s","url":"https://example.org/2"}' "$head"
}
heard() { :; }
line=$(grep -o 'autotests.sh [^`]*--shared-stack [^`]*' "$root/.agents/skills/next/SKILL.md")
read -r -a args <<<"$(printf '%s' "${line#autotests.sh }" | sed "s/<number>/1/g;s|<group-worktree>|group|g;s/<pr-base-sha>/$first/g")"
for LANDING in pr merge; do
  (
    set -- "${args[@]}" --task-file .review/current-task.json
    . ./run.sh
    test "$BASE_BRANCH" = task/A
    test "$DIFF_FROM_COMMIT" = "$first"
    test "$PR_HEAD" = "$head"
    echo "$LANDING checks the immediate predecessor"
  )
done

# An independent member can take its target from a verified group.
# A pinned member cannot substitute the same proof for its different parent.
DEPENDENT=yes PR_TARGET=task/C
if member_target B main group 1; then exit 1; fi
PR_TARGET=task/A
test "$(member_target B main group 1)" = task/A

# Missing "since" must not shift the recorded head into the comparison base.
qa_records_of() {
  printf '[{"run":"incomplete","head":"%s"},{"run":"with-base","since":"%s"}]' "$first" "$first"
}
qa_records_marked B refs/remotes/origin/task/A | jq -e 'map(.whole) == [false, true]'
