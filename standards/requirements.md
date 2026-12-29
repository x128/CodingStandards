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

| Level | File or folder | What it holds | Id |
|---|---|---|---|
| L0 | `L0-business-goals` | what the business wants | `goal.` |
| L0 | `L0-policies` | what the product must keep whatever its features are: a principle of its owner, a law, a rule of the business | `policy.` |
| L1 | `L1-product-features` | what a user can do or get, and what changes for them | `feature.` |
| L1 | `L1-design-system` | how everything looks: the direction, the rules of the look, the components | `design.` |
| L2 | `L2-system-requirements` | exact behaviour and exact look: scenarios, messages, screens, numbers, data, contracts with other systems | `requirement.` |
| L3 | `src/`, `tests/` | the code | |

Each step down is a choice of how to meet the level above. A project starts at any level; a level
with no text is not an error.

## Where the files are

```
requirements/
├── L0-business-goals.md
├── L0-policies.md
├── L1-product-features.md
├── L1-design-system/         # design-system.md
├── L2-system-requirements.md
└── media/                    # recordings of the features, pictures of components and screens
```

A level is one file; when the file grows past about 400 lines it becomes a folder of the same name
with a file per area.

Files named without the L (`1-product-features.md`) are renamed with `git mv`, with every mention of
them, in the next change of the requirements.

## The look

How a product with screens looks is required too. The **design system** stands on level 1 beside the
features: both answer to the goals and the policies, and the screens of level 2 are made of both. It
holds the direction the user chose, the colour schemes, the rules every screen keeps, and each
component: its parts and sizes, its states, its texts in every language, and its picture. A colour
is named by its role, and the sample shows it. A file that only the build of the pictures reads,
such as colour values, icon sources or fonts, is not a requirement: it stays with their source. What
a press or a gesture does is level 2, and so is a screen: which components stand where, every state
with its sample, what happens when the window narrows.

**The sample decides how a screen looks, the words what it does**; where the two disagree it is a
question, never the developer's choice. A point such as "there is a button" says neither: it names
the component. A decision about the look that is only in a chat, a mock-up or its source is not
made: it is written here first, and what was not chosen is taken out.

A task that builds a screen starts when its direction, components and samples are `agreed`. The
skill `/ui-design` makes them.

**The screen the product is made for first** is a policy, `policy.<name>`, with its size: every
sample and recording is made at that size. Where the user named a phone and no size, it is a small
one, 375 by 812 points. A picture has another size only where this one cannot show the point: a
feature that lives on a tablet, in landscape or in a desktop window.

**Colour schemes do not depend on the direction.** There is a light one, a dark one and each with
high contrast, unless the user wants fewer; they follow the system's setting until the user of the
product picks one, and whatever a colour says can be told without it.

## Pictures

A feature that is seen on a screen has one recording of it, in the current design system, at its
right; a component has its picture:

```markdown
<img align="right" width="375" src="media/lend-a-book.gif" alt="The owner types two letters, picks
the book from three, taps a friend's name. The row now shows the name and today's date.">
```

The picture is for people: it is shown at the size of its screen, so that its text is read without
enlarging, and drawn at twice as many pixels. One wider than the page is shown in parts, each at
that size. The `alt` tells an agent everything that happens in it, so that nobody spends tokens on
opening it: an agent opens a picture only when it works on the look. Both come from one scene in the
mock-up's source, and are made again when the look or the behaviour changes.

`CodingStandards/tools/requirements-page.py` makes one page of all the requirements with their
pictures and links, for a person to read; with `--since <commit>`, of what changed, before and
after.

## Working with them

- **Read the whole chain upward** before a feature: the system requirements it touches, the features
  they serve, the goals and policies above them, as far up as there is text. In a small project read
  everything.
- **A feature is done on every level at once.** One change edits the feature, the system
  requirements, the code and the tests; it edits a goal or a policy only when the user said
  something that belongs there, or the reason of a requirement is missing.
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

The owner of the books records which book went to which friend while the friend is still at the door.
```

- The line under the heading is the id: `goal.`, `policy.`, `feature.`, `design.` or `requirement.`,
  then words. An id never changes, unless the requirement moves to another level: then every link to
  it changes too.
- **Status**: `agreed`, `waiting for an answer`, `wanted, not planned` or `dropped`. **Serves**: the
  id of what it carries out above it. Every requirement has one, a policy too; only a goal has
  `nothing above`. The link says why the lower one exists: were the upper one dropped, the lower one
  would be dropped or changed. A policy that a law demands names the law instead. While the reason
  is not found it is `not known` and the owner is asked; until they answer nothing new is built from
  it, and a ban holds. In the end it has a reason or it is dropped. Where the level above has no
  text yet, **Serves** is left out and the work goes on.
- What a whole section of features serves stands once, under the section's heading; a feature names
  only what it serves besides. The direction and the rules of the look serve goals and policies; a
  component serves the features it shows, and what the owner likes is `the owner's taste`, a reason
  enough.
- What was never a requirement is not written as a dropped one.
- A dropped requirement stays in its file, under `## Dropped`, with one line of why.
- A system requirement states its input and its outcomes, then numbered points of exact behaviour.
  Every point has an automated test, and a test counts only if it fails when the behaviour is
  broken. One that names another requirement whole takes on every point of it: name the points you
  mean.
- What you decided yourself, where nobody had said, is `agreed` and marked in the requirement
  itself, except a goal, a guessed reason and the look, which wait for the user:
  `Decided by: agent`, or the mark the project already uses; `Decided by: agent, points 4–9` where
  only those are yours.
- A question that cannot be asked now is written into the task that waits on it, with the answer you
  would choose; what waits for it has `Status: waiting for an answer`: of a requirement the user
  stated themselves, only its reason.
- A requirement says what holds now: no record of who said what and when, and no quotes.

Restoring requirements that are missing, and sorting out ones that contradict each other, is the
work of the skill `/system-analyst`.
