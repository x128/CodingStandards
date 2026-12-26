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
   - Which correction of the human would the text have made unnecessary, and where should it stand,
     so that the agent has it in front of it at that moment: `AGENTS.md`, the skill called then, a
     line a script prints, an assignment? A file that is only linked to is not read.
   - What let that happen, asked again until the answer is something whose change would have stopped
     the case? Which requirement of the standards (`requirements/`) does it serve: was it broken,
     does it say too little, or is there none?
   - For repeats compare each example and fix with its prior expectation, independent checks, cost,
     later failures and feedback. What should the loop try sooner or stop repeating?
   - What worked and should stay?
3. **The changes.** For each: the lines old and new, the evidence with its source, how sure you
   are and what would prove it wrong, what measuring it would cost, and whether it needs the human
   (a new or removed rule, anything against one of their decisions, anything they would want to
   see first) or can be tried next and brought back with its result.
4. **The issue**: the problem, the cause and what is not sure about it, what to do, done when, and
   the cases, a line each with where the facts are. No quotes of the human: their meaning is the
   problem. From the standards run `./create-issue --resume` first to reconcile pending reports.
   From a project prefix commands with `CodingStandards/`. For each unsent draft and new report
   check existing issues with `templates/review/lib/standards-issue.sh`. For the same cause reread
   before each `./create-issue --to NUMBER report.md`, rewriting the full text with earlier cases
   and this one. Verify the new case in the issue, including after an uncertain edit. For a new
   cause retry a saved draft with `./create-issue --retry ID` or run
   `./create-issue "title" report.md`. Own delivery until you have the private issue link. On
   rejection read the independent review in the log or command output and return to step 2. When
   access returns, resume in the same repository. Check uncertain sends before any new submission.
   If blocked, give the reason and the issue text privately, continue other work and never ask the
   owner to relay a command. Local drafts cannot reach a disconnected machine. Never relay them
   through a public branch. A cause in the project itself goes into its requirements or, on how its
   code is made, into its `AGENTS.md`.
5. **The report**, short: expected and happened; causes; lost or contradicted; keep; the issue.

## Allowed Prompts
- Read the standards, the decisions of the human, the work and its results
- Write nothing but the report and the issue

## Example Usage

```
/reflect the refactoring of the player feature
/reflect the human's correction about deleted comments
```
