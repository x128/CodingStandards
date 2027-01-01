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
   `requirements/` paths) and `exit_criteria`. Before review set `"regression": "after-merge"` and
   list the changed cases in `affects`. Batch ready tasks. Deliver each promptly. Start independent
   work together on base even for one device. Finish local work and fast checks separately. At PR
   levels order ready branches just before shared tests. Keep first on base. Integrate preceding
   published head into each next branch for delivery only. Integrate and pin code dependencies
   before work. Pin `predecessor` with `task` ID, PR `number` and full `head`. Integrate advances,
   repin and recheck. One PR per task. Review against immediate predecessor. Confirm GitHub stack
   before reporting it. Keep PRs and retry failed registration.

2. **Work** within scope. Read task requirements and stack checklists first. Ask before widening
   scope. Update requirements and tests with the code. Number each point. Mark choices left open
   `Decided by: agent`. Record affected uses, shared state and visible risks for the batch.
3. **Commit and publish** with `land.sh --task-file .review/current-task.json`. It checks scope,
   runs the build and fast gates, commits on `task/<id>`, pushes and opens the PR.
4. **Autotests** via `autotests.sh --task-file .review/current-task.json`. Run end-to-end tests for
   the changed behaviour on each affected platform. Restore or replace missing devices. Fix failures
   and prove the fix. Check possible data loss independently before delivery. Each shared task
   covers all platforms unless `affected_platforms` lists a subset.

   For shared runs with branch authority, from base run `batch.sh copy task/<group-id>`. There
   `batch.sh combine <worktree> ...` in order, commit and run `autotests.sh --base <base-sha>` once.
   For PRs run `batch.sh verify-stack <number>`. At `push` combine staged tasks and use `local` for
   the number. Each member runs `autotests.sh --shared-stack <number> <group-worktree>`. Pass task
   files to both runs. Recheck changed heads and bases. On failure
   `batch.sh route <case-id-or-path>`, test suspects alone and together, fix at source and rebuild.
   Follow `batch.sh decide --help` for joint checks and known noncritical fixes. Return only
   critical failures to their tasks. Merge independent checked tasks.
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
8. **Evidence**. Prove each exit criterion by test, `/qa` observation or manual check. Mark done in
   the tracker. Record findings for later tasks on those tasks. Run `/groom --change` if plan
   assumptions change. Land records (step 3).
9. **Merge** bottom up into project base. Shared at `LANDING=merge` from group run
   `batch.sh merge-stack <number> <worktree> ...` with all members in order. For ready bottom PRs
   only, reuse green proof on that exact tree or test them together. Insert
   `--through <last-PR> <tested-copy>` after number and list only those worktrees.

   Single PR uses `publish.sh --task-file .review/current-task.json --merge`. At `pr` use `--check`,
   user merges and integrates. After each predecessor merge integrate updated base into child
   without rewriting history. Republish same PR and recheck diff and changed inputs. Continue
   independent work. Immediately check `OWED AFTER THE MERGE` with `/qa --after-merge <task>` and
   post via `pr-post.sh after-merge <folder>`. Treat `pr-post.sh comments` as findings and answer
   via `pr-post.sh reply`.

   After batch merges (including user merges), run `batch.sh regression` then `/qa --full` once each
   on clean merged base. Record commit, tasks and results. Resume interruptions from records. File
   each defect with evidence for next batch. Keep merged work closed.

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

- `autotests.sh` 0 → step 5. On 2 (red) fix, land at PR levels and retry. On 7 (E2E) likewise unless
  told to retry. On 75 restore device/tool and retry tests only.
- `review.sh` 0 → batch step 8, legacy step 7. On 3 → step 6, 4 answer below, 5 retry.
- Both 6 (stopped) or 1 (error or missing green tests) and landing/publication 3 mean refusal.
- `land.sh` 0 landed, 4 committed, run only `publish.sh`. Publication 0 done, 5 checks pending so
  retry later, 75 GitHub unavailable so continue locally and retry only publication.

**On refusal** fix defects. If only procedure blocks delivery, wait for standards only when no
equivalent route exists. Use the cheapest permitted by project and `LANDING`. Prove all landing and
merge conditions on exact head and current base (scope, review, QA due, human feedback,
`as-asked.py`). Preserve protections, evidence and follow-ups. Record how and why. Name missing
proof, authority or decisions and who supplies them. Continue independent work.

**At any limit** act now. Counts alone never justify asking, parking or repeating. Compare cases,
quotes, causes, fixes and outcomes across series. Nearby lines may hide distinct faults. Separate
new examples from regressions and guesses from broken promises. If stalled get independent
`/reflect` from records. For each new failure add or tune a regression test per 6. Run it separately
on the old revision and now on the repair.

Set or raise budgets by harm (especially data loss), reproducibility and last gain versus time,
tokens and cost. Change tack on fruitless retries. Run required checks and reassess each result.
Code changes reset only same-work E2E retries. Only at active limits use `--past-limit` with
`--because "<evidence, change and budget>"` if requested.

After proof, justify residual risk against requirements, file needed follow-ups, show a usable
example for user testing and finish within Git permissions. Respect blockers, data loss risk and
explicit bans. Log choice, evidence, budget, actual time, tokens and money where known, next result,
recurrence and feedback in `.review/decisions/tasks.jsonl`. Tune future checks and retry thresholds
from outcomes without changing success criteria.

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
/next --dry-run    # stop before land.sh commits
```
