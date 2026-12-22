---
name: next
description: >-
  Take the next task, or the one the user names by its number or in words, through the task loop —
  work, checks, review, fixes, landing — or set the loop up with --init. Use for task work: "next
  task", "do T-014", "continue"; and for a request to work by the loop or the full cycle, which
  starts with the setup where the loop is not set up.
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

Runs the task loop on one task at a time — the work, the checks, the review, the fixes, the
landing — and shows the finished task to the user; or sets the loop up in a project that has none.
Without a tracker a task is what the user asked. The steps that need judgment live here; the fixed
ones are scripts: `gates.sh` for the checks, `autotests.sh` for the checks with the end-to-end
tests, `review.sh` for review and triage, `land.sh` for the commit, `publish.sh` for the push, the
pull request and the merge, `pr-post.sh` for what the loop writes on the pull request. The loop
calls them and never does their work by hand.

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
to git" says. One task at a time for an agent. Tasks that wait on no other go on at once, each by an
agent in a worktree of its own; at the pull request levels all that are finished are checked and
merged together ("Several tasks at once"). The fixed steps are scripts. A script that stops says in
its last line what is missing and whose turn it is: do what it says, and never do a script's work by
hand.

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

`review.sh` starts the reviewer and sorts its findings; only the accepted ones reach the developer.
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
   `/qa` saw that nothing describes and that has one reasonable answer, the loop decides before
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

#### Several tasks at once

At `LANDING=pr` and `merge` no task waits its turn for a device: what is finished is checked once,
together.

- **An executor** does steps 1 and 2 and ends with `land.sh --ready` in place of step 3, with no
  simulator, emulator or device. It hands over what its change may affect; the next task starts in a
  new worktree from the base branch.
- **The joint check** is this session's. When no joint check goes on and a task is ready, run
  `joint.sh make` in a worktree where nobody works: it brings all that are ready into one branch and
  one task file, and does not wait for those still in work. One ready task alone goes on from
  `publish.sh` by the steps above. What gets ready meanwhile is taken by the next joint check, which
  starts as soon as this one is merged or waits for the user.
- **Steps 3 to 9 once for all of them**: one run of the autotests, one review of the joint change,
  one `/qa` over the cases of every task, whose `qa.json` names the `task` of each item and failure.
- **What is found is sorted by task**: by the case (`affects`), by the code (`scope`), and where
  neither tells, by the failed test run again without one of the tasks. What the review found is
  fixed in step 6 on the joint branch, and so is what shows only with the tasks together: in
  `qa.json` its `task` is the joint id.
- **A red task leaves**, one whose test or case failed: `joint.sh out <task>`. It goes back to its
  executor, with what the script names as mended here, and the others go on without it: the
  autotests and the review again, and `/qa` of what it touched. This stands in place of the way back
  in step 7.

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
| both | 6 | the script stopped the task | its last line says why and whose turn it is |
| | 1 | an error, or it refuses: no green autotests of this work | read the output |
| `land.sh` | 0 | landed | |
| | 3 | refused, the condition named | meet it; never work around it |
| | 4 | committed, publishing not finished | run `publish.sh` alone |
| `joint.sh` | 0 | joined, or taken out | its last line says what follows |
| | 3 | refused, the reason named | do what its last line says |
| `publish.sh` | 0 | done | |
| | 3 | refused, the item named | meet it |
| | 5 | waiting for the checks | run it again later |
| | 75 | GitHub gives no answer | go on with the work here; `publish.sh` alone sends what is owed |

**Questions the review could not settle** (exit 4): find out first — read the code, run the check
that settles it — then decide yourself. Record each answer in `<run>/escalations-answered.json` and
one line in `.review/decisions/escalations.jsonl`; at the pull request levels post them with
`pr-post.sh answers <run>`.

### What goes to the user

The loop goes on by itself wherever it can name no decision of the user's, and says nothing of how a
task goes: the user hears of it when it is done. A script that stops for the user says so in a line
`For the user, <why it is theirs>: <what they decide or do>`; every other stop is the loop's, with
its next step in the line `The loop goes on: …` where the script names one, and is done without a
question. Where no script speaks, the same list holds. The user is asked, or told, only this:

- **What should be**, where it is written nowhere — no requirement, exit criterion or case of
  `qa/test-cases.md` says it — or two of them disagree, and the reasonable answers differ noticeably
  in what the user gets. One reasonable answer is no question: take it, write it where it belongs,
  say it in the report. A behaviour that is written is no question: a defect against it is fixed, or
  goes to a task (step 7). The look and place of an element a licence or a store demands is never
  one answer.
- **Beyond what was agreed**: a scope the task did not have, or what cannot be undone — a file
  outside the scope that widens what the task covers, a library the plan does not name, a merge
  without a check that `/qa` could not make after the loop tried again. Where it serves the
  product's main goal, recommend the check, not the merge. While a test that sees the defect can be
  written, write it: a merge without the proof of a fix is no question.
- **The work does not converge**: a script read a circle — the same finding or the same failing case
  came back after its fixes, or the same red check after the cause the loop found — or you cannot
  tell what to do next after finding out.
- **Only they can**: an act no agent may do or can do — the merge at `pr`, moving the checkout below
  the full cycle, reopening a pull request a person closed, their machine, their accounts, an edit
  of `land.conf` after the setup. A conflict with the base branch is theirs below the full cycle; at
  the full cycle it is the loop's, which merges the base in. It is told, with the act, not asked.
- **What a person wrote** on the pull request and the loop answered `not-a-problem` or `other-task`,
  and changes a person requested.
- **The finished task**, at `ADVANCE=ask`.

When the first line of `autotests.sh` says the standards are behind their origin, the run goes on
and the user is told once, in the task's report: whether to update is theirs. When they say so,
`CodingStandards/update.sh` makes the update and says what follows. A setting is told by what it
does, never by its name: "the agent merges a finished task once its checks pass", not
`LANDING=merge`.

A question says, in this order: what they decide, as two or more actions they can picture; why it is
theirs — what is written nowhere and where you looked, what it costs, what repeats; what the loop
already did; what stands still until they answer, and what goes on meanwhile. It is asked once.
While it is open the loop does every step and task that does not depend on the answer, and a later
message names the question in one line instead of asking again. A count, a second failure or a red
check alone is never a question.

Never a question: an agent's miss, where a script's line names the user too — what the loop itself
made wrong in this task, against a requirement, a fact or a script's output; a second agent confirms
it independently, then a new run makes it anew, and nothing is edited or weakened for it; how the
code is written; tidying the working tree after a merge; what the description of a tool tells an
agent to ask. A correction of the user that is to hold from now on is written at once, and never
into the assistant's memory, which the next session does not have: how the product should be, into
the requirements; how its code is made, into `AGENTS.md`; how you worked by these standards, into an
issue with `/reflect`.

**What the loop started** its scripts end, never `pkill` or `simctl delete`: `stop.sh` a run of the
autotests or the review that hangs and each process recorded with `stop.sh --started <pid>`,
`device.sh off` a device, `device.sh delete ios` the simulators the checks created.

### Rules

- `--dry-run` runs every step with `land.sh --dry-run`, to show the files and the message that
  would land; at the pull request levels the autotests and the review then take the uncommitted work
  as at `push`, and nothing is posted.
- In a task only `land.sh`, `joint.sh` and `publish.sh` write to git, and `pr-post.sh` to the pull
  request, as far as the answer to "Who writes to git" allows. Outside a task, at the full cycle,
  the agent's own git is free, but for a commit or a push onto the base branch, which takes changes
  only through a pull request, a force push, and a change of history a remote has.
- An objection of the user at a task boundary goes to `/policy`; what it changes in merged work is a
  new task, or a revert, never the old task again.
- When in doubt about advancing, ask.
- Where the loop is not set up it is not imitated by hand: it is set up, or said not to be.
- A task given to this session is carried to the end: for an executor of one of several,
  `land.sh --ready`; else the merge at the full cycle, or the line of `publish.sh` that names what
  keeps it from being merged. A long command is waited for: no reply ends with word that it runs,
  unless its end starts this session again.

## Allowed Prompts
- Read the requirements, the plan, the tracker, the diff, source files, `.review/**` and the
  standards
- Run `setup-check.sh`, `gates.sh`, `autotests.sh`, `review.sh`, `land.sh`, `joint.sh`,
  `publish.sh`, `pr-post.sh`, `device.sh`, `stop.sh`, `update.sh`, tests and linters
- Start the `reviewer` and `maintainer` subagents; run `/qa`, `/qa --after-merge` for what a merged
  task owes, `/groom`, and `/policy` for an escalation answered the same way again
- Write `.review/runs/**`, `.review/current-task.json` and `.review/decisions/*.jsonl`; the task's
  status, proposed tasks and the exit criteria of later tasks in the tracker; the task's `[x]` in
  the plan; in `--init`, the files of setup steps 1 to 6
- Delete what the checks left under `.review/runs`
- Git below the full cycle: read-only (`status`, `diff`, `log`, `show`, and `remote` in `--init`);
  `gh`: read-only (`pr view`, its comments and reviews included, `pr checks`, and `auth status` in
  `--init`)
- Git and `gh` at the full cycle: any command but a commit or a push onto the base branch and a
  change of history a remote already has

## Example Usage

```
/next --init          # set up .review/ for this project's stack, or bring it up to date
/next                 # the next task that nothing blocks
/next T-014           # that task
/next login errors    # the tasks these words fit first; where none does, this is the task
/next --dry-run       # run the loop but stop before land.sh commits
```
