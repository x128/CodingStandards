# Policies

The principles of the owner that the standards keep, whatever their documents, skills and scripts
hold. A change of the standards that contradicts one is not made: the owner alone changes a policy.
**Kept by** names what implements a policy, **Behind it** what does not keep it yet.

### A change of the standards is measured before it is merged
`policy.change-is-measured`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `AGENTS.md`, "Contributing Guidelines"; `/self-improve`, without which
  `.claude/hooks/by-self-improve.sh` lets no change through; `tools/evals/`, whose cases
  `tools/release.sh` asks for
- **Behind it**: the kept cases show what agents start, not how well they do it

No text agents read is changed on a guess: before the merge it is shown what agents do with the text
before the change and with the text after. A reading by another agent and the scripts' self-test do
not stand for it.

### A change of the standards cures a cause, not a case
`policy.cause-not-case`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `templates/review/lib/overfit.py`, without which `standards-issue.sh` files nothing;
  `tools/evals/unseen.py`, without which `.claude/hooks/by-self-improve.sh` lets no merge through

This is the main gate of the standards, at each step: when an issue is filed, when the change is
made, when it is checked. An issue names a cause that brings about other failures than the one seen.
A change is proven on cases its author has not seen. "The agent did not think" is no cause.

### What is merged is what was asked
`policy.merged-is-asked`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `templates/review/lib/as-asked.py`, without which neither `publish.sh` nor the hook
  `.claude/hooks/by-self-improve.sh` merges

Before a merge the work is compared with its task, each thing asked for on its own. What is missing
is done, or proposed to the owner as a task of its own before the merge. Something else in the place
of what was asked is never the agent's to accept, whatever its reason. A merged task is closed and
is not opened again: what is left lives in a new one.

### Work that was asked for runs to its end
`policy.work-runs-to-its-end`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `/write`, where a question is written; `/next`, "What goes to the user"

An agent does not stop work it was given to ask whether it may go on, spend more tokens or take a
cheaper way. The owner is asked what should come out, where that is written nowhere, and before what
cannot be undone. Thrift is the agent's own care: the cheapest way that gives all of what was asked.

### The standards learn from what went wrong
`policy.standards-learn`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `/reflect`; `templates/review/lib/standstill.sh` and `review.sh`, which notice;
  `standards-issue.sh`; `/self-improve`
- **Behind it**: no script sees a question that has one reasonable answer before it is repeated, nor
  work on the wrong thing

When agents go in circles, stand still or repeat a mistake, the loop notices it before the owner
does. The cause is looked for to its source, up the requirements, and becomes an issue, while the
work goes on. The standards are changed later, in a clean session that asks the same questions anew.
Both are done by their skill, never by memory. The issues are in the owner's private repository, a
setting of the machine, and nothing is filed or changed without it: the standards are public.

### The steps of the loop agree
`policy.steps-agree`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `tools/whole-way.py`, without which `tools/merge.sh` merges nothing

What one step of the loop lets in, no later step stops. A script proves that on the whole way of the
work, without a model, and a change of the standards is judged by the proof that was there before
it. A protection stops wrong work alone: where it stops, it says what the loop does next, and it is
not the owner who removes it. The reason: each such disagreement reached the owner as a question
about the scripts' own matters, however many tests each script had.

### A gate is a check between those who do the work
`policy.gate-between-executors`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `gates.sh` and `e2e.sh` of a project; `land.sh` and `publish.sh`, which let no red
  work further
- **Behind it**: no gate checks that a new test fails when its code is broken
  (`standards/testing.md`)

The build, the unit, integration and end-to-end tests, the format, the lint and the checks of the
architecture are gates. A red gate returns the work to its author and lets it no further. No step
after a gate repeats it or counts it as a check of its own. Where there is no CI the gates run
locally.

### QA looks at the running product from outside
`policy.qa-from-outside`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `.agents/skills/qa/SKILL.md`

QA looks at the running product from outside, as its user does. It starts when the gates are green.
It checks no build, runs no test and counts nothing by them. What to look at, how and how much is
the tester's own decision, made from the whole product. Testers look differently, and that is the
strength of the check: so QA has no checklist and no required measure of proof. What can be
automated is automated in the gates.

### A change is tested as far as it reaches
`policy.tested-by-reach`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `e2e_extent` of `templates/review/lib/common.sh`; `.agents/skills/qa/SKILL.md`, "The
  extent"; `times.sh`, which compares the settings; `/next`, "Several tasks at once", and `joint.sh`
- **Behind it**: projects with devices of their own still wait for each other; until a project's
  harness can run chosen tests, which the update names as a task, no change of its app is reviewed

Every task is covered by end-to-end tests before its merge. Where tasks are merged through pull
requests, those made at the same time are checked once, together, all that are finished by then:
what is found is sorted by task, a red task is taken out and the rest merge. No task of a project
waits its turn for a device alone. A small change runs those of the area it affects, which its
executor names. Only a very large one is tested in full on its branch; one of critical behaviour
counts as larger. So it works in every project with nothing to set. How careful the executor is,
whether another estimates the area too, and how large a change must be for the full regression are
varied, and what they came to is compared afterwards: the time all of it took, and what was missed.

### The review reads the code
`policy.review-reads-code`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `templates/agents/reviewer.md`

The review reads the code. It runs no gate.

### The loop corrects an agent's miss
`policy.loop-corrects-agents-miss`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `/next`, `templates/review/lib/`
- **Behind it**: the scripts' line names the user for what a second `/qa` left open, a miss among it

A miss of an agent is corrected by the loop. Only decisions about the product go to the owner. What
counts as a miss: `requirement.agents-miss`.
