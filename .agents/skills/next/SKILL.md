---
name: next
description: >-
  Take the next or named task through the loop —
  work, review, focused repairs, landing and regression on the merged batch.
  Use for "next task", "do T-014", "continue" or full-cycle work. Set up with --init.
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
only the fix. Merge ready tasks separately. After the last merge run full regression and `/qa`
together once, even for one task. File defects. Send standards faults and pending reports from
`CodingStandards/create-issue --resume` to `/reflect` and keep working. Change standards or delegate
changes only on request.

## Instructions

### Setup: `--init`

In Codex, unless a client was chosen, export `EVAL_PROVIDER=codex` for setup and the loop. Run
`CodingStandards/templates/review/lib/setup-check.sh` before work. Complete printed steps, including
any required GitHub repository, then run the task. Reuse project answers including Git permissions.
Consumer setup grants no CodingStandards rights.

### The loop

Answer questions and do typo fixes, renames and explicit "skip the review" requests directly without
offering the loop again. Commit work already done at the user's request under "Who writes to git"
without creating a task. Run every other task, tracked or stated, through the loop. Run independent
tasks concurrently in separate working copies. Share builds only for identical build inputs. A
common build never makes one task depend on another. Keep each task's checks and review.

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
   task and exit criteria. Resume assigned work when asked to continue. Before choosing new work,
   refresh the tracker and comments. For TASK_TRACKER.md run
   `python3 CodingStandards/templates/review/lib/ready_tasks.py`. Read `inspect` against the tracker
   before choosing from `ready`. For confirmed prose rerun with `--prose TASK FIELD LINE TEXT`
   for each confirmed line. Hold possible dependents of unclear links. Take the highest-priority
   unblocked task, using the open list for other trackers. Keep independent work moving.

   If splitting, state the first delivery and what remains. Proceed. Keep the full goal and each
   remaining part’s status in the plan through handoffs. Before an epic's first task, `/groom` it.
   Screens without an `agreed` look in `requirements/` wait for `/ui-design`. Write
   `.review/current-task.json` with `id`, `title`, `category`, `scope` (allowed code, test and
   `requirements/` paths) and `exit_criteria`. Include each external observation the request needs
   as a separate criterion with its original `text`. Before review set `"regression": "after-merge"`
   and list the changed cases in `affects`. Batch ready tasks. Deliver each promptly. At PR levels,
   only if the task needs an open task's code, start from that task's published head. Set
   `predecessor` to an object with its `task` ID, PR `number` and full commit ID `head`. If it
   advances, integrate the new head, update the pin and recheck. Keep one PR per task. Review
   against the immediate predecessor. Report a GitHub stack only after confirmation. If registration
   fails, keep the PRs and retry publication.
2. **Work** within scope. Read task requirements and stack checklists first. Ask before widening
   scope. Update requirements and tests with the code. Number each point. Mark choices left open
   `Decided by: agent`. Record affected uses, shared state and visible risks for the batch.
3. **Commit and publish** with `land.sh --task-file .review/current-task.json`. It checks scope,
   runs the build and fast gates, commits on `task/<id>`, pushes and opens the PR.
4. Run `autotests.sh --task-file .review/current-task.json` on all affected platforms. Restore or
   replace missing devices. Check data loss independently. Fix and retest failures. For joint
   checks or known noncritical fixes follow `batch.sh decide --help` first. Only critical failures
   return their task. Merge independent checked tasks.
5. Run `review.sh --task-file .review/current-task.json` once after checks and transfers.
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
8. **Evidence**. Give each completed criterion a `verified_by` with the check and what it showed.
   Run every available check, including an equivalent test. Fix failures and incomplete work. For a
   current `/qa` item use `regression: <id>` for an owner check or `after the merge: <id>` for a
   check possible only then. If the work is complete and only an external prerequisite is
   unavailable, open a follow-up. Replace `verified_by` on that criterion with a `deferred` object.
   Give it a unique `id`, the missing prerequisite in `reason`, the method and expected observation
   in `check`, the trigger in `when` and the open follow-up ID in `task`. Require independent review
   of the deferral at delivery. If the prerequisite returns, perform the check and update the
   evidence. Keep the pending check visible in the PR and handoff. Land records (step 3). Record
   delivery after it succeeds (after merge for PRs). Keep the follow-up open until the result is
   recorded. A closed task alone proves nothing. Record findings on their tasks. Run
   `/groom --change` if plan assumptions change.
9. **Merge**: `publish.sh --task-file .review/current-task.json --merge`. It merges once everything
   holds and otherwise names what is missing. With `LANDING=pr` it is `--check`, and the user
   merges. Merge from the bottom into the project base only. After the predecessor merges, integrate
   the updated base into the child without rewriting history (at `pr`, the user integrates). Run
   `publish.sh` on the same PR, then recheck the new diff and changed inputs. Continue independent
   work while waiting. For `OWED AFTER THE MERGE`, check at once with `/qa --after-merge <task>` and
   post them with `pr-post.sh after-merge <folder>`. What people wrote on the pull request is read
   with `pr-post.sh comments`, weighed like a finding and answered with `pr-post.sh reply`. **After
   the batch merges**, run `batch.sh regression` once on a clean merged base, then `/qa --full` once
   there for the batch. At `pr` resume after the user merges. Record the base commit, covered tasks
   and results. File each defect with evidence as a new task for the next batch. Keep merged work
   closed. Resume interrupted checks from the recorded results.
10. **Report** work, autotests, review, QA («автотесты», «ревью», «проверка»), checks pending and
    what needs them, and the version from `review.sh`. Write one line into
    `.review/decisions/tasks.jsonl` (its example is in `templates/review/project/decisions/`) and
    after batch QA delete recordings, copies and builds under `.review/runs`. At `ADVANCE=ask` wait
    for their acceptance; at `auto` go on, unless the task touched `RISK_PATHS`, its category is not
    in `ADVANCE_CATEGORIES`, or a question waits on it.

`LANDING` in `.review/land.conf` cannot exceed “Who writes to git” in `AGENTS.md`. Below `pr`, skip
PR steps, run steps 4 and 5 before commit, pass `--run <run>` to `land.sh` and check the batch after
integration. At `on` commit on the current unprotected branch, at `push` on `task/<id>`. At `off`
`land.sh` only prints files and message.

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

**Unresolved review questions** (exit 4). Read the code, run the decisive check and decide. Record
each answer in `<run>/escalations-answered.json` and a line in
`.review/decisions/escalations.jsonl`. At PR levels post with `pr-post.sh answers <run>`.

### What goes to the user

Report only at completion. Handle every stop yourself (`The loop goes on: …`) except
`For the user, <why>: <action>`. With or without a script, involve the user only for:

- **Product decisions** with visibly different reasonable outcomes when requirements, exit criteria
  and `qa/test-cases.md` are silent or conflict. If only one answer makes sense, use it, document it
  where it belongs and report it. Elements required by a licence or store always admit multiple
  choices of appearance and placement. Fix deviations from written behaviour or file a task (step
  7).
- **Wider scope or irreversible actions**, including files extending scope, unplanned libraries or
  merging without an owed legacy check (step 7). Recommend checks for the main goal. If a test can
  catch the defect, write it. Never ask to merge without proof of repair.
- **Actions only the user can or may take**. State the required action once, without asking. These
  include merging at `pr`, moving the checkout below full cycle, reopening a human-closed PR, access
  to their machine or accounts and post-setup `land.conf` edits. Below full cycle they resolve base
  conflicts. At full cycle merge the base in yourself.
- **Human PR feedback** answered `not-a-problem` or `other-task`, and human requests for changes.
- **Finished tasks** at `ADVANCE=ask`.

If the first line of `autotests.sh` says standards lag origin, continue. Mention it once in the task
report. Only on user request run `CodingStandards/update.sh` and report follow-ups. Describe
settings by effect alone, e.g. “the agent merges a finished task once its checks pass”.

Ask once. Give two or more concrete actions, then why the user decides (what is unspecified, where
you looked, cost, repetition), what you did, what waits and what continues. Continue all independent
steps and tasks. Later mention the pending question in one line. Counts, repeat failures and red
checks alone never justify asking.

Never ask about implementation, post-merge cleanup, tool prompts or an agent's miss, even if a
script names the user. For a miss, another agent must independently confirm that this task's own
work contradicts a prior requirement, fact or script output. Rerun to produce a fresh result without
editing or deleting prior records or weakening checks. Record lasting user corrections at once.
Never use assistant memory for them. Put product behaviour in requirements, coding practice in
`AGENTS.md` and work under these standards in a `/reflect` issue.

**What the loop started** its scripts end, never `pkill` or `simctl delete`: `stop.sh` a run of the
autotests or the review that hangs and each process recorded with `stop.sh --started <pid>`,
`device.sh off` a device, `device.sh delete ios` the simulators the checks created.

### Rules

- With `--dry-run` run all steps using `land.sh --dry-run` to preview files and message. At PR
  levels run autotests and review on uncommitted work as at `push`. Post nothing.
- Default to `land.sh`, `publish.sh` and `pr-post.sh`. Full delivery requires a PR. At that level
  never commit or push to base. Never force push or rewrite published history.
- Send user objections at task boundaries to `/policy`. Change merged work by new task or revert.
  Never reopen it.
- Set up a missing loop or report it missing. Never imitate it manually.
- Finish the assigned work within the chosen Git level. Wait for long commands unless completion
  resumes this session automatically.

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
/next --init       # set up or update .review/ for this stack
/next              # next unblocked task
/next T-014        # named task
/next login errors # matching tasks first, else use these words as the task
/next --dry-run    # stop before land.sh commits
```
