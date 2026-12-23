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
#       with its task. Where one conflicts with those before it, it stops with the conflict in
#       the files: settle it there and run it again, or make --without <task> leaves that one
#       ready for the next time.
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

WITHOUT=""
case "$#:${1:-}:${2:-}" in
  1:make: | 2:out:*) ;;
  3:make:--without) WITHOUT="$3" ;;
  *) echo "usage: joint.sh make [--without <task>] | out <task>" >&2; exit 1 ;;
esac
TOP="$(git rev-parse --show-toplevel)" && cd "$TOP" || exit 1
CONFIG=.review/land.conf
TASK_FILE=.review/current-task.json
LANDING="$(landing_level "$CONFIG")" || refuse "$LANDING"
COMMITS=false
! landing_opens_pull_request "$LANDING" || COMMITS=true

# The submodules stand where the index has them: git moves them with no switch and no merge.
submodules_follow() {
  [ ! -f .gitmodules ] || git submodule update -q || {
    echo "a submodule could not be brought where the work has it; git says why above" >&2
    exit 1
  }
}

# A file nobody added would go into the joint work too, as that of nobody.
clean_here() {
  [ -z "$(git status --porcelain --untracked-files=no
          git status --porcelain -- . ':(exclude).review')" ] || \
    refuse "this copy has work that is not committed" loop "land it first, or use another worktree"
}

# Stops with the conflict in the files; the same command goes on once it is settled.
in_conflict() {
  halt 3 "NOT JOINED YET — $1 conflicts with those joined before it, or with $(kept base), in "\
"$2" loop "write into these files what keeps the work of each task, with no conflict mark left, "\
"and run joint.sh make again; one that has no marks — binary, or deleted on one side — is settled "\
"with git add or git rm. joint.sh make --without $1 leaves it ready for the next time"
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
  submodules_follow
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
  # git apply leaves a submodule where it is.
  git diff --raw --no-abbrev "$head^" "$head" | awk -F'\t' '
    { split($1, was, " ") } was[1] == ":160000" && was[2] == "160000" { print was[3] "\t" $2 }' \
    | while IFS=$'\t' read -r before name; do git -C "$name" checkout -q "$before" || exit 1; done \
    || exit 1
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
  # One that was stopped after the undoing goes on with the task file.
  UNDONE=false
  own_tasks "$JOINT" | grep -qxF -- "$TASK" || {
    json_holds --arg task "$TASK" 'any(.tasks[]; .id == $task)' "$TASK_FILE" && \
      tasks_out "$JOINT" | grep -qxF -- "$TASK" || refuse "$JOINT holds no $TASK"
    UNDONE=true
  }
  [ "$UNDONE" = true ] || [ "$(own_tasks "$JOINT" | grep -c .)" -gt 1 ] || \
    refuse "$TASK is the last task of $JOINT" loop "fix it here"
  MENDED="if anything"
  NEXT="publish.sh, autotests.sh, review.sh"
  [ "$COMMITS" = true ] || NEXT="autotests.sh, review.sh"
  if [ "$UNDONE" = true ]; then :
  elif [ "$COMMITS" = true ]; then undo_by_commit
  else undo_in_tree; fi
  jq --arg task "$TASK" '
    .tasks |= map(select(.id != $task)) | .exit_criteria |= map(select(.task != $task))
    | .title = ([.tasks[].title] | join("; "))
    | .scope = ([.tasks[].scope[]] | unique) | .affects = ([.tasks[].affects[]?] | unique)' \
    "$TASK_FILE" >"$TASK_FILE.new" && mv "$TASK_FILE.new" "$TASK_FILE" || exit 1
  echo "taken out: $TASK; $JOINT goes on with $(own_tasks "$JOINT" | tr '\n' ' ')"
  turn loop "give $TASK back to its executor with what was found — a case /qa failed for it "\
"names it (— task: $TASK) — and with what was mended here for it ($MENDED); mended, it is "\
"made ready again. Check the others again: $NEXT, and /qa of what this touched"
  exit 0
fi

# What a joint task is made from while it is made: the folder STATE, in every worktree's sight,
# with the task files in todo/, joined/ (in their order) and left/, and `top`, `was`, `from` and
# `base`. It outlives the script only while a conflict of a task waits to be settled in this
# worktree, and then `conflict` names its files; whatever else is there was left by one that was
# killed, or its worktree is gone, and its tasks are ready again.
READY="$(ready_folder)"
MAKING="$(shared_records)/joining"
# Where the joint work is not committed, the task files stay in JOINED_FILES until land.sh lands
# it: with its worktree gone, its tasks are ready again.
JOINED_FILES="$(shared_records)/joined"
STATE="$MAKING/$(printf '%s' "$TOP" | cksum | cut -d ' ' -f 1)"
give_back() {
  local file
  mkdir -p "$READY" && for file in "$1"/todo/*.json "$1"/joined/*.json "$1"/left/*.json; do
    [ ! -f "$file" ] || [ -e "$READY/$(jq -r '.id' "$file").json" ] \
      || mv "$file" "$READY/$(jq -r '.id' "$file").json" || return 1
  done && rm -rf "$1"
}
WAITING=""
for other in "$MAKING"/*/ "$JOINED_FILES"/*/; do
  other="${other%/}"
  [ -d "$other" ] && [ "$other" != "$STATE" ] || continue
  if [ ! -d "$(cat "$other/top" 2>/dev/null)" ]; then
    give_back "$other"
  elif [ -f "$other/conflict" ]; then
    WAITING="$WAITING; $(jq -r '.id' "$other"/*/*.json | tr '\n' ' ')wait in $(cat "$other/top") "\
"for a conflict to be settled"
  elif [ "${other%/*}" = "$MAKING" ] && ! kill -0 "$(cat "$other/pid" 2>/dev/null)" 2>/dev/null; then
    give_back "$other"
  fi
done
kept() { cat "$STATE/$1"; }
go_back() {
  git switch -q "$(kept was)" 2>/dev/null || git switch -q --detach "$(kept was)"
  submodules_follow
}
marked() { grep -qE '^(<<<<<<<|>>>>>>>) ' "$1" 2>/dev/null; }
stopped() {
  CODE=$?
  [ ! -d "$STATE" ] || [ -f "$STATE/conflict" ] || give_back "$STATE"
  say_next_step "$CODE"
}
# The task whose work was merged is joined: its file goes behind those before it.
is_joined() {
  mv "$1" "$STATE/joined/$(printf '%04d' "$(ls "$STATE/joined" | wc -l)").json" || exit 1
}

if [ -f "$STATE/conflict" ] && git rev-parse -q --verify MERGE_HEAD >/dev/null; then
  file="$(ls "$STATE"/todo/*.json | head -n 1)"
  id="$(jq -r '.id' "$file")"
  if [ "$WITHOUT" = "$id" ]; then
    git merge --abort || exit 1
    mv "$file" "$STATE/left/" || exit 1
  elif [ -n "$WITHOUT" ]; then
    refuse "the conflict here is of $id, not of $WITHOUT"
  else
    while IFS=$'\t' read -r how name; do
      if [ "$how" = marks ]; then
        ! marked "$name" || in_conflict "$id" "$name"
        git --literal-pathspecs add -A -- "$name" || exit 1
      else
        [ -z "$(git --literal-pathspecs ls-files -u -- "$name")" ] || in_conflict "$id" "$name"
      fi
    done <"$STATE/conflict"
    git commit -q --no-verify --no-edit || exit 1
    is_joined "$file"
  fi
  rm -f "$STATE/conflict"
else
  [ -z "$WITHOUT" ] || refuse "no conflict waits here"
  [ ! -d "$STATE" ] || give_back "$STATE"
  clean_here
  WAS="$(current_branch)"
  if landing_publishes "$LANDING"; then
    REMOTE="$(resolve_remote "$CONFIG")" || refuse "$REMOTE"
    BASE="$(resolve_base_branch "$CONFIG" "$REMOTE")" || refuse "$BASE"
    FROM="refs/remotes/$REMOTE/$BASE"
    git fetch -q "$REMOTE" "+refs/heads/$BASE:$FROM" || \
      refuse "$BASE could not be read from $REMOTE"
    [ -n "$WAS" ] || WAS="$(git rev-parse HEAD)"
  else
    [ -n "$WAS" ] || refuse "HEAD is detached, and at LANDING=$LANDING the work lands on the "\
"branch the copy is on" loop "run it on that branch"
    BASE="$WAS"
    FROM=HEAD
  fi
  # Of two sessions that make one at the same moment, one takes the folder, whole.
  mkdir -p "$STATE/joined" "$STATE/left" && printf '%s\n' "$$" >"$STATE/pid" \
    && printf '%s\n' "$TOP" >"$STATE/top" && printf '%s\n' "$WAS" >"$STATE/was" \
    && printf '%s\n' "$BASE" >"$STATE/base" \
    && git rev-parse "$FROM" >"$STATE/from" || exit 1
  trap stopped EXIT
  mv "$READY" "$STATE/todo" 2>/dev/null || refuse "no task is ready$WAITING" \
    loop "finish one with land.sh --ready${WAITING:+, or settle that conflict there}"
  git switch -q --detach "$(kept from)" || exit 1
fi
printf '%s\n' "$$" >"$STATE/pid"
trap stopped EXIT

for file in "$STATE"/todo/*.json; do
  [ -f "$file" ] || continue
  id="$(jq -r '.id' "$file")"
  head="$(jq -r '.head' "$file")"
  branch="$(jq -r '.branch // ""' "$file")"
  [ -z "$branch" ] || [ "$(git rev-parse -q --verify "refs/heads/$branch")" = "$head" ] || {
    echo "── $id changed after it was ready: it is left out until land.sh --ready again"
    mv "$file" "$STATE/left/"
    continue
  }
  other="$(git rev-list --no-merges "$(kept from)..$head" | while IFS= read -r commit; do
      task_id_of "$commit"; done | grep -vxF -- "$id" | grep . | sort -u | tr '\n' ' ')"
  [ -z "$other" ] || {
    echo "── $id stands on $other: it is left out until that is merged"
    mv "$file" "$STATE/left/"
    continue
  }
  [ "$COMMITS" = true ] || [ -z "$(git rev-list "$(kept from)..$head^")" ] || {
    echo "── $id stands on commits that $(kept base) does not have: it is left out until it has them"
    mv "$file" "$STATE/left/"
    continue
  }
  git merge -q --no-ff -m "$id joined" -m "Joined-Task: $id" "$head" >/dev/null 2>&1 || {
    CONFLICT="$(git -c core.quotePath=false diff --name-only --diff-filter=U)"
    [ -n "$CONFLICT" ] || { echo "$id could not be merged; git merge $head says why" >&2; exit 1; }
    printf '%s\n' "$CONFLICT" | while IFS= read -r name; do
      if marked "$name"; then printf 'marks\t%s\n' "$name"; else printf 'none\t%s\n' "$name"; fi
    done >"$STATE/conflict"
    in_conflict "$id" "$(printf '%s' "$CONFLICT" | tr '\n' ' ')"
  }
  is_joined "$file"
done
JOINED=("$STATE"/joined/*.json)
[ -f "${JOINED[0]}" ] || JOINED=()
if [ "${#JOINED[@]}" -lt 2 ]; then
  go_back
  [ "${#JOINED[@]}" -eq 1 ] || refuse "no task that is ready can be joined"
  ALONE="$(jq -r '.id' "${JOINED[0]}")"
  STEPS="publish.sh, then the autotests, the review and /qa"
  BRING="git switch task/$ALONE"
  [ "$COMMITS" = true ] || {
    STEPS="the autotests, the review and /qa, then land.sh"
    BRING="git cherry-pick -n refs/ready/$ALONE"
  }
  refuse "one task is ready, $ALONE: it needs no other" \
    loop "in its copy go on alone: $STEPS. Where that copy is gone, any other takes it: $BRING, and "\
"its task file $READY/$ALONE.json becomes $TASK_FILE"
fi
JOINT="$(jq -rs 'map(.id) | join("+")' "${JOINED[@]}")"
WORK="$(git rev-parse HEAD)"
START="$WORK"
[ "$COMMITS" = true ] || START="$(kept from)"
if landing_publishes "$LANDING"; then
  task_id_names_branch "$JOINT" && git switch -q -c "task/$JOINT" "$START" || {
    go_back
    refuse "the branch task/$JOINT cannot be made" loop "where it is there from a joint task of "\
"before, go on with that one on it; where that one was given up, delete the branch and run this again"
  }
else
  go_back
fi
[ "$COMMITS" = true ] || git read-tree -m -u HEAD "$WORK" || exit 1
submodules_follow
[ "$COMMITS" = true ] || git reset -q || exit 1
rm -f "$(shared_records)/taken-out/$JOINT"
jq -s --arg id "$JOINT" '{id: $id, title: (map(.title) | join("; ")), category: "joint",
    scope: (map(.scope[]) | unique), affects: (map(.affects[]?) | unique),
    tasks: map({id, title, category, scope, affects: (.affects // []), head, hand_over}),
    exit_criteria: [.[] | .id as $task | .exit_criteria[]? | . + {task: $task}],
    left: (map(.left[]?))}' "${JOINED[@]}" >"$TASK_FILE" || exit 1
if [ "$COMMITS" = true ]; then
  rm -f "${JOINED[@]}"
else
  mkdir -p "$JOINED_FILES" && rm -rf "$JOINED_FILES/$JOINT" && mkdir "$JOINED_FILES/$JOINT" \
    && cp "$STATE/top" "$JOINED_FILES/$JOINT/" && mv "$STATE/joined" "$JOINED_FILES/$JOINT/" || exit 1
fi
echo "joined: $JOINT on $(current_branch), in $TASK_FILE"
FAULT="$(joint_fault "$TASK_FILE")"
[ -z "$FAULT" ] || refuse "$FAULT" loop "write it into $TASK_FILE, then go on with the joint task"
if [ "$COMMITS" = true ]; then
  turn loop "take it through the loop as one task: land.sh, autotests.sh, review.sh, one /qa, "\
"which reads the hand_over of each task"
else
  turn loop "take it through the loop as one task: autotests.sh, review.sh, one /qa, which reads "\
"the hand_over of each task, and land.sh"
fi
