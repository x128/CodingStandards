#!/usr/bin/env bash
#
# update.sh — moves the project's copy of the standards to the head of their origin and
# carries what changed in the templates into the files the project copied out of them.
#
# Run from the project's root, manually or as a separate task at full delivery:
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
# The first run in a project's copy of the standards turns the copy's hooks on (.githooks),
# where the copy has none of its own: from then on their commit moved by hand — a checkout
# or a pull inside the copy, git submodule update --remote — runs this script too.
#
# A run remembers in the copy's own configuration which revision it carried to
# (update.carried). The next one, where that move was not committed, carries from the
# committed file again and lays over it what the user changed since: the lines the earlier
# run brought would otherwise stand against the template's as the project's own. Whether a
# file is that run's work with changes, or the committed one with changes, is told by which
# of the two it is nearer to.
#
# Only an already committed full delivery choice carries the routine Claude permissions.
# Other levels keep their restrictions and see changes in the example as a notice.

# What the standards do that the project's own files do not let them do yet (area_lacks,
# common.sh) is part of the update's task, or a task before any other where nothing is updated.
#
# A path into the standards that a file of the project names and that the new revision no longer
# has is listed with its line: a pointer to nothing is no rule.
#
# The links of the skills, where the project has them, follow: one to a skill the standards no
# longer have is removed, and a skill new in them is linked. One the project dropped stays dropped.
#
# The update is a task of its own for the loop: its scope is the standards' folder and the
# files carried outside .review/. land.sh takes the loop's settings under .review/ into
# that task's commit as this script left them, and in no other shape (carried_settings,
# common.sh): one that had changes of its own, not committed, stays the user's to commit,
# and the script names it.
#
# Usage: update.sh [--check-release | --release <selection>]
# Exit:  0 — carried, or nothing to update; 1 — it could not, and says why
#
# Requires: git, jq >= 1.6

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/templates/review/lib" && pwd)" || exit 1
# shellcheck source=templates/review/lib/common.sh
. "$LIB_DIR/common.sh"
names_next_step

die() { halt 1 "update.sh: $1"; }

case "$#:${1:-}" in
  0:|1:--check-release|2:--release) ;;
  *) die "usage: update.sh [--check-release | --release <selection>]" ;;
esac
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "not inside a git repository"
cd "$ROOT" || exit 1
HERE="$(standards_here)" || die "the standards are not a repository inside this project"
OLD="$(git rev-parse -q --verify "HEAD:$HERE" 2>/dev/null)" \
  && git -C "$HERE" cat-file -e "$OLD^{commit}" 2>/dev/null \
  || die "the project's HEAD records no revision of $HERE/ — it is no submodule there, so "\
"there is nothing to compare the templates with"
NEW="$(git -C "$HERE" rev-parse -q --verify HEAD)" || die "$HERE/ has no commit checked out"
if [ "$#" -gt 0 ]; then
  if [ "$1" = --check-release ]; then
    python3 -B "$LIB_DIR/release_notes.py" check "$HERE" || echo "Continue other work."
    exit 0
  fi
  state=$(git status --porcelain --ignore-submodules=none) || die "cannot verify project state"
  git config --get standards.pin >/dev/null
  [ "$?" = 1 ] && [ "$OLD" = "$NEW" ] && [ -n "$2" ] &&
    [ "$(landing_level .review/land.conf)" = merge ] &&
    git ls-files --error-unmatch .review/land.conf >/dev/null &&
    [ -z "$state" ] ||
    die "automatic update needs a clean, unpinned full-delivery project"
fi
# From here on the commit of the standards moved by hand carries the templates too.
if [ "$#" -eq 0 ] && [ -x "$HERE/.githooks/post-checkout" ] \
   && [ -z "$(git -C "$HERE" config --local core.hooksPath 2>/dev/null)" ] \
   && [ -z "$(ls "$(git -C "$HERE" rev-parse --absolute-git-dir 2>/dev/null)/hooks" \
                2>/dev/null | grep -v '\.sample$')" ] \
   && git -C "$HERE" config --local core.hooksPath .githooks 2>/dev/null; then
  echo "── from now on $HERE/'s commit moved by hand carries the templates too"\
" ($HERE/.githooks)"
fi

# What the project lacks for what the standards do (area_lacks, common.sh), a line each. The
# template of the harness as it was copied is the setup's to fill in, and says so itself.
LACKS=""
cmp -s .review/e2e.sh "$HERE/templates/review/project/e2e.sh" \
  || LACKS="$(area_lacks | sed 's/^/     /')"

check_delivery_permissions() {
  if [ -d .claude/skills ] && [ -f .review/land.conf ] \
     && [ "$(landing_level .review/land.conf)" = merge ] && [ -f "$LIB_DIR/permissions.py" ]; then
    local committed
    committed="$(mktemp)" || return 1
    git show HEAD:.review/land.conf >"$committed" 2>/dev/null || :
    local level
    level="$(landing_level "$committed")"
    rm -f "$committed"
    if [ "$level" = merge ]; then
      echo "── installing Claude permissions for the full delivery cycle"
      if python3 "$LIB_DIR/permissions.py" --install; then
        echo "── include changed .claude/settings.json and .review/command-guard.py in the update and restart Claude"
      else
        echo "── Claude delivery still needs setup step 6"
      fi
    else
      python3 "$LIB_DIR/permissions.py" || echo "── finish setup step 6 before delivery"
    fi
  fi
}

if [ "$NEW" = "$OLD" ]; then
  [ -z "$(git -C "$HERE" status --porcelain 2>/dev/null)" ] \
    || die "$HERE/ has changes of its own; the standards are never edited in place"
  GIT_TERMINAL_PROMPT=0 git -C "$HERE" fetch -q 2>/dev/null \
    || die "the origin of $HERE/ gives no answer"
  # The head of the origin as it is now: a default branch renamed there is followed.
  GIT_TERMINAL_PROMPT=0 git -C "$HERE" remote set-head origin -a >/dev/null 2>&1
  NEW="$(git -C "$HERE" rev-parse -q --verify origin/HEAD)" \
    || die "the origin of $HERE/ names no head"
  if [ "${1:-}" = --release ]; then
    NEW=$(python3 -B "$LIB_DIR/release_notes.py" check "$HERE" "$2") ||
      die "release unavailable or changed; keep working on other tasks"
  fi
  if [ "$NEW" = "$OLD" ]; then
    link_skills "$HERE" || die "could not link skills"
    check_delivery_permissions
    echo "── the standards in $HERE/ are at the head of their origin; nothing to update"
    [ -z "$LACKS" ] || printf '%s\n' "── but one task comes before any other, since until it is"\
" done every change waits for all the end-to-end tests:" "$LACKS"
    exit 0
  fi
  git -C "$HERE" merge-base --is-ancestor "$OLD" "$NEW" 2>/dev/null \
    || die "the head of the origin of $HERE/ does not hold the project's revision"
  # The hook would carry here what the new revision carries below.
  git -C "$HERE" -c core.hooksPath=/dev/null checkout -q --detach "$NEW" \
    || die "$HERE/ could not be moved to $NEW"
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
trap 'CODE=$?; rm -rf "$SCRATCH"; say_next_step "$CODE"' EXIT
# The revision an earlier run carried to from the same one, the move not committed since.
EARLIER="$(git -C "$HERE" config --local update.carried 2>/dev/null)"
case "$EARLIER" in "$OLD "*) EARLIER="${EARLIER#* }" ;; *) EARLIER="" ;; esac
# A file the project keeps under the name or in the place of before goes where the scripts
# and the roles look now, with what the project wrote in it: a blank template beside the
# project's policy would hide it, and the roles' settings would be the template's.
# In how many lines two files differ.
lines_apart() { diff "$1" "$2" 2>/dev/null | grep -c '^[<>]'; }
name_before() {
  case "$1" in
    .review/review-policy.md) echo .review/REVIEW_POLICY.md ;;
    .claude/agents.conf) echo .review/agents.conf ;;
    *) echo "$1" ;;
  esac
}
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
moved_first "$(name_before .review/review-policy.md)" .review/review-policy.md
moved_first "$(name_before .claude/agents.conf)" .claude/agents.conf
[ ! -f .review/REVIEW_POLICY.md ] || echo "── .review/REVIEW_POLICY.md and"\
" .review/review-policy.md are both there: the scripts read the second"
CARRIED=()
KEPT=()
THEIRS=()
GONE=()
FAILED=()
while IFS=$'\t' read -r template file; do
  # Also a template the earlier run carried and that is now as the project's HEAD has it.
  ! git -C "$HERE" diff --quiet "$OLD" "$NEW" -- "$template" 2>/dev/null \
    || { [ -n "$EARLIER" ] \
         && ! git -C "$HERE" diff --quiet "$OLD" "$EARLIER" -- "$template" 2>/dev/null; } \
    || [[ " ${MOVED[*]:-} " == *" $file "* ]] || continue
  mine="$file"
  [ -f "$file" ] || mine=""
  # After an earlier run whose move was not committed the file is what that run made of
  # the committed one, with what the user changed since. It is carried from the committed
  # one again, and the user's changes are laid over: the lines the earlier run brought
  # would otherwise stand against the template's as the project's own. A file that is the
  # committed one — the earlier run's work taken back —, or is nearer to it than to what
  # that run made, is carried as any other; one that run made and the user took out stays
  # out.
  again=false
  edited=false
  if [ -n "$EARLIER" ]; then
    committed=""
    for before in "$file" "$(name_before "$file")"; do
      git show "HEAD:$before" >"$SCRATCH/committed" 2>/dev/null || continue
      committed="$SCRATCH/committed"
      break
    done
    if carried_over "$HERE" "$OLD" "$EARLIER" "$template" "$committed" \
         >"$SCRATCH/earlier" 2>/dev/null; then
      if [ -z "$mine" ]; then
        [ -n "$committed" ] || continue
      elif cmp -s "$SCRATCH/earlier" "$file"; then
        again=true
      elif [ -n "$committed" ] && cmp -s "$committed" "$file"; then
        :
      elif [ "$(lines_apart "$SCRATCH/earlier" "$file")" \
             -le "$(lines_apart "${committed:-/dev/null}" "$file")" ]; then
        again=true
        edited=true
      fi
    fi
  fi
  if [ "$again" = true ]; then
    carried_over "$HERE" "$OLD" "$NEW" "$template" "$committed" >"$SCRATCH/carried"
    status=$?
    if [ "$status" -eq 0 ] && [ "$edited" = true ]; then
      cp "$SCRATCH/carried" "$SCRATCH/fresh" || status=1
      case "$template" in
        *.conf)
          conf_carried_over "$SCRATCH/earlier" "$file" "$SCRATCH/fresh" \
            >"$SCRATCH/carried" 2>"$SCRATCH/dropped" || status=1
          CARRY_DROPPED="$CARRY_DROPPED$(tr '\n' ' ' <"$SCRATCH/dropped")" ;;
        *)
          git merge-file -p -q "$file" "$SCRATCH/earlier" "$SCRATCH/fresh" \
            >"$SCRATCH/carried" 2>/dev/null
          merged=$?
          if [ "$merged" -gt 0 ] && [ "$merged" -lt 128 ]; then
            CARRY_KEPT=true
            git merge-file -p -q --ours "$file" "$SCRATCH/earlier" "$SCRATCH/fresh" \
              >"$SCRATCH/carried" 2>/dev/null
            merged=$?
          fi
          [ "$merged" -eq 0 ] || status=1 ;;
      esac
    fi
  else
    carried_over "$HERE" "$OLD" "$NEW" "$template" "$mine" >"$SCRATCH/carried"
    status=$?
  fi
  case "$status" in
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
        if [ "$again" = true ]; then
          [ "$edited" = false ] || is_harness "$file" || is_record "$file" \
            || THEIRS+=("$file")
        else
          [ -z "$mine" ] || is_harness "$file" || is_record "$file" \
            || { git show "HEAD:$file" 2>/dev/null | cmp -s - "$file"; } || THEIRS+=("$file")
        fi ;;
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
# The skills: a folder of links to them in the project follows what the standards have.
skills_at() { git -C "$HERE" ls-tree --name-only "$1:.agents/skills" 2>/dev/null | grep -v '\.md$'; }
for folder in .agents/skills .claude/skills; do
  [ ! -L "${folder%/*}" ] && [ ! -L "$folder" ] || continue
  links="$(find "$folder" -maxdepth 1 -type l -lname "../../$HERE/.agents/skills/*" 2>/dev/null)"
  [ -n "$links" ] || continue
  while IFS= read -r link; do
    [ -e "$link" ] || { rm -f "$link" && CARRIED+=("$link — the standards no longer have it"); }
  done <<<"$links"
  while IFS= read -r skill; do
    [ -z "$skill" ] || [ -e "$folder/$skill" ] || [ -L "$folder/$skill" ] \
      || { ln -s "../../$HERE/.agents/skills/$skill" "$folder/$skill" \
        && CARRIED+=("$folder/$skill"); }
  done < <(comm -13 <(skills_at "$OLD" | sort) <(skills_at "$NEW" | sort))
done
link_skills "$HERE" || die "could not link skills"
DROPPED="$(cd "$HERE" && changed_names --diff-filter=D "$OLD" "$NEW" -- \
  templates/review/project templates/agents 2>/dev/null \
  | grep -v -e '/REVIEW_POLICY\.md$' -e '^templates/review/project/agents\.conf$')"

VERSION="$(git -C "$HERE" show "$NEW:VERSION" 2>/dev/null | head -n 1 | tr -d '[:space:]')"
VERSION_WAS="$(git -C "$HERE" show "$OLD:VERSION" 2>/dev/null | head -n 1 | tr -d '[:space:]')"
echo "── the standards in $HERE/ moved from ${OLD:0:7} to ${NEW:0:7}"\
"${VERSION:+, version ${VERSION_WAS:+$VERSION_WAS → }$VERSION}"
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
check_delivery_permissions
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
# What the project's own texts name in the standards and is not there any more.
DEAD="$(git grep --untracked -InoE "$HERE/[A-Za-z0-9_./-]+[A-Za-z0-9_]" -- . ":!$HERE" ":!.review/runs" \
    2>/dev/null | while IFS=: read -r file line path; do
      inside="${path#"$HERE"/}"
      ! git -C "$HERE" cat-file -e "$OLD:$inside" 2>/dev/null \
        || git -C "$HERE" cat-file -e "$NEW:$inside" 2>/dev/null || echo "$file:$line: $path"
    done)"
if [ -n "$DEAD" ]; then
  echo "── these name what the standards no longer have: take each out or name what took its place;"
  echo "   a skill is called by its name and needs no path. Files outside .review/ join the scope:"
  printf '%s\n' "$DEAD" | sed 's/^/     /'
fi
git -C "$HERE" config --local update.carried "$OLD $NEW" 2>/dev/null
if [ "${#FAILED[@]}" -gt 0 ]; then
  echo "── not carried, the template could not be merged into the file — by hand:" >&2
  printf '     %s\n' "${FAILED[@]}" >&2
  exit 1
fi
if [ -n "$LACKS" ]; then
  echo "── next: the update is a task of its own for the loop, before any other — scope:"\
" $HERE, the files carried outside .review/ and those named here. It is done when this is too,"\
" since until then every change waits for all the end-to-end tests:"
  printf '%s\n' "$LACKS"
else
  echo "── next: the update is a task of its own for the loop — scope: $HERE and the files"\
" carried outside .review/"
fi
