# CodingStandards

Reusable coding standards and agent skills for consistent, clean code across projects.

- Every reply to the user in the chat is written with `/write`.

## Structure
```
AGENTS.md, README.md
standards/                 # What the work must be like
  clean-code.md            #   language-agnostic principles
  architecture.md          #   Clean Architecture, package organization, presentation patterns
  testing.md               #   testing pyramid, conventions, per-layer strategies
  kotlin.md, swift.md      #   per-stack standards
  kotlin-multiplatform.md  #   KMP project init, test locations, runners, frameworks
  cpp.md                   #   C++ core under native apps: the code owner's decisions
  requirements.md          #   requirements of a project in levels: what they are, their form
  checklists/              #   the rules of each guide, one sentence each: read before a task
  examples/                #   the BAD/GOOD examples of the guides, by guide and number
workflows/                 # How the work goes
  planning-guide.md        #   FIRST: intake, requirements, plan, task tracker — before any code
  execution-guide.md       #   rules for finishing a task — whoever does the work
  task-loop.md             #   the machine that runs those rules: gates → executor → reviewer → maintainer
  maintainer-training.md   #   how a correction becomes a rule, and which file it goes in
.agents/skills/            # Skills, open Agent Skills format; .claude/skills/ links to them
templates/                 # Copy-and-fill starting points (.review/, .claude/agents/)
templates/self-improve/    # Tools of /self-improve; never copied into a project that is measured
tools/mdwrap.py            # Line breaks of the Markdown at 100 columns: check, fill
```

Language-specific standards (kotlin.md, swift.md, cpp.md) are per-stack. Everything else — including
the review pipeline — is language-agnostic by design: only `templates/review/project/gates.sh` knows
what language a project is written in.

This repo is consumed as a submodule at `CodingStandards/`. Templates are split by ownership:
`templates/review/lib/` runs from the submodule and is never copied or edited by host projects;
`templates/review/project/` and `templates/agents/` are copied out into `.review/`, and into
`.claude/agents/` and `.claude/` (`agents.conf`), and belong to the host project from then on. When
adding to `templates/`, decide which side a file is on — shared and identical everywhere, or
project-specific.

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

When adding a new language standard (e.g., `TYPESCRIPT.md`):
1. Follow the structure of existing standards (kotlin.md, swift.md)
2. Cover: Naming, Functions, Types, Error Handling, Async, Testing
3. Include language-specific idioms and best practices
4. Put its examples into `standards/examples/` and its rules in short into `standards/checklists/`
5. Update README.md to include the new standard
