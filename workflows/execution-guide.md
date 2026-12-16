# Task Execution Guide

> The rules for getting a task from to-do to committed. See `planning-guide.md` for how to create
> the requirements, the plan and the tracker.

**These rules hold whoever does the work**: the user by hand, Claude on request, or the loop of
`task-loop.md`, which is built on them and is not described here.

---

## Who runs the work

- **By hand** — the user writes the code. Nothing here constrains that; the rules describe what
  makes a task finished, not who types.
- **On request** — Claude implements, presents, the user reviews and commits, or at the full cycle
  asks Claude to commit (see "Who writes to git").
- **Through the loop** — where the loop is set up (`setup-check.sh` says), this is the default path
  for task work, with or without the skill name being typed; a request to work by the loop where it
  is not set up starts with the setup. See `task-loop.md`.

Default means default: any change can be made outside the loop on request,
without a reason. "Just make this change", "skip the review", "I'll write it
myself" are complete instructions — follow them and do not re-propose the loop.
What is not optional is honesty about what actually ran; never present a partial
run as a completed one.

---

## One Task at a Time

An agent does **one task at a time**, never several batched into one work unit; tasks that wait on
no other run at once ("Work given to other agents").

The shape of every task:

1. **Pick the next task** — the next unblocked `💡 to-do`
2. **Do the work** — implement, test, verify exit criteria
3. **Stop and present** — show what changed, mark the task `✅ done`
4. **The user reviews** — and decides whether the task is actually finished
5. **The change is committed** — after that decision, never before it
6. **Repeat** — once this one is settled, or waits on a question, not its acceptance or merge

The loop changes steps 4 and 5 alone: the user reviews the finished task, not the raw diff, and
where the answer to "Who writes to git" lets the loop commit, the commit, and at the full cycle the
merge, come before the user looks. Who decides that the task is finished never moves: an objection
to a task in main is a new task on top of it, or a revert.

---

## Rules

### Who writes to git

The agent does, the full cycle: the loop takes a finished task through `land.sh` and `publish.sh`
(below) — it commits and pushes a branch, opens a pull request and merges it. That is the answer to
"Who writes to git" in the project's `AGENTS.md` ([planning-guide.md](./planning-guide.md)); it is
not asked, and where `AGENTS.md` has none the agent writes it there. A user who wants less says so
and may change it at any time: agents only read git and the user commits; or the loop stops at the
pushed branch, or at the pull request.

**At the full cycle nothing forbids the agent git or `gh`.** A task still lands through `land.sh`,
`publish.sh` and `pr-post.sh`; outside a task the agent uses git and `gh` itself: the setup's first
commit, a commit or a revert the user asks for in chat, the checkout moved to the updated base
branch. One rule holds instead of a ban: the main branch takes changes only through a pull request,
merged once its gates have passed — never a commit or a push onto it, never a force push, never
history rewritten that a remote has. The host's protection of the branch holds this where there is
one, the process where there is none: a free plan of GitHub does not protect a branch of a private
repository.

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

This includes tidying up and staging: `git add` on the user's behalf empties the `git diff` they
review. A git command is not pasted into a reply either, unless they ask for one: say which files
changed and what is in each.

### The loop's landing

Where the answer to "Who writes to git" says so, the loop commits and, as far as it says, pushes,
opens a pull request and merges it — only through `land.sh`, `publish.sh` and `pr-post.sh`
([task-loop.md § Landing](./task-loop.md#landing)). **Nothing generalizes from it.** Below the full
cycle, in a chat session and everywhere outside the loop, git is read-only for agents.

### The task boundary belongs to the user

The maintainer may only stop asking for a category of task when the user has said so — nothing
measures its way out of asking ([maintainer-training.md](./maintainer-training.md)).

### Reporting to the user

Every message to the user, the line under a question with buttons too, is in their language and
written by [.agents/skills/write](../.agents/skills/write/SKILL.md). The points below are about the
work, not the text; rules for the text were measured to make messages worse next to the skill
([measured.md](../.agents/skills/write/measured.md)).

- **The user hears of a task when it is done**, not how it goes: its reviews, findings, fixes and
  checks are never told. A long command is waited for — in the foreground or with a wait until it
  ends — never by ending the reply with word of it: the next message is the finished task or a
  question.
- **Keep working while the next step serves the request.** Ask only what the user must decide: what
  should be, where nothing written says it — a requirement, an exit criterion, a case of
  `qa/test-cases.md`, a wider scope — and what cannot be undone. A question with one reasonable
  answer is not asked: take that answer, and say so in the report. Never stop to ask whether to run
  the next step of the work they asked for, nor over its tokens, however many: an hour the work
  waits for the user costs them more. Spend no more than it needs, and say in the report what it
  took.
- **Ask in the chat, one thing at a time**, except where a guide or skill gathers them: the planning
  questions come a block at a time (planning-guide.md, Step 0); review findings go where
  `/code-review` sends them; books are asked for in one list. A long file does not replace the
  questions; it is named by its absolute path for the rest.
- **Each option says something the others do not, and its label keeps it**: who does what, as a
  phrase, never one word cut out of it. Two wordings of one meaning are not a choice; take the one
  the user already used, and do not ask.

### The user's own device

A device of the user's own, not one the project keeps for checks, is theirs: installing, recording
and driving each need their yes, given for a term — this once, this session, today — that every
agent using it is told and that is not asked again. A check that needs them is never asked for: it
is `regression` in `/qa`. A step only they can do at a certain moment is a question that waits: a
recording started before the answer, or one where nothing happened, is a check not made, never their
fault.

### Work given to other agents

Their assignment names the task and the standards they follow — these documents, the project's
`AGENTS.md`, requirements and plan, its `.review/` — and adds no rule of its own. A rule they need
that the standards lack goes to the user first. The one exception is a measurement of these
standards, whose skill lists the rules its assignments add.

Tasks that wait on no other run at once: the session starts an agent for each, in a work copy of its
own, and each goes through the loop.

In a project with the task loop, each agent runs on the model and effort of its role in
`.claude/agents.conf` (task-loop.md, "Models"), passed when it starts. The task's report says how
many ran, on which model, and how many tokens they took.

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

### An agent's miss

What the loop made in this task — a list or a record of `/qa`, a test, a command, the task's
commit — against a requirement, a fact of the project, a standard or a script's output written
before it, never an opinion, a page or another's output, is an agent's miss. The loop corrects it
unasked, by `requirement.agents-miss` (`CodingStandards/requirements/2-system-requirements.md`): a
second agent confirms it independently first; a new run makes a new thing. Nothing is edited,
deleted or weakened for it, and what cannot be undone is never a miss.

### Exit criteria are the definition of done

A task is done when all its exit criteria are met and its behavior is covered by
tests. If a criterion can't be verified, flag it — don't skip it silently.
