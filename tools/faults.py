"""Faults the loop's scripts had, or the nearest to them, put back by tools/whole-way.py --prove:
each must be seen on its way. One is added with the mend of each fault that got past the check. None
is taken out: where the scripts were rewritten, the text here is renewed, the fault stays the same.

name: (the way that must see it, the script, the text as it is, the text with the fault)
"""
import re
from pathlib import Path


def renamed_task():
    """Rename only the command in the current dispatcher, independent of adjacent lines."""
    source = (Path(__file__).resolve().parents[1] / "templates/review/lib/number.sh").read_text()
    label = r"(?m)(^[ \t]*|\|[ \t]*)1:task(?=[ \t]*[|)])"
    broken, count = re.subn(label, r"\g<1>1:tasks", source)
    if count != 1:
        # broken() reports an unmatched fixture without preventing the other checks.
        return "", ""
    # The text checker also sees a literal helper argument as a command. Keep
    # passing the same singular kind inside the renamed command.
    argument = r"""(\$\([\w-]+[ \t]+)(?:task|'task'|"task")(?=[ \t]*\))"""
    return source, re.sub(argument, r'\1"${1%s}"', broken)


# This module runs inside batch.sh. The joint scenario checks both outputs
# through that command, including the exact wrong verdict, on every run.
JOINT_FAULT = ("stops: joint failures", "batch_decisions.py",
               'action="repair" if key in repair', 'action="review" if key in repair')


FAULTS = {
    "the merge refuses a setting an update carried": (
        "an update of the standards", "common.sh",
        '          [ -n "$commit" ] && grep -qxF', '          false && grep -qxF'),
    "only the last setting an update carried is let through": (
        "an update of the standards", "common.sh",
        '[ -n "$commit" ] && grep -qxF -- "$file" <<<"$(carried_settings "$commit")"',
        '[ -n "$commit" ] && carried_settings "$commit" | grep -qxF -- "$file"'),
    "the landing leaves what an update carried": (
        "an update of the standards", "land.sh",
        '  CARRIED_SETTINGS="$(carried_settings)"', '  CARRIED_SETTINGS=""'),
    "half of a renamed file is committed": (
        "files", "common.sh", 'changed_names_z() { git diff --name-only --no-renames',
        'changed_names_z() { git diff --name-only -M'),
    "a script names the changed files its own way": (
        "one source of names", "land.sh", '$({ changed_names; changed_names --cached;',
        '$({ git diff --name-only; changed_names --cached;'),
    "a name in another alphabet is another name": (
        "files", "common.sh",
        'new_names() { git ls-files --others --exclude-standard -z -- "$@" | tr \'\\0\' \'\\n\'; }',
        'new_names() { git ls-files --others --exclude-standard -- "$@"; }'),
    "a file that became a folder cannot land": (
        "files", "land.sh", '&& [ ! -e "$file/.git" ] || COMMITTED', '&& false || COMMITTED'),
    "a binary file beside the tests' scripts hides what they say": (
        "files", "common.sh", "LC_ALL=C grep -av '^[[:space:]]*#'",
        "{ sleep 1; grep -v '^[[:space:]]*#'; }"),
    "a folder of the harness lands and is not reviewed": (
        "files", "common.sh", " ':(glob).review/e2e-*/**')", ")"),
    "the reviewer is not shown a new file": (
        "files", "task-run.sh", '  git -c core.quotePath=false diff "$DIFF_FROM" -- . "${NOT',
        '  git diff "$DIFF_FROM" -- . "${NOT'),
    "the merge forgets what the landing commits beside the scope": (
        "files", "common.sh", '        lands_beside_scope "$file" ||',
        '        is_harness "$file" ||'),
    "a refusal does not say what comes next": (
        "stops: another task's file", "common.sh", 'turn() {\n', 'turn() {\n  return 0\n'),
    "a script stops past the one way out": (
        "every stop names a next step", "pr-post.sh",
        '; say_next_step "$CODE"', ''),
    "the update stops past the one way out": (
        "an update of the standards", "../../../update.sh", 'die() { halt 1 "update.sh: $1"; }',
        'trap - EXIT; die() { echo "update.sh: $1" >&2; exit 1; }'),
    "work lands at a level without a pull request and is not asked for": (
        "the level on", "land.sh",
        '    [ "$WITH_RECORDS" != yes ] && is_record "$file" || TO_COMMIT+=("$file")',
        '    TO_COMMIT+=("$file")'),
    "the user is asked about the loop's own step": (
        "stops: no review", "common.sh", '  turn "${3:-loop}" "${4:-$WAY_ON}"\n',
        '  turn "${3:-user:beyond-agreed}" "${4:-$WAY_ON}"\n'),
    "the merge takes a setting changed by hand": (
        "stops: a setting by hand", "common.sh",
        '          [ -n "$commit" ] && grep -qxF', '          true || grep -qxF'),
    "the merge takes another task's file": (
        "stops: another task's file", "common.sh", '\noutside_scope() {\n',
        '\noutside_scope() {\n  cat >/dev/null; return 0\n'),
    "work that failed /qa is merged": (
        "stops: failed /qa", "common.sh", 'qa_failures_proven() {\n',
        'qa_failures_proven() {\n  return 0\n'),
    "work that is not what was asked is merged": (
        "stops: not what was asked", "publish.sh",
        '       refuse M11 "the work is not what $TASK_ID asks for: see above" ;;', '       : ;;'),
    "a red test does not stop the review": (
        "stops: a red test", "e2e-gate.sh", '     elif ($red | length) > 0 then "red"',
        '     elif false then "red"'),
    "no network is taken for a refusal": (
        "no network at the landing", "common.sh", 'connection_lost() {\n',
        'connection_lost() {\n  return 1\n'),
    "a second task cannot be merged after the first": (
        "two tasks", "common.sh", 'other_tasks_on() {\n', 'other_tasks_on() {\n  echo T-000\n'),
    "a landing after a review is refused": (
        "a second landing", "common.sh", 'qa_checked_this_work() {\n',
        'qa_checked_this_work() {\n  [ "$(git rev-list --count "$3..HEAD")" = 1 ] || '
        'refuse 7 "x"\n'),
    "the base that moved cannot be taken in": (
        "the base is taken in", "common.sh", 'qa_checked_this_work() {\n',
        'qa_checked_this_work() {\n  [ -z "$(git rev-list --merges "$3^..HEAD")" ] || '
        'refuse 7 "x"\n'),
    "the review does not see the owner's file that lands": (
        "other settings", "review.sh",
        '  { changed_names "$DIFF_FROM" -- "${RECORDS[@]}"; new_names "${RECORDS[@]}"; } | sort -u',
        '  :'),
    "the review lets through a finding that is at the threshold": (
        "findings, major, merge", "review.sh",
        'and $rank[$verdict.severity] >= $rank[$threshold])',
        'and $rank[$verdict.severity] > $rank[$threshold])'),
    "the review goes by the reviewer's severity, the later steps by the triage's": (
        "findings, major, push", "review.sh",
        'and $rank[$verdict.severity] >= $rank[$threshold])\n    | $verdict',
        'and $rank[$verdict.severity] >= $rank[$threshold])\n    | select($rank[($findings[0]'
        '.findings[] | select(.id == $verdict.finding_id)).severity] >= $rank[$threshold])\n'
        '    | $verdict'),
    "a finding nobody answered does not hold the step after the review": (
        "findings, blocker, push", "common.sh",
        '  [ "$count" -eq 0 ] || refuse 4 "$count accepted finding(s)',
        '  true || refuse 4 "$count accepted finding(s)'),
    "a finding sent up and not answered lands": (
        "findings, nit, push", "common.sh",
        '  [ "$count" -gt 0 ] || return 0\n  [ -f "$answers" ] || \\\n',
        '  return 0\n  [ -f "$answers" ] || \\\n'),
    "a documented Python option disappears": (
        "the texts name what is there", "permissions.py",
        '.add_argument("--install",', '.add_argument("--renamed-install",'),
    "a text for agents names an option the script takes no more": (
        "the texts name what is there", "publish.sh",
        '    --check)     MODE=check; shift ;;', '    --look)      MODE=check; shift ;;'),
    "a text for agents names a command the script has no more": (
        "the texts name what is there", "number.sh",
        *renamed_task()),
}
