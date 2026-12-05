#!/usr/bin/env bash
#
# update.sh — moves the project's copy of the standards to the head of their origin and
# carries what changed in the templates into the files the project copied out of them.
#
# Run from the project's root, by the user or by the agent when the user said to update:
#   CodingStandards/update.sh
#
# The standards move first, unless they were moved already and the move is not committed.
# Then each template that changed between the revision the project's HEAD records and
# the new one changes the project's file: .review/ for templates/review/project,
# .claude/agents/ and .claude/agents.conf for templates/agents. The template's changes come
# in; where the project and the template changed the same lines, the project's stay, and
# the script names the file and the command that shows what the template changed. A file
# of settings (*.conf) gets every setting of the template and keeps each value the project
# set. A new template is copied; one the project dropped stays dropped; one the standards
# dropped is named and the project's copy stays. What a project keeps under a name or in
# a place of before moves first: the policy REVIEW_POLICY.md to review-policy.md, the
# roles' settings .review/agents.conf to .claude/agents.conf.
#
# .claude/settings.json is never written: what the agent may run is the user's to change.
# Where the template of the permissions changed, the script names what it adds that the
# project's settings lack — by their number where they are many — and what it dropped
# that they still have, for the agent to tell the user by what it lets the loop do; the
# loop works without it.
#
# The update is a task of its own for the loop: its scope is the standards' folder and the
# files carried outside .review/. land.sh takes the loop's settings under .review/ into
# that task's commit as this script left them, and in no other shape (carried_settings,
# common.sh): one that had changes of its own, not committed, stays the user's to commit,
# and the script names it.
#
# Usage: update.sh
# Exit:  0 — carried, or nothing to update; 1 — it could not, and says why
#
# Requires: git, jq >= 1.6

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/templates/review/lib" && pwd)" || exit 1
# shellcheck source=templates/review/lib/common.sh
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
  # The head of the origin as it is now: a default branch renamed there is followed.
  GIT_TERMINAL_PROMPT=0 git -C "$HERE" remote set-head origin -a >/dev/null 2>&1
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
  [ -x "$HERE/update.sh" ] \
    || die "$HERE/ moved to ${NEW:0:7}, which has no update.sh: carry the templates over by hand"
  exec "$HERE/update.sh"
fi
git -C "$HERE" merge-base --is-ancestor "$OLD" "$NEW" 2>/dev/null \
  || die "$HERE/ is not ahead of the revision the project's HEAD records"
git -C "$HERE" merge-base --is-ancestor "$NEW" origin/HEAD 2>/dev/null \
  || die "$HERE/ is at a revision the head of its origin does not hold"

SCRATCH="$(mktemp -d)" || exit 1
trap 'rm -rf "$SCRATCH"' EXIT
# A file the project keeps under the name or in the place of before goes where the scripts
# and the roles look now, with what the project wrote in it: a blank template beside the
# project's policy would hide it, and the roles' settings would be the template's.
MOVED=()
moved_first() {
  local from="$1" to="$2"
  [ -f "$from" ] && [ ! -e "$to" ] && [ ! -L "$to" ] || return 0
  # A link moved to another folder would point at nothing.
  if [ -L "$from" ] && [ "$(dirname "$from")" != "$(dirname "$to")" ]; then
    echo "── $from is a link and stays: what it points at is the project's to put into $to"
    return 0
  fi
  mkdir -p "$(dirname "$to")" && mv "$from" "$to" || die "$from could not be moved to $to"
  MOVED+=("$to")
  echo "── $from is $to now"
}
moved_first .review/REVIEW_POLICY.md .review/review-policy.md
moved_first .review/agents.conf .claude/agents.conf
[ ! -f .review/REVIEW_POLICY.md ] || echo "── .review/REVIEW_POLICY.md and"\
" .review/review-policy.md are both there: the scripts read the second"
CARRIED=()
KEPT=()
THEIRS=()
GONE=()
FAILED=()
while IFS=$'\t' read -r template file; do
  ! git -C "$HERE" diff --quiet "$OLD" "$NEW" -- "$template" 2>/dev/null \
    || [[ " ${MOVED[*]:-} " == *" $file "* ]] || continue
  mine="$file"
  [ -f "$file" ] || mine=""
  carried_over "$HERE" "$OLD" "$NEW" "$template" "$mine" >"$SCRATCH/carried"
  case $? in
    0) ;;
    2) continue ;;
    *) FAILED+=("$file"); continue ;;
  esac
  if [ "$CARRY_KEPT" = true ]; then
    paths="-- $template"
    ! before="$(template_before "$HERE" "$OLD" "$template")" || [ "$before" = "$template" ] \
      || paths="-M -- $before $template"
    KEPT+=("$file — git -C $HERE diff ${OLD:0:7} ${NEW:0:7} $paths")
  fi
  [ -z "$CARRY_DROPPED" ] || GONE+=("$file: $CARRY_DROPPED")
  changed=false
  if ! cmp -s "$SCRATCH/carried" "$file"; then
    # A setting that is not the committed file — changed and not committed, or never
    # committed — is no longer what the update alone makes of the committed one, so
    # land.sh leaves it to the user.
    case "$file" in
      .review/*)
        [ -z "$mine" ] || is_harness "$file" || is_record "$file" \
          || { git show "HEAD:$file" 2>/dev/null | cmp -s - "$file"; } || THEIRS+=("$file") ;;
    esac
    { mkdir -p "$(dirname "$file")" && cat "$SCRATCH/carried" >"$file"; } 2>/dev/null \
      || { FAILED+=("$file"); continue; }
    changed=true
  fi
  case "$(git -C "$HERE" ls-tree "$NEW" -- "$template")" in
    100755*) [ -x "$file" ] || { chmod +x "$file"; changed=true; } ;;
  esac
  [ "$changed" = false ] || CARRIED+=("$file")
done < <(copied_out "$HERE" "$NEW")
# A moved file is new to the tree also where the carry left its words as they were.
for file in ${MOVED[@]+"${MOVED[@]}"}; do
  [[ " ${CARRIED[*]:-} " == *" $file "* ]] || CARRIED+=("$file")
done
DROPPED="$(git -C "$HERE" diff --no-renames --diff-filter=D --name-only "$OLD" "$NEW" -- \
  templates/review/project templates/agents 2>/dev/null \
  | grep -v -e '/REVIEW_POLICY\.md$' -e '^templates/review/project/agents\.conf$')"

echo "── the standards in $HERE/ moved from ${OLD:0:7} to ${NEW:0:7}"
if [ "${#CARRIED[@]}" -gt 0 ]; then
  echo "   carried into the project:"
  printf '     %s\n' "${CARRIED[@]}"
else
  echo "   no file the project copied out of them changed"
fi
if [ "${#KEPT[@]}" -gt 0 ]; then
  echo "   the project's own lines stayed where the template changed the same ones; a line the"
  echo "   template put next to them may be missing — what the template changed:"
  printf '     %s\n' "${KEPT[@]}"
fi
if [ "${#THEIRS[@]}" -gt 0 ]; then
  echo "   these had changes of their own that are not committed, so they do not land with the"
  echo "   update's task and stay to be committed with those changes:"
  printf '     %s\n' "${THEIRS[@]}"
fi
if [ "${#GONE[@]}" -gt 0 ]; then
  echo "   settings the project had set and the standards no longer have; their values are"
  echo "   not carried — see what took their place in the template:"
  printf '     %s\n' "${GONE[@]}"
fi
if [ -n "$DROPPED" ]; then
  echo "   the standards no longer have these templates; the project's copies stay as they are:"
  printf '%s\n' "$DROPPED" | sed 's/^/     /'
fi
for file in "${RETIRED[@]}"; do
  [ ! -e "$file" ] || echo "   no script reads $file any more: remove it, the removal lands"\
" with the task"
done
PERMISSIONS=templates/review/project/settings.example.json
if ! git -C "$HERE" diff --quiet "$OLD" "$NEW" -- "$PERMISSIONS" 2>/dev/null \
   && git -C "$HERE" show "$NEW:$PERMISSIONS" >"$SCRATCH/new.json" 2>/dev/null; then
  git -C "$HERE" show "$OLD:$PERMISSIONS" >"$SCRATCH/old.json" 2>/dev/null \
    || echo '{}' >"$SCRATCH/old.json"
  cp .claude/settings.json "$SCRATCH/has.json" 2>/dev/null || echo '{}' >"$SCRATCH/has.json"
  ASKED="$(jq -rn --slurpfile old "$SCRATCH/old.json" --slurpfile new "$SCRATCH/new.json" \
    --slurpfile has "$SCRATCH/has.json" '
    def entries($list): (.[0].permissions[$list]? // []) | if type == "array" then . else [] end;
    ("allow", "deny", "ask") as $list
    | ($old | entries($list)) as $before | ($new | entries($list)) as $after
    | ($has | entries($list)) as $has
    | ($after - $before - $has) as $added
    | (if ($added | length) > 10
       then "     + \($list): \($added | length) entries, in .review/settings.example.json"
       else $added[] | "     + \($list): \(.)" end),
      (($before - $after - ($before - $after - $has))[] | "     - \($list): \(.)")' 2>/dev/null)" \
    || ASKED="     what it adds could not be told from .claude/settings.json: the template is"\
" .review/settings.example.json"
  if [ -n "$ASKED" ]; then
    echo "── the template of the agent's permissions changed. .claude/settings.json is the"
    echo "   user's to change: tell them what each line lets the loop do; the loop works without."
    printf '%s\n' "$ASKED"
  fi
fi
if [ "${#FAILED[@]}" -gt 0 ]; then
  echo "── not carried, the template could not be merged into the file — by hand:" >&2
  printf '     %s\n' "${FAILED[@]}" >&2
  exit 1
fi
echo "── next: the update is a task of its own for the loop — scope: $HERE and the files"\
" carried outside .review/"
