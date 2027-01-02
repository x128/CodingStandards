#!/bin/bash -p
#
# merge.sh — merges a change of these standards and closes its issue, so that neither is left to
# memory: a merged issue that stays open is taken for work, and one closed by hand loses its
# version. What was not done is an issue of its own before this runs.
#
# It is run from the checkout that stands on the base branch, never from that of the change: so a
# change is judged by the checks that were there before it, and cannot weaken its own. The hook
# by-self-improve.sh lets no other copy of this file merge.
#
# Usage: <checkout of the base branch>/tools/merge.sh <pull request> <issue> <result.md>
# tools/merge.sh --check-pr NUMBER discovers and checks the current path through that PR.
# tools/merge.sh --check-stack SHA [SHA ...] checks an ordered chain, oldest first.
# Compatible steps share one self-test at the tip. Earlier inputs hidden by later edits
# get targeted checks. Changes to executing launcher commands or runner code can reject
# a middle step even when its successor passes. When several steps inherit that
# launcher, its tip runs first unless a retry is due. Earlier launchers still run
# their guards and reuse only matching group results. Merges stay oldest first.
# tools/merge.sh --stack PR SHA ISSUE RESULT PR SHA ISSUE RESULT [...] also checks each
# report and integration independently before merging the reviewed steps in order.
# Optional early integration only: tools/merge.sh --check-merge <commit> <result.md>
# Exit: 0 — merged and closed; 1 — not merged, or merged and the issue still open, and why

unset BASH_ENV ENV CDPATH
local_names="$(git rev-parse --local-env-vars)" || exit 1
while IFS= read -r name; do unset "$name"; done <<<"$local_names"
export GIT_NO_REPLACE_OBJECTS=1
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
stop() { echo "$1" >&2; exit 1; }
case "${1:-}" in
  --check-pr|--check-merge|--link-stack|--stack|--check-stack) exec python3 -B "$here/tools/stack.py" "$@" ;;
esac
[ $# -eq 3 ] && [ -s "$3" ] || stop "usage: tools/merge.sh <pull request> <issue> <result.md>"
report="$(cd "$(dirname "$3")" && pwd)/$(basename "$3")"
cd "$here" || exit 1
work="$(mktemp -d)" || exit 1
trap 'git worktree remove --force "$work/merged" 2>/dev/null; rm -rf "$work"' EXIT

result="$work/result.md"
cp "$report" "$result" || stop "Cannot copy the result"

# Resolve a branch or URL once. Do not follow a moved branch to a different PR.
if ! [[ "$1" =~ ^[1-9][0-9]*$ ]]; then
  link="$(gh pr view "$1" --json url -q .url)" &&
    project="$(gh repo view --json url -q .url)" &&
    number="${link#"$project"/pull/}" &&
    [[ "$number" =~ ^[1-9][0-9]*$ ]] || stop "Cannot identify a PR in this repository"
  set -- "$number" "$2" "$3"
fi

IFS=$'\t' read -r head base <<<"$(gh pr view "$1" --json headRefOid,baseRefName \
  -q '[.headRefOid, .baseRefName] | @tsv')"
target="$base"
url="$(gh repo view --json url -q .url)"
[ -n "$head" ] && [ -n "$base" ] && [ -n "$url" ] \
  && git fetch -q "$url" "$head" && git fetch -q "$url" "refs/heads/$base" \
  && base="$(git rev-parse FETCH_HEAD)" || stop "NOT MERGED — pull request $1 could not be read"
check_step() {
  [ -n "${STACK_HEAD:-}" ] || return 0
  [ "$base" = "$STACK_BASE" ] && [ "$head" = "$STACK_HEAD" ] &&
    [ "$(git rev-parse HEAD)" = "$base" ] &&
    [ "$(git ls-remote --exit-code "$url" "refs/heads/$STACK_BRANCH" | cut -f1)" = "$base" ] &&
    [ "$(gh pr view "$1" --json headRefOid,headRefName,baseRefName \
      -q '[.headRefOid,.headRefName,.baseRefName] | join(" ")')" = "$head $STACK_NAME $STACK_BRANCH" ] ||
    stop "NOT MERGED — step $1 changed. Check the remaining work against the current base."
}
check_step "$1"
if [ -z "${STACK_HEAD:-}" ] && [ "$(git rev-parse HEAD)" != "$base" ]; then
  python3 -B tools/stack.py --check-pr "$1" "$head" || exit 1
  stop "NOT MERGED — compare the requested PR with its current base"
fi
git diff --quiet "$base" -- tools .claude \
  || stop "NOT MERGED — the checks of this checkout, $here, are not those of the base branch: "\
"bring it there, then run this again"
git merge-base --is-ancestor "$base" "$head" \
  || stop "NOT MERGED — the base branch moved: take it into the branch, then run this again"
[ -f "$(cd "$(git rev-parse --git-common-dir)" && pwd)/unseen/$(git rev-parse "$head^{tree}")" ] \
  || stop "NOT MERGED — this change has not passed tools/evals/unseen.py <name>.public.json (see --help for authorized private checks)"
mkdir "$work/change" "$work/base" && PYTHONPATH=tools python3 -B - "$head" "$base" "$work" <<'PYTHON' || stop "NOT MERGED — the change was not copied"
from pathlib import Path
import sys
import stack

head, base, work = sys.argv[1:]
stack.unpack(head, Path(work) / "change")
stack.unpack(base, Path(work) / "base")
PYTHON
if [ -f tools/faults.py ]; then
  python3 -B tools/preflight.py "$work/change" || stop "NOT MERGED — correct the source errors above"
fi
key="$(tools/scripts-key.sh "$work/change")" && [ -n "$key" ] \
  || stop "NOT MERGED — cannot identify change"
# A repair can remove a broken input. Require its own pass if the base cannot be compared.
if [ -n "${STACK_UPPER:-}" ]; then
  python3 -B tools/stack.py --check-lower "$base" "$head" "$STACK_UPPER" "$work" \
    || stop "NOT MERGED — restore the missing stack checks"
elif ! original="$(tools/scripts-key.sh "$work/base")" || [ "$key" != "$original" ]; then
  pass="$(cd "$(git rev-parse --git-common-dir)" && pwd)/selftest/$key" || exit 1
  expected="$(python3 -B tools/selftest_context.py "$key")" && [ -n "$expected" ] \
    && grep -Fqx "$expected" "$pass" 2>/dev/null \
    || {
      [ -z "${STACK_HEAD:-}" ] || stop "NOT MERGED — resume the stack check from its base"
      python3 -B tools/stack.py --check-pr "$1" "$head" || exit 1
      grep -Fqx "$expected" "$pass" 2>/dev/null || stop "NOT MERGED — missing self-test result"
    }
fi
# What a release would refuse is refused here, while the change is still open.
git fetch -q --tags "$url" || stop "Cannot check release tags"
last="$(python3 "$here/tools/release-version.py" "$url" "$(cat "$work/change/VERSION")" \
  "$(git show "$base:VERSION")")" || stop "Check the pending version"
tools/promised.sh "$last" "$head" "$(cat "$work/change/VERSION")" \
  || stop "NOT MERGED — add to tools/acts.sh the promise this change brings, or leave VERSION"
[ "$(git rev-parse HEAD)" = "$base" ] || stop "Run the check from the current base"
gate=(python3 -B tools/stack.py --gate "$head" "$result" "$base")
if [ -n "${STACK_CHAIN:-}" ]; then
  project="$(gh repo view --json nameWithOwner -q .nameWithOwner)" || stop "Cannot identify stack repository"
  gate+=("$1" "$2" "$target" "$project")
fi
STACK_RETRY_PR="$1" "${gate[@]}" \
  || stop "NOT MERGED — tools/whole-way.py says above what does not hold"

[ "$(git rev-parse HEAD)" = "$base" ] && cmp -s "$report" "$result" \
  || stop "The base or report changed during integration"
check_step "$1"
repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)" &&
  route="$(PYTHONPATH=tools python3 -B -c 'import sys, stack; print(stack.merge_pr(*sys.argv[1:]) or "stack")' \
    "$1" "$head" "$base" "$repo" "$target")" \
  || stop "MERGE NOT CONFIRMED — check GitHub's response above before retrying"
# The issue is closed from the merged commit: its number is the version the fix is in.
merged="$(gh pr view "$1" --json mergeCommit -q .mergeCommit.oid)" \
  && git fetch -q "$url" "$merged" \
  && { [ -z "${STACK_HEAD:-}" ] && [ "$route" = standalone ] || {
    [ "$(git rev-parse "$merged^")" = "$base" ] &&
    [ "$(git rev-parse "$merged^{tree}")" = "$(git rev-parse "$head^{tree}")" ]
  }; } \
  && git worktree add -q --detach "$work/merged" "$merged" \
  || stop "MERGED: check the resulting commit before queuing regression or closing the issue"
retry=""
python3 -B "$work/merged/tools/regression.py" queue "$merged" ||
  retry="python3 -B tools/regression.py queue $merged && "
[ -z "$retry" ] \
  && "$work/merged/templates/review/lib/standards-issue.sh" --close "$2" "$result" \
  || {
    folder="$(git rev-parse --path-format=absolute --git-common-dir)" &&
      saved="$(mktemp "$folder/result-$2.XXXXXXXX")" &&
      cp "$result" "$saved" ||
      stop "MERGED, closure unconfirmed. Could not retain the checked report for issue $2"
    stop "MERGED, closure unconfirmed. On the merged commit run:"$'\n'"${retry}$(printf \
      'templates/review/lib/standards-issue.sh --close %q %q' "$2" "$saved")"
  }
