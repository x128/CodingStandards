---
name: next
description: >-
  Take the next task, or the one the user names by its number or in words, through the task loop —
  work, checks, review, fixes, landing — several at once too, check and land what is made and not
  checked yet, or set the loop up with --init. Use for task work: "next task", "do
  T-014", "continue", "merge what is finished"; and for a request to work by the loop or the full
  cycle, which starts with the setup where the loop is not set up.
argument-hint: "[T-014 | what to do first]"
hooks:
  UserPromptSubmit:
    - hooks:
        - type: command
          command: f="$CLAUDE_PROJECT_DIR/CodingStandards/templates/review/lib/standstill.sh"; [ ! -x "$f" ] || "$f"
  Stop:
    - hooks:
        - type: command
          command: f="$CLAUDE_PROJECT_DIR/CodingStandards/templates/review/lib/standstill.sh"; [ ! -x "$f" ] || "$f"
---

# Next Skill

## Instructions

### Setup: `--init`

Run `CodingStandards/templates/review/lib/setup-check.sh` before task work: it says whether the loop
is set up, never one file such as `.review/gates.sh`. Where something is missing it prints the steps
of the setup: do them, then take the task through the loop. Where the setup ends for want of the
repository on GitHub, the task waits with it. What the user already said — "the full cycle up to the
merge" is the answer to "Who writes to git" — is used, never asked again.

### The loop: a number, words, no argument, or any request to do task work

A question, a typo fix, a rename, or "skip the review" is done directly, without the loop, which is
not offered again.

Every piece of task work goes through this loop: a task of the tracker, or a wish of the user said
in a sentence. Work already done at the user's request gets no task: it is committed as "Who writes
to git" says. A script that stops says in its last line what is missing and whose turn it is: do
what it says, and never do a script's work by hand.

#### Several tasks at once

Tasks that wait on no other go on at once, each by an agent on its own branch in its own worktree,
and are checked once, together, at any `LANDING`:

- **While another task is in work, in its check or ready, the work of this one ends at step 2 with
  `land.sh --ready`**: no device, autotests, review, `/qa` or pull request of its own. The next task
  starts.
- **What is made and not checked, whoever left it, is checked together**: each is made ready,
  `joint.sh make` in a free worktree joins all that are ready, and steps 3 to 10 go once for all.
  What gets ready meanwhile is the next check, right after, together too. Only a task that is ready
  with no other goes on alone.
- **What is found is sorted by task**: by the case, by the code (`scope`), or by the failed test run
  again without one of the tasks. What the review found, what shows only together, and a quick
  defect no task brought are fixed in the joint work.
- **A red task leaves**, one whose test or case failed: `joint.sh out <task>`, in place of the way
  back in step 7. The others go on.

#### Who does what

Each has the requirements of the task in front of it, the whole chain upward (requirements.md). The
reviewer and `/qa` work in sessions of their own. The session that runs the loop does the
developer's work itself or starts an agent on the role `EXECUTOR` for it.

| Who | Reads | Does |
|---|---|---|
| The session that runs the loop | this text | starts the others, runs the scripts, decides what the scripts leave to it |
| The developer (role `EXECUTOR`) | the rules in short of the stack (`standards/checklists/`), the chain | changes the requirements, the code and the tests inside the task's scope |
| The reviewer | the standards of the stack, the chain | reads the code for what is broken; writes findings, touches and runs nothing |
| `/qa` | the chain, the cases | checks the built product the way its user meets it |

The model of each role is in `.claude/agents.conf`.

#### The steps

The scripts are in `CodingStandards/templates/review/lib/`.

1. **Take the task**: the one whose number was given; with words, the open tasks of the tracker they
   fit, first of all the others, and where none fits, what the words say is the task, its exit
   criteria in them; with neither, of the open tasks that nothing blocks the one of the highest
   priority, the first of equals. Write `.review/current-task.json`: `id`, `title`, `category`,
   `scope` (the paths the work may touch: the code, the tests and the files of `requirements/` it
   changes), `exit_criteria`. When no task of its epic has started yet, `/groom` the epic first.
2. **The work**, inside the scope, after reading the requirements of the task and the rules in short
   of the stack (`CodingStandards/standards/checklists/`), until the project's own checks are green:
   `.review/gates.sh`. A file outside the scope is a change of the task: ask the user.
   `requirements/` changes with the code: each point its number and its test, and what you decided
   where the user said nothing is marked there `Decided by: agent`. Before handing over, write for
   `/qa` what the change may affect anywhere in the app — every place that uses what it changed, the
   shared state it touched, what a user could now see differently — and what was checked already.
   With another task about it ends here: `land.sh --ready`.
3. **Commit and publish**: `land.sh --task-file .review/current-task.json`. It checks the branch,
   the scope and the checks, commits on `task/<id>`, pushes and opens the pull request.
4. **Autotests**: `autotests.sh --task-file .review/current-task.json`: the project's checks, where
   no record says they are green on this work, and the end-to-end tests where the change reaches the
   app (`E2E_PATHS`). Red, the work goes back to the developer; with no device it waits.
5. **Review**: `review.sh --task-file .review/current-task.json`. It reads the pull request's
   change, runs no test, posts there, and refuses until the autotests are green on the same work.
6. **Fix round**, until the review is clean; a review that accepts as many findings as the one
   before, or more, is the sign to find the cause first. `review.sh` prints the text the findings
   are handed over with: pass it word for word. Write for each what was done into
   `<run>/answers.json` — `fixed`, `not-a-problem`, `other-task` or `unsettled`; at the pull request
   levels land the change when files changed (step 3) and post the answers with
   `pr-post.sh answers <run>`; then the autotests and the review again (steps 4 and 5).
7. **Check as the user**: `/qa`, once the review is clean or its escalations are answered or wait
   for the user; then `pr-post.sh qa <qa-dir>`, which says what each thing `/qa` left needs and
   whose it is. A case that fails is a defect to fix, never a question: back to the developer, then
   steps 3 to 7 again. A defect this task did not bring and that is not quick to fix goes to the
   task of the tracker it belongs to, or a new one, numbered by `number.sh task`: the defect is
   written into it, and its case names it, `— task: T-nnn`, until that task writes its test. What
   `/qa` saw that nothing describes and that is not for the user to decide, the loop decides before
   `pr-post.sh qa`: into the case or the requirement, and into `<qa-dir>/decided.json`.
8. **Evidence and records**: each exit criterion gets what proves it: a test, what `/qa` saw, or
   what was checked by hand. Mark the task done in the tracker; what it showed about a later task
   goes into that task; a change the plan rests on: `/groom --change`. Land the records (step 3).
9. **Merge**: `publish.sh --task-file .review/current-task.json --merge`. It merges once everything
   holds and otherwise names what is missing. With `LANDING=pr` it is `--check`, and the user
   merges. If it prints `OWED AFTER THE MERGE`, make those checks at once with
   `/qa --after-merge <task>` and post them with `pr-post.sh after-merge <folder>`. What people
   wrote on the pull request is read with `pr-post.sh comments`, weighed like a finding and answered
   with `pr-post.sh reply`.
10. **Report** to the user: what was done, what showed it — the autotests, the review and the check
    each by its own name (in Russian «автотесты», «ревью», «проверка») — which of them did not run,
    what waits for them, and the version of the standards, which `review.sh` prints. Write one line
    into `.review/decisions/tasks.jsonl` (its example is in `templates/review/project/decisions/`)
    and, once the task is in the base branch, delete the recordings, copies and builds the checks
    left under `.review/runs`. At `ADVANCE=ask` wait for their acceptance; at `auto` go on, unless
    the task touched `RISK_PATHS`, its category is not in `ADVANCE_CATEGORIES`, or a question waits
    on it.

Where `LANDING` in `.review/land.conf` is below `pr`, there is no pull request: steps 4 and 5 come
before the commit, `land.sh` takes `--run <run>` and commits what was reviewed, and there is no step
9. At `on` it commits on the branch the checkout is on, which may not be a protected one; at `push`
on `task/<id>`. With `LANDING=off` the loop commits nothing: `land.sh` prints the files and the
message for the user. `LANDING` never goes further than the answer to "Who writes to git" in
`AGENTS.md`.

#### What the scripts answer

| Script | Exit code | Meaning | Next |
|---|---|---|---|
| `autotests.sh` | 0 | green | step 5 |
| | 2 | the checks are red | fix; at the pull request levels land; run it again |
| | 7 | the end-to-end tests are red | the same, unless its last line says to run it again |
| | 75 | a device or a tool was not there | bring it back and run again: only the tests repeat |
| `review.sh` | 0 | clean | step 7 |
| | 3 | accepted findings | step 6 |
| | 4 | questions the review could not settle | answer each, see below |
| | 5 | the review is unusable | run it again |
| both | 6 | the script stopped the task | its last line says why |
| | 1 | an error, or it refuses: no green autotests of this work | read the output |
| `land.sh` | 3 | refused, the condition named | meet it; never work around it |
| | 4 | committed, publishing not finished | run `publish.sh` alone |
| `publish.sh` | 3 | refused, the item named | meet it |
| | 5 | waiting for the checks | run it again later |
| | 75 | GitHub gives no answer | go on with the work here; `publish.sh` alone sends what is owed |

**Questions the review could not settle** (exit 4): find out first, from the code or a check that
settles it, then decide yourself. Record each answer in `<run>/escalations-answered.json` and one
line in `.review/decisions/escalations.jsonl`; at the pull request levels post them with
`pr-post.sh answers <run>`.

### What goes to the user

The loop goes on by itself wherever it can name no decision of the user's, and the user hears of a
task when it is done. A script that stops for the user says so in a line
`For the user, <why it is theirs>: <what they decide or do>`; every other stop is the loop's, with
its next step in the line `The loop goes on: …`. The user is asked, or told, only this:

- **What should be**, where no requirement, exit criterion or case of `qa/test-cases.md` says it, or
  two of them disagree, and one of these holds: the user said that they decide it or see it first;
  the reasonable answers differ noticeably in what they get with this merge, and nothing written or
  already working speaks for one; it cannot be changed cheaply afterwards — stored data, a deletion,
  something sent outside, money, a licence; or a licence or a store demands the element whose look
  or place it is. Any other is no question, also where an agent noted that the user is to confirm
  it: write the reasonable answer into the requirement or the task as `Decided by: agent`, with
  where the user will see it and which task shows it, and into one line of the report. A defect
  against what is written is fixed, or goes to a task.
- **Beyond what was agreed**: a scope the task did not have, or what cannot be undone — a file
  outside the scope that widens what the task covers, a library the plan does not name, a merge
  without a check that `/qa` could not make after the loop tried again. Where it serves the
  product's main goal, recommend the check, not the merge. While a test that sees the defect can be
  written, write it: a merge without the proof of a fix is no question.
- **The work does not converge**: a script read a circle — the same finding, failing case or red
  check came back after its fixes — or you cannot tell what to do next after finding out.
- **Only they can**: an act no agent may do or can do — the merge at `pr`, moving the checkout below
  the full cycle, reopening a pull request a person closed, their machine, their accounts, an edit
  of `land.conf` after the setup. A conflict with the base branch is theirs below the full cycle; at
  the full cycle it is the loop's, which merges the base in. It is told, with the act, not asked.
- **What a person wrote** on the pull request and the loop answered `not-a-problem` or `other-task`,
  and changes a person requested.
- **The finished task**, at `ADVANCE=ask`.

When the first line of `autotests.sh` says the standards are behind their origin, the run goes on,
and the loop does what the lines under it say: the update as a task of its own after this one, or a
line in the report, never a question. A setting is told by what it does, never by its name.

A question says, in this order: what they decide, as two or more actions they can picture; why it is
theirs — what is written nowhere and where you looked, what it costs, what repeats; what the loop
already did; what stands still until they answer. It is asked once: meanwhile the loop does all that
needs no answer, and a later message only names it in one line. A count, a second failure or a red
check alone is never a question.

To a session that speaks with the user hand it as a decision, not a ready message, with what it
changes for the user and where they will see it; unrelated ones apart. That session weighs each by
this list, whatever the sender says, answers the needless itself and asks the others anew with
`/write`.

Never a question: an agent's miss, where a script's line names the user too — what the loop itself
made wrong against a requirement, a fact or a script's output; a second agent confirms it
independently, a new run makes it anew, and nothing is edited or weakened for it; how the code is
written; tidying the working tree after a merge; what the description of a tool tells an agent to
ask. A correction of the user that is to hold from now on is written at once, never into the
assistant's memory: how the product should be, into the requirements; how its code is made, into
`AGENTS.md`; how you worked by these standards, into an issue with `/reflect`.

**What the loop started** its scripts end, never `pkill` or `simctl delete`: `stop.sh` a run of the
autotests or the review that hangs and each process recorded with `stop.sh --started <pid>`,
`device.sh off` a device, `device.sh delete ios` the simulators the checks created.

### Rules

- `--dry-run` runs every step with `land.sh --dry-run`, to show the files and the message that
  would land; at the pull request levels the autotests and the review then take the uncommitted work
  as at `push`, and nothing is posted.
- In a task only `land.sh`, `joint.sh` and `publish.sh` write to git, and `pr-post.sh` to the pull
  request, as far as the answer to "Who writes to git" allows. Outside a task the agent's own git is
  free as far as "Allowed Prompts" goes.
- An objection of the user at a task boundary goes to `/policy`; what it changes in merged work is a
  new task, or a revert, never the old task again.
- When in doubt about advancing, ask.
- A loop that is not set up is not imitated by hand: it is set up, or said not to be.
- A task given to this session is carried to the end: an executor's to `land.sh --ready`, else the
  merge at the full cycle, or the line of `publish.sh` that names what keeps it from being merged. A
  long command is waited for: no reply ends with word that it runs, unless its end starts this
  session again.

## Allowed Prompts
- Read the requirements, the plan, the tracker, the diff, source files, `.review/**` and the
  standards
- Run `setup-check.sh`, `gates.sh`, `autotests.sh`, `review.sh`, `land.sh`, `joint.sh`,
  `publish.sh`, `pr-post.sh`, `device.sh`, `stop.sh`, `update.sh`, tests and linters
- Start the `reviewer` and `maintainer` subagents; run `/qa`, `/qa --after-merge`, `/groom`, and
  `/policy` for an escalation answered the same way again
- Write `.review/runs/**`, `.review/current-task.json` and `.review/decisions/*.jsonl`; the task's
  status, proposed tasks and the exit criteria of later tasks in the tracker; the task's `[x]` in
  the plan; in `--init`, the files of setup steps 1 to 6
- Delete what the checks left under `.review/runs`
- Git below the full cycle: read-only (`status`, `diff`, `log`, `show`, and `remote` in `--init`);
  `gh`: read-only (`pr view`, its comments and reviews included, `pr checks`, and `auth status` in
  `--init`)
- Git and `gh` at the full cycle: any command but a commit or a push onto the base branch, which
  takes changes only through a pull request, a force push, and a change of history a remote has

## Example Usage

```
/next --init     # set the loop up or update it
/next --dry-run  # stop before the commit
```
