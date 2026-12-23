---
name: design
description: >-
  Decide how the screens of a product look and behave before they are built: directions the user
  chooses from, components, a sample of every state, a working model where a picture is not enough.
  Use when a feature has a screen with no agreed sample, when a screen changes, and when asked for a
  design, a mock-up or a prototype.
---

# Design Skill

Takes a feature with a screen from words to an agreed sample, so that two developers would build the
same screen. It needs the feature in `requirements/`; it gives back `design/` — the components and
the samples — and system requirements that point at them. No product code is written.

## Instructions

The steps go in this order. A later one starts when the one before has given its result.

### 1. What has to be shown

Read the requirements of the feature up to the goals. Write the inventory into `design/README.md`: a
row for each screen and each state of it — the usual one, empty, loading, each failure, the longest
text, the narrowest window, each theme and language — and a row for each thing the user does there.
Every point of the requirements that is seen on a screen has its row, and a state no requirement
names goes back into them.

### 2. What decides the look

In this order: what the user said, the `design/` that is there, the product as it is, the rules of
its platform. Then load a skill of visual design — `frontend-design`, or another the session has —
and work by its process. Where none is found, say so and how to add one, and wait: a design made
without one is not shown.

### 3. The direction is the user's

Where `design/` has no agreed direction, make two to four, each the main screen in its usual state,
with believable content of this product. They differ in where things stand and how the screen is
used; one arrangement in other colours is one direction. Give each a name that stays, what it is good
for and what it costs, and your recommendation. The user may look from a phone: a wide window is shown
whole and, beside that, its places that differ, large enough to read. Nothing of the next steps is made until the user has
chosen.

The choice is written into `design/README.md` as the user's decision, with their reason; what only
the other directions used is deleted from `design/`.

### 4. Components

Everything on the screens is made of components, and each is made once: the samples and the working
model are built from the same source, so they cannot disagree. `design/tokens.json` holds the
colours, the type, the spacing and the radii; `design/src/` the components; `design/README.md`
describes each:

| What | Says |
|---|---|
| Name | the one the code will use |
| For | what it is for, and where it is used |
| Parts and sizes | in the units of the platform, by the names of the tokens |
| States | usual, pointed at, pressed, focused, switched off, and its own |
| Texts | word for word, in every language; what happens to one that does not fit |
| Serves | the points of the system requirements it carries out, by their identifiers |
| Does | on a click, a key, a gesture; what it does when the window narrows |

A new component is added only where no existing one, or a state of it, will do.

### 5. Samples

One picture for every row of the inventory, `design/screens/<screen>-<state>.png`, made by a script
from the components at a fixed size, time and content. A picture is never corrected by hand.

### 6. A working model, where a picture leaves a question

For each row of what the user does, ask: from the pictures and the words, could two developers make
it differ in a way the user would notice? Where they could — a gesture, a threshold, what stays in
place while something changes, an order of events — the working model has it, and the inventory names
the question it answers. What a picture settles is not put into it.

### 7. The check, before the user sees it

- Text is readable on its real ground (4.5:1, 3:1 from 24 px); nothing is cut or overlaps, in the
  narrowest window and the longest language.
- Every picture was opened and looked at in full size: a font draws the letters of each language as
  its readers write them, and no sign is broken.
- Every component and every sample names a requirement, and every point seen on a screen has both.
- Every row of the inventory has its picture or its place in the model.
- A fresh agent gets the pictures, the model and the descriptions, and nothing of this
  conversation. It writes how it would build each screen, and lists every place where it had to
  decide something itself. Each is settled in the samples or the words, and a fresh one is asked
  again, until the list has nothing the user would notice.

### 8. Agreement, and the requirements

Show the user the samples and the model, with what you decided yourself. Their corrections go into
the components, and everything is made again. Once they agree, each screen gets a system requirement:
its sample files, and numbered points for what the elements do. **The picture decides how it looks,
the words what it does**; where the two disagree it is a question, never the developer's choice.

### 9. What the developer gets

The components are built under their names here, and a change of a screen starts in `design/`. An
end-to-end test takes each state in the product and compares it with its sample; what may differ —
the smoothing of the text, a control the platform draws itself — is written beside the sample.

## Where the user looks

With the tools of Claude Design (artifacts) in the session, the components are published as a design
system and the samples with the model as a canvas made from it. Without them, `design/index.html`
shows both. The files of the project are the source; what the user changes on the canvas is brought
back into them before anything else is made.

## Allowed Prompts
- Read the project and the standards; write `design/` and `requirements/`
- Render pictures, start fresh agents for the check, publish private artifacts
- Write no product code

## Example Usage

```
/design                    # the next feature with a screen that has no agreed sample
/design the settings window
```
