---
name: reflect
description: >-
  Find why the agent's own work went wrong, up to the requirement, and file an issue about the
  standards, changing none. Use before answering a reproach or a correction of the user, also one
  put as a question; when the work goes in circles or stands still, or a hook or a script of the
  loop says so; after a refactoring, a review or a change of the standards.
---

# Reflect Skill

Looks back at one piece of work — a refactoring, a review, a change of the standards, a correction
of the human — and says what it teaches: where the result differs from what was expected, which
line of a standard, a skill or an assignment caused it, and what to change. It changes nothing
itself: what is about the standards becomes an issue, and a later session changes them. It runs in
an agent that did not do the work: the one who did it judges it too kindly, and has work of its own
to go on with.

## Instructions

1. **The facts.** What was expected: the task, or the human's request in their words. What happened:
   the results, each number with where it comes from, and the diff. Every correction of the human
   during the work, in their words.
2. **The answers**, in plain short sentences:
   - Where does the result differ from what was expected?
   - What caused it? Quote the line of a standard, a skill or an assignment that the agents
     followed. "The agents did X" is what happened, not the cause.
   - Was a reason, a unit, a warning or a convention lost? Where did it go?
   - Did anything go against a decision of the human — in the requirements, in `AGENTS.md`, or in
     the file of decisions that the caller names?
   - Which correction of the human would the text have made unnecessary, and which file should
     say it ([maintainer-training.md](../../../workflows/maintainer-training.md))?
   - What let that happen, asked again until the answer is something whose change would have stopped
     the case? Which requirement of the standards (`requirements/`) does it serve: was it broken,
     does it say too little, or is there none?
   - What worked and should stay?
3. **The changes.** For each: the lines old and new, the evidence with its source, how sure you
   are and what would prove it wrong, what measuring it would cost, and whether it needs the human
   (a new or removed rule, anything against one of their decisions, anything they would want to
   see first) or can be tried next and brought back with its result.
4. **The issue.** `standards-issue.sh`, in `templates/review/lib/` of the standards, shows the open
   issues; the same cause there gets this case as a comment (`--to`), a new one a new issue: what
   was expected, what happened, the cause and what is not sure about it, the human's words, where
   the facts are (the session, the run, the commit). Where it files nothing, its last line says why:
   tell the user, with the text of the issue. A cause in the project itself goes where
   maintainer-training.md says.
5. **The report**, short: expected and happened; causes; lost or contradicted; keep; the issue.

## Allowed Prompts
- Read the standards, the decisions of the human, the work and its results
- Write nothing but the report and the issue

## Example Usage

```
/reflect the refactoring of the player feature
/reflect the human's correction about deleted comments
```
