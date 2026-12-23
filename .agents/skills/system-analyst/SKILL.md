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
   - a requirement that serves nothing above it;
   - behaviour of the code that no requirement names;
   - a point of a requirement that can be read two ways, or that no test could check;
   - two requirements that contradict each other;
   - a screen or a component whose look no requirement says, or that has no sample: `/design`.

   A goal or a feature that the code does not carry out yet is not a gap.
3. **Close what can be closed from what is known.**
   - *Upward from the code.* What the code does is exact behaviour: system requirements. What a user
     gets from that behaviour is the feature. What the feature is for is the goal. Each step up is a
     guess about intent: write it and mark it `Decided by: agent`.
   - *Downward from a goal or a feature.* Choose the feature or the exact behaviour that meets it.
     Where the choice changes what a user gets and nothing above settles it, it is a question; so is
     the look of an element a licence or a store demands, the demand written with its source.
   - *From the user's words.* What they want is a goal; what a user can do is a feature; exact
     behaviour is a system requirement; what must hold whatever the features are is a policy. Write
     what they said on the level it belongs to, and nothing they did not say.
4. **Ask the user only what they alone can say**: the questions the work waits for first, a few at a
   time, in their words, each with why it is needed and the answer you would choose. What is not
   answered stays `waiting for an answer` and is written into the task that waits on it, and the
   work goes on with what does not depend on it.
5. **Write** in the form of requirements.md, every level touched in one change. Then say in two or
   three lines what was written, what was guessed and what waits for the user.

Restore as far as the work at hand needs. Offer the rest once — "the features have no goals above
them: shall I restore them?" — and do not insist.

## The form

The form of a requirement is in [requirements.md](../../../standards/requirements.md), "The form".
Beyond it:

- A feature says for whom it is and what changes for them.
- A goal says what the business wants. Where it can be measured, it names the measure and the value
  wanted; a goal without them is still a goal.
