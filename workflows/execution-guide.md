# Task Execution Guide

> The rules for getting a task from to-do to committed. See `planning-guide.md` for how to create
> the requirements, the plan and the tracker.

**These rules do not depend on who does the work.** They hold when the user writes the code by hand,
when Claude writes it on request, and when the automated loop in `task-loop.md` runs it. That loop
is a machine built *on* these rules — it mechanizes them and adds a way to delegate the commit and,
as far as the project decided, what follows it. It is not an alternative set of rules, and this
document does not describe it.

---

## Who runs the work

- **By hand** — the user writes the code. Nothing here constrains that; the rules describe what
  makes a task finished, not who types.
- **On request** — Claude implements, presents, the user reviews and commits, or at the full cycle
  asks Claude to commit (see "Who writes to git").
- **Through the loop** — where the loop is set up, this is the default path for task work, with or
  without the skill name being typed. Whether it is set up is told by `setup-check.sh` over the
  whole set the loop needs, never by one file; a request to work by the loop where it is not set up
  starts with the setup. See `task-loop.md`.

Default means default: any change can be made outside the loop on request,
without a reason. "Just make this change", "skip the review", "I'll write it
myself" are complete instructions — follow them and do not re-propose the loop.
What is not optional is honesty about what actually ran; never present a partial
run as a completed one.

`/maintain`'s description is what makes "next task", "do T-014" and
"continue" start the loop.

---

## One Task at a Time

Tasks are executed **one at a time**. Never batch multiple tasks into a
single work unit.

The shape of every task:

1. **Pick the next task** — the next unblocked `💡 to-do`
2. **Do the work** — implement, test, verify exit criteria
3. **Stop and present** — show what changed, mark the task `✅ done`
4. **The user reviews** — and decides whether the task is actually finished
5. **The change is committed** — after that decision, never before it
6. **Repeat** — the next task starts only once this one is settled

Steps 4 and 5 are the only ones the loop changes: there, the user reviews the finished task rather
than the raw diff, and, where the answer to "Who writes to git" lets the loop commit, the commit
happens through the landing contract instead of by hand, and before the user looks — where the loop
opens a pull request, before the review too, which runs on it; where the last of its options lets
the loop merge, so does the merge into main. That order is what the user chose with that answer. Who
decides that the task is finished — step 4 — never moves: an objection to a task already in main is
a new task on top of it, or a revert the user makes or asks for.

---

## Rules

### One task, one cycle

Do not start T-002 until T-001 is reviewed and committed. Even if tasks
seem small or related, each one goes through the full cycle. No exceptions.

### Who writes to git

The project decides, and records its answer to "Who writes to git" in its `AGENTS.md`
([planning-guide.md](./planning-guide.md)): agents only read git and the user commits; or the loop
takes a finished task further, through `land.sh` and `publish.sh` (below): it commits and pushes a
branch, it also opens a pull request, or, the full cycle, it also merges that pull request. It is
the user's preference, not a rule of these standards, and the user may change it. Before it presents
its first finished work, the agent asks that question (planning-guide.md, "Three questions of every
project") if it is not answered, and writes the answer into `AGENTS.md`.

**At the full cycle nothing forbids the agent git or `gh`.** It commits and opens the pull request
itself: in the loop through `land.sh`, `publish.sh` and `pr-post.sh`, which do those steps of a
task; outside them with git and `gh` — the first commit and pull request of the setup, a commit the
user asks for in chat, made on a branch and brought to main by a pull request like any change, the
checkout moved back to the updated base branch after a merge. One rule holds instead of a ban: the
main branch (main or master) takes changes only through a pull request, merged once all its gates
have passed — never a commit or a push onto it, never a force push, never history rewritten that a
remote already has. Where the host protects a branch, its protection of the main branch holds this;
where it does not, the process alone holds it: a free plan of GitHub does not protect a branch of a
private repository.

**At the other answers** the loop's scripts are the only way an agent writes to git, as far as the
answer goes, and a commit the user asks for in chat is theirs: give the files and the message.
Outside `land.sh` and `publish.sh`, `pr-post.sh` on the loop's own pull request, and `/research`'s
own `land.sh` for its folder where the user answered that it commits, git is read-only for agents.
The rest of this section is about those answers.

These rules are about the project's repository and its submodules. A test script
that builds a throwaway repository in a temporary folder and deletes it
(`templates/review/lib/selftest.sh`) writes no git the user owns.

**Never run a git command that changes anything.** Not `add`, `commit`, `reset`, `checkout`,
`switch`, `restore`, `stash`, `rm`, `mv`, `branch`, `merge`, `rebase`, `push`, `pull`, `fetch`,
`tag`, or `clean`. Read-only only: `status`, `diff`, `log`, `show`, `blame`, and `remote` to list
the remotes. The same goes for `gh`: never `gh pr create`, `merge`, `close` or `edit`, `gh api`, or
`gh repo`; `gh pr view`, `gh pr checks` and `gh auth status` only read.

This includes tidying up. A messy `git status` after moving files is the
user's to read, not yours to clean. Staging is part of how the user reviews
work: `git add` on their behalf empties `git diff` and destroys the review
they were about to do.

**Do not hand over the command either.** `git add …` or `git commit -m …`
pasted into a reply is blind: the user cannot see from it what would be staged
or what would land, and a stray keystroke runs it. It also assumes they commit
from a terminal.

Say what changed instead — which files, and what is in each — and stop there.
They commit in their own tool, where staging is visible before it happens.
Print a git command only when they ask for one.

### The loop's landing: `land.sh`, `publish.sh` and `pr-post.sh`

Where the answer to "Who writes to git" says so, the loop commits — that is the point of the
maintainer role — and, as far as it says, pushes, opens a pull request and merges it. It does so
through two scripts, and writes on a pull request through a third. The answer is the permission:
`/maintain --init` writes it to `.review/land.conf`, and one line there revokes it. `land.sh`
refuses unless eight conditions hold, stages *and commits* only the task's declared files, the files
the loop keeps as it goes (the tracker, the test cases), the end-to-end harness the task changed,
and, where `land.conf` says `WITH_RECORDS=yes`, the owner's files and the loop's records; it has no
code path for push, amend or force, and the only branch it may create or move to is `task/<id>`.
`publish.sh` has no code path for commit, amend or force, and publishes only what landings made.
Where the loop opens a pull request, `land.sh` commits the work once the project's checks pass,
before the review; at `merge` `publish.sh` merges it with squash only once the review, the
end-to-end tests and `/qa` on the pull request, and the answers there, meet the merge contract, and
at `pr` `publish.sh --check` says it is ready for the user to merge; `pr-post.sh` writes their
results on the pull request and has no code path for push, commit or merge. The loop reaches main
only through a pull request, never a direct commit
([task-loop.md § Landing](./task-loop.md#landing)).

Everything about the loop's landing is what makes it different from an agent running `git commit`:
it is delegated in advance, narrow in what it can do, revocable, and auditable in the commit
trailers. **Nothing generalizes from it.** Below the full cycle, in a chat session and everywhere
outside the loop, git is read-only for agents — including "just staging" and "just tidying up".

### The task boundary belongs to the user

By hand or on request, the user reviews the diff and commits it, or at the full cycle asks the agent
to. Through the loop, the user reviews **the finished task** — what changed and what the checks
showed — and the maintainer commits it where the answer lets the loop commit; otherwise the user
does.

The unit of review differs; the authority does not. The user, never the agent, decides that a task
is genuinely done and that work may continue. The maintainer may only stop asking for a category of
task when the user has said so — nothing measures its way out of asking
([maintainer-training.md](./maintainer-training.md)).

### Reporting to the user

Every message to the user is written by [.agents/skills/write](../.agents/skills/write/SKILL.md).
The points below are about the work, not the text; rules for the text were measured to make messages
worse next to the skill ([measured.md](../.agents/skills/write/measured.md)).

- **During long work, say what runs and what comes next** when a step starts or ends, in the user's
  terms: what it does to their product, not a step name. Never leave the user without word.
- **Keep working while the next step serves the request.** Ask only what the user must decide: what
  should be, where nothing written says it — a requirement, an exit criterion, a case of
  `qa/test-cases.md` — and a price or a scope beyond what was agreed. A question with one reasonable
  answer is not asked: take that answer, and say so in the report. Never stop to ask whether to run
  the next step of the work they asked for, or whether it is worth its tokens.
- **Ask in the chat, one thing at a time**, except where a guide or skill gathers them: the planning
  questions come a block at a time (planning-guide.md, Step 0); review findings go where
  `/code-review` sends them; books are asked for in one list. A long file does not replace the
  questions; it is named by its absolute path for the rest.
- **Each option says something the others do not, and its label keeps it**: who does what, as a
  phrase, never one word cut out of it. Two wordings of one meaning are not a choice; take the one
  the user already used, and do not ask.

### Work given to other agents

Their assignment names the task and the standards they follow — these documents, the project's
`AGENTS.md`, requirements and plan, its `.review/` — and adds no rule of its own. A rule they need
that the standards lack goes to the user first. The one exception is a measurement of these
standards, whose skill lists the rules its assignments add.

A task given to another session goes there through `/maintain`, which carries it to the end, at the
full cycle the merge, or to the line that names what keeps it from being merged. The session that
gave it does not carry it: nothing in the task waits for that session to wake.

In a project with the task loop, each agent runs on the model and effort of its role in
`.claude/agents.conf` (task-loop.md, "Models"), passed when it starts. Before agents start, the user
reads in one line how many, on which model, and roughly how many tokens they will take; after they
finish, how many they took.

### A review's findings

A finding that reaches the one who wrote the change — from a person, `/code-review` or the loop's
review — is not an instruction, and it may itself be wrong. Check each against the code and the
task — under the bar of a later round of `/code-review`, as its "Another round" says — those you are
least sure of first, and answer it:

- real: the fix is at its cause, which may be elsewhere than the finding points — another place, an
  architecture change, a new task proposed to the user — and in your own words, never the suggested
  fix pasted; check that it makes nothing worse. A fix that goes against a decision of the project
  is not a fix; it is a question for the user;
- wrong, a choice of the task reported as a defect included: say why, naming the line or the
  decision that shows it — a decision of the user, quoted from where it is written, never your own
  earlier reasoning;
- real but another task's: propose writing it into that task, or into a new one;
- unsettled once checked: say what was checked and what is still assumed.

A finding that comes again is judged again, and it is never fixed for coming again: the earlier
answer stands unless the code, the task or your view of them changed. Say why it came: the reviewer
is wrong about the code, or it lacked a decision of the task — then propose writing that decision
where the next reviewer reads it. Never apply a suggestion you don't fully understand.

Where the loop opens a pull request, each answer goes there too, as a reply to its finding, and what
a person writes on the pull request is checked and answered the same way.

### No moving on without confirmation

After presenting a completed task, wait for the user to confirm the work
is accepted before picking up the next one.

### Exit criteria are the definition of done

A task is done when all its exit criteria are met and its behavior is covered by
tests. If a criterion can't be verified, flag it — don't skip it silently.

---

## Why

- Small, reviewed increments catch mistakes early
- Each commit is a clean, reviewable unit of work
- The user stays in control of what enters the repository
- Rolling back a single task is trivial
