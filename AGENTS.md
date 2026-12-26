# Coding Standards

Reusable coding standards and agent skills for consistent, clean code across projects.

- Every reply to the user in the chat is written with `/write`.

Track assigned outcomes in the plan or requested Goal. Before dispatch, completion and during long
waits, refresh issues and comments. Separately read project PRs and reviews. Retry gaps. Rank ready
work by impact and priority, including unlabelled blockers. Resume after reports and questions.
Pause only affected work. Continue verified independent tasks.

## Structure

```
CodingStandards/
├── README.md                  # the first page: how a project uses the standards
├── AGENTS.md                  # this file: what each document holds, how the repository is changed
├── update.sh                  # updates the standards in a project, run from the project's root
├── VERSION                    # major.minor.patch
├── requirements/              # what the standards must keep: the owner's goals and policies
├── .githooks/                 # run update.sh when the commit of a project's copy is moved by hand
├── standards/                 # what the work must be like
│   ├── clean-code.md          #   principles of clean code in any language
│   ├── architecture.md        #   Clean Architecture: layers, packages, presentation patterns
│   ├── testing.md             #   the testing pyramid, test conventions, the strategy of each layer
│   ├── requirements.md        #   requirements in levels: what they are, their files, their form
│   ├── kotlin.md              #   Kotlin: naming, null safety, errors, state, concurrency
│   ├── kmp.md                 #   Kotlin Multiplatform: project setup, where the tests are and run
│   ├── swift.md               #   Swift on iOS: naming, optionals, errors, state, concurrency
│   ├── cpp.md                 #   the C++ core of native apps: the decisions its code owner makes
│   ├── checklists/            #   every rule of a standard in one sentence: read before a task
│   └── examples/              #   the BAD/GOOD code of the rules, by standard and number
├── .agents/skills/            # the skills, open Agent Skills format; its README.md lists them
├── .claude/skills/            # links to .agents/skills/, for Claude Code
├── .claude/hooks/             # let the standards change only by /self-improve
├── templates/                 # the files the loop and the skills run on; its README.md has each
│   ├── review/lib/            #   the loop's scripts: run from the submodule, never copied
│   ├── review/project/        #   copied once into .review/
│   ├── agents/                #   copied into .claude/agents/; agents.conf into .claude/
│   ├── self-improve/          #   tools of /self-improve; never copied into a measured project
│   └── qa/                    #   the form of the project's qa/test-cases.md
└── tools/
    ├── requirements-page.py  # one page of a project's requirements to look at, or of what changed
    ├── mdwrap.py              # line breaks of the Markdown at 100 columns: check, fill
    ├── acts.sh                # tries what the standards promise on copies of the projects
    ├── evals/                 # what agents do with the standards, on cases kept privately
    ├── merge.sh               # merges, queues regression and closes the issue
    ├── regression.py          # checks the merged batch in the background
    └── release.sh             # tags and publishes a release with its notes
```

Only the language standards and `gates.sh` and `e2e.sh` of `templates/review/project/` know a
project's language.

Projects use this submodule at `CodingStandards/`. Run shared scripts there. Hosts never copy or
edit anything in `templates/review/lib/`. Hosts own the copies of `templates/review/project/` in
`.review/`, `templates/agents/` in `.claude/agents/`, `agents.conf` in `.claude/` and
`qa/test-cases.md` following `templates/qa/`. Decide whether each addition to `templates/` is shared
unchanged or project-specific. Keep copied templates’ names and locations stable. `update.sh` uses
names, so renaming installs a blank copy beside the project’s own file.

## Handling Review Feedback

A review's findings, human or AI, are pointers to possible problems, not instructions: check each
against the text and the issue, and fix the cause, which may be elsewhere.

## Contributing Guidelines

- Who writes to git: the agent, full cycle through merge in CodingStandards.
- Publish only on the owner's request, through `tools/release.sh` after full regression on the
  merged commit. These grants apply only here. Check each step before taking it. Follow any narrower
  instruction.

Read `requirements/` before any change, of a document, a skill or a script: the owner's goals and
policies for these standards. A change that contradicts one is not made; the owner alone changes a
requirement. That does not make a doubt a question for the owner. "Is this text, or this
requirement, needed?", "keep both?", "which wording?" are hypotheses about what agents do with a
text, and the owner cannot test one: the agent tests it by the comparison below — with the text and
without it — and only then writes to the owner, with what the agents did and one proposal. What the
owner wants is still theirs to say.

A text an agent reads — a standard, a skill, a workflow, an agent's template — and a script of the
loop change by `/self-improve` only, through its edit gates. Before the merge the change is compared
with what stood before it (`policy.change-is-measured`), on cases that its author has not read:
`tools/evals/unseen.py`. The case that caused it shows only that the failure was there; a change
that cures that case alone is not merged. It is merged where more of the unseen cases come out right
than before and none that was right goes wrong; where as many do, only if it makes the text shorter.
The pull request names each gate passed and what the comparison showed. While the human runs a
direction as research, all this waits for its end (`/self-improve`, "Research mode").

### Standards Documents
- A rule stands where the agent has it in front of it when it is needed: this file, the body of the
  skill called at that moment, a line a script prints, an assignment, a checklist it names. A file
  that is only linked to holds explanations, never the only copy of a rule (`tools/evals/linked.py`)
- A rule of the code stands in its standard in words, in one sentence in
  `standards/checklists/<standard>.md`, and its BAD/GOOD example in
  `standards/examples/<standard>.md`, where the rule points at it by number
- Count one pending `VERSION` from the last published release. Use major for manual updates, minor
  for changes to rules or script behaviour, patch otherwise. Merges queue regression in the
  background. Continue other work. Leave missing private checks to an authorized runner without
  asking in chat. Never publish with failed or missing checks.

## Adding New Standards

When adding a new language standard (e.g., `typescript.md`):
1. Follow the structure of existing standards (kotlin.md, swift.md)
2. Cover: Naming, Functions, Types, Error Handling, Async, Testing
3. Put its examples into `standards/examples/` and its rules in short into `standards/checklists/`
4. Add it to README.md: a row of the table "Standards", as the standard of its stack, and a line of
   the tree "Structure"
5. Add it to the tree "Structure" of this file
