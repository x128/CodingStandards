#!/usr/bin/env bash
#
# merge.sh — merges a change of these standards and closes its issue, so that neither is left to
# memory: a merged issue that stays open is taken for work, and one closed by hand loses its
# version. What was not done is an issue of its own before this runs.
#
# Usage, from the checkout of the branch, its change passed by tools/evals/unseen.py:
#   tools/merge.sh <pull request> <issue> <result.md>
# Exit: 0 — merged and closed; 1 — not merged, or merged and the issue still open, and why

set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
stop() { echo "$1" >&2; exit 1; }
[ $# -eq 3 ] && [ -s "$3" ] || stop "usage: tools/merge.sh <pull request> <issue> <result.md>"
result="$(cd "$(dirname "$3")" && pwd)/$(basename "$3")"
passed="$(cd "$root" && cd "$(git rev-parse --git-common-dir)" && pwd)/unseen"
[ -f "$passed/$(git -C "$root" rev-parse 'HEAD^{tree}')" ] \
  || stop "NOT MERGED — this change has not passed tools/evals/unseen.py <issue.md>"
cd "$root" && gh pr merge "$1" --squash --match-head-commit "$(git rev-parse HEAD)" \
  || stop "NOT MERGED — GitHub's reason is above"
# The issue is closed from the merged commit: its number is the version the fix is in.
merged="$(gh pr view "$1" --json mergeCommit -q .mergeCommit.oid)" \
  && git fetch -q "$(gh repo view --json url -q .url)" "$merged" \
  && git checkout -q --detach "$merged" \
  && templates/review/lib/standards-issue.sh --close "$2" "$result" \
  || stop "MERGED, and issue $2 is still open: on the merged commit, "\
"templates/review/lib/standards-issue.sh --close $2 $result"
