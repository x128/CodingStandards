---
name: new-project
description: >-
  Plan a new project before any code: ask the user what decides the plan, then write the
  requirements, the plan, the task tracker and AGENTS.md. Use when a project or a product is
  started from an idea, and when existing code has no requirements, plan or tracker and the user
  wants them reconstructed.
---

# New Project Skill

Takes a project from an idea to files the work can start from: `requirements/`, `PLAN.md`,
`TASK_TRACKER.md` and `AGENTS.md`, committed before a line of product code exists. A plan that
stays in the conversation does not exist: the next session cannot tell a defect from work never
started. Say which step you are on as you go.

## Instructions

### 1. Ask

Ask 10–20 questions whose answers change the plan, and stop when they are enough for the business
goals and the policies. A block at a time, in this order, without what the user already said:

- **The product**: what it does, how the user does that today, what is hardest in it; who the user
  is. Asked as text, without options: made-up options read as already settled.
- **The core**: platforms; online, offline or both; the things the product is about; what the user
  does again and again.
- **The limits**: what is not in the first version, three things at least; what AI does, if
  anything; who else meets the result; history, sharing, export, the law, where the product has
  them.
- **The use**: how the user sees progress; the smallest thing they decide.
- **The technology**: what they want or rule out; how the product reaches its users.
- **The two questions of every project**, below, last, unless already answered.

A card is all the user sees while it is open: its first question opens with its topic in plain
words, and each question says in its own text what it is about. Only an answer settles a question:
"go on", silence, a recommendation or a conclusion of yours settle nothing, and the question stays
open in the task that waits on it.

**The two questions** are copied, translated sentence by sentence into the user's language, with
nothing added and no example from the product. ViewModel, use case, git and pull request stay in
English. In a project with no screens, the screens and ViewModels become the classes that call the
use cases.

> Now let's talk a bit about the app's architecture. I will build the app in three layers:
>
> Presentation: screens with ViewModels
> ㅤㅤ↓
> Domain: use cases
> ㅤㅤ↑
> Data: repositories
>
> Where there is business logic, there is a use case. Where there is no logic, does the ViewModel
> call the repository directly, or still go through a use case? This rule is for the whole app.

- *Directly to the repository*: a use case only where there is logic. Fewer classes, but a
  ViewModel may call both use cases and repositories.
- *Always through a use case*: even if the use case is one line. A ViewModel calls only use cases,
  but there are more classes.

> Comments in the code: do we try to write code without them, so that it explains itself, or are
> comments a normal part of the code?

- *Code without comments (Recommended)*: the code's structure says what it does: simple functions,
  each with its own job, clear names.
- *Comments are fine*: the agent writes and updates them where it sees fit.

Who writes to git is not asked: the agent takes a finished task through the full cycle, up to the
merge into the main branch. A user who wants less says so, at any time.

### 2. The requirements and the plan

The requirements, in levels, are written as `CodingStandards/standards/requirements.md` says: read
it now. From existing code they are restored with `/system-analyst`. Only what the user decided goes
in; a choice you made where nobody had said is marked `Decided by: agent`. What the product is built
with is no requirement: it goes into `AGENTS.md`.

`PLAN.md` is an index and nothing else: under the name of each epic, lines `- [ ] T-001 Title`; what
comes after the first version is `F-001`, in epics named `Post-MVP: …`.

**An epic is one thing the user can do after it that they could not do before**, named in their
words, whatever layers it touches. "Save a recipe from a web page" is one; "Data model", "Storage",
"Screens" are not: after any of them the user can do nothing new. The first epic is the smallest
thing the user can try, and T-001, the first task in it, sets the project up by the standard of its
stack. What an epic works without belongs to a later one. A study an epic needs, such as the choice
of the engine or the database, is its task, before the tasks that use it (`/research`): the
candidates are tried on the target device against the numbers of the goal, and the user decides. A
prototype names what becomes of its code — deleted, or taken over by a named task — and is written
by the same standards.

Show the user the list of epics, each with one line on how they will see that it works, before you
write the tasks: the list is theirs to check, the tasks are yours.

### 3. The tracker

`TASK_TRACKER.md` holds every task in full:

```markdown
# [Product] — Task Tracker

> All tasks. What they build: requirements/. In what order: PLAN.md.

## Rules

- An ID is permanent. The next one is printed by
  `CodingStandards/templates/review/lib/number.sh task`.
- Status: 💡 to-do · ⏳ in progress · ✅ done · ❌ cancelled, with the reason.
- An exit criterion is what the user sees or what the product must match, and only where the user
  said it or there is nothing to choose. None is invented: a task may have none yet.
- An epic is one thing the user can do after it that they could not do before.

## Epics

1. **[What the user can do]** — how the user sees that it works

## [What the user can do]

### T-001: Task title
- **Status**: 💡 to-do
- **Epic**: [What the user can do]
- **Blocks**:
    T-002 Another title

What to do.

Measurable exit criteria:
- ✅ Opens every sample file of format version 1.1
```

The relations are `Shares context with`, `Blocks`, `Blocked by`, each reference on its own line with
its title; one with no entries is left out. One deliverable a task, and no task nobody asked for. No
estimates of time. A criterion never says that the code builds, that the tests pass or how the code
is made: the checks and the review hold that. A choice about the product nobody made is written into
the task as a question, never as a criterion.

Then compare the two files: every task is in both, under the same epic, and no epic needs a task of
a later one.

### 4. AGENTS.md and the first commit

1. Where the stack names packages in reverse-domain notation, ask for the root package name and
   wait. Never derive an identifier of the owner — a package, a domain, an account — from a remote,
   a folder or `git config`, nor offer such a guess as an option.
2. Complete `AGENTS.md`. It is read on every request, so it holds only this, with the line on
   `/write` that the link command added:

   ```markdown
   # ProjectName

   One sentence on what the product is.

   Code follows the standards in `CodingStandards/`; `CodingStandards/README.md` says which to read
   and when. An empty folder means the submodule is not initialised.

   Requirements — `requirements/`, plan — `PLAN.md`, tasks — `TASK_TRACKER.md`.

   ## How the code is made

   - A request with nothing to check or decide: [the answer]
   - Comments in the code: [the answer]
   - Who writes to git: the agent, the full cycle up to the main branch, which takes changes only
     through a pull request

   ### Tech Stack

   | Component | Library | Module |
   |-----------|---------|--------|

   ### Architecture

   A diagram in ASCII, the components, the key interfaces.
   ```
3. `/maintain --init` sets the task loop up and makes the first commit, with every file of this
   skill in it. No product code is in it.

## Allowed Prompts
- Read the project and the standards; write `requirements/`, `PLAN.md`, `TASK_TRACKER.md`,
  `AGENTS.md`
- Write no product code

## Example Usage

```
/new-project
/new-project reconstruct the plan of this code
```
