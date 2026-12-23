# Requirements

What the product must do, written in levels, from what the business wants down to the code. The
requirements are files in the project, in `requirements/`. Everyone who works on the product reads
them, and whoever does a feature changes them together with the code.

A requirement is something that can be seen from outside the code: in the product's behaviour, in
its terms, or in a contract with another system. How the product looks is seen from outside: it is a
requirement like any other. How the code is made and the plan are not requirements. What a project
decided on how its code is made — its answers to the questions the standards ask of every project,
its tech stack, its architecture, an exception to a rule of the code — stands in its `AGENTS.md`,
section "How the code is made".

## Levels

| Number | File or folder | What it holds | Id |
|---|---|---|---|
| 0 | `0-business-goals` | what the business wants | `goal.` |
| 0 | `0-policies` | what the product must keep whatever its features are: a principle of its owner, a law, a rule of the business | `policy.` |
| 1 | `1-product-features` | what a user can do or get, and what changes for them | `feature.` |
| 2 | `2-system-requirements` | exact behaviour and exact look: scenarios, messages, screens, components, numbers, data, contracts with other systems | `requirement.` |
| 3 | `src/`, `tests/` | the code | |

Each step down is a choice of how to meet the level above. A project starts at any level; a level
with no text is not an error.

## Where the files are

```
requirements/
├── 0-business-goals.md
├── 0-policies.md
├── 1-product-features.md
├── 2-system-requirements.md
├── tokens.json               # colours, type, spacing, radii, by name
└── pictures/                 # the samples of the screens
```

A level is one file; when the file grows past about 400 lines it becomes a folder of the same name
with a file per area.

## The look

How a product with screens looks is required on the same levels, in the same form:

| Level | Requirement | Says |
|---|---|---|
| 0 | the direction, a policy | how every screen is arranged and what it feels like; the user chose it |
| 0 | a policy of the look | what every screen keeps: readable text, a meaning never told by colour alone |
| 2 | a component | its parts and sizes by the names of the tokens, its states, its texts in every language, what it does |
| 2 | a screen | which components stand where, every state with its sample, what happens when the window narrows |

**The sample decides how a screen looks, the words what it does**; where the two disagree it is a
question, never the developer's choice. A point such as "there is a button" says neither: it names
the component. A decision about the look that is only in a chat, a mock-up or its source is not
made: it is written here first, and what was not chosen is taken out.

A task that builds a screen starts when its direction, components and samples are `agreed`. The
skill `/design` makes them.

## Working with them

- **Read the whole chain upward** before a feature: the system requirements it touches, the features
  they serve, the goals and policies above them, as far up as there is text. In a small project read
  everything.
- **A feature is done on every level at once.** One change edits the feature, the system
  requirements, the code and the tests; it edits a goal or a policy only when the user said
  something that belongs there.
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
- A dropped requirement stays in its file, under `## Dropped`, with one line of why.
- A system requirement states its input and its outcomes, then numbered points of exact behaviour.
  Every point has an automated test, and a test counts only if it fails when the behaviour is
  broken. One that names another requirement whole takes on every point of it: name the points you
  mean.
- What you decided yourself, where nobody had said, is marked in the requirement itself:
  `Decided by: agent`, or the mark the project already uses.
- A question that cannot be asked now is written into the task that waits on it, with the answer you
  would choose; the requirement it is about has `Status: waiting for an answer`.
- A requirement says what holds now: no record of who said what and when, and no quotes.

Restoring requirements that are missing, and sorting out ones that contradict each other, is the
work of the skill `/system-analyst`.
