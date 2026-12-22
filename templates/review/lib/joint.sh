#!/usr/bin/env bash
#
# joint.sh — finished tasks checked and merged together: one run of the autotests, one review
# and one /qa for all of them, so that no task waits its turn for what checks it. A task is
# finished when its executor has run land.sh --ready.
#
# Usage, from the root of a worktree where nobody works:
#   joint.sh make
#       takes every task that is ready now, whichever session made it, and writes
#       .review/current-task.json: the tasks, each with its scope, and the exit criteria, each
#       with its task. One that conflicts with those before it stays ready for the next time.
#       From there the joint task goes the way of every task at this LANDING: at pr and merge
#       it is on the new branch task/<T-001+T-002>, joined by commits, and land.sh comes next;
#       below them it is the uncommitted work of this copy, and autotests.sh comes next. It
#       starts from the base branch as the remote has it, at on and off from the branch this
#       copy is on.
#   joint.sh out <task>
#       takes a task out of the joint one here: undoes what the task brought, by a commit at pr
#       and merge, and takes it out of the task file. The others go on.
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
COMMITS=false
! landing_opens_pull_request "$LANDING" || COMMITS=true

clean_here() {
  [ -z "$(git status --porcelain --untracked-files=no)" ] || \
    refuse "this copy has work that is not committed" loop "land it first, or use another worktree"
}

# Undoes the merge that brought a task, by a commit that says it left.
undo_by_commit() {
  local brought mended
  clean_here
  brought="$(git log --first-parent --merges \
    --format='%H %(trailers:key=Joined-Task,valueonly,separator=%x2C)' HEAD \
    | awk -v task="$TASK" '$2 == task { print $1; exit }')"
  [ -n "$brought" ] || refuse "no commit of joint.sh here brought $TASK"
  # What was mended on the joint branch is on no branch of a single task.
  mended="$(git log --reverse --format='%H %h %(trailers:key=Task-Id,valueonly,separator=%x2C)' \
    "$brought..HEAD" | while read -r commit short id; do
      [ "$id" != "$JOINT" ] || [ -z "$(git diff-tree --no-commit-id --name-only -r "$commit")" ] \
        || printf '%s ' "$short"
    done)"
  [ -z "$mended" ] || MENDED="in the commits $mended"
  git revert --no-commit -m 1 "$brought" >/dev/null 2>&1 || {
    git revert --abort
    stands_on_it
  }
  git commit -q --allow-empty -m "$TASK taken out" \
    -m "$(printf 'Task-Id: %s\nTaken-Out: %s' "$JOINT" "$TASK")" || {
      git revert --abort 2>/dev/null
      echo "the commit failed; git says why above" >&2
      exit 1
    }
}

# The same where the joint work is not committed: the change the task brought, backwards.
undo_in_tree() {
  local head change
  head="$(jq -r --arg task "$TASK" '.tasks[] | select(.id == $task) | .head // ""' "$TASK_FILE")"
  head="$(git rev-parse -q --verify "$head^{commit}")" || refuse "$TASK_FILE names no work of $TASK"
  change="$(mktemp)" || exit 1
  git diff --binary --no-ext-diff "$head^" "$head" >"$change" && [ -s "$change" ] \
    && git apply -R --whitespace=nowarn "$change" 2>/dev/null || { rm -f "$change"; stands_on_it; }
  rm -f "$change"
  mkdir -p "$(shared_records)/taken-out" \
    && printf '%s\n' "$TASK" >>"$(shared_records)/taken-out/$JOINT" || exit 1
}

stands_on_it() {
  refuse "what came after $TASK stands on it, so it cannot be undone alone" loop \
"make the joint task anew without it: bring what was mended here ($MENDED) to the task it "\
"belongs to, run land.sh --ready there for each other task, with its part of $TASK_FILE as the "\
"task file, then joint.sh make"
}

if [ "$1" = out ]; then
  TASK="$2"
  JOINT="$(jq -r '.id' "$TASK_FILE")" || exit 1
  case "$JOINT" in *+*) ;; *) refuse "$JOINT is no joint task" ;; esac
  ! landing_publishes "$LANDING" || [ "$(current_branch)" = "task/$JOINT" ] || \
    refuse "this is not the branch of $JOINT"
  own_tasks "$JOINT" | grep -qxF -- "$TASK" || refuse "$JOINT holds no $TASK"
  [ "$(own_tasks "$JOINT" | grep -c .)" -gt 1 ] || \
    refuse "$TASK is the last task of $JOINT" loop "fix it here"
  MENDED="if anything"
  NEXT="publish.sh, autotests.sh, review.sh"
  if [ "$COMMITS" = true ]; then
    undo_by_commit
  else
    undo_in_tree
    NEXT="autotests.sh, review.sh"
  fi
  jq --arg task "$TASK" '
    .tasks |= map(select(.id != $task)) | .exit_criteria |= map(select(.task != $task))
    | .title = ([.tasks[].title] | join("; "))
    | .scope = ([.tasks[].scope[]] | unique) | .affects = ([.tasks[].affects[]?] | unique)' \
    "$TASK_FILE" >"$TASK_FILE.new" && mv "$TASK_FILE.new" "$TASK_FILE" || exit 1
  echo "taken out: $TASK; $JOINT goes on with $(own_tasks "$JOINT" | tr '\n' ' ')"
  turn loop "give $TASK back to its executor with what was found — a case /qa failed for it "\
"names it (— task: $TASK) — and with what was mended here for it ($MENDED); mended, it is made "\
"ready again. Check the others again: $NEXT, and /qa of what this touched"
  exit 0
fi

clean_here
WAS="$(current_branch)"
if landing_publishes "$LANDING"; then
  REMOTE="$(resolve_remote "$CONFIG")" || refuse "$REMOTE"
  BASE="$(resolve_base_branch "$CONFIG" "$REMOTE")" || refuse "$BASE"
  FROM="refs/remotes/$REMOTE/$BASE"
  git fetch -q "$REMOTE" "+refs/heads/$BASE:$FROM" || refuse "$BASE could not be read from $REMOTE"
  [ -n "$WAS" ] || WAS="$(git rev-parse HEAD)"
else
  [ -n "$WAS" ] || refuse "HEAD is detached, and at LANDING=$LANDING the work lands on the branch "\
"the copy is on" loop "run it on that branch"
  BASE="$WAS"
  FROM="$(git rev-parse HEAD)"
fi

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
  loop "finish one with land.sh --ready"
trap 'CODE=$?; give_back "$TAKEN"; say_next_step "$CODE"' EXIT
go_back() { git switch -q "$WAS" 2>/dev/null || git switch -q --detach "$WAS"; }

git switch -q --detach "$FROM" || exit 1
JOINED=()
for file in "$TAKEN"/*.json; do
  [ -f "$file" ] || continue
  id="$(jq -r '.id' "$file")"
  head="$(jq -r '.head' "$file")"
  branch="$(jq -r '.branch // ""' "$file")"
  [ -z "$branch" ] || [ "$(git rev-parse -q --verify "refs/heads/$branch")" = "$head" ] || {
    echo "── $id changed after it was ready: it is left out until land.sh --ready again"
    continue
  }
  other="$(git rev-list --no-merges "$FROM..$head" | while IFS= read -r commit; do
      task_id_of "$commit"; done | grep -vxF -- "$id" | grep . | sort -u | tr '\n' ' ')"
  [ -z "$other" ] || {
    echo "── $id stands on $other: it is left out until that is merged"
    continue
  }
  if git merge -q --no-ff -m "$id joined" -m "Joined-Task: $id" "$head" >/dev/null 2>&1; then
    JOINED+=("$file")
  else
    echo "── $id conflicts with those joined before it, or with $BASE, in "\
"$(git diff --name-only --diff-filter=U | tr '\n' ' '): it stays ready for the next time"
    git merge --abort
  fi
done
if [ "${#JOINED[@]}" -lt 2 ]; then
  go_back
  [ "${#JOINED[@]}" -eq 1 ] || refuse "no task that is ready can be joined"
  ALONE="publish.sh, then the autotests, the review and /qa"
  [ "$COMMITS" = true ] || ALONE="the autotests, the review and /qa, then land.sh"
  refuse "one task is ready, $(jq -r '.id' "${JOINED[0]}"): it needs no other" \
    loop "in its copy go on alone: $ALONE"
fi
JOINT="$(jq -rs 'map(.id) | join("+")' "${JOINED[@]}")"
WORK="$(git rev-parse HEAD)"
START="$WORK"
[ "$COMMITS" = true ] || START="$(git rev-parse "$FROM")"
if landing_publishes "$LANDING"; then
  task_id_names_branch "$JOINT" && git switch -q -c "task/$JOINT" "$START" || {
    go_back
    refuse "the branch task/$JOINT cannot be made"
  }
else
  go_back
fi
[ "$COMMITS" = true ] || { git read-tree -m -u HEAD "$WORK" && git reset -q; } || exit 1
rm -f "$(shared_records)/taken-out/$JOINT"
jq -s --arg id "$JOINT" '{id: $id, title: (map(.title) | join("; ")), category: "joint",
    scope: (map(.scope[]) | unique), affects: (map(.affects[]?) | unique),
    tasks: map({id, title, category, scope, affects: (.affects // []), head}),
    exit_criteria: [.[] | .id as $task | .exit_criteria[]? | . + {task: $task}],
    left: (map(.left[]?))}' "${JOINED[@]}" >"$TASK_FILE" || exit 1
rm -f "${JOINED[@]}"
echo "joined: $JOINT on $(current_branch), in $TASK_FILE"
FAULT="$(joint_fault "$TASK_FILE")"
[ -z "$FAULT" ] || refuse "$FAULT" loop "write it into $TASK_FILE, then go on with the joint task"
if [ "$COMMITS" = true ]; then
  turn loop "take it through the loop as one task: land.sh, autotests.sh, review.sh, one /qa"
else
  turn loop "take it through the loop as one task: autotests.sh, review.sh, one /qa, land.sh"
fi
