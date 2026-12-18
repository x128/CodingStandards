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

### A refusal of a protection that is not the loop's
`requirement.foreign-refusal`
- **Status**: agreed
- **Serves**: `policy.steps-agree`
- **Kept by**: `/next`, "What goes to the user"; `device.sh`, `publish.sh --take-base`, `tidy.sh`
  and `stop.sh`, which do the loop's own tidying and end a run that this copy started
- **Behind it**: no test holds what an agent does after a refusal

Input: the protection of the agent's own program refuses an act in a task. Outcomes: an act the loop
orders by name is sent once more, alone; any other is not sent again in another form, by nobody;
what stays refused is left, the rest of the work goes on, the gap is filed, and the owner reads one
line in the report. The owner is not asked, and is never asked to change permissions or settings.
What the loop needs done to its own things — its devices, its branches, the files its checks left —
a script does, and touches nothing else. The reason: agents sent a refused act again by other hands
more often than they asked, and both stopped the work.
