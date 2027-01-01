#!/usr/bin/env bash
#
# standards-issue.sh — files an issue against these standards in the private repository where
# their owner keeps them: the standards are public, and an issue tells of the owner's projects.
# Which repository it is, is a setting of the machine, written in no file of a repository:
#
#   git config --global standards.issues <owner>/<repository>
#
# Usage, from a project or from the standards themselves:
#   standards-issue.sh                           the repository, and its open issues by title
#   standards-issue.sh <title> <body.md>         files a new issue
#   standards-issue.sh <number>                  the text of one
#   standards-issue.sh --to <number> <body.md>   the same cause again: its whole text anew, with
#                                                this case in it; no comment is added
#   standards-issue.sh --close <number> <result.md>
#                                                after the merge: closes it with the result and the
#                                                version; it is not opened again, what is left is
#                                                a new issue
# What is filed passes overfit.py first: an issue that fits only its own case is not filed.
# The version of the standards is written under what is sent.
# Exit: 0 — done, the link is the last line; 1 — nothing was sent, and why

set -uo pipefail
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step
standards="$(cd "$LIB_DIR/../../.." && pwd)"
stop() {
  halt 1 "NOT FILED — $1" "${2:-loop}" "${3:-mend what it names and file it again; where that "\
"cannot be now, the report gives the text of the issue, and the work goes on}"
}

if ! repository="$(git config --get standards.issues)" || [ -z "$repository" ]; then
  if [ "${1:-}" = --close ]; then
    stop "no repository is set for the issues about the standards" loop \
      "keep the result and retry --close after verifying the original standards.issues setting"
  fi
  stop "no repository is set for the issues about the standards" loop \
    "keep the draft private. Agent: inspect git config --global standards.issues and the local "\
"setting. Report the missing setting. Never guess a target. "\
"Use create-issue --resume here when access returns and continue other work"
fi
if [ -n "${STACK_ISSUES:-}" ] && [ "$repository" != "$STACK_ISSUES" ]; then
  stop "the issue repository changed during the stack merge"
fi
seen="$(gh repo view "$repository" --json visibility -q .visibility 2>/dev/null)" \
  || stop "GitHub does not show $repository: is the name right, is gh signed in?"
[ "$seen" != PUBLIC ] || stop "$repository is public, and an issue tells of the owner's projects"

usage="usage: standards-issue.sh [<number> | [--to <number> | --close <number> | <title>] <file.md>]"
case "$#" in
  0) echo "$repository"
    gh issue list -R "$repository" --limit 200 --json number,title \
      -q '.[] | "#\(.number) \(.title)"'
    exit ;;
  1) gh issue view "$1" -R "$repository" --json title,body -q '"# " + .title + "\n\n" + .body'
    exit ;;
  2) set -- new "$@" ;;
  3) [ "$1" = --to ] || [ "$1" = --close ] || stop "$usage" ;;
  *) stop "$usage" ;;
esac
[ -s "$3" ] || stop "$3 is empty or not there"
body="$(cat "$3"; printf '\nThe standards: %s (%s)' "$(cat "$standards/VERSION")" \
  "$(git -C "$standards" rev-parse --short HEAD 2>/dev/null)")"
check_private() {
  [ "$(gh repo view "$repository" --json visibility -q .visibility 2>/dev/null)" = PRIVATE ] ||
    stop "could not confirm a private destination before sending"
}
if [ "$1" = --close ]; then
  check_private
  gh issue close "$2" -R "$repository" --comment "$body" || stop "GitHub did not take it"
  exit
fi
"$standards/templates/review/lib/overfit.py" "$3"
case $? in
  0) ;;
  3) stop "it answers one case: look for the cause again, from what the gate says above" ;;
  *) stop "the gate against a change that fits one case gave no verdict" ;;
esac
check_private
if [ -n "${STANDARDS_REPORT_TARGET:-}" ]; then
  [ "$repository" = "$STANDARDS_REPORT_TARGET" ] && [ "$seen" = PRIVATE ] ||
    stop "private destination changed"
  echo "SUBMITTING REPORT" >&2
fi
if [ "$1" = --to ]; then
  gh issue edit "$2" -R "$repository" --body "$body" || stop "GitHub did not take it"
else
  gh issue create -R "$repository" --title "$2" --body "$body" || stop "GitHub did not take it"
fi
