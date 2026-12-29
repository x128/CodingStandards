---
name: system-analyst
description: >-
  Write, restore, refine or sort out the requirements of a project, on any level, from what there
  is: the code, the other levels, what the user says. Use when requirements are missing, unclear or
  contradict each other, before a feature that has none, and when asked what is missing.
---

# System Analyst Skill

Brings the requirements of a project to where the work can rest on them. It writes what is missing
on any level from what can be known, and asks the user only what cannot be known.

## Instructions

1. **Read what there is**: every level of `requirements/`, the code and its tests where the question
   touches them, and what the user has said in this conversation.
2. **Find the gaps:**
   - a level with no text;
   - a requirement with no reason above it, or with one that does not hold: "A requirement with no
     reason";
   - behaviour of the code that no requirement names;
   - a point of a requirement that can be read two ways, or that no test could check;
   - a requirement that rests on an unchecked fact about someone else's service, platform, format or
     law (requirements.md, "Working with them"): check it now, and where it is false, look again at
     all that was built on it;
   - two requirements that contradict each other;
   - a screen or a component whose look no requirement says, or that has no sample: `/ui-design`;
   - a feature seen on a screen with no recording beside it, or with one that shows an old look:
     `/ui-design`.

   A goal or a feature that the code does not carry out yet is not a gap.
3. **Close what can be closed from what is known.**
   - *Upward from the code.* What the code does is exact behaviour: system requirements. What a user
     gets from that behaviour is the feature. What the feature is for is the goal. Each step up is a
     guess about intent: write it, marked `Decided by: agent`; a goal also waits for an answer.
   - *Downward from a goal or a feature.* Choose the feature or the exact behaviour that meets it.
     Where the choice changes what a user gets and nothing above settles it, it is a question; so is
     the look of an element a licence or a store demands, the demand written with its source.
   - *From the user's words.* What they want to get from the product themselves is a goal; what a
     user can do or feel is a feature; exact behaviour is a system requirement; what must hold
     whatever the features are is a policy. Write what they said on the level it belongs to, and
     nothing they did not say, except a missing reason, as the two sections below say. A wish no
     test could check ("people should enjoy it") is asked about: what would show it, and what it
     gives the owner.
4. **Ask the user only what they alone can say**: the questions the work waits for first, a few at a
   time, in their words, each with why it is needed and the answer you would choose. What is not
   answered stays `waiting for an answer` and is written into the task that waits on it, and the
   work goes on with what does not depend on it.
5. **Write** in the form of requirements.md, every level touched in one change. Then say in two or
   three lines what was written, what was guessed and what waits for the user.

Restore as far as the work at hand needs. Offer the rest once — "the features have no goals above
them: shall I restore them?" — and do not insist.

## Business goals

A goal says what changes for whoever pays for the product, once it works: money, a market, a cost or
a risk gone, something they can do next that they could not before. What a user can do or feel is a
feature. How the product behaves is a policy. Owners rarely say a goal aloud; their decisions show
it.

1. **List the decisions that cost the owner something**: what they insist on, refuse, pay for, put
   off, and what they do although a cheaper way is known. Beside each, what for.
2. **Go up from each** — "and what does that give the owner?" — until the answer is about the owner
   and not about the product.
3. **Look for what is left over.** A decision that no goal explains points at a goal nobody named.
   Write the likeliest one, also when the owner has not said it.
4. **Try to break each goal.** It is out, or goes down a level, where any answer is no:
   - Could every feature work and the goal still fail?
   - Could quite another product reach it?
   - Would the owner change or stop this product if the goal fell away?
5. **Write what is left**, seldom more than three, the strongest first, each with the decisions it
   explains. Its measure and value are what the owner said; where they said none and it can be
   measured, that is a question, and the goal stands without them. A goal the owner has not said is
   `waiting for an answer`, never `agreed`.

## A requirement with no reason

Each level carries out the one above it. Where that level has text and a requirement has no true
link to it, somebody still had a reason for it, or it is not needed. Find out which:

1. **Look for the reason**: what does it save, bring or prevent, and for whom? What would the owner
   lose without it? "No server of our own" is there so that the product costs nothing to run.
2. **The reason is plain** from what the owner said or decided: link to the goal, policy or feature
   that says it. Where none does, the missing one is written on its level, with its own link upward.
3. **It is a guess**: write the reason the same way, `Decided by: agent`, `waiting for an answer`,
   and ask the owner: the requirement, the reason you suppose, what goes if it is not so. What the
   owner said themselves stays `agreed` meanwhile.
4. **No reason is found**, or only one that would fit anything: ask the owner whether to drop it,
   and say what is lost by that. Until they answer, its **Serves** is `not known`.

Never write a link only so that there is one. Drop on your own only what an agent added.

## Review of the whole chain

When asked to check the requirements, and after a change of a goal, a policy or many features. A
fresh agent does it, which wrote none of them; it reads every level and goes both ways:

- **Up, each link.** Drop the upper requirement in thought: would the owner drop or change the lower
  one? If not, the link is wrong, whatever words the two share, and the true reason is looked for as
  "A requirement with no reason" says: taking the link out is not the end of it.
- **Down, each goal and each policy.** What on the lower levels makes it come true? Where nothing
  does, or only what would be there anyway, the goal is not carried, or is no goal.
- **Each claim of an owner's decision** — `agreed` with no `Decided by: agent`, "the owner decided",
  a reason — has words of the owner behind it. What an agent proposed or explained is
  `Decided by: agent`.
- **Each level holds its own**: no feature among the goals, no exact behaviour among the features,
  no look among the policies.
- **Two that say one thing, or contradict each other.**

It gives back a list: the requirement, what is wrong, the change or the question to the owner. Fix
them, and have the changed parts read once more.

## The form

The form of a requirement is in [requirements.md](../../../standards/requirements.md), "The form".
Beyond it:

- A feature says for whom it is and what changes for them.
