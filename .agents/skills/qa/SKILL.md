---
name: qa
description: >-
  Check a finished change the way its user will meet it before it is shown as done: each exit criterion with evidence, the app run on each platform with
  every touched transition recorded and read frame by frame, edge states, budgets and regressions —
  each check by its own agent, each pass challenged by another. Use before a task is shown as done,
  when asked to test, check or verify a change, and when a defect got past an earlier check.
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
or a test (`policy.qa-from-outside`, `CodingStandards/requirements/0-policies.md`). It never fixes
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

### 1. The list of what to check

`/qa` keeps the project's test cases in `qa/test-cases.md` (format:
`templates/qa/test-cases.example.md`): each says what the user does and sees, and how it is
covered — by `/qa` by hand, or by a named end-to-end test. A case that no end-to-end test can see
says why, `manual: <why>`: `/qa` writes that reason, never the one who fixes. A unit or integration
test does not take a case off `/qa`; an end-to-end test does. A project without the file starts it
with the list of this run.

**The extent.** `/qa` decides between the cases the change can reach and the full regression, every
case of `qa/test-cases.md`, and writes the choice and its reason at the top of the list. Full when
the change reaches what other features share — the app's start, the shared (core) part of how its
objects are made, a binding other features resolve, navigation, the storage schema or its
migrations, the build or its configuration, the shared theme or components, the platform versions —
or when the cases it can reach are most of the file anyway. What a new feature only adds — its own
bindings, its module added to the list the app starts with, its screen added to the navigation —
stays with that feature's cases, the cases of the screen it is reached from, and the app's first and
next launch; a change to how existing screens are reached is navigation. The user or the
requirements can still ask for a full run (`--full`).

Write the list of this run down before any check runs: what is not on the list is not checked,
and the report says so.

1. **The change**: the uncommitted work, or `--base <ref>`; the task and its exit criteria from the
   tracker. At `LANDING=pr` and `merge` (`.review/land.conf`) it is the pull request's: the first
   `/qa` checks its whole change, from the merge base; one after a fix or a merge of the base
   branch, the change since the work the last `/qa` checked, with only the cases it can reach —
   after a merge, only those the pull request's change reaches as well.
2. **What the change can break.** Hold the whole app in view: the requirements, `qa/test-cases.md`,
   the code around the change. Read what the change's author wrote it may affect, and the diff.
   Judge from the whole app which features the change can reach — through shared code, state, data,
   navigation and platforms — including what the author did not name, and take their cases. A
   behaviour the change adds or changes gets its case added or changed in the file, a new one under
   the number that `CodingStandards/templates/review/lib/number.sh case` prints. A case covered
   by an end-to-end test is not walked by hand, except a few chosen anew each run to check the
   tests themselves; a case that fails by hand while its test passes is reported as a fault of
   that test or its environment.
3. **The neighbours**: behaviours that share the changed code but are not the point of the change —
   they are where regressions hide.
4. **The states of each behaviour**: first launch and later launches; empty, one, many, the largest
   the requirements name; slow, failing and missing data; no network; no permission; the app sent to
   the background and back, and its process killed and started again; rotation or a window size
   change; light and dark appearance; the largest text size; the same action twice quickly; leaving
   in the middle. Keep the ones the change can reach.
5. **The numbers the requirements set** for these behaviours — time, memory, size — and where each
   is written.
6. **The version to compare with**: `--base` or `HEAD`, at the pull request levels the commit the
   change is checked from, taken out into its own folder ("Another version of the code", below) and
   built there. Neighbours and numbers are compared with it.
7. **The time of each check**, set by what is at stake in its items, so that the whole run fits
   the time the work has.

### 2. The checks

Each check is run by its own agent, on the model of the role `QA` in `.claude/agents.conf`. It gets
the list and the standards, never the reasoning of whoever made the change, and returns a verdict
per item — pass, fail, unproven, not checked, after the merge or regression — with its evidence: a
log, a frame, a measurement, each by path. A pass with no evidence is not a pass. What the app does
that no requirement, exit criterion or case describes is none of these: nothing says what should be,
and `/qa` does not decide it. The check reports it apart, with what the user does and sees and
where, and `/qa` writes no case for it until what should be is decided (`/maintain`, "What goes to
the user"). What any user would call broken is no such thing: a crash, a hang, lost data, a control
that looks usable and does nothing, a screen that jumps, changes its look by itself or whose parts
disagree with each other fail whatever is written, on the list or not, wherever a check saw them;
`/qa` writes the case of each and lists it in `failures`.

An item is after the merge only when nothing can check it while the pull request is open. Its reason
says why, and its `check` says what will be looked at then. An item that needs the user — their
account, their hand, a device of theirs with no yes in force — is `regression`, with why and what
they check: it holds no merge and proves no failure fixed. An item that a tool or a device kept from
being checked is not checked, never after the merge, and `/qa` never puts a case of
`qa/test-cases.md` off: it is what the user sees in the app.

| Check | Fails when |
|---|---|
| **Criteria** — each exit criterion the running product can show, by a check there repeated with its artefact, whatever tests cover it | a criterion is not met, or is claimed without evidence; one that cannot be checked is reported as not checked, never as met; one that can be checked only once the change is merged, as after the merge |
| **Motion** — the app run on each platform; every transition on the list recorded and read frame by frame (below) | any frame the user would see as a flash, a jump or a wrong state |
| **States** — each state on the list driven on the device and captured | the app does what the requirements, an exit criterion or a case say it must not for that state, or is broken, as above; what none of them describes is reported apart, as a question |
| **Numbers** — each number of the list measured with the platform's tools, the same way on both versions | the measurement misses the number |
| **Neighbours** — the neighbours, with the same checks, on both versions | anything that worked in the version to compare with does not |
| **Parity**, only where the project ships more than one platform — the same behaviour on each | the platforms differ where the requirements do not say they differ |

Checks that build in the same tree, or drive the same simulator, emulator or device, run one after
another, never at once. The list gives each check a time; a check that has spent it reports what it
has, and the rest as not checked, rather than holding a device the next check waits for. A check
that changed a device setting — network, permissions, appearance, text size, rotation — sets it back
before it ends. Before a check boots, drives, erases or switches off a simulator, emulator or
device, it takes the platform with `CodingStandards/templates/review/lib/device.sh take <platform>`,
which waits while a run of the end-to-end tests, or a check of another copy of the project, is on
it; it takes it again to keep it, and the last check switches off what the checks booted and gives
the platform back with `device.sh release <platform>`. A device is switched off only with
`device.sh off`, never another way. A device of the user's own: execution-guide.md, "The user's own
device".

**Measuring.** Smoothness and the frame rate are checked only on a real device of the class the
requirements name, never on a simulator. A measurement repeats what the user or the requirement
described, under the heaviest load — an empty cache, data not seen before, the fastest gestures —
with its scenario written beside the result.

**Recording a transition.** A screenshot after a transition shows where it ended, not what the user
saw on the way.

- iOS: `xcrun simctl io <device> recordVideo --codec=h264 <file> &`, wait for `Recording started`,
  touch, wait until nothing moves, then `kill -INT` the recorder and `wait` for it. Touch with the
  session's simulator control tool where there is one, or with the project's end-to-end harness.
  Stop a recorder only with `INT`: one whose client is killed any other way keeps recording inside
  the simulator, and every later recording fails with "Host recording is already in progress" until
  the simulator is shut down and booted again.
- Android: `adb shell settings put system show_touches 1`, so the touch is visible in the frames;
  `adb shell screenrecord /sdcard/<file>.mp4 &`, `adb shell input tap <x> <y>`, then
  `adb shell pkill -INT screenrecord` and `adb pull`.

**Reading the frames.** Cut every frame the recorder wrote, each named by its own timestamp:
`ffmpeg -i <video> -fps_mode passthrough -frame_pts 1 <dir>/%d.png`. A resampling filter such
as `-vf fps=60` drops frames, and a flash is often exactly one frame. The time of a frame is its
number times the stream's `time_base` (`ffprobe -show_entries stream=time_base <video>`). Look
at every frame from the touch until nothing moves any more. Every frame in that range must show
either the screen being left, the screen arriving, the animation between them, or a state the
requirements describe. Report with frame numbers and times:
- a frame that is blank, white or black where the previous screen or content should be;
- content shown and then replaced by other content: a placeholder of one size swapped for content
  of another, a spinner or progress text that appears and is gone, two versions of the same thing
  at once;
- an element that moves without the user moving it: a layout jump, a scroll position lost;
- text, images or colours that change and change back.

Also take from the frames the time from the touch to the first frame with the final content; it
is the number the user feels.

**Another version of the code.** A replay and the version to compare with are built in a folder of
their own, never by changing the working tree:
`CodingStandards/templates/review/lib/export-version.sh <ref> <folder>` (or `WORKTREE` for a
copy of the uncommitted work). Once no check or challenge of the run needs a copy any more, the
copy and its builds are deleted, and the reports and logs cited as evidence are kept with the run's
other evidence; recordings and frames stay until the task is in the base branch.

### 3. Challenge every pass

A separate agent gets every pass with its evidence and tries to show it wrong: reads the frames
again, repeats the check, tries the neighbouring input or state. A pass it breaks becomes a fail, or
unproven when the evidence settles nothing. It gets every item put off until after the merge or left
to regression testing too, and tries to check it now: one it can check is checked.

### 4. Report

As execution-guide.md, "Reporting to the user", says. The failures come first, each with what the
user sees, how to reproduce it and the evidence by path, and with each the case of
`qa/test-cases.md` that reproduces it; then what is unproven and why — it does not count as passed;
then what passed, with its evidence; then what was not checked and why; then what waits for the
merge or for the user's regression testing, each with its check; then what the app does that nothing
written describes — a question, not a failure. Never "everything works": the report says what was
checked.

Each run, one where nothing failed too, is kept in a folder of its own, `.review/runs/qa-<time>/`:
the report as `report.md`, and its record as `qa.json` — `task`; `started` and `time`, when the
check began and when it ended, in seconds since 1970; `head`; `work`, the fingerprint of the work
checked; `since`, the commit the change was checked from; `extent`, `reachable` or `full`, with its
`reason`; `counts` of `pass`, `fail`, `unproven`, `not_checked`, `after_merge` and `regression`, the
items of the list; `items`, one `{"id", "verdict", "reason", "check"}` for each — the id of its case
or the name of the item, an item of a case on one platform starting with the case id and then a
blank, a colon or another character that is no letter, digit or dash (`TC-012 on iOS`); the verdict
as `counts` names it, the reason for every verdict but `pass`, and for `after_merge` and
`regression` the check that will be made then; `failures`, `[{"case": "TC-nnn"}]`; and
`behaviour_without_requirement`, `[{"what", "where"}]`, what the app does that nothing written
describes. Run in an agent, `/qa` writes no file `pr-post.sh` reads, now or after the merge: it
returns their text, and the session that runs the loop, or without a loop the top one, writes them
word for word and runs `pr-post.sh`. At every level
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

An item `qa` in the list means that no `/qa` checked the task yet (`QA_AFTER_MERGE` of
`.review/land.conf`). An item `e2e` beside it is settled before that by `e2e-gate.sh merged` on the
updated base branch, and by no result. `/qa --after-merge <task>...` then names every task that
waits, and one run on the updated base branch checks them all, by sections 1 to 3: the list is of
their changes together, each thing on it checked once. `results.json` of a task gets an entry for
each of its exit criteria and each case its change reaches, and one for `qa` only where it has
neither; a `fail` also says in `brought_by` the task whose change brought it, or `earlier` where
none of them did, found by the version before that task's merge where the diff does not show it.
`report.md` of each says what was seen for that task.

### 5. When a defect got past

A defect found after this skill passed the change — by the user, by a later check, by a later
task — is a defect of this skill as well as of the code.

1. **The case**: add to `qa/test-cases.md` the case that should have caught it, or sharpen the
   one that was there, with the commit that still has the defect, the commit that fixed it, and
   the check that should have caught it.
2. **Find why it passed**: the case was never written; the change's author left the place out of
   what it may affect, and `/qa` did not reach it either; the behaviour or the state was not on the
   list; no check looked at it; a check looked at the wrong thing (the screen after the transition
   instead of the frames during it); the challenge accepted weak evidence.
3. **Correct where it went wrong**: this file when a check missed it, a case was never written or
   `/qa` did not see how far the change reaches; `/maintain`, where it asks the author what the
   change may affect, when that account left the place out; the general instruction that would have
   caught it, never the single case. In a project the correction is an issue, never an edit of the
   project's copy of the standards (maintainer-training.md), and the replay is made where the issue
   is taken up.
4. **Replay**: run the skill on the commit that still has the defect and see the defect reported.
   A correction that was not replayed is a guess.
5. **Replay the other cases** of `qa/test-cases.md` that got past `/qa` too, so that the correction
   broke none of them.

## Allowed Prompts
- Read code, tests, the requirements, the tracker and `.review/**`
- Take and release a platform with `device.sh`; build, install and run the app on the simulators,
  emulators and devices it holds, record the screen, cut frames
- Start an agent for each check and for the challenge
- Take another version of the code out into a folder of its own, and delete it and its builds once
  the run no longer needs them
- Write recordings, frames and reports under `.review/runs/` when the project has `.review/`, and
  otherwise under a temporary directory; write `qa/test-cases.md`; outside a project, correct this
  file, or `/maintain`, after a defect got past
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
/qa --after-merge T-016 T-017   # merged tasks that no /qa checked yet, in one run
```
