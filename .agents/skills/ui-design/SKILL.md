---
name: ui-design
description: >-
  Write the requirements for how the screens of a product look and behave, before they are built:
  directions the user chooses from, components, a sample of every state, a working model where a
  picture is not enough. Use when a feature has a screen whose look is not agreed in the
  requirements, when a screen changes, and when asked for a design, a mock-up or a prototype.
---

# UI Design Skill

Writes the requirements for the look: the direction, the components, the screens with a sample of
every state. They stand in `requirements/`, in the form of
`CodingStandards/standards/requirements.md`, "The look" and "Pictures" (read it now), so that two
developers would build the same screen. `mockups/` holds only the source the samples are made from;
nothing is decided there, in the chat or in a mock-up. No product code is written.

## Instructions

The steps go in this order. Each ends with its result written into `requirements/`.

### 1. The screens and their states

Read the requirements of the feature up to the goals. Each screen gets a requirement of its own
beside those of the behaviour it shows, with a table: the state, the requirement it comes from, its
sample. The states are those the platform has: the usual one, empty, loading, each failure, the
longest text, the narrowest window, each language. A state that no requirement names is written into
the one it belongs to; a text size the platform brings is a rule of the design system. The screen
the product is made for first stands in a policy (requirements.md, "The look"); where none names it,
the user is asked together with the direction, and the pictures are of the one you would choose.
What is not known yet has the status `waiting for an answer`.

### 2. What decides the look

In this order: the requirements, the product as it is, the rules of its platform. Then load a skill
of visual design — `frontend-design`, or another the session has, listed or in its folders of
skills — and work by its process. Where none is found, say so and how to add one, and wait: a design
made without one is not shown.

### 3. The direction is the user's

Where no direction is `agreed`, write it into the design system with
`Status: waiting for an answer`: two to four directions, each with a name that stays, how the screen
is arranged, what it is good for, what it costs and its picture, and the one you would choose. Each
picture is the main screen in its usual state with believable content. They differ in where things
stand and how the screen is used; one arrangement in other colours is one direction, and what it
costs is never a missing colour scheme. The user gets the pictures themselves, laid out for the
screen they look from, and one question.

Their answer makes the direction they chose `agreed`; the others go out of the requirements and
`mockups/`. Then the colour schemes of requirements.md, "The look", are made in it, each with a
sample of the main screen, and how the user chooses one is a feature. What is drawn before the
answer is in the direction you would choose, says so, and is made again by the same script when they
choose another.

### 4. Components

Everything on the screens is made of components, each in
`requirements/L1-design-system/design-system.md` with its picture. It has an id, a status and
**Serves** as every requirement has, and says:

| What | Says |
|---|---|
| Name | the one the code will use |
| Parts and sizes | in the units of the platform; colours by their role |
| States | usual, pointed at, pressed, focused, switched off, and its own |
| Texts | word for word, in every language; what happens to one that does not fit |

What a click, a key, a gesture or a narrower window does is a system requirement. A new component is
added only where no existing one, or a state of it, will do. `mockups/src/` draws each once, from
the values in `mockups/tokens.json`, and the samples and the working model are both made of that.

### 5. Samples

One picture for every row of a screen's states, `requirements/media/<screen>-<state>.png`, placed in
that row as an `<img>` with its `alt` and made by a script from the components at a fixed time and
content, at the size requirements.md, "The look", says, two pixels to a point. A picture is never
corrected by hand: the requirement is, then the source, then the picture is made again.

Each feature seen on a screen gets its recording the same way, `requirements/media/<feature>.gif`,
placed as requirements.md, "Pictures", says: three to eight seconds of a user doing the thing, the
pointer or the fingers seen, the last picture held, at the same size as the samples. The scene, its
`alt` and the feature say the same.

### 6. A working model, where a picture leaves a question

For each thing the user does, ask: from the pictures and the words, could two developers make it
differ in a way the user would notice? Where they could — a gesture two parts could take, a second
tap before the first is done, what the search counts as a match, what stays in place, an order of
events — the working model shows it, and what it settled is written as a point of the requirement.
What a picture settles, or a page cannot show, is not put into it.

### 7. The check, before the user sees it

- Text is readable on its real ground in every colour scheme (4.5:1; 3:1 from 24 px or points; 7:1
  in high contrast), counted by the script that builds the pictures; nothing is cut or overlaps,
  in the narrowest window and the longest language.
- Every picture was opened and looked at in the size the requirements show it, and its text read;
  then in full size: a font draws the letters of each language as its readers write them, and no
  sign is broken.
- Every state has its picture, every feature seen on a screen its recording, and the source does
  nothing that no requirement says.
- A fresh agent gets `requirements/` alone, without `mockups/` and without this conversation. It
  writes how it would build each screen, and lists every place where it had to decide something
  itself, each marked as ordinary use or rare. What a user would notice is settled in the
  requirements, and a fresh one is asked again, until nothing of ordinary use is left; a feature
  that turned out to be missing is a question to the user. Where no agent can be started, its
  assignment is written and the user told: nothing becomes `agreed` before it has run.

### 8. Agreement

Show the user the samples and the model, with what you decided yourself, marked in the requirements
`Decided by: agent`. A correction changes the requirement first, then the source, and the samples
are made again. Once they agree, the components and the screens become `agreed`, and the work on the
screen can start.

### 9. What the developer gets

The requirements. The components are built under their names there. An end-to-end test takes each
state in the product and compares it with its sample; what may differ — the smoothing of the text, a
control the platform draws itself — is said once for all screens.

## Where the user looks

With the tools of Claude Design (artifacts) in the session, and where the user wants to look there,
the components are published as a design system and the samples with the model as a canvas made from
it. It is a copy for looking: what the user changes there is written into the requirements before
anything else is made.

## Allowed Prompts
- Read the project and the standards; write `requirements/` and `mockups/`
- Render pictures, start fresh agents for the check, publish private artifacts
- Write no product code

## Example Usage

```
/ui-design                    # the next feature with a screen whose look is not agreed
/ui-design the settings window
```
