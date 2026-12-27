---
name: qa
description: >-
  Check the merged batch once from the user’s point of view. Independent testers use the
  running product and decide themselves what to look at, each pass is challenged by another agent.
  Use after batch regression, for explicit or outstanding checks, and when a
  defect got past an earlier check.
hooks:
  PreToolUse:
    - matcher: "Workflow|Agent|Task|mcp__Claude_Code_iOS_Simulator__.*"
      hooks:
        - type: command
          command: '"$CLAUDE_PROJECT_DIR"/CodingStandards/templates/review/lib/e2e-gate.sh check'
---

# QA Skill

Checks a finished change from the outside, as its user will meet it, and reports what fails with the
evidence. It starts on green gates and repeats none: it runs no test and counts nothing by a build
or a test (`policy.qa-from-outside`, `CodingStandards/requirements/L0-policies.md`). It never fixes
anything: the report goes to whoever does the work. A defect that gets past it is a defect of this
skill too, and the skill is corrected and replayed on that defect ("When a defect got past").

It reads the project's requirements and tracker where there are; without a tracker the task's exit
criteria are those the user gave, in the pull request's description at the pull request levels. It
needs a simulator, emulator or device for each platform the project ships, taken with
`device.sh take` and given back with `device.sh release`; `ffmpeg`; and the platform's command-line
tools (`xcrun simctl`, `adb`). A check whose tool or device is missing is reported as not checked,
never as passed. A check that can be made only once the change is merged — a build of the base
branch, a job that runs when the pull request closes — is reported as after the merge, with why and
with the check that will be made then.

## Instructions

### 1. What this run answers for

`/qa` keeps the project's test cases in `qa/test-cases.md` (format:
`templates/qa/test-cases.example.md`): each says what the user does and sees, and how it is
covered — by `/qa` by hand, or by a named end-to-end test. A case that no end-to-end test can see
says why, `manual: <why>`: `/qa` writes that reason, never the one who fixes. A unit or integration
test does not take a case off `/qa`; an end-to-end test does. A project without the file starts it
with the list of this run.

**Merged batch**: run `--full` once on its base commit for all merged tasks. Resume its report in
`.review/runs/batch-<commit>/`. File defects for the next batch without reopening merged tasks. Skip
PR-only steps.

**The extent** is that of the task's newest end-to-end run, `.extent.extent` of its `e2e.json`:
`area`, or none, is `reachable`, the cases the change reaches; `whole` is `full`, every case of
`qa/test-cases.md`, as with `--full`. Write it and its reason at the top of the list.

Write the list of this run down before the testers start. It is what the report answers for, and the
testers do not get it.

1. **The change**: the uncommitted work, or `--base <ref>`; the task and its exit criteria from the
   tracker, each seen in the product, whatever tests cover it. At `LANDING=pr` and `merge`
   (`.review/land.conf`) it is the pull request's: the first `/qa` checks its whole change, from the
   merge base; one after a fix or a merge of the base branch, the change since the work the last
   `/qa` checked, with only the cases it can reach — after a merge, only those the pull request's
   change reaches as well.
2. **What the change can break.** Hold the whole app in view: the requirements, `qa/test-cases.md`,
   the code around the change. Read what the change's author wrote it may affect, and the diff.
   Judge from the whole app which features the change can reach — through shared code, state, data,
   navigation and platforms — including what the author did not name, and take their cases. A
   behaviour the change adds or changes gets its case added or changed in the file, a new one under
   the id that `CodingStandards/templates/review/lib/number.sh case` prints. Keep the id (including
   old numeric ids) when editing or merging cases. A case covered by an end-to-end test is not
   walked by hand, except a few chosen anew each run to check the tests themselves; a case that
   fails by hand while its test passes is reported as a fault of that test or its environment.
   For a case linked by `— task: T-…`, check the current tracker. If another open task owns
   the same defect, list its reproduction separately with the task and affected platform. It
   earns no pass. Keep every other action, platform and current acceptance check in scope.
   Restore normal coverage for the repair itself or whenever the link no longer proves this.
3. **The numbers the requirements set** for these behaviours — time, memory, size — and where each
   is written: `/qa` has each measured.
4. **The time the run has**, set by what is at stake, and the share of each tester.

### 2. The testers

**Broken** is what any user would call so, whatever is written: a crash, a hang, lost data, a
control that looks usable and does nothing, a screen that jumps, changes its look by itself or whose
parts disagree with each other, what worked in the version before and no longer does, a platform
unlike another where nothing says it should be.

Use one tester for an area and at least two for the whole product. Start each in a fresh independent
session on `EVAL_PROVIDER` with `.claude/agents.conf` role `QA` (Claude, default) or `CODEX_QA`
(Codex, CLI default if absent). Record each tester’s client and retain completed checks. Only
confirmed quota exhaustion permits restarting an unfinished check on an authorized `EVAL_FALLBACK`.
Without one name the available client for `EVAL_PROVIDER`.

One starts from the task’s user benefit. For the whole product another explores freely, unaware of
any change. Give each the requirements location, "Broken" verbatim, time budget and running product
on every shipped platform. Withhold the list, suggested actions, developer reasoning and other
testers’ observations. Each acts as an intended user, choosing what, how and how much to explore,
and reports actions, observations and every defect or requirement mismatch encountered.

Then `/qa` gives each item of the list its verdict by what the testers saw — pass, fail, unproven,
not checked, after the merge or regression. Give one more tester the items none met. Recheck
linked tasks first and omit only manual repeats of defects still assigned elsewhere. Report
anything the explorers found, including known failures.
What is broken fails, on the list or not: `/qa` writes its case and lists it in `failures`. What the
app does that is not broken and that no requirement, exit criterion or case describes is none of
these: nothing says what should be, and `/qa` does not decide it. It is reported apart, with what
the user does and sees and where, and `/qa` writes no case for it until what should be is decided
(`/next`, "What goes to the user").

An item is after the merge only when nothing can check it while the pull request is open. Its reason
says why, and its `check` says what will be looked at then. An item that needs the user — their
account, their hand, a device of theirs with no yes in force — is `regression`, with why and what
they check: it holds no merge and proves no failure fixed. An item that a tool or a device kept from
being checked is not checked, never after the merge, and a case of `qa/test-cases.md` is never put
off: it is what the user sees in the app.

Testers that build in the same tree, or drive the same simulator, emulator or device, work one after
another, never at once; one whose time is spent says what it did not get to. A tester that changed a
device setting — network, permissions, appearance, text size, rotation — sets it back before it
ends. Before a tester boots, drives, erases or switches off a simulator, emulator or device, it
takes the platform with `CodingStandards/templates/review/lib/device.sh take <platform>`, which
waits while a run of the end-to-end tests, or a check of another copy of the project, is on it; it
takes it again to keep it, records each device it boots with `device.sh booted <platform> <platform>
<id>`, each simulator it creates with `device.sh created ios <udid>` and each process it leaves in
the background with `stop.sh --started <pid>`, and the last tester switches off what the run booted
with `device.sh off <platform>`, deletes what it created with `device.sh delete ios`, ends those
processes with `stop.sh` and gives the platform back with `device.sh release <platform>`; where the
copy does not hold it, that ends its own `take` that still waits. A device is switched off only with
`device.sh off`, never another way, and one the run did not boot is left as it is.

**A device of the user's own**, not one the project keeps for checks, is theirs: installing,
recording and driving each need their yes, given for a term — this once, this session, today — that
every tester is told and that is not asked again. A check that needs such a device is not asked for:
it is `regression`.

**Measuring.** Smoothness and the frame rate show only on a real device of the class the
requirements name, never on a simulator. A number is measured in the scenario the requirement
describes, under the heaviest load — an empty cache, data not seen before, the fastest gestures —
with that scenario written beside the result.

**Recording.** A screenshot after a transition shows where it ended, not what the user saw on the
way; a recording shows that.

- iOS: `xcrun simctl io <device> recordVideo --codec=h264 <file> &`, wait for `Recording started`,
  touch, wait until nothing moves, then `kill -INT` the recorder and `wait` for it. Touch with the
  session's simulator control tool where there is one, or with the project's end-to-end harness.
  Stop a recorder only with `INT`: one whose client is killed any other way keeps recording inside
  the simulator, and every later recording fails with "Host recording is already in progress" until
  the simulator is shut down and booted again.
- Android: `adb shell settings put system show_touches 1`, so the touch is visible in the frames;
  `adb shell screenrecord /sdcard/<file>.mp4 &`, `adb shell input tap <x> <y>`, then
  `adb shell pkill -INT screenrecord` and `adb pull`.
- The frames: `ffmpeg -i <video> -fps_mode passthrough -frame_pts 1 <dir>/%d.png` cuts every frame
  the recorder wrote; the time of a frame is the number in its name times the stream's `time_base`
  (`ffprobe -show_entries stream=time_base <video>`). A resampling filter such as `-vf fps=60` drops
  frames, and a flash is often exactly one frame.

**Another version of the code.** A replay, and the version before the change where somebody compares
with it — `--base` or `HEAD`, at the pull request levels the commit the change is checked from — is
built in a folder of its own, never by changing the working tree:
`CodingStandards/templates/review/lib/export-version.sh <ref> <folder>` (or `WORKTREE` for a copy of
the uncommitted work). Once nobody in the run needs a copy any more, the copy and its builds are
deleted, and the reports and logs cited as evidence are kept with the run's other evidence;
recordings and frames stay until the task is in the base branch.

### 3. Challenge every pass

A separate agent, given the requirements and the paragraph "Broken", gets every pass with what was
seen and tries to show it wrong, its own way. A pass it breaks becomes a fail, or unproven when what
was seen settles nothing. It gets every item put off until after the merge or left to regression
testing too, and tries to check it now: one it can check is checked.

### 4. Report

The failures come first, each with what the user sees, how to reproduce it and the evidence by path,
and with each the case of `qa/test-cases.md` that reproduces it; then what is unproven and why — it
does not count as passed; then what passed, with what was seen; then what was not checked and why;
then what waits for the merge or for the user's regression testing, each with its check; then what
the app does that nothing written describes — a question, not a failure. Never "everything works":
the report says what was checked.

Each non-batch run, even a clean one, is kept in a folder of its own, `.review/runs/qa-<time>/`:
the report as `report.md`, and its record as `qa.json` — `task`; `started` and `time`, when the
check began and when it ended, in seconds since 1970; `head`; `work`, the fingerprint of the work
checked; `since`, the commit the change was checked from; `extent`, `reachable` or `full`, with its
`reason`; `counts` of `pass`, `fail`, `unproven`, `not_checked`, `after_merge` and `regression`, the
items of the list; `items`, one `{"id", "verdict", "reason", "check"}` for each — the id of its case
or the name of the item, an item of a case on one platform starting with the case id and then a
blank, a colon or another character that is no letter, digit or dash (`TC-012 on iOS`); the verdict
as `counts` names it, the reason for every verdict but `pass`. Mark an open item `required: false`
only if no requirement, exit criterion or mandatory check needs its proof. For `after_merge` and
`regression` give the check due then; `failures`, `[{"case": "<case id>"}]`; and
`behaviour_without_requirement`, `[{"what", "where"}]`, what the app does that nothing written
describes. Run in an agent, `/qa` writes no file `pr-post.sh` reads, now or after the merge: it
returns their text, and the session that runs the loop, or without a loop the top one, writes them
word for word. Before `pr-post.sh` that session adds only the destination `task` and `cause` to
items it transferred under step 7 of `/next`. At every level
`CodingStandards/templates/review/lib/pr-post.sh work` prints `work` and `head` as they are, and at
the pull request levels `merge_base` too: there a `/qa` of the whole pull request records
`merge_base` as `since`, any other the `head` of the `qa.json` before it. Then, at every level,
`CodingStandards/templates/review/lib/pr-post.sh qa <qa-dir>`: it checks the record, prints what
each thing `/qa` left needs next and whose it is, and at the pull request levels posts the report,
in several comments when it is long.

**After the merge.** `publish.sh` lists what `/qa` put off once the pull request is merged — by
`--merge`, or at `pr` when it finds it merged — in `owed.json` in the folder it names:
`.review/runs/after-merge-<task>/`, or one of its own for a task id that was used before.
`/qa --after-merge <task>` makes each check then: `results.json` beside the list gets one
`{"id", "verdict", "evidence", "reason", "task"}` for each — `pass` with what was seen, `fail` with
its reason and the task of the tracker that takes the defect, `not_checked` with its reason, or
`regression` with why it needs the user — and `report.md` says what was looked at.
`pr-post.sh after-merge <folder>` posts the report on the merged pull request.

### 5. When a defect got past

A defect found after this skill passed the change — by the user, by a later check, by a later
task — is a defect of this skill as well as of the code.

1. **The case**: add to `qa/test-cases.md` the case that should have caught it, or sharpen the
   one that was there, with the commit that still has the defect, the commit that fixed it, and what
   a tester had to see to notice it.
2. **Find why it passed**: the case was never written; the change's author left the place out of
   what it may affect, and `/qa` did not reach it either; no tester looked there; a tester looked
   and did not see it (the screen after the transition, not the transition); the challenge accepted
   it.
3. **Correct where it went wrong**: this file when a tester missed it, a case was never written or
   `/qa` did not see how far the change reaches; `/next`, where it asks the author what the change
   may affect, when that account left the place out; the general instruction that would have caught
   it, never the single case, and never by a list of what to look at. In a project the correction is
   an issue (`/reflect`), never an edit of the project's copy of the standards, and the replay is
   made where the issue is taken up.
4. **Replay**: run the skill on the commit that still has the defect and see the defect reported.
   A correction that was not replayed is a guess.
5. **Replay the other cases** of `qa/test-cases.md` that got past `/qa` too, so that the correction
   broke none of them.

## Allowed Prompts
- Read code, tests, the requirements, the tracker and `.review/**`
- Take and release a platform with `device.sh`; build, install and run the app on the simulators,
  emulators and devices it holds, record the screen, cut frames
- Start the testers and the agent of the challenge
- Take another version of the code out into a folder of its own, and delete it and its builds once
  the run no longer needs them
- Write recordings, frames and reports under `.review/runs/` when the project has `.review/`, and
  otherwise under a temporary directory; write `qa/test-cases.md`; outside a project, correct this
  file, or `/next`, after a defect got past
- At every level, read `pr-post.sh work` and run `pr-post.sh qa <qa-dir>`
- The working tree's source and tests: read only — QA reports, the work is done elsewhere
- Git: read-only (`status`, `diff`, `log`, `show`, `ls-tree`, `cat-file`)

## Example Usage

```
/qa                    # the uncommitted change
/qa --task T-016       # against the exit criteria of a task
/qa --base main        # the whole branch since main
/qa --full             # every case of qa/test-cases.md: a full regression
/qa --replay           # every case of qa/test-cases.md that got past /qa
/qa --after-merge T-016   # the checks a merged task put off until then
```
