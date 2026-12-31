---
name: self-improve
description: >-
  Change these coding standards by evidence — a text, a skill or a script of the loop: an issue, its
  cause asked anew, the change measured before and after. Use in their own repository for any request
  to fix, add, shorten or finish something in them, and when asked why something in them failed.
hooks:
  UserPromptSubmit:
    - hooks:
        - type: command
          command: f="$CLAUDE_PROJECT_DIR/templates/review/lib/standstill.sh"; [ ! -x "$f" ] || "$f"
  Stop:
    - hooks:
        - type: command
          command: f="$CLAUDE_PROJECT_DIR/templates/review/lib/standstill.sh"; [ ! -x "$f" ] || "$f"
---

# Self-Improve Skill

After `/reflect` files a failure, reassess its cause, change these standards, skills or loop scripts
and measure before and after. The human directs and corrects.

## Instructions

### 1. The issue and its cause

Export `EVAL_PROVIDER` (`claude` by default or `codex`) from diagnosis through edit gates and
measurement. Record each step’s client. Only confirmed quota exhaustion permits retrying an
unfinished independent step in a fresh authorized `EVAL_FALLBACK` session. Without one preserve
progress and name an available authorized client for `EVAL_PROVIDER`. Restart paired trials together
(§5).

- Find the private repository and open issues with `templates/review/lib/standards-issue.sh`. Retry
  failed reads. Ask for a missing repository name. Change nothing without the private repository.
  File missing issues first through `/reflect`.
- For queues run it with `--changes FILE` before dispatch and completion. Keep FILE private outside
  Git. Match `changes` to its `rows` and `removed`. Verify disappearances directly. Check authors
  and dates. Follow the owner's latest explicit priorities. Read project PRs and reviews separately.
  Pass the token only after processing all pending changes. Omit it after interruption to replay.
  Use `--changes FILE wait` for hints during waits. Retry `blocked` alongside verified independent
  work. Finish only after a full read with no pending changes.
- Before work, delegation or resumption check the private issue for refusals. Record refusals there.
  Never repeat denied transfers or questions or switch clients to evade a refusal. Continue
  independent work. Check inputs, checkout and diff for each recipient, including fallbacks, before
  transfer. Keep private data local unless authorized. Require authorized results for this change.
- **Clean context.** Authors judge their own work too kindly. If this session did the failed work,
  give a fresh agent just the issue number to diagnose independently.
- **Trace the facts.** From the issue, work records, run logs and available local history (Claude:
  `~/.claude/projects/`), compare expectation with outcome. Never write to history or sessions.
  Question each cause, including the issue’s, until changing a line, script or missing check would
  prevent this and similar failures.
- **Trace requirements** to policy and goal in `requirements/`. At each level identify a breach,
  insufficient rule or omission. A matching "Behind it" identifies the cause. Write omissions per
  `/system-analyst`. The human confirms anything they have not said.
- Record a changed diagnosis in the issue. Before editing run `tools/evals/unseen.py --write
  <issue.md>`. Add `--plan scripts` for scripts alone, `--plan texts` for instructions, even with
  scripts. Unsure? Omit the plan to prepare both. The committed change decides which must pass.

Copies and runs are in a work folder outside every repository: the human names it, or it is
`$SELF_IMPROVE_WORK`; results on another machine are copied over first. The human's decisions about
the standards, the sources each part rests on, what was measured and what runs cost are kept in the
private repository, current before every long run, so that another session can go on.

### 2. One direction, and its hypothesis

One direction per iteration: the one the human named, or the issue with the strongest evidence. What
else is found about the rules on the way becomes an issue, or a comment on the one that is there,
with the project and the quoted lines. Before anything runs, write down the lines that change (old
and new), what should get better and the number that will show it, what must not get worse and its
number, and which result means the change failed.

- **The human decides** a new rule, a removed rule, anything against a decision of theirs, and
  anything they would want to see first. So is every name a person types or sees, new or left behind
  by a changed role — a skill, a command, a setting, a file they edit: they choose it, before the
  release that brings it, from a list of names that say what they get by it and that the tool does
  not use itself. Put it in two or three plain sentences with the evidence and the cost, so they can
  say "go", "not now" or "go this other way". Propose the wording yourself; the human corrects.
- **You decide** a change that follows from the evidence and from what the human already decided:
  make it, and bring back the numbers before and after. A default you chose where the standards
  needed one answer you may change on evidence; a rule the human decided goes in once it passes
  the edit gates, and a measurement does not revert it.
- **Fix obvious defects without asking**: an example that does not compile, two files that say
  different things, a broken link. Of two files that disagree, the one that agrees with the human's
  decisions is right; if neither does, it is a question of direction. Such a fix passes edit gates 1
  to 3; gate 4 and the comparison of `AGENTS.md` only when the meaning of a rule changes.

### 3. The cost

Finish requested work without asking about cost. Resume after limits. Report the cheapest sufficient
check and its cost. Answer questions directly. For speed, time a sample first, separate first and
repeat runs, and tackle delays while checks run.

### 4. The change and its edit gates

Put in every change that is waiting first, so a run is not paid twice, and pass gates 1 to 3 on it
against a copy made before it. Then copy the standards into the work folder (arm A), and make the
measured change. While a refactoring of a project reads these standards through its submodule,
change a copy in the work folder, pass the gates there, and pass gate 3 again on the working tree
when it is brought in. The line that led to the failure is changed or taken out first; a new line
comes last, where no change of an old one will do. Shorten rather than add. Every assignment that
compares two versions names `diff -ru`. Before any project sees the change:

1. **Nothing is lost:** `/loss-check` on arm A against the changed text, by an agent that did not
   write the change.
2. **Examples are real code:** a changed Kotlin example compiles with the compiler, a Swift one
   with `swiftc -typecheck`, against stubs; the pseudocode of clean-code.md has no placeholder
   that is not code (`{ ... }` for a left-out body is allowed), and every name it calls says what
   it does.
3. **One meaning:** a fresh agent reads every file that names the changed thing and lists what
   contradicts it.
4. **Readers:** three fresh agents, given nothing but the changed text, apply it to five to ten
   concrete cases; if they answer differently, the text is not clear yet. The final text is checked
   as it will be committed.
5. **A changed skill is run**, on a small project made for it, and a second agent compares what it
   did with what its name and its text say.
6. **The loop's scripts:** after a change to `autotests.sh`, `review.sh`, `land.sh`, `publish.sh`,
   `pr-post.sh`, `common.sh`, `update.sh`, the schemas or the decision rules,
   `templates/review/lib/selftest.sh` passes, and `tools/acts.sh` of this repository shows that what
   changed acts in the human's projects.

### Research mode

When the human names a trial, file its issue and prepare cases as above. Use one branch in one
project. Commit each change with its reason, without individual gates, comparisons or releases.
Check out the branch in the project’s submodule. `update.sh` does not select it. Feed findings
straight back into the branch. When the human ends the trial, apply sections 4 and 5 to the whole
branch before merging anything.

### 5. Measure before and after

Use one client for both revisions and judges. On quota exhaustion keep records and restart on an
authorized client with `unseen.py --cases-from <original client>`. Only inputs carry over.

**Agent behaviour.** Run `tools/evals/evals.py <cases>` (see its header) on messages or steps. Keep
actual failures verbatim and nearby controls in private `evals/*.json`. Known cases establish
reproduction alone. Each new reproduction must fail before the change. Controls must pass on both
revisions. Compare with `--against <before>` and read failed transcripts before trusting grades. Run
the entire suite once with `--record` on final text. Keep passing cases.

**Generalization.** Merge waits for `tools/evals/unseen.py <issue.md>` on the committed change.
Another model writes both versions’ shared cases from the cause alone. Never read them. On failure
revisit the cause and compare on fresh cases.

**What they build or refactor**, where no such case can show it: [projects.md](./projects.md).

If no measure shows the promised gain, revert the change, unless it makes the text shorter and
nothing gets worse. Save each result as soon as a run ends, copy each project before the next run
touches it, and never delete results.

### 6. Reflect

Run `/reflect` in a fresh agent with the hypothesis, the numbers and the human's words. What it
finds is filed, not changed in the same run.

### 7. Report and record

- To the human: what changed, what the numbers say and where each comes from, and what you propose
  next. The options of a question include the move the human would make themselves.
- Keep or revert by the result. A rule brought in by measurements on one application stays a trial
  until a second, different application confirms it, is taken out if it does not, and stays a trial
  while the second is mixed.
- Use only the Git and release decisions in CodingStandards’ base `AGENTS.md` or explicit user
  instructions here. Respect narrower limits. A question grants nothing. Without Git authority give
  files and a commit message.
- At full cycle land only checked heads. For a single PR run the base branch’s
  `tools/merge.sh <pr> <issue> <result.md>`. It alone runs full `whole-way.py`. Target each
  dependent PR at its predecessor. As each joins, run `tools/merge.sh --link-stack PR1 PR2 ...` from
  the clean base in order. It reads membership before writing, so retry an unanswered call. Cite
  only a confirmed stack. If unavailable, report the branch chain and continue checks. A shared
  build alone creates no dependency. Compare each change against its predecessor. Land pairs from
  the bottom. From the clean base run `tools/merge.sh --check-stack SHA1 SHA2` early. After fixes
  update both branches in order and repeat. Land both with
  `tools/merge.sh --stack PR1 SHA1 ISSUE1 RESULT1 PR2 SHA2 ISSUE2 RESULT2` using full commit IDs. If
  the first landed, finish its issue, retarget the next PR to the updated base and recheck the
  remaining changes in order. Integrate the squash without rewriting history, verify the expected
  tree and rerun checks on the new head. Verify merge and issue closure. With separate release
  authority run `tools/release.sh <notes.md>` on the updated base and verify publication. Keep
  private state current.

## Corrections of the human

Restate the correction in one sentence with one case before and after; if it reads two ways, ask.
Write the human's words and what is open into the state at once. Carry it out without losing
information. Find the line that led to the mistake, and fix it where the agent has it in front of it
when the same situation comes up again — `AGENTS.md`, the body of the skill called then, a line a
script prints, an assignment; a file only linked to is not read — through the edit gates of section
4 and the comparison of `AGENTS.md`, once the human agrees with its wording.

## Sources

The books, papers and notes the standards rest on are in the folder `CodingStandards-Sources`,
outside this repository; ask the human where it is. A new book goes there as
`Author - Title (year)`, its notes into `Notes`, each with a row in its `INDEX.md`; when a question
has no source there, ask the human for every book you need at once. Read each source on its own,
by meaning and not by the word, give chapter and page, follow the author's own reasoning, and have
a second reader check each claim against the page. Authors may name one thing differently; check
what each says it does before taking two words for one thing. Never merge authors into one
definition, never write a definition no source gives, and never call a book irrelevant before
reading it.

## Allowed Prompts
- Read the standards and the work folder
- Change the standards and the work folder
- Run agents and workflows
- Run compilers, builds, tests and measuring scripts in the work folder; compare folders with
  `diff -ru`
- Read the human's projects and the records of their sessions; never write into either
- Never download without naming the file, its source and its size, and asking; ask also before the
  first run of a tool that downloads on its own, and when the size cannot be known, say so

## Example Usage

```
/self-improve
```
