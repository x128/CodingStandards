# Requirements

What the product must do, written in levels, from what the business wants down to the code. The
requirements are files in the project, in `requirements/`. Everyone who works on the product reads
them, and whoever does a feature changes them together with the code.

A project keeps its requirements either in levels, as this document says, or in one file,
`REQUIREMENTS.md`, as planning-guide.md, Step 1, writes it. Which of the two a project has is seen
by what lies in it. What the standards say about levels — the chain upward, requirement files in the
scope of a task, the skill `/system-analyst` — holds for a project that has `requirements/`.

A requirement is something that can be seen from outside the code: in the product's behaviour, in
its terms, or in a contract with another system. How the code is made, its design and the plan are
not requirements. In a project with levels the decisions on how the code is made — the answers to
planning-guide.md, "Three questions of every project", the tech stack, the architecture — stand in
the project's `AGENTS.md`, section "How the code is made": where the standards say to read or write
in the requirements a decision on how the code is made — the requirement "Who writes to git", the
Tech Stack, the architecture, a recorded exception to a rule of the code — in such a project they
mean that section.

## Levels

| Number | File or folder | What it holds | Id |
|---|---|---|---|
| 0 | `0-business-goals` | what the business wants | `goal.` |
| 0 | `0-policies` | what the product must keep whatever its features are: a law, a rule of the business | `policy.` |
| 1 | `1-product-features` | what a user can do or get, and what changes for them | `feature.` |
| 2 | `2-system-requirements` | exact behaviour: scenarios, messages, numbers, data, contracts with other systems | `requirement.` |
| 3 | `src/`, `tests/` | the code | |

Each step down is a choice of how to meet the level above. A project starts at any level; a level
with no text is not an error.

## Where the files are

```
requirements/
├── 0-business-goals.md
├── 0-policies.md
├── 1-product-features.md
└── 2-system-requirements.md
```

A level is one file; when the file grows past about 400 lines it becomes a folder of the same name
with a file per area.

## Working with them

- **Read the whole chain upward** before a feature: the system requirements it touches, the features
  they serve, the goals and policies above them, as far up as there is text. In a small project read
  everything.
- **A feature is done on every level at once.** One change edits the feature, the system
  requirements, the code and the tests.
- **Decide by the chain.** With the goal and the feature in front of you, make the technical
  decisions yourself. Ask the user only what the levels above do not settle and what changes the
  product a user gets.
- **Text and code agree when the change is done.** Requirements may run ahead of the code, never
  behind it.

## The form

```markdown
### Record who took a book
`feature.record-who-took-book`
- **Status**: agreed
- **Serves**: `goal.books-come-back`

The owner of the books records which book went to which friend in ten seconds, while the friend is
still at the door.
```

- The line under the heading is the id: `goal.`, `policy.`, `feature.` or `requirement.`, then
  words. An id never changes.
- **Status**: `agreed`, `waiting for an answer`, `wanted, not planned` or `dropped`. **Serves**: the
  id of what it serves on the level above, or `nothing above`.
- A system requirement states its input and its outcomes, then numbered points of exact behaviour.
  Every point has an automated test, and a test counts only if it fails when the behaviour is
  broken. One that names another requirement whole takes on every point of it: name the points you
  mean.
- What you decided yourself, where nobody had said, is marked in the requirement itself:
  `Decided by: agent`, or the mark the project already uses.
- A question that cannot be asked now is written into the task that waits on it, with the answer you
  would choose (planning-guide.md); the requirement it is about has `Status: waiting for an answer`.
- A requirement says what holds now: no record of who said what and when, and no quotes.

Restoring requirements that are missing, and sorting out ones that contradict each other, is the
work of the skill `/system-analyst` in a project with levels; a project with the one file restores
it as planning-guide.md, Steps 1-2, says. A project that has neither yet gets the one file, unless
its user asks for levels.
