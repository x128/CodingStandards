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

- Run `templates/review/lib/standards-issue.sh` for the private repository and open issues.
  Pass a number for details. Change nothing without that repository. Ask for missing names only.
  Retry failed reads. File missing issues through `/reflect` before editing.
- For queues use `--changes FILE` privately outside Git. Read open PRs separately. Use `wait` for
  hints only. Read open issues and comments, then changes including closures. Inspect pending IDs
  in `FILE` under `rows` and `removed`. Verify authorship and timing of priority changes separately.
  Retry `blocked` IDs while verified independent work proceeds. Finish only after a full read.
  Pass the matching token after processing to acknowledge and refresh. Omit for replay on restart.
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

Keep copies and runs outside all repositories in the human’s chosen folder or `$SELF_IMPROVE_WORK`.
Copy remote results there first. Before every long run update the private repository with human
decisions, sources for each part, measurements and costs so another session can continue.

### 2. One direction, and its hypothesis

Follow one direction per iteration, the human’s choice or the issue with the strongest evidence.
File other findings about rules as issues or comments on existing issues, naming the project and
quoting the lines. Before running anything record old and proposed lines, what should improve, what
must not worsen, the numeric measure for each and what result means failure.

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
- At full cycle verify the exact pull request head, rechecking changes. Once green, immediately run
  the base branch’s `tools/merge.sh <pr> <issue> <result.md>`. It alone runs full `whole-way.py`.
  For two dependent changes targeting the same base branch, compare each against its predecessor.
  From the clean base run `tools/merge.sh --check-stack SHA1 SHA2` early. After fixes update both
  branches in order and repeat. Land both with
  `tools/merge.sh --stack PR1 SHA1 ISSUE1 RESULT1 PR2 SHA2 ISSUE2 RESULT2` using full commit IDs. If
  the first landed, resume only the second. Verify merge and issue closure. With separate release
  authority run `tools/release.sh <notes.md>` on the updated base and verify publication. Keep
  private state current.

## Corrections of the human

Restate the correction in one sentence with a before-and-after case. Ask if ambiguous. Record the
human’s words and open points in the state immediately. Apply the correction without loss. Trace the
mistake to the line that caused it. Once the human agrees on wording, apply §4’s edit gates and the
`AGENTS.md` comparison. Put the fix where the agent sees it next time, in `AGENTS.md`, the active
skill’s body, script output or an assignment. A linked file alone goes unread.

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
