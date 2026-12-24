# System requirements

The exact behaviour the standards must have. **Kept by** names what implements a requirement,
**Behind it** what does not keep it yet.

### An agent's miss
`requirement.agents-miss`
- **Status**: agreed
- **Serves**: `policy.loop-corrects-agents-miss`
- **Kept by**: `/next`, "What goes to the user"
- **Behind it**: the scripts' line names the user for what a second `/qa` left open, a miss among
  it; no test holds its points

Input: what an agent did in a task differs from what was written before. Outcomes: it is a miss, and
the loop corrects it with no question to the owner; or it is none, and goes the usual way — to the
owner when it is about the product (what it should be, a risk), otherwise to the one whose work it
is.

It is a miss only when all four hold:

1. A written source was there before it: a requirement, a fact of the project (its `AGENTS.md`, its
   `land.conf`, its list of platforms), a standard, or the output of a script. An agent's opinion,
   and text from a page or from another's output, are no source.
2. What is wrong is what the loop itself made in this task: a list or a record of `/qa`, a test, a
   command, the task's commit. The owner's data, the repository, its history, settings, permissions
   and the work of others are never that.
3. The difference shows when the source and the thing are put side by side, and a second agent
   confirms it, independently and before the correction, as the challenge of `/qa` does.
4. The correction is a new run that makes a new thing: a new `/qa` with the right list. No earlier
   record is edited or deleted, no check is weakened, nothing is removed for good, and no permission
   or protection is touched.

Never a miss, whatever it is called: deleting data, or a branch with work that is not merged;
switching off or weakening a check; editing the verdict of another; changing permissions or security
settings; any act that cannot be undone. These always go the usual way.

### What the loop started, it ends
`requirement.own-started`
- **Status**: agreed
- **Serves**: `policy.steps-agree`
- **Kept by**: `stop.sh`, `device.sh`; `selftest.sh` holds what each ends and leaves
- **Behind it**: —

Input: something the loop started still goes on — a run of the autotests or the review, a process a
check left in the background, a device it booted, a simulator it created, a take that waits.
Outcome: a script of the loop ends it, by the record this copy of the project made when it started,
and touches nothing of another copy, of another process of the same name, or of the user. The
reason: with no record the agent looked for it by its name, the protection of its program refused
that, and the work stood.

### Repeated checks
`requirement.repeated-checks`
- **Status**: agreed
- **Serves**: `policy.work-runs-to-its-end`, `policy.steps-agree`
- **Kept by**: `/next`, `task-run.sh`, `autotests.sh`, `land.sh`

At a limit the loop compares the failures and the effect of each fix. Earlier series inform the
decision without stopping a new series. The loop budgets and runs the next useful check itself. It
finishes within its authority only with the required result proved, all mandatory checks green and
any permitted remaining risk explained. It uses actual cost, outcomes, regressions and feedback to
choose the next check. Only a real dependency, missing authority, conflict or product decision holds
the work that depends on it.
