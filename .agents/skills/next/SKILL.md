---
name: next
description: >-
  Deliver the next or named task through review, repair, merge and batch regression. Use for
  "next task", "do T-014", "continue" or full-cycle work. Set up first with --init if needed.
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
each review fix alone. Merge ready tasks separately. Run full regression and `/qa` once
after the last merge, even for one task. File defects. Route standards faults to `/reflect` while
work continues. Change standards or delegate changes only on request.

## Instructions

### Setup: `--init`

In Codex default to `export EVAL_PROVIDER=codex` for setup and work. First run
`CodingStandards/templates/review/lib/setup-check.sh` and follow its steps. If setup needs a GitHub
repository, the task waits too. Reuse project answers including Git permissions. Consumer setup
grants no rights in CodingStandards.

### The loop

Handle questions, typos, renames and explicit review skips directly. Commit finished work on request
under "Who writes to git" without creating a task. Run other tasks through the loop. Run independent
tasks in parallel in separate copies. Deliver each promptly. With branch authority run
`batch.sh copy <new-branch>`. Send builds, caches and recordings to `REVIEW_OUTPUTS` as in
`gates.sh`. Save evidence separately.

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

1. **Take the task** by number. For verbal requests prefer matching open tasks or use the request as
   task and exit criteria. Otherwise take the first highest-priority unblocked open task. If
   splitting, state the first delivery and what remains, then proceed. Keep the full goal and each
   remaining part’s status in the plan through handoffs. Before an epic's first task, `/groom` it.
   Screens without an `agreed` look in `requirements/` wait for `/ui-design`. Write
   `.review/current-task.json` with `id`, `title`, `category`, `scope` (allowed code, test and
   `requirements/` paths) and `exit_criteria`. Before review set `"regression": "after-merge"` and
   list changed cases in `affects`.
2. **Work** within scope. Read requirements and stack checklists first. Ask before widening scope.
   Update requirements and tests with code. Number each point. Mark open choices
   `Decided by: agent`. Record affected uses, shared state and visible risks. Preserve required PRs.
   Share the device run across compatible tasks. Stage each on `task/<id>`. Before combining,
   set `stack_after` in each later task file to the preceding task ID. From their base run
   `batch.sh copy task/<group-id>`, then `batch.sh combine <worktree> ...` there in dependency
   order. Keep separate PRs in a GitHub Stack on the same base, each targeting its predecessor.
   Commit the combined tree once. Land each task in order on its predecessor’s published head.
   Run `autotests.sh --base <base-sha>` on the group, fetch the PR heads,
   then run `batch.sh verify-stack <number>`. In each PR run
   `autotests.sh --shared-stack <number> <group-worktree>`. Pass
   `--task-file .review/current-task.json` to both autotest commands. Review each PR. Recheck the
   stack after any head or base changes. On failure run
   `batch.sh route <case-id-or-path>`, test suspects alone and together, fix at source and rebuild.
   For a known minor fix, file a follow-up. For a critical fault return the responsible work. In a
   fresh copy from the same base run `batch.sh without <group-worktree> <task-id> ...`. Check the
   remaining tasks together, or a lone task in its own copy. Recheck affected cases and
   interactions. Merge only what passed on the resulting tree.
3. **Publish** via `land.sh --task-file .review/current-task.json` (scope, build, fast gates, commit
   on `task/<id>`, push, PR).
4. **Autotests** via `autotests.sh --task-file .review/current-task.json`. Test changes end to end
   per affected platform. Restore or replace missing devices. Fix failures and prove fixes. Check
   possible data loss independently before delivery.
5. **Review** via `review.sh --task-file .review/current-task.json` after green tests.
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
9. **Merge** a single PR with `publish.sh --task-file .review/current-task.json --merge`. For shared
   checks at `LANDING=merge`, run `batch.sh merge-stack <number> <worktree> ...` from the group with
   every member in stack order. To land only the ready PRs at the bottom,
   test just those tasks together as above. Reuse a passing run on that exact tree. Put
   `--through <last-PR> <tested-copy>` after the stack number and list their worktrees in order.
   Check the remaining stack afresh. Confirm each merge before recording delivery. A queued stack still
   needs confirmation. At `LANDING=pr` use
   `publish.sh --task-file .review/current-task.json --check` on each PR and resume after the user
   merges. If the result includes `OWED AFTER THE MERGE`, make those checks at once with
   `/qa --after-merge <task>` and post them with `pr-post.sh after-merge <folder>`. Read PR comments
   (`pr-post.sh comments`), assess as findings and answer (`pr-post.sh reply`). **After the batch
   merges**, run `batch.sh regression` once on a clean merged base, then `/qa --full` once there for
   the batch. Record the base commit, covered tasks and results. File each defect with evidence as a
   new task for the next batch. Keep merged work closed. Resume interrupted checks from the recorded
   results.
10. **Report** work, autotests, review, QA («автотесты», «ревью», «проверка»), checks pending and
    why, and the version from `review.sh`. Add one line to `.review/decisions/tasks.jsonl` (example
    in `templates/review/project/decisions/`) and after recording batch QA run
    `batch.sh tidy <finished-branch>...` on the merged base for idle copies with evidence saved.
    Report sizes. Clear spent builds and recordings in `.review/runs`. At `ADVANCE=ask` wait for
    their acceptance; at `auto` go on, unless the task touched `RISK_PATHS`, its category is not in
    `ADVANCE_CATEGORIES`, or a question waits on it.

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

Ask once. Give concrete options, why only the owner can decide (what is missing, where you
looked, cost and recurrence), what you tried, what waits and what continues. Continue all
independent work. Refer to the pending question in one line. Counts, retries and red checks
alone never require a decision.

Never a question: an agent's miss, where a script's line names the user too — what the loop itself
made wrong in this task, against a requirement, a fact or a script's output; a second agent confirms
it independently, then a new run makes it anew, and nothing is edited or weakened for it; how the
code is written; tidying the working tree after a merge; what the description of a tool tells an
agent to ask. A correction of the user that is to hold from now on is written at once, and never
into the assistant's memory, which the next session does not have: how the product should be, into
the requirements; how its code is made, into `AGENTS.md`; how you worked by these standards, into an
issue with `/reflect`.

Use `stop.sh` for hung tests, reviews and jobs registered by `stop.sh --started <pid>`. Never use
`pkill`, direct shutdown or `simctl delete`. Use `CodingStandards/templates/review/lib/device.sh`.
Names, IDs and past leases prove nothing. Use `take ios --simulator` or, under an exclusive hold,
`boot ios <udid>` or `boot android <avd> <port>` on stopped devices. `booted` only verifies. Restart
only this lease’s launch. Run `off ios <udid>` or `off android android <serial>` alone, then repeat
take or boot. Leave refused devices alone. Finish with `release <platform>`. Keep `update.sh`
grants. Repair local loss in the active full-cycle checkout with
`python3 CodingStandards/templates/review/lib/permissions.py --refresh`. Preserve staged edits and
unrelated restrictions. Report pending repairs and continue other work.

### Rules

- `--dry-run` uses `land.sh --dry-run` to preview files and message. At PR levels tests and review
  use uncommitted changes as at `push`. Post nothing.
- Default to `land.sh`, `publish.sh` and `pr-post.sh`. Full delivery requires a PR. Never commit or
  push to base there. Never force push or rewrite published history.
- Route user objections at task boundaries to `/policy`. Change merged work by new task or revert.
- Set up a missing loop or report it. Never imitate it manually.
- Finish within the chosen Git level. Wait for long commands unless completion resumes the session.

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
- Retire copies and spent `.review/runs` outputs per step 10
- Git below the full cycle: read-only (`status`, `diff`, `log`, `show`, and `remote` in `--init`);
  `gh`: read-only (`pr view`, its comments and reviews included, `pr checks`, and `auth status` in
  `--init`)
- Git and `gh` at the full cycle: any command but a commit or a push onto the base branch and a
  change of history a remote already has

```
/next --init # set up or update .review/ for this stack
/next # next unblocked task
/next T-014
/next login errors # matches first, else this task
/next --dry-run # stop before land.sh commits
```
