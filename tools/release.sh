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
export GH_PROMPT_DISABLED=1 GIT_TERMINAL_PROMPT=0
stop() { echo "NOT RELEASED — $1" >&2; exit 1; }

if [ "${1:-}" = --guide ]; then
  cat <<'GUIDE'
Write these three sections for projects upgrading from the previous release.
- ## What changes for your project
  Describe practical effects and who benefits.
- ## How to update
  From the project root, fetch and check out the published tag in the submodule unless
  already recorded. Run CodingStandards/update.sh. Where supported, full delivery can
  preview with CodingStandards/update.sh --check-release and install only the reviewed
  selection with CodingStandards/update.sh --release <shown-selection>.
- ## To do after the update
  Identify affected projects, settings, restarts and checks. Explain each follow-up
  found by project verification. If none are needed, say so explicitly.
GUIDE
  exit
fi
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
revision="$(git rev-parse HEAD)" || exit 1
before="$(python3 tools/release-version.py "$repository" "$(cat VERSION)")" \
  || stop "check the next version against the published release"
last="$(gh release view "$before" --repo "$repository" --json publishedAt --jq .publishedAt)" \
  || stop "the previous release is unavailable"
[ "${2:-}" = --hotfix ] || python3 - "$last" <<'PYTHON' || stop "less than a day since the previous release"
import datetime, sys, time
sys.exit(time.time() - datetime.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00")).timestamp() < 86400)
PYTHON
tools/promised.sh "$before" "$revision" "$(cat VERSION)" || stop "missing update check"
python3 -B tools/regression.py verify "$revision" || stop "complete the pending regression"
[ "$(git rev-parse HEAD)" = "$revision" ] && [ -z "$(git status --porcelain)" ] &&
  [ "$(git ls-remote --exit-code "$remote" "refs/heads/$branch" | cut -f1)" = "$revision" ] \
  || stop "the base moved during verification"
shown=$(mktemp) || exit 1
trap 'rm -f "$shown"' EXIT
log="$(git rev-parse --git-common-dir)/regression/$revision/updates.log"
python3 -B templates/review/lib/release_notes.py publish "$notes" "$log" >"$shown" ||
  stop "complete the release guidance before tagging"
notes="$shown"
if git show-ref --verify --quiet "refs/tags/$tag"; then
  [ "$(git rev-parse "$tag^{commit}")" = "$revision" ] || stop "$tag points elsewhere"
else
  git tag -a "$tag" -m "$tag" "$revision" || exit 1
fi
git push -q "$remote" "refs/tags/$tag" &&
  gh release create "$tag" --repo "$repository" --verify-tag --title "$tag" --notes-file "$notes"
