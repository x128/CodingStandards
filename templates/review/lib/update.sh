#!/usr/bin/env bash
#
# update.sh — moves the project's copy of the standards to the head of their origin and
# carries what changed in the templates into the files the project copied out of them.
#
# Runs FROM THE SUBMODULE, from the project's root, when the user said to update.
#
# The standards move first, unless they were moved already and the move is not committed.
# Then each template that changed between the revision the project's HEAD records and
# the new one changes the project's file: .review/ for templates/review/project,
# .claude/agents/ and .claude/agents.conf for templates/agents. The template's changes come
# in; where the project and the template changed the same lines, the project's stay. A new
# template is copied; one the project dropped stays dropped.
#
# .claude/settings.json is never written: what the agent may run is the user's to change.
# Where the template of the permissions changed, the script says what it adds and drops,
# for the agent to tell the user by what it lets the loop do; the loop works without it.
#
# The update is a task of its own for the loop: its scope is the standards' folder and the
# files carried outside .review/. land.sh takes the loop's settings under .review/ into
# that task's commit as this script left them, and in no other shape (carried_settings,
# common.sh).
#
# Usage: update.sh
# Exit:  0 — carried, or nothing to update; 1 — it could not, and says why
#
# Requires: git, jq >= 1.6

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"

die() { echo "update.sh: $1" >&2; exit 1; }

[ $# -eq 0 ] || die "usage: update.sh"
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "not inside a git repository"
cd "$ROOT" || exit 1
HERE="$(standards_here)" || die "the standards are not a repository inside this project"
OLD="$(git rev-parse -q --verify "HEAD:$HERE" 2>/dev/null)" \
  && git -C "$HERE" cat-file -e "$OLD^{commit}" 2>/dev/null \
  || die "the project's HEAD records no revision of $HERE/ — it is no submodule there, so "\
"there is nothing to compare the templates with"
NEW="$(git -C "$HERE" rev-parse -q --verify HEAD)" || die "$HERE/ has no commit checked out"

if [ "$NEW" = "$OLD" ]; then
  [ -z "$(git -C "$HERE" status --porcelain 2>/dev/null)" ] \
    || die "$HERE/ has changes of its own; the standards are never edited in place"
  GIT_TERMINAL_PROMPT=0 git -C "$HERE" fetch -q 2>/dev/null \
    || die "the origin of $HERE/ gives no answer"
  NEW="$(git -C "$HERE" rev-parse -q --verify origin/HEAD)" \
    || die "the origin of $HERE/ names no head"
  if [ "$NEW" = "$OLD" ]; then
    echo "── the standards in $HERE/ are at the head of their origin; nothing to update"
    exit 0
  fi
  git -C "$HERE" merge-base --is-ancestor "$OLD" "$NEW" 2>/dev/null \
    || die "the head of the origin of $HERE/ does not hold the project's revision"
  git -C "$HERE" checkout -q --detach "$NEW" || die "$HERE/ could not be moved to $NEW"
  # The rest is the new revision's to do.
  exec "$HERE/templates/review/lib/update.sh"
fi
git -C "$HERE" merge-base --is-ancestor "$OLD" "$NEW" 2>/dev/null \
  || die "$HERE/ is not ahead of the revision the project's HEAD records"
git -C "$HERE" merge-base --is-ancestor "$NEW" origin/HEAD 2>/dev/null \
  || die "$HERE/ is at a revision the head of its origin does not hold"

SCRATCH="$(mktemp -d)" || exit 1
trap 'rm -rf "$SCRATCH"' EXIT
CARRIED=()
KEPT=()
while IFS=$'\t' read -r template file; do
  ! git -C "$HERE" diff --quiet "$OLD" "$NEW" -- "$template" 2>/dev/null || continue
  mine="$file"
  [ -f "$file" ] || mine=""
  carried_over "$HERE" "$OLD" "$NEW" "$template" "$mine" >"$SCRATCH/carried"
  case $? in
    0) ;;
    2) continue ;;
    *) die "$template could not be carried into $file" ;;
  esac
  [ "$CARRY_KEPT" = false ] || KEPT+=("$file")
  ! cmp -s "$SCRATCH/carried" "$file" || continue
  mkdir -p "$(dirname "$file")" && cat "$SCRATCH/carried" >"$file" || die "$file is not written"
  case "$(git -C "$HERE" ls-tree "$NEW" -- "$template")" in 100755*) chmod +x "$file" ;; esac
  CARRIED+=("$file")
done < <(copied_out "$HERE" "$NEW")

echo "── the standards in $HERE/ moved from ${OLD:0:7} to ${NEW:0:7}"
if [ "${#CARRIED[@]}" -gt 0 ]; then
  echo "   carried into the project:"
  printf '     %s\n' "${CARRIED[@]}"
else
  echo "   no file the project copied out of them changed"
fi
if [ "${#KEPT[@]}" -gt 0 ]; then
  echo "   the project's own lines stayed where the template changed the same ones:"
  printf '     %s\n' "${KEPT[@]}"
fi
PERMISSIONS=templates/review/project/settings.example.json
if ! git -C "$HERE" diff --quiet "$OLD" "$NEW" -- "$PERMISSIONS" 2>/dev/null \
   && git -C "$HERE" show "$OLD:$PERMISSIONS" >"$SCRATCH/old.json" 2>/dev/null \
   && git -C "$HERE" show "$NEW:$PERMISSIONS" >"$SCRATCH/new.json" 2>/dev/null; then
  echo "── the template of the agent's permissions changed. .claude/settings.json is the"
  echo "   user's to change: tell them what each line lets the loop do; the loop works without."
  jq -rn --slurpfile old "$SCRATCH/old.json" --slurpfile new "$SCRATCH/new.json" '
    ("allow", "deny", "ask") as $list
    | ($old[0].permissions[$list] // []) as $before | ($new[0].permissions[$list] // []) as $after
    | (($after - $before)[] | "     + \($list): \(.)"),
      (($before - $after)[] | "     - \($list): \(.)")' 2>/dev/null
fi
echo "── next: the update is a task of its own for the loop — scope: $HERE and the files"\
" carried outside .review/"
