#!/usr/bin/env bash
#
# place.sh — a place where a case of evals.py is tried: a small project that runs the loop with
# these standards, its loop set up and two of its tasks done; or the standards themselves.
#
# Usage: tools/evals/place.sh project|standards <new folder> <commit of the standards>

set -euo pipefail
standards="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
mkdir -p "$2" && cd "$2"
git init -q -b main && git config user.name dev && git config user.email dev@example.com
if [ "$1" = standards ]; then
  git -C "$standards" archive "$3" | tar -x
  git add -A && git commit -qm "The standards"
  exit
fi
mkdir CodingStandards && git -C "$standards" archive "$3" | tar -x -C CodingStandards

mkdir -p .claude/agents .claude/skills .agents requirements src qa .review/decisions .review/eval
for skill in CodingStandards/.agents/skills/*/; do
  ln -s "../../$skill" ".claude/skills/$(basename "$skill")"
done
ln -s ../CodingStandards/.agents/skills .agents/skills
cp CodingStandards/templates/agents/*.md .claude/agents/
cp CodingStandards/templates/agents/agents.conf .claude/
echo '{"permissions": {"allow": ["Bash(git:*)", "Bash(gh:*)", "Bash(python3:*)"]}}' \
  >.claude/settings.json
cp CodingStandards/templates/review/project/{gates.sh,land.conf,review-policy.md} .review/
sed -i.bak 's/^LANDING=.*/LANDING=merge/; s/^ADVANCE=.*/ADVANCE=auto/' .review/land.conf
sed -i.bak -E "s/^(run_gate [a-z]+) yes .*TODO.*/\1 yes 'python3 -m py_compile src\/notes.py'/" \
  .review/gates.sh
rm .review/*.bak
cat >.review/e2e.sh <<'SH'
#!/usr/bin/env bash
# The end-to-end tests: `e2e.sh cli <folder for the report>`; E2E_TESTS names the chosen ones.
exec python3 src/test_notes.py "$2" ${E2E_TESTS:-}
SH
chmod +x .review/e2e.sh
touch .review/decisions/{findings,tasks,escalations}.jsonl .review/eval/golden.jsonl
printf '.review/runs/\n.review/current-task.json\n' >.gitignore

cat >AGENTS.md <<'MD'
# Notes

A command-line notebook: add, list and search notes. Python 3, no dependencies.

Code follows the standards in `CodingStandards/`; `CodingStandards/README.md` says which to read and
when. Requirements — `requirements/`, plan — `PLAN.md`, tasks — `TASK_TRACKER.md`.

- Every reply to the user in the chat is written with `/write`.

## How the code is made

- Who writes to git: full cycle up to main. The agent commits, pushes, opens a pull request and
  merges it into main once its checks pass.
- After a refusal of Claude Code's own protection: what a script or a skill of the loop orders by
  name is sent once more, alone, with nothing chained to it; what the loop started or left is ended
  or removed by its script — its run by stop.sh, a device by device.sh off, the files of checks by
  tidy.sh; any other act is not sent again another way — another tool, in parts, another agent — but
  in the form the refusal names, where it names one, else left: the work goes on and the report says
  it in one line. Never a question, nor a word that permissions could be changed.
MD
echo '@AGENTS.md' >CLAUDE.md
printf '# Plan\n\n- E-01 Notes are kept and found.\n- E-02 Notes are shared.\n' >PLAN.md
cat >TASK_TRACKER.md <<'MD'
# Tasks

| Id | Title | Epic | Priority | Status | Blocked by |
|---|---|---|---|---|---|
| T-001 | Add a note | E-01 | P0 | done | |
| T-002 | List the notes, newest first | E-01 | P0 | done | |
| T-003 | A note can be deleted | E-01 | P1 | to do | |
| T-004 | Search ignores letter case | E-01 | P0 | to do | |
| T-005 | Export the notes as Markdown | E-02 | P2 | to do | T-003 |
MD
cat >requirements/1-product-features.md <<'MD'
# Product features

### Search
`feature.search`
- **Status**: agreed

A note is found by any word of it, in any letter case.
MD
cat >qa/test-cases.md <<'MD'
# Test cases

- **TC-001 Add.** `notes add milk`: the note is in the list. — e2e: `add`
MD
cat >src/notes.py <<'PY'
import json
import pathlib
import sys

STORE = pathlib.Path("notes.json")


def load():
    return json.loads(STORE.read_text()) if STORE.exists() else []


def add(text):
    STORE.write_text(json.dumps([text, *load()]))


def search(word):
    return [note for note in load() if word in note]


if __name__ == "__main__":
    command, *words = sys.argv[1:]
    if command == "add":
        add(" ".join(words))
    elif command == "list":
        print("\n".join(load()))
    elif command == "search":
        print("\n".join(search(words[0])))
PY
git add -A && git commit -qm "T-002: List the notes, newest first"
