#!/usr/bin/env bash
#
# number.sh case prints TC-u followed by a UUID, independently on every machine.
# number.sh task reserves the next T-nnn across worktrees and known branches.
# Run either from a project. Only tasks consult the remote and keep reservations.
# Task numbers can still collide across machines until a branch is published.

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$LIB_DIR/common.sh"
names_next_step

case "$#:${1:-}" in
  1:case|1:task) ;;
  *) echo "usage: number.sh case | task" >&2; exit 1 ;;
esac
TOP="$(git rev-parse --show-toplevel)" && cd "$TOP" || exit 1
if [ "$1" = case ]; then
  exec python3 -c 'from uuid import uuid4; print("TC-u" + uuid4().hex)'
fi
FILE="$(numbers_file task)"
GIVEN="$(git rev-parse --git-common-dir)/loop-numbers"
mkdir -p "$GIVEN" || exit 1

if REMOTE="$(resolve_remote .review/land.conf)"; then
  git fetch -q "$REMOTE" "+refs/heads/*:refs/remotes/$REMOTE/*" 2>/dev/null || \
    echo "── $REMOTE could not be read: its branches are counted as last fetched" >&2
fi

# Count task headings, not references in the text.
TAKEN="$({ git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r copy; do
             [ ! -f "$copy/$FILE" ] || cat "$copy/$FILE"
           done
           git for-each-ref --format='%(objectname)' refs/heads refs/remotes | sort -u \
             | while IFS= read -r commit; do git show "$commit:$FILE" 2>/dev/null; done
         } | sed -nE 's/^### T-([0-9]+).*/\1/p'
         ls "$GIVEN" | sed -nE 's/^T-([0-9]+)$/\1/p')"
NEXT="$(printf '%s\n' "$TAKEN" | awk '$1 + 0 > newest { newest = $1 + 0 } END { print newest + 1 }')"
# mkdir makes a folder once, so of two that ask at the same moment one goes on to the next.
while :; do
  NUMBER="$(printf 'T-%03d' "$NEXT")"
  if mkdir "$GIVEN/$NUMBER" 2>/dev/null; then break; fi
  [ -d "$GIVEN/$NUMBER" ] || { echo "$GIVEN cannot be written" >&2; exit 1; }
  NEXT=$((NEXT + 1))
done
printf '%s\n' "$NUMBER"
