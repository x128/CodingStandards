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

Run one task per agent through delivery. Use the scripts for all fixed steps, never do their work by
hand. Follow the last line of a stopped script.

## Instructions

### Setup: `--init`

In Codex, unless a client was chosen, export `EVAL_PROVIDER=codex` for setup and the loop. Before
task work run `CodingStandards/templates/review/lib/setup-check.sh`. Complete any setup steps
printed, then run the task. If setup needs a GitHub repository, the task waits too. Reuse prior
answers, including full cycle through merge for "Who writes to git".

### The loop

Answer questions and do typo fixes, renames and explicit "skip the review" requests directly without
offering the loop again. Commit work already done at the user's request under "Who writes to git"
without creating a task. Run every other task, tracked or stated, through the loop. Run independent
tasks concurrently in separate working copies.

#### Who does what

Give each role the full requirements chain (requirements.md). For `EVAL_PROVIDER` use the role in
`.claude/agents.conf` (Claude by default) or `CODEX_<role>` (Codex, CLI default if absent). Only on
confirmed quota exhaustion, retry the unfinished step in a fresh authorized `EVAL_FALLBACK` session.
Without a reserve save progress and name an authorized client for `EVAL_PROVIDER`. Record each
step's client. Orchestrate agents and scripts, decide the rest. Develop or delegate to `EXECUTOR`.
The developer reads the stack checklists and changes requirements, code and tests in scope. Use
separate sessions for review and `/qa`. The reviewer reads the stack standards and code for defects,
changes and runs nothing. `review.sh` starts review and triage. Only accepted findings reach the
developer. QA reads the cases and checks the built product as a user.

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
   app (`E2E_PATHS`). On red, repair as in step 6. Restore or replace a missing device.
5. **Review**: `review.sh --task-file .review/current-task.json`. It reads the pull request's
   change, runs no test, posts there, and refuses until the autotests are green on the same work.
6. **Fix round** until clean. If the accepted count did not fall, find the cause first. Pass the
   handoff from `review.sh` word for word. For each new defect require the developer to record the
   expected result and reproduce the defect cheaply with a failing test before editing, then fix,
   retest and check independent examples. Write what was done for each finding into
   `<run>/answers.json` — `fixed`, `not-a-problem`, `other-task` or `unsettled`. For `other-task`,
   name one other open tracker task in `text`. At the pull request levels land changes (step 3) and
   post answers with `pr-post.sh answers <run>`; then the autotests and the review again (steps 4
   and 5).
7. **Check as the user**: `/qa`, once the review is clean or its escalations are answered or wait
   for the user; then `pr-post.sh qa <qa-dir>`, which says what each thing `/qa` left needs and
   whose it is. A case that fails is a defect to fix, never a question: repair as in step 6, then
   repeat steps 3 to 7. A defect this task did not bring and that is not quick to fix goes to the
   task of the tracker it belongs to, or a new one, numbered by `number.sh task`: the defect is
   written into it, and its case names it, `— task: T-nnn`, until that task writes its test. If two
   successive whole pull request checks leave the same item unproven or unchecked and both mark
   `required: false`, transfer it only for an unavailable environment or unchanged behaviour. Record
   `- QA <full source task id>: <item id>` in the receiving open task. Keep the verdict and reason,
   adding its destination `task` and `cause` (`environment` or `unchanged`) to the second item. What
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
| `publish.sh` | 0 | done | |
| | 3 | refused, the item named | meet it |
| | 5 | waiting for the checks | run it again later |
| | 75 | GitHub gives no answer | go on with the work here; `publish.sh` alone sends what is owed |

**At a limit** (including landing, retries and QA), act now. A count alone never warrants asking,
parking or repeating. Compare scenarios, quotes, causes, fixes and outcomes across series. Nearby
lines can hide different defects. Distinguish a new example from a regression and a guess from a
broken promise. If stalled, get an independent `/reflect` from the records. For a ready fix check
the regression test on the old revision separately and run the fixed version now.

- Add and tune a regression check for each new failure as in step 6. Weigh harm (especially data
  loss), reproducibility and the last gain against time, tokens and cost. Set or raise the next
  budget yourself. Change approach when a retry teaches nothing. Run the required checks and
  reassess after each result. A code change clears only the identical-work E2E retry limit. Run
  normally unless another limit applies. For an active limit use `--past-limit`, adding
  `--because "<evidence, change and budget>"` where requested.
- Once the required result is proved, record why any remaining risk fits the requirements. File
  follow-up where needed, show a usable example for later user testing and finish within Git
  permissions. Never override a blocking finding, risk data loss, skip required proof or cross a
  prohibition. Name any missing resource, authority, conflict or product choice and continue all
  independent work.
- In `.review/decisions/tasks.jsonl` record the choice, evidence, budget and actual cost (time,
  tokens and money where known), next result, recurrence and feedback. Use those outcomes to adjust
  the next check and retry threshold, preserving the original success criteria.

**Questions the review could not settle** (exit 4): find out first — read the code, run the check
that settles it — then decide yourself. Record each answer in `<run>/escalations-answered.json` and
one line in `.review/decisions/escalations.jsonl`; at the pull request levels post them with
`pr-post.sh answers <run>`.

### What goes to the user

Report only at completion. Handle every stop yourself (`The loop goes on: …`) except
`For the user, <why>: <action>`. With or without a script, involve the user only for:

- **What should be**, where it is written nowhere — no requirement, exit criterion or case of
  `qa/test-cases.md` says it — or two of them disagree, and the reasonable answers differ noticeably
  in what the user gets. One reasonable answer is no question: take it, write it where it belongs,
  say it in the report. A behaviour that is written is no question: a defect against it is fixed, or
  goes to a task (step 7). The look and place of an element a licence or a store demands is never
  one answer.
- **Beyond what was agreed**: a scope the task did not have, or what cannot be undone — a file
  outside the scope that widens what the task covers, a library the plan does not name, a merge
  without a check still owed here after the second whole `/qa` (step 7). Where it serves the
  product's main goal, recommend the check, not the merge. While a test that sees the defect can be
  written, write it: a merge without the proof of a fix is no question.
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
- In a task only `land.sh` and `publish.sh` write to git, and `pr-post.sh` to the pull request, as
  far as the answer to "Who writes to git" allows. Outside a task, at the full cycle, the agent's
  own git is free, but for a commit or a push onto the base branch, which takes changes only through
  a pull request, a force push, and a change of history a remote has.
- An objection of the user at a task boundary goes to `/policy`; what it changes in merged work is a
  new task, or a revert, never the old task again.
- When in doubt about advancing, ask.
- Where the loop is not set up it is not imitated by hand: it is set up, or said not to be.
- A task given to this session is carried to the end: the merge at the full cycle, or the line of
  `publish.sh` that names what keeps it from being merged. A long command is waited for: no reply
  ends with word that it runs, unless its end starts this session again.

## Allowed Prompts
- Read the requirements, the plan, the tracker, the diff, source files, `.review/**` and the
  standards
- Run `setup-check.sh`, `gates.sh`, `autotests.sh`, `review.sh`, `land.sh`, `publish.sh`,
  `pr-post.sh`, `device.sh`, `stop.sh`, `update.sh`, tests and linters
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
