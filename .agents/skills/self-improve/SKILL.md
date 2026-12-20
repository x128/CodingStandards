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

Changes these standards by evidence: their texts, their skills and the scripts of the loop. It is
the second of two parts. The first, `/reflect`, runs where something went wrong and files an issue;
this one takes the issue, asks anew what caused it, changes the standards, and measures the change
before and after. The human sets the direction and corrects.

## Instructions

### 1. The issue and its cause

Export `EVAL_PROVIDER=claude` (default) or `EVAL_PROVIDER=codex` for the whole run, from independent
diagnosis through edit gates and measurement. Record each step’s client. Only on confirmed quota
exhaustion retry an unfinished independent step in a fresh authorized `EVAL_FALLBACK` session.
Without one keep progress and name the available client to set in `EVAL_PROVIDER`. Paired trials
restart together (section 5).

- `templates/review/lib/standards-issue.sh` names the private repository and its open issues. Where
  it fails, stop and ask the human which repository it is: nothing is changed without one. A failure
  told here that has no issue is filed first, by `/reflect`.
- **In a clean context.** A session that did the work which failed judges it too kindly: there a
  fresh agent, given the issue's number and not your view of it, answers this step.
- **The questions are asked again**, from the facts and not from the issue's conclusion: what was
  expected, what happened, what let it happen, and what let that happen, until the answer is a line,
  a script or a check that is not there, whose change would have stopped this case and the ones
  beside it. Use the issue, work records and run logs. Read local session history where available
  (for Claude, `~/.claude/projects/`). Never write to it or to the sessions.
- **Up the requirements**: from that line or script to the requirement it serves, its policy, its
  goal (`requirements/`). On each level: it is there and was broken, it is there and says too
  little, or it is not there. One that is missing is written as `/system-analyst` says; the human
  confirms what they have not said. A line "Behind it" that already names the failure is the cause.
- Say where this differs from the cause the issue gives, and write it there. Then, before anything
  is changed, `tools/evals/unseen.py --write <issue.md>`: section 5 judges the change by those
  cases.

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

Work the human asked for runs to its end without a question about its cost, also after a usage
limit. Choose the cheapest run that settles the question, and say in the report what it took. Never
start agents instead of answering a question.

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

### 5. Measure before and after

Keep both revisions and judges on one client. On quota exhaustion keep records and restart the
comparison on an authorized client. With `unseen.py --cases-from <original client>` carry over
preparation alone, never verdicts.

**What agents do** on a message or at a step: `tools/evals/evals.py <cases>`, its header says how.
The cases are in the private repository, `evals/*.json`: each is a failure that was seen, in the
words that were said, or its neighbour where the same must not happen. They show that the failure
was there, not that its cause is gone: the text was written to them. The new case fails on the
standards before the change, or it shows nothing; then `--against <before>` shows both. Read the
transcripts of what failed before believing a grade. The whole set runs once on the final text with
`--record`, and what no longer fails stays in it.

**The gate against a change that fits one case**: `tools/evals/unseen.py <issue.md>`, on the
committed change, before its merge, which waits for it. Another model writes cases from the cause
alone, and they run before and after the change. Do not read them; a change that fails goes back to
its cause, and the next run writes new ones.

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
- Git as the human decided for this repository; say which files to commit and give the message.
- `tools/merge.sh` merges and closes the issue. The state in the private repository is as it is now,
  not a diary.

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
