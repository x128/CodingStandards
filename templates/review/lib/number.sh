#!/usr/bin/env bash
#
# number.sh — gives the number of a new case or task: the next one after every number in the
# files of every copy of the project here (git worktree), on every branch here and on the
# remote, and given by this script before, used or not. Branches that go on at once on this
# machine then never take the same number. Two machines may, until one publishes its branch;
# at LANDING=pr and merge land.sh and publish.sh refuse a number that is taken (common.sh,
# numbers_clash).
#
# Usage, from the project root:
#   number.sh case    # TC-nnn, for qa/test-cases.md
#   number.sh task    # T-nnn, for TASK_TRACKER.md
#
# The numbers given are kept in the folder loop-numbers of the repository's own git folder,
# which every copy shares and no commit holds. The remote is asked for its branches first;
# where it gives no answer, those it had when it last did are counted, and stderr says so.

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$LIB_DIR/common.sh"
names_next_step

case "$#:${1:-}" in
  1:case) PREFIX=TC ;;
  1:task) PREFIX=T ;;
  *) echo "usage: number.sh case | task" >&2; exit 1 ;;
esac
KIND="$1"
TOP="$(git rev-parse --show-toplevel)" && cd "$TOP" || exit 1
FILE="$(numbers_file "$KIND")"
GIVEN="$(git rev-parse --git-common-dir)/loop-numbers"
mkdir -p "$GIVEN" || exit 1

if REMOTE="$(resolve_remote .review/land.conf)"; then
  git fetch -q "$REMOTE" "+refs/heads/*:refs/remotes/$REMOTE/*" 2>/dev/null || \
    echo "── $REMOTE could not be read: its branches are counted as last fetched" >&2
fi

# The numbers that stand in the file as a case or a task of its own.
TAKEN="$({ git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r copy; do
             [ ! -f "$copy/$FILE" ] || cat "$copy/$FILE"
           done
           git for-each-ref --format='%(objectname)' refs/heads refs/remotes | sort -u \
             | while IFS= read -r commit; do git show "$commit:$FILE" 2>/dev/null; done
         } | if [ "$KIND" = case ]; then
               sed -nE 's/^[[:space:]]*([-*+]|[0-9]+[.)])[[:space:]]+(\*\*)?TC-([0-9]+).*/\3/p'
             else
               sed -nE 's/^### T-([0-9]+).*/\1/p'
             fi
         ls "$GIVEN" | sed -nE "s/^$PREFIX-([0-9]+)\$/\1/p")"
NEXT="$(printf '%s\n' "$TAKEN" | awk '$1 + 0 > newest { newest = $1 + 0 } END { print newest + 1 }')"
# mkdir makes a folder once, so of two that ask at the same moment one goes on to the next.
while :; do
  NUMBER="$(printf '%s-%03d' "$PREFIX" "$NEXT")"
  if mkdir "$GIVEN/$NUMBER" 2>/dev/null; then break; fi
  [ -d "$GIVEN/$NUMBER" ] || { echo "$GIVEN cannot be written" >&2; exit 1; }
  NEXT=$((NEXT + 1))
done
printf '%s\n' "$NUMBER"
