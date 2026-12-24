# Coding Standards

Standards for how code is written, tested and planned; agent skills that plan a project by them and
take each task from its start to its merge; and templates of the files the skills run on. A project
adds this repository as a git submodule at `CodingStandards/`, and its agent reads everything from
there.

## Usage

### Starting a new project

Every path below is relative to the project root. Add the repository first:

```bash
git submodule add https://github.com/x128/CodingStandards.git CodingStandards
```

Before the agent starts, run the "Setup" command of
[.agents/skills/README.md](./.agents/skills/README.md) in the project root. It links the skills into
the project and adds a line to `AGENTS.md` that tells the agent to write every reply with `/write`.
Then start the agent and type:

```text
/new-project
```

It asks what decides the plan, writes the requirements, the plan, the tracker and `AGENTS.md`, sets
the task loop up and commits all of it before any product code. At the end it says what is left for
you to do, if anything.

A project set up this way holds:

```
MyApp/
├── CodingStandards/       # this repository, as a submodule
├── requirements/
├── PLAN.md
├── TASK_TRACKER.md
├── AGENTS.md
├── .agents/
│   └── skills/            # links to CodingStandards/.agents/skills/
├── .claude/
│   ├── skills/            # links to CodingStandards/.agents/skills/
│   ├── agents/            # from templates/agents/
│   ├── agents.conf        # from templates/agents/
│   └── settings.json      # permissions; below the full cycle, the write-git deny list
├── .review/               # from templates/review/project/
└── qa/
    └── test-cases.md      # kept by /qa, in the form of templates/qa/
```

The URL of the submodule is HTTPS on purpose. It is written into the project's `.gitmodules` and
used by everyone who clones the project, CI included; an SSH URL there makes a GitHub key a
requirement for building it. The repository is public, so HTTPS needs no credentials. To use SSH
yourself, keep the URL and rewrite it on your machine, once, for every repository:

```bash
git config --global url."git@github.com:".insteadOf https://github.com/
```

### Starting from existing code

An inherited repository, or one built before these standards, has no requirements, no plan and no
tracker, so nothing can tell a defect from work never started. Reconstruct the intent before
reviewing or running the loop:

```text
/new-project reconstruct the requirements, the plan and the tracker from the existing code
```

### Running the next task

```text
Do the next task.
```

Any request for task work starts a full run of the loop (autotests, review, triage, fix rounds,
landing), not just an edit. The agent starts the skill `/next` for it by the skill's description, so
you do not type `/next`: "next task", "do T-014" and "continue" start it as well.

A run goes the full cycle, `merge`, unless you say that you want less; `/next --init` writes
it to `.review/land.conf`:

- `merge`: the loop commits on a branch, pushes it, opens a pull request before the autotests — the
  build, fast tests, end-to-end tests for new behaviour and one review cover each task. Each review
  fix needs only its own test. Squash each ready PR separately. After the last merge, run full
  end-to-end regression and `/qa` once for the batch. File defects as new tasks.
- `pr`: it stops at the pull request, and you merge.
- `push`: it stops at the pushed branch.
- `off`: it runs to the end and prints the commit instead of making it.

Whatever the answer, the loop never commits to main directly: a change reaches main only through a
pull request.

The loop is the **default**, never an obligation. "Just make this change", "skip the review", "I'll
write this one myself" are complete instructions.

### Updating the standards

From the project's root:

```bash
CodingStandards/update.sh
```

It moves the submodule to the newest revision and carries what changed in the templates into the
files the project copied out of them; the project's own lines stay. It commits nothing: the update
lands as a task of the loop, or you commit it. Its first run in a clone turns on the hooks of the
standards' copy (`CodingStandards/.githooks`): from then on the submodule's commit moved by hand,
with a checkout or a pull inside it or with `git submodule update --remote`, carries the templates
too. A project whose revision of the standards has no `update.sh` there yet runs
`git submodule update --remote CodingStandards` first and does not commit that move: a move that is
committed leaves the program nothing to carry.

For projects already committed to full delivery, the update installs Claude permissions for routine
Git and GitHub work and a local pre-push check. It keeps existing hooks and reports conflicts with
custom settings. Review the settings diff and restart Claude after setup.

## Structure

```
CodingStandards/
├── README.md
├── AGENTS.md              # for agents: what each document holds, how this repository is changed
├── update.sh              # updates the standards in a project, run from the project's root
├── VERSION                # major.minor.patch
├── requirements/          # what the standards must keep: the owner's goals and policies
├── .githooks/             # run update.sh when the commit of a project's copy is moved by hand
├── standards/             # what the work must be like
│   ├── clean-code.md
│   ├── architecture.md
│   ├── testing.md
│   ├── requirements.md
│   ├── kotlin.md
│   ├── kmp.md
│   ├── swift.md
│   ├── cpp.md
│   ├── checklists/        # every rule of a standard in one sentence
│   └── examples/          # the BAD/GOOD code of the rules
├── .agents/
│   └── skills/            # a folder per skill, each with its SKILL.md
│       ├── README.md
│       ├── code-review/
│       ├── document/
│       ├── groom/
│       ├── loss-check/
│       ├── next/
│       ├── new-project/
│       ├── policy/
│       ├── qa/
│       ├── refactor/
│       ├── reflect/
│       ├── research/
│       ├── self-document/
│       ├── self-improve/
│       ├── system-analyst/
│       ├── test/
│       ├── theory/
│       ├── ui-design/
│       └── write/
├── .claude/
│   ├── hooks/             # what holds the sessions that change this repository
│   └── skills/            # links to .agents/skills/, for Claude Code
├── templates/
│   ├── README.md
│   ├── review/
│   │   ├── lib/
│   │   └── project/
│   ├── agents/
│   ├── self-improve/
│   └── qa/
└── tools/
    ├── mdwrap.py
    ├── requirements-page.py  # one page of a project's requirements, or of what changed in them
    ├── acts.sh            # whether what the standards promise acts in the projects
    ├── evals/             # what agents do with the standards, on kept cases
    └── release.sh
```

## Standards

The first four hold for every project. Each of the other four holds for one stack; a language with
no standard here follows the first four alone.

| Standard | For | What it holds |
|----------|-----|---------------|
| [standards/clean-code.md](./standards/clean-code.md) | Every project | Principles of clean code in any language: SOLID, DRY, naming |
| [standards/architecture.md](./standards/architecture.md) | Every project | Clean Architecture: layers, packages, presentation patterns |
| [standards/testing.md](./standards/testing.md) | Every project | The testing pyramid, test conventions, the strategy of each layer |
| [standards/requirements.md](./standards/requirements.md) | Every project | Requirements in levels: what they are, their files, their form |
| [standards/kotlin.md](./standards/kotlin.md) | Kotlin | Naming, null safety, errors, state, concurrency |
| [standards/kmp.md](./standards/kmp.md) | Kotlin Multiplatform | Project setup, where the tests are, how they run |
| [standards/swift.md](./standards/swift.md) | Swift on iOS | Naming, optionals, errors, state, concurrency, SwiftUI |
| [standards/cpp.md](./standards/cpp.md) | C++ core of native apps | The decisions its code owner makes before any C++ is written |

Five of them (clean-code, architecture, testing, kotlin, swift) have a checklist and a file of
examples under the same file name. The checklist, in
[standards/checklists/](./standards/checklists/), gives every rule in one sentence: a developer
reads it before a task and opens the standard where a line is not clear. The examples, in
[standards/examples/](./standards/examples/), give the BAD/GOOD code of each rule by its number, for
when the words of a rule are not enough. A reviewer reads the standards themselves, and everyone
reads requirements.md.

## Skills

The skills apply the standards, in the open Agent Skills format that Claude Code, Codex, Gemini CLI
and other agents read. [.agents/skills/README.md](./.agents/skills/README.md) says what each one
does and gives the command that links them into a project.

## Templates

A template with a path under "Copy to" is copied into the project once and is the project's own from
then on; the others stay in the submodule and are never edited.
[templates/README.md](./templates/README.md) says what each file does and how the loop is installed.

| Template | Copy to | What it holds |
|----------|---------|---------------|
| [templates/review/lib/](./templates/review/lib/) | — | The loop's scripts, with their prompts and schemas |
| [templates/review/project/](./templates/review/project/) | `.review/` | The project's checks, end-to-end tests, review policy and landing settings, and the forms of its records |
| [templates/agents/](./templates/agents/) | `.claude/agents/`<br>`.claude/agents.conf` | The `reviewer` and `maintainer` subagents, and the model of each role |
| [templates/qa/](./templates/qa/) | — | The form of the project's `qa/test-cases.md`, which `/qa` keeps |
| [templates/self-improve/](./templates/self-improve/) | — | The tools of `/self-improve`; never copied into a project that is measured |

## Editing this repository

[AGENTS.md](./AGENTS.md) holds the rules an agent follows when it changes this repository.
[tools/mdwrap.py](./tools/mdwrap.py) keeps the Markdown wrapped at 100 columns (`check`, `fill`).
