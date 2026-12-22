#!/usr/bin/env bash
#
# joint.sh — finished tasks checked and merged together: one run of the autotests, one review
# and one /qa for all of them, so that no task waits its turn for a device. A task is finished
# when its executor has landed it with land.sh --ready.
#
# Usage, from the root of a copy of the project where nobody works, at LANDING=pr and merge:
#   joint.sh make
#       takes every task that is ready now into the new branch task/<T-006+T-012>, started from
#       the base branch as the remote has it, and writes .review/current-task.json: the tasks,
#       each with its scope, and the exit criteria, each with its task. One that conflicts with
#       those before it stays ready for the next time. From there the joint task goes the way of
#       every task, from land.sh on.
#   joint.sh out <task>
#       takes a task out of the joint one on this branch: a commit that undoes what the task
#       brought, and the task file without it. The others go on.
#
# Exit: 0 — done; 3 — refused, and why; 1 — usage or environment error
#
# Requires: jq >= 1.6, git >= 2.23

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step

refuse() { halt 3 "NOT JOINED — $1" "${2:-}" "${3:-}"; }

case "$#:${1:-}" in
  1:make | 2:out) ;;
  *) echo "usage: joint.sh make | out <task>" >&2; exit 1 ;;
esac
TOP="$(git rev-parse --show-toplevel)" && cd "$TOP" || exit 1
CONFIG=.review/land.conf
TASK_FILE=.review/current-task.json
LANDING="$(landing_level "$CONFIG")" || refuse "$LANDING"
landing_opens_pull_request "$LANDING" || \
  refuse "tasks are joined on a pull request, and LANDING=$LANDING opens none" \
    loop "take the tasks one after another"
[ -z "$(git status --porcelain --untracked-files=no)" ] || \
  refuse "this copy has work that is not committed" loop "land it first, or use another copy"

if [ "$1" = out ]; then
  TASK="$2"
  JOINT="$(jq -r '.id' "$TASK_FILE")" || exit 1
  [ "$(current_branch)" = "task/$JOINT" ] || refuse "this is not the branch of $JOINT"
  case "$JOINT" in *+*) ;; *) refuse "$JOINT is no joint task" ;; esac
  own_tasks "$JOINT" | grep -qxF -- "$TASK" || refuse "$JOINT holds no $TASK"
  [ "$(own_tasks "$JOINT" | grep -c .)" -gt 1 ] || \
    refuse "$TASK is the last task of $JOINT" loop "fix it here"
  BROUGHT="$(git log --first-parent --merges \
    --format='%H %(trailers:key=Joined-Task,valueonly,separator=%x2C)' HEAD \
    | awk -v task="$TASK" '$2 == task { print $1; exit }')"
  [ -n "$BROUGHT" ] || refuse "no commit of joint.sh here brought $TASK"
  # What was mended on the joint branch is on no branch of a single task.
  MENDED="$(git log --reverse --format='%H %h %(trailers:key=Task-Id,valueonly,separator=%x2C)' \
    "$BROUGHT..HEAD" | while read -r commit short id; do
      [ "$id" != "$JOINT" ] || [ -z "$(git diff-tree --no-commit-id --name-only -r "$commit")" ] \
        || printf '%s ' "$short"
    done)"
  git revert --no-commit -m 1 "$BROUGHT" >/dev/null 2>&1 || {
    git revert --abort
    refuse "what came after $TASK stands on it, so it cannot be undone alone" loop \
"make the joint task anew without it: bring what was mended here (${MENDED:-nothing }) to the "\
"branch of the task it belongs to, land.sh --ready there for each other task, with its part of "\
"$TASK_FILE as the task file, then joint.sh make"
  }
  git commit -q --allow-empty -m "$TASK taken out" \
    -m "$(printf 'Task-Id: %s\nTaken-Out: %s' "$JOINT" "$TASK")" || {
      git revert --abort 2>/dev/null
      echo "the commit failed; git says why above" >&2
      exit 1
    }
  jq --arg task "$TASK" '
    .tasks |= map(select(.id != $task)) | .exit_criteria |= map(select(.task != $task))
    | .title = ([.tasks[].title] | join("; "))
    | .scope = ([.tasks[].scope[]] | unique) | .affects = ([.tasks[].affects[]?] | unique)' \
    "$TASK_FILE" >"$TASK_FILE.new" && mv "$TASK_FILE.new" "$TASK_FILE" || exit 1
  echo "taken out: $TASK; $JOINT goes on with $(own_tasks "$JOINT" | tr '\n' ' ')"
  turn loop "give $TASK back to its executor with what was found — a case /qa failed for it "\
"names it (— task: $TASK) — and check the others again: publish.sh, autotests.sh, review.sh, "\
"and /qa of what this touched${MENDED:+. Mended on this branch, and not on that of $TASK: "\
"$MENDED— bring there what is its own}"
  exit 0
fi

REMOTE="$(resolve_remote "$CONFIG")" || refuse "$REMOTE"
BASE="$(resolve_base_branch "$CONFIG" "$REMOTE")" || refuse "$BASE"
BASE_REF="refs/remotes/$REMOTE/$BASE"
git fetch -q "$REMOTE" "+refs/heads/$BASE:$BASE_REF" || refuse "$BASE could not be read from $REMOTE"

# A session that makes a joint task at the same moment takes none of these: each takes the
# folder of what is ready away, whole, and gives back what it leaves. What one that was killed
# had taken is ready again.
READY="$(ready_folder)"
TAKEN="$READY.$$"
give_back() {
  mkdir -p "$READY" && for file in "$1"/*.json; do
    [ ! -f "$file" ] || [ -e "$READY/${file##*/}" ] || mv "$file" "$READY/" || return 1
  done && rm -rf "$1"
}
for left in "$READY".*; do
  [ ! -d "$left" ] || kill -0 "${left##*.}" 2>/dev/null || give_back "$left"
done
mv "$READY" "$TAKEN" 2>/dev/null || refuse "no task is ready" \
  loop "land a finished one with land.sh --ready"
WAS="$(current_branch)"
[ -n "$WAS" ] || WAS="$(git rev-parse HEAD)"
trap 'CODE=$?; give_back "$TAKEN"; say_next_step "$CODE"' EXIT

git switch -q --detach "$BASE_REF" || exit 1
JOINED=()
for file in "$TAKEN"/*.json; do
  [ -f "$file" ] || continue
  id="$(jq -r '.id' "$file")"
  head="$(jq -r '.head' "$file")"
  [ "$(git rev-parse -q --verify "refs/heads/$(jq -r '.branch' "$file")")" = "$head" ] || {
    echo "── $id changed after it was ready: it is left out until land.sh --ready again"
    continue
  }
  other="$(cd "$TOP" && git rev-list --no-merges "$BASE_REF..$head" | while IFS= read -r commit; do
      task_id_of "$commit"; done | grep -vxF -- "$id" | grep . | sort -u | tr '\n' ' ')"
  [ -z "$other" ] || { echo "── $id stands on $other: it is left out until that is merged"; continue; }
  if git merge -q --no-ff -m "$id joined" -m "Joined-Task: $id" "$head" >/dev/null 2>&1; then
    JOINED+=("$file")
  else
    echo "── $id conflicts with those joined before it, or with $BASE, in "\
"$(git diff --name-only --diff-filter=U | tr '\n' ' '): it stays ready for the next time"
    git merge --abort
  fi
done
if [ "${#JOINED[@]}" -lt 2 ]; then
  git switch -q "$WAS" 2>/dev/null || git switch -q --detach "$WAS"
  [ "${#JOINED[@]}" -eq 1 ] || refuse "no task that is ready can be joined"
  refuse "one task is ready, $(jq -r '.id' "${JOINED[0]}"): it needs no other" \
    loop "in its copy go on alone: publish.sh, then the autotests, the review and /qa"
fi
JOINT="$(jq -rs 'map(.id) | join("+")' "${JOINED[@]}")"
task_id_names_branch "$JOINT" && git switch -q -c "task/$JOINT" || {
  git switch -q "$WAS" 2>/dev/null || git switch -q --detach "$WAS"
  refuse "the branch task/$JOINT cannot be made"
}
jq -s --arg id "$JOINT" '{id: $id, title: (map(.title) | join("; ")), category: "joint",
    scope: (map(.scope[]) | unique), affects: (map(.affects[]?) | unique),
    tasks: map({id, title, category, scope, affects: (.affects // [])}),
    exit_criteria: [.[] | .id as $task | .exit_criteria[]? | . + {task: $task}],
    left: (map(.left[]?))}' "${JOINED[@]}" >"$TASK_FILE" || exit 1
rm -f "${JOINED[@]}"
echo "joined: $JOINT on task/$JOINT, in $TASK_FILE"
FAULT="$(joint_fault "$TASK_FILE")"
[ -z "$FAULT" ] || refuse "$FAULT" loop "write it into $TASK_FILE, then land.sh"
turn loop "take it through the loop as one task: land.sh, autotests.sh, review.sh, one /qa"
