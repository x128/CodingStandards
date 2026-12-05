# Coding Standards

Reusable coding standards and agent skills for consistent, clean code across projects.

- Every reply to the user in the chat is written with `/write`.

## Structure

```
CodingStandards/
├── README.md                  # the first page: how a project uses the standards
├── AGENTS.md                  # this file: what each document holds, how the repository is changed
├── update.sh                  # updates the standards in a project, run from the project's root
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
├── workflows/                 # how the work goes
│   ├── planning-guide.md      #   first: intake, requirements, plan, task tracker, before any code
│   ├── execution-guide.md     #   the rules that take a task from to-do to committed
│   ├── task-loop.md           #   the loop that applies them: gates, executor, reviewer, maintainer
│   └── maintainer-training.md #   how a correction becomes a rule, and which file it goes in
├── .agents/skills/            # the skills, open Agent Skills format; its README.md lists them
├── .claude/skills/            # links to .agents/skills/, for Claude Code
├── templates/                 # the files the loop and the skills run on; its README.md has each
│   ├── review/lib/            #   the loop's scripts: run from the submodule, never copied
│   ├── review/project/        #   copied once into .review/
│   ├── agents/                #   copied into .claude/agents/; agents.conf into .claude/
│   ├── self-improve/          #   tools of /self-improve; never copied into a measured project
│   └── qa/                    #   the form of the project's qa/test-cases.md
└── tools/mdwrap.py            # line breaks of the Markdown at 100 columns: check, fill
```

Language-specific standards (kotlin.md, kmp.md, swift.md, cpp.md) are per-stack. Everything else —
including the review pipeline — is language-agnostic by design: only `gates.sh` and `e2e.sh` of
`templates/review/project/` know what language a project is written in.

This repo is consumed as a submodule at `CodingStandards/`. Templates are split by ownership:
`templates/review/lib/` runs from the submodule and is never copied or edited by host projects;
`templates/review/project/` and `templates/agents/` are copied out into `.review/`, and into
`.claude/agents/` and `.claude/` (`agents.conf`), and belong to the host project from then on, as
does `qa/test-cases.md`, written in the form of `templates/qa/`. When adding to `templates/`, decide
which side a file is on — shared and identical everywhere, or project-specific. A template that is
copied out keeps its name and its place in the project: `update.sh` carries a file by its name, and
a renamed one reaches the project as a blank copy beside the project's own file.

## Handling Review Feedback

Reviewers — human or AI — find issues. They don't have your full context, and a finding may itself
be wrong. Treat every review comment as a pointer to a possible problem, not as an instruction to
follow. The reviewer identifies the issue, you own the fix: how each finding is checked and answered
is in execution-guide.md, "A review's findings".

## Contributing Guidelines

### Standards Documents
- A rule stands in its guide in words; its BAD/GOOD example stands in
  `standards/examples/<guide>.md`, and the rule points at it by number
- The rule in one sentence stands in `standards/checklists/<guide>.md`
- Keep examples concise but realistic
- Follow the existing section structure (Table of Contents, clear headers)

## Adding New Standards

When adding a new language standard (e.g., `typescript.md`):
1. Follow the structure of existing standards (kotlin.md, swift.md)
2. Cover: Naming, Functions, Types, Error Handling, Async, Testing
3. Include language-specific idioms and best practices
4. Put its examples into `standards/examples/` and its rules in short into `standards/checklists/`
5. Add it to README.md: a row of the table "Standards", as the standard of its stack, and a line of
   the tree "Structure"
6. Add it to the tree "Structure" of this file
