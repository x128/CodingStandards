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

Export `EVAL_PROVIDER` (default `claude`, or `codex`) throughout. Record clients per step. Only
confirmed quota exhaustion permits retrying unfinished independent work in a fresh authorized
`EVAL_FALLBACK` session. Without a reserve preserve progress and name an authorized available
provider. Restart paired trials together (§5).

- Find the private tracker and open issues via `templates/review/lib/standards-issue.sh`. Retry
  failures. Ask for missing repository names. Change nothing without the private repository. File
  missing issues via `/reflect` first.
- For queues use `--changes FILE` before dispatch and completion. Keep FILE private outside Git.
  Match `changes` to `rows` and `removed`. Verify disappearances directly. Check authors and dates.
  Read project PRs and reviews separately. Follow the owner's latest explicit priorities.
  Acknowledge by token only after processing everything. Omit the token for replay after
  interruption. During waits use `--changes FILE wait` for hints. Retry `blocked` alongside verified
  independent work. Require a full final read without pending changes.
- Record refusals in the private issue. Check before starting, delegating or resuming. Never repeat
  denied transfers or questions or evade refusals by switching clients. Continue independent work.
  Before transfers check each recipient’s inputs, checkout and diff, including fallbacks. Keep
  private data local unless authorized. Require authorized results for this change.

- **Clean context.** If responsible for the failure, give a fresh agent only the issue number for
  independent diagnosis.
- **Trace the facts.** Compare expected and actual outcomes using issues, work records, logs and
  local history (Claude: `~/.claude/projects/`). Never modify history or sessions. Challenge every
  proposed cause until a specific edit or check prevents this and similar failures.
- **Trace requirements** through policy to goal in `requirements/`. Identify breaches, insufficient
  rules or omissions per level. Matching “Behind it” identifies the cause. Document omissions via
  `/system-analyst`. Confirm unstated requirements with the human.
- Record revised diagnoses in the issue. Before editing run
  `tools/evals/unseen.py --write <issue.md>`. Use `--plan scripts` for scripts alone, `--plan texts`
  for instructions including mixed changes. Omit when unsure to prepare both. The commit determines
  which must pass.

Keep copies and runs outside repositories in the human's chosen folder or `$SELF_IMPROVE_WORK`. Copy
remote results there first. Before long runs update the private repository with the owner's
decisions about standards, sources for each part, measurements and costs for handoff.

### 2. One direction, and its hypothesis

Pursue one direction per iteration, the human's choice or the best supported issue. Record other
findings with project and quotes in existing or new issues. Before running anything record old and
proposed lines, numerical improvement and nonregression criteria and failure criteria.

- **The human decides** a new rule, a removed rule, anything against a decision of theirs, and
  anything they would want to see first. So is every name a person types or sees, new or left behind
  by a changed role — a skill, a command, a setting, a file they edit: they choose it, before the
  release that brings it, from a list of names that say what they get by it and that the tool does
  not use itself. Put it in two or three plain sentences with the evidence and the cost, so they can
  say "go", "not now" or "go this other way". Propose the wording yourself; the human corrects.
- **You decide** changes supported by evidence and prior human decisions. Report before and after
  measurements. Evidence can change agent-selected defaults. Apply human rules after edit gates
  regardless of measurements.
- **Fix obvious defects without asking**, including broken links, uncompilable examples and
  contradictions. Follow human decisions when reconciling files. Ask about direction if neither
  matches. Apply gates 1–3. Gate 4 and `AGENTS.md` comparison apply only to meaning changes.

### 3. The cost

Finish requested work without asking about cost. Resume after limits. Report the cheapest sufficient
check and its cost. Answer questions directly. For speed, time a sample first, separate first and
repeat runs, and tackle delays while checks run.

### 4. The change and its edit gates

First apply pending changes together and pass gates 1–3 against their original copy. Copy those
standards into the work folder (arm A) before the measured change. During consumer refactoring
through the submodule, edit and check the isolated copy there. Repeat gate 3 on transfer to the
working tree. Shorten, replace or remove the failing line first. Add only when existing lines cannot
suffice. Name `diff -ru` in every comparison assignment. Before project use:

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
   `pr-post.sh`, `common.sh`, `update.sh`, the schemas or the decision rules, self-tests must pass.
   For an open PR, start or resume from the clean default branch with
   `tools/merge.sh --check-pr NUMBER`. It finds the path through that PR and checks compatible
   changes together. Follow running checks. At a fork check each path through its tip. Before a PR
   exists use `templates/review/lib/selftest.sh`. Run `tools/acts.sh` to show that what changed acts
   in the human's projects.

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
  only a confirmed stack. If unavailable, report the branch chain. As each PR joins, run
  `--check-pr` on it. A shared build alone creates no dependency. Compare each change against its
  predecessor. Land from the bottom. After fixes update branches in order and resume with
  `--check-pr`. Land a pair with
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
