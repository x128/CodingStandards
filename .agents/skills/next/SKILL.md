---
name: next
description: >-
  Deliver the next task or one named by number or in words through the loop —
  work, review, focused repairs, landing and regression on the merged batch. Set up with --init.
  For "next task", "do T-014", "continue" or full-cycle work.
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

One task per agent. Build, run fast tests, test new behaviour end to end and review once. Retest
review fixes only with their own tests. Merge ready tasks separately. Run full regression with `/qa`
once after the last merge, even for one task. File defects. Send standards faults to `/reflect`
while product work continues. Edit shared standards or delegate edits only on request.

## Instructions

### Setup: `--init`

In Codex export `EVAL_PROVIDER=codex` for setup and the loop unless another client was chosen.
Before task work run `CodingStandards/templates/review/lib/setup-check.sh`. Finish printed setup
steps before task work, including any required GitHub repository. Reuse this project’s prior
answers, including its Git decision. Setup in a consuming project cannot grant rights in
CodingStandards.

### The loop

Handle questions, typos, renames and explicit "skip the review" requests directly without reoffering
the loop. Commit finished work on request per "Who writes to git" without a task. Run every other
task, tracked or stated, through the loop. Run independent tasks in parallel in separate working
copies.

Keep ongoing goals in the session plan. Use native Goal if requested and available. Read tasks and
comments once, then only changes before assigning or stopping and during waits. Failed reads leave
status unknown. Prioritize blockers by impact as slots free. Respect pauses and scope. Required
acceptance holds all new work unless scoped.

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

Use scripts in `CodingStandards/templates/review/lib/`.

1. **Take the task** by number. For a request in words, prioritize matching open tasks or use the
   request itself as task and exit criteria. Without either, take the first highest-priority
   unblocked open task. Before an epic's first task, `/groom` it. A task that builds a screen whose
   look is not `agreed` in `requirements/` waits: `/ui-design` first. Write
   `.review/current-task.json` with `id`, `title`, `category`, `scope` (allowed code, test and
   `requirements/` paths) and `exit_criteria`. Before review set `"regression": "after-merge"` and
   list the changed cases in `affects`. Group ready tasks into one batch. Deliver each as soon as
   ready.
2. **Work** within scope. Read task requirements and stack checklists first. Ask before widening
   scope. Update requirements and tests with the code. Number each point. Mark choices left open
   `Decided by: agent`. Record affected uses, shared state and visible risks for the batch.
3. **Commit and publish** with `land.sh --task-file .review/current-task.json`. It checks scope,
   runs the build and fast gates, commits on `task/<id>`, pushes and opens the PR.
4. **Autotests** via `autotests.sh --task-file .review/current-task.json`. Run end-to-end tests for
   the changed behaviour on each affected platform. Restore or replace missing devices. Fix failures
   and prove the fix. Check possible data loss independently before delivery.
5. **Review once** with `review.sh --task-file .review/current-task.json` after green tests.
6. **Resolve findings.** Relay the handoff verbatim. Reproduce accepted defects with a focused test,
   fix and retest. For a faulty test, test that test independently. Name extra files with `--also`.
   For each accepted batch finding run
   `batch.sh red <run> <id> '<failure text>' [--also path]... <command> [args...]` before edits,
   then `batch.sh green` with the same arguments on the final fix. Check the actual diagnostic.
   Record each response in `<run>/answers.json` as `fixed`, `not-a-problem`, `other-task` or
   `unsettled`. For `other-task` (never a blocker), name the open task in `text` and record
   `- Review <run name>: <finding id>` there. On PRs repeat step 3 and post
   `pr-post.sh answers <run>`. For a proven repair skip gates, autotests and review. On PRs post
   `pr-post.sh statuses` and go to step 8. Separate unrelated changes. Review only new work if the
   change goes beyond the findings.
7. **Existing reviews without the batch setting only**: honour checks already owed. Run `/qa` and
   post `pr-post.sh qa <qa-dir>` on a PR. Prove each failure fixed. Keep explicit after-merge
   obligations and answer all existing reports before merging. For two whole PR checks leaving the
   same optional item open, transfer only unavailable environments or unchanged behaviour. Keep the
   verdict and reason. Add `task` and `cause` (`environment` or `unchanged`) to the second item and
   `- QA <full source task id>: <item id>` to the receiving open task.
8. **Evidence**: each exit criterion gets what proves it: a test, what `/qa` saw, or what was
   checked by hand. Mark the task done in the tracker; what it showed about a later task goes into
   that task; a change the plan rests on: `/groom --change`. Land the records (step 3).
9. **Merge**: `publish.sh --task-file .review/current-task.json --merge`. It merges once everything
   holds and otherwise names what is missing. With `LANDING=pr` it is `--check`, and the user
   merges. If it prints `OWED AFTER THE MERGE`, make those checks at once with
   `/qa --after-merge <task>` and post them with `pr-post.sh after-merge <folder>`. What people
   wrote on the pull request is read with `pr-post.sh comments`, weighed like a finding and answered
   with `pr-post.sh reply`. **After the batch merges**, run `batch.sh regression` once on a clean
   merged base, then `/qa --full` once there for the batch. At `pr` resume after the user merges.
   Record the base commit, covered tasks and results. File each defect with evidence as a new task
   for the next batch. Keep merged work closed. Resume interrupted checks from the recorded results.
10. **Report** work, autotests, review, QA («автотесты», «ревью», «проверка»), checks pending and
    what needs them, and the version from `review.sh`. Write one line into
    `.review/decisions/tasks.jsonl` (its example is in `templates/review/project/decisions/`) and
    after batch QA delete recordings, copies and builds under `.review/runs`. At `ADVANCE=ask` wait
    for their acceptance; at `auto` go on, unless the task touched `RISK_PATHS`, its category is not
    in `ADVANCE_CATEGORIES`, or a question waits on it.

Where `LANDING` in `.review/land.conf` is below `pr`, there is no pull request: steps 4 and 5 come
before the commit. Pass `--run <run>` to `land.sh`. Skip PR steps. Run batch checks after
integration. At `on` it commits on the branch the checkout is on, which may not be a protected one;
at `push` on `task/<id>`. With `LANDING=off` `land.sh` prints the files and message. `LANDING` never
goes further than the answer to "Who writes to git" in `AGENTS.md`.

#### What the scripts answer

| Script | Exit code | Meaning | Next |
|---|---|---|---|
| `autotests.sh` | 0 | green | step 5 |
| | 2 | red checks | fix, land at PR levels, retry |
| | 7 | red end-to-end tests | same unless told to retry |
| | 75 | missing device or tool | restore it and retry, only tests repeat |
| `review.sh` | 0 | clean | step 8 for batch tasks, otherwise 7 |
| | 3 | accepted findings | step 6 |
| | 4 | unresolved questions | answer each, see below |
| | 5 | unusable review | retry |
| both | 6 | stopped | see refusal below |
| | 1 | error or no green autotests | see refusal below |
| `land.sh` | 0 | landed | |
| | 3 | refused | see refusal below |
| | 4 | committed, unpublished | run `publish.sh` alone |
| `publish.sh` | 0 | done | |
| | 3 | refused | see refusal below |
| | 5 | checks pending | retry later |
| | 75 | GitHub unavailable | continue locally, retry only `publish.sh` |

**On refusal**, fix defects. A script’s advice to wait for a standards fix applies only if no
equivalent route exists. If only the procedure blocks delivery, use the cheapest equivalent route
within both `LANDING` and project permissions. Prove every applicable landing and merge condition on
the exact head against the current base, including scope, review, any QA due, human feedback and
`as-asked.py`. Preserve branch protections, evidence and follow-up checks. Record how and why. Name
missing proof, authority or decisions and who can supply them. Continue independent work.

**At a limit** (including landing, retries and QA), act now. A count alone never warrants asking,
parking or repeating. Compare scenarios, quotes, causes, fixes and outcomes across series. Nearby
lines can hide different defects. Distinguish a new example from a regression and a guess from a
broken promise. If stalled, get an independent `/reflect` from the records. For a ready fix check
the regression test on the old revision separately and run the fixed version now.

- Add and tune a regression check for each new failure as in step 6. Weigh harm (especially data
  loss), reproducibility and the last gain against time, tokens and cost. Set or raise the next
  budget yourself. Change approach when a retry teaches nothing. Run the required checks and
  reassess after each result. Code changes reset only same-work E2E retries. Run normally unless
  another limit applies. For an active limit use `--past-limit`, adding
  `--because "<evidence, change and budget>"` where requested.
- Once the required result is proved, record why any remaining risk fits the requirements. File
  follow-up where needed, show a usable example for later user testing and finish within Git
  permissions. Blocking findings, risk of data loss and explicit prohibitions still apply.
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
  missing an owed legacy check (step 7). Recommend checks serving the main goal. While a test that
  sees the defect can be written, write it: a merge without the proof of a fix is no question.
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
- Use `land.sh`, `publish.sh` and `pr-post.sh` by default. Full delivery requires a PR. Never commit
  or push to the base branch at this level. Never force a push or rewrite published history.
- An objection of the user at a task boundary goes to `/policy`; what it changes in merged work is a
  new task, or a revert, never the old task again.
- Where the loop is not set up it is not imitated by hand: it is set up, or said not to be.
- Finish the assigned work within the chosen Git level. Continue after reports and questions. While
  commands run, do other available work. Otherwise wait unless automatically resumed. Collect
  results.

## Allowed Prompts
- Read the requirements, the plan, the tracker, the diff, source files, `.review/**` and the
  standards
- Run `batch.sh`, `setup-check.sh`, `gates.sh`, `autotests.sh`, `review.sh`, `land.sh`,
  `publish.sh`, `pr-post.sh`, `device.sh`, `stop.sh`, `update.sh`, tests and linters
- Own delivery. Assign `reviewer` only review and `maintainer` only triage, even if their templates
  include delivery. Run `/qa`, `/qa --after-merge` for merged work, `/groom`, and `/policy` for an
  escalation answered the same way again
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
/next --init # set up or update .review/ for this stack
/next     # next unblocked task
/next T-014
/next login errors # matches first, else this task
/next --dry-run    # stop before land.sh commits
```
