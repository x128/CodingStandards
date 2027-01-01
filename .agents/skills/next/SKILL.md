---
name: next
description: >-
  Take the next task, or the one the user names by its number or in words, through the task loop —
  work, review, focused repairs, landing and regression on the merged batch. Set up with --init.
  Use for "next task", "do T-014", "continue" or full-cycle work. Set up first where needed.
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

In Codex default to `export EVAL_PROVIDER=codex` for setup and work unless a client was chosen. Run
`CodingStandards/templates/review/lib/setup-check.sh`. Follow its steps including required GitHub
setup, then run the task. Reuse project answers and Git permissions. Consumer setup grants no
CodingStandards rights.

### The loop

Handle questions, typos, renames and explicit review skips directly. Commit finished work on request
under "Who writes to git" without a new task. Run all other tasks through the loop. Run independent
tasks concurrently in separate copies. With branch rights run `batch.sh copy <new-branch>` from
base. Integrate a published dependency there before work. Put builds, caches and temporary
recordings in `REVIEW_OUTPUTS` per `gates.sh`, evidence elsewhere. Only identical inputs may share a
build. Keep checks and review per task, without adding dependencies.

#### Who does what

Give each role the requirements chain (requirements.md). Use its `.claude/agents.conf` entry for
Claude (default), `CODEX_<role>` for Codex (CLI default). Log each step's client. Only on confirmed
quota exhaustion retry unfinished work in a fresh authorized `EVAL_FALLBACK` session. Without one
save progress and name an authorized `EVAL_PROVIDER`. Orchestrate scripts and agents, decide the
rest. Develop or delegate to `EXECUTOR`. Read stack checklists before changing requirements, code
and tests. Use fresh sessions for review and `/qa`. `review.sh` starts review and triage. Reviewers
read stack standards and code for defects, edit and run nothing. Send only accepted findings to the
developer. QA reads cases and exercises the build as a user.

#### The steps

Use `lib=CodingStandards/templates/review/lib`. If a manual job may outlive its launcher, use
`python3 "$lib/run-owned.py" command args... &` from the project root. Register direct workers and
any leaving that group in their starting shell with `stop.sh --started "$!"`. Stop hung tests,
reviews and registered jobs with `stop.sh` in the same checkout and session. Let iOS recorders
finish on INT.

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
   `requirements/` paths) and `exit_criteria`. Before review set `"regression": "after-merge"` and
   list the changed cases in `affects`. Batch ready tasks. Deliver each promptly. At PR levels, only
   if the task needs an open task's code, start from that task's published head. Set `predecessor`
   to an object with its `task` ID, PR `number` and full commit ID `head`. If it advances, integrate
   the new head, update the pin and recheck. Keep one PR per task. Review against the immediate
   predecessor. Report a GitHub stack only after confirmation. If registration fails, keep the PRs
   and retry publication.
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
8. **Evidence**. Prove each exit criterion by test, `/qa` observation or manual check. Mark done in
   the tracker. Record findings for later tasks on those tasks. Run `/groom --change` if plan
   assumptions change. Land records (step 3).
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
    why they remain and what needs them, and the version from `review.sh`. Write one line into
    `.review/decisions/tasks.jsonl` (example in `templates/review/project/decisions/`). After
    recording batch QA run `batch.sh tidy <finished-branch>...` on the merged base only for idle
    copies with evidence saved. Report sizes. Clear spent builds and recordings in `.review/runs`.
    At `ADVANCE=ask` wait for acceptance. At `auto` go on unless the task touched `RISK_PATHS`, a
    question waits on it or its category is not in `ADVANCE_CATEGORIES`.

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
| both | 130, 143 | interrupted, unverified | resume the stopped step when ready |
| | 6 | stopped | see refusal below |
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

Report at completion. Handle `The loop goes on: …` yourself. Escalate only
`For the user, <why>: <action>` or these cases, even without scripts:

- **Product decisions** only if reasonable visible outcomes differ and requirements, exit criteria
  and `qa/test-cases.md` conflict or are silent. Apply, document and report the sole sensible
  choice. Licence and store mandates leave appearance and placement open. Fix deviations or file
  them (7).
- **Wider scope or irreversible actions**, including extra files, unplanned libraries and merging
  without an owed legacy check (7). Recommend checks for the goal. Automate detectable defects.
  Never ask to merge an unproven repair.
- **Owner-only actions**. State once, without asking. Examples include merging at `pr`, moving the
  checkout or resolving base conflicts below full cycle, reopening a human-closed PR, private access
  and post-setup `land.conf` edits. At full cycle merge base yourself.
- **Human PR feedback** answered `not-a-problem` or `other-task`, and human change requests.
- **Finished tasks** at `ADVANCE=ask`.

If `autotests.sh` first reports outdated standards, continue and mention once at completion. Only on
user request run `CodingStandards/update.sh` and report follow-ups. Describe settings by effect
alone, e.g. “the agent merges a finished task once its checks pass”.

Ask once with concrete options, why the user decides (gap, sources, cost, repetitions), work done,
pending and continuing. Continue independent work. Later give one-line reminders. Counts, retries
and red checks alone never justify asking.

Never ask about implementation, cleanup after merge, tool prompts or agent misses, even on script
request. Another agent must verify the task contradicts a prior requirement, fact or output. Rerun
without altering records or weakening checks. Record lasting corrections immediately outside
assistant memory. Use requirements for behaviour, `AGENTS.md` for coding and a `/reflect` issue for
work under these standards.

**End only what the loop started.** Use `stop.sh` for hung tests, reviews and jobs registered by
`stop.sh --started <pid>`. Never use `pkill`, direct shutdown or `simctl delete`. Use
`CodingStandards/templates/review/lib/device.sh`. Names, IDs and past leases prove nothing. Use
`take ios --simulator <device-type-id> <runtime-id>`. Under an exclusive hold use `boot ios <udid>`
or `boot android <avd> <port>` on stopped devices. `booted` only verifies. Restart only this lease’s
launch. Run `off ios <udid>` or `off android android <serial>` alone, then repeat take or boot.
Leave refused devices alone. Under the exclusive iOS hold use `device.sh delete ios` only for
stopped temporary simulators created by this session. Finish with `release <platform>`. Keep
`update.sh` grants. Repair local loss in the active full-cycle checkout with
`python3 CodingStandards/templates/review/lib/permissions.py --refresh`. Preserve staged edits and
unrelated restrictions. Report pending repairs and continue other work.

### Rules

- `--dry-run`: run all steps with `land.sh --dry-run` to preview files and message. At PR levels
  test and review uncommitted work as at `push`. Post nothing.
- Default to `land.sh`, `publish.sh` and `pr-post.sh`. Full delivery requires a PR. Never force
  push, rewrite published history or commit or push to base at full cycle.
- Send objections at task boundaries to `/policy`. Change merged work by new task or revert, never
  reopen it.
- Set up a missing loop or report it. Never imitate it manually.
- Finish within the chosen Git level. Wait for long commands unless completion resumes this session.

## Allowed Prompts

- Read requirements, plan, tracker, diff, sources, `.review/**` and standards.
- Run `batch.sh`, `setup-check.sh`, `gates.sh`, `autotests.sh`, `review.sh`, `land.sh`,
  `publish.sh`, `pr-post.sh`, `device.sh`, `stop.sh`, `update.sh`, tests and linters.
- Own delivery regardless of templates. Use `reviewer` only for review, `maintainer` only for
  triage. Run `/qa`, `/qa --after-merge` on merged work, `/groom` and `/policy` on repeated
  escalation answers.
- Write `.review/runs/**`, `.review/current-task.json`, `.review/decisions/*.jsonl`, tracker status,
  proposals and later exit criteria, plan `[x]` and setup files (steps 1–6 in `--init`). Retire
  copies and spent outputs per step 10.
- Below full cycle read only with Git (`status`, `diff`, `log`, `show`, setup `remote`) and `gh`
  (`pr view` including comments and reviews, `pr checks`, setup `auth status`).
- At full cycle allow Git and `gh` except base commits, base pushes and remote history rewrites.

## Example Usage

```
/next --init
/next
/next T-014
/next login errors # matches first, else use as task
/next --dry-run
```
