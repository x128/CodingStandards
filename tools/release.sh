#!/usr/bin/env bash
#
# release.sh — releases what is merged: tags the base branch with v<VERSION> and publishes the
# release on GitHub with its notes. One release holds all that was done together, and comes no
# sooner than a day after the one before it, unless it mends what that one broke. What is merged
# is not yet what the owner gets: nothing is released, a hotfix neither, unless tools/acts.sh
# shows on copies of the owner's projects that what the standards promise acts there, and that
# agents do what they should on the cases kept in the private repository, tools/evals/evals.py.
#
# Usage, on the updated base branch: tools/release.sh <notes.md> [--hotfix]
# The notes are for the one who updates a project: what is different for them, what to do.

set -uo pipefail
stop() { echo "NOT RELEASED — $1" >&2; exit 1; }

[ -s "${1:-}" ] || stop "usage: tools/release.sh <notes.md> [--hotfix]"
notes="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
branch="$(git symbolic-ref --short HEAD)" || stop "no branch is checked out"
remote="$(git config "branch.$branch.remote")" || stop "$branch follows no remote"
tag="v$(cat VERSION)"
git fetch -q --tags "$remote" || stop "$remote gives no answer"
[ "$branch" = "$(git remote show "$remote" | sed -n 's/^ *HEAD branch: //p')" ] \
  && [ -z "$(git status --porcelain)" ] \
  && [ "$(git rev-parse HEAD)" = "$(git rev-parse "$remote/$branch")" ] \
  || stop "this is not the clean, updated base branch of $remote"
repository="$(git remote get-url "$remote" | sed -E 's|.*[:/]([^/]+/[^/]+)$|\1|; s|\.git$||')"
python3 tools/public.py HEAD "$notes" || stop "check the release notes before publishing"
publish() {
  gh release create "$tag" -R "$repository" --verify-tag --title "$tag" --notes-file "$notes"
}
if [ -n "$(git tag --list "$tag")" ]; then
  # A release whose tag alone was made is finished here.
  [ "$(git rev-parse "$tag^{commit}")" = "$(git rev-parse HEAD)" ] \
    && ! gh release view "$tag" -R "$repository" >/dev/null 2>&1 \
    || stop "$tag is released; what came after it raises VERSION"
  git push -q "$remote" "$tag" && publish
  exit
fi
last="$(git for-each-ref --sort=-creatordate --count=1 --format='%(creatordate:unix)' 'refs/tags/v*')"
[ "${2:-}" = --hotfix ] || [ $(($(date +%s) - ${last:-0})) -ge 86400 ] \
  || stop "the last release is less than a day old: what is merged goes out with the next one; "\
"--hotfix only for what mends a defect the last one brought"
before="$(git tag --sort=-v:refname --list 'v*' | head -n 1)"
tools/promised.sh "$before" HEAD "$(cat VERSION)" 2>/dev/null \
  || stop "the loop's scripts do something new since $before, and tools/acts.sh does not try it"
private="$(git config --get standards.issues)" \
  || stop "the private repository is not set: git config --global standards.issues <owner>/<name>"
private="$(cd "$(git rev-parse --git-common-dir)/../../${private##*/}" 2>/dev/null && pwd)" \
  || stop "no copy of the private repository stands beside this one"
python3 tools/evals/evals.py "$private/evals" --recorded "$private/evals/results" \
  || stop "run tools/evals/evals.py $private/evals --record $private/evals/results"
acts="$(tools/acts.sh)" \
  || { printf '%s\n' "$acts" >&2; stop "what it promises does not act in the projects"; }
printf '%s\n' "$acts"
shown="$(mktemp)" && { cat "$notes"; printf '\n%s\n' "$(tail -n 1 <<<"$acts")"; } >"$shown" \
  && notes="$shown" || exit 1
python3 tools/public.py HEAD "$notes" || stop "check the final release notes"
git tag -a "$tag" -m "$tag" && git push -q "$remote" "$tag" && publish
