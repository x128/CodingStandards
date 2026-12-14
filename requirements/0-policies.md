# Policies

The principles of the owner that the standards keep, whatever their documents, skills and scripts
hold. A change of the standards that contradicts one is not made: the owner alone changes a policy.
**Kept by** names what implements a policy, **Behind it** what does not keep it yet.

### A change of the standards is measured before it is merged
`policy.change-is-measured`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `AGENTS.md`, "Contributing Guidelines"; `/self-improve`, its edit gates and its
  measurement on projects
- **Behind it**: nothing checks that a pull request was measured; one run of one agent on one case
  is a weak measure

No text agents read is changed on a guess. Before the merge it is shown, on the case that caused the
change, what an agent does with the text before and with the text after. A change that makes it
worse is not merged, nor one that shows no difference and adds words. A reading by another agent and
the scripts' self-test do not stand for it.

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
- **Kept by**: `.agents/skills/qa/SKILL.md`, in part
- **Behind it**: the skill still says what the tester looks at and how — its table of checks, the
  frames of every transition, the evidence of every pass

QA looks at the running product from outside, as its user does. It starts when the gates are green.
It checks no build, runs no test and counts nothing by them. What to look at, how and how much is
the tester's own decision, made from the whole product. Testers look differently, and that is the
strength of the check: so QA has no checklist and no required measure of proof. What can be
automated is automated in the gates.

### The review reads the code
`policy.review-reads-code`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `templates/agents/reviewer.md`
- **Behind it**: `review.sh` runs the gates and the end-to-end tests; `reviewer.md` lets the
  reviewer run a test

The review reads the code. It runs no gate.

### The loop corrects an agent's miss
`policy.loop-corrects-agents-miss`
- **Status**: agreed
- **Serves**: `goal.working-code-without-owner`
- **Kept by**: `workflows/task-loop.md`, `templates/review/lib/`
- **Behind it**: the scripts' line names the user for what a second `/qa` left open, a miss among it

A miss of an agent is corrected by the loop. Only decisions about the product go to the owner. What
counts as a miss: `requirement.agents-miss`.
