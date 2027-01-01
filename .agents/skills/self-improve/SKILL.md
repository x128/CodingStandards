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

Find the private repository and open issues via `templates/review/lib/standards-issue.sh`. If
unavailable, stop and ask which repository. Change nothing without one. File missing issues first
through `/reflect`.

- Check `./create-issue --resume` and `--list`. Route pending or missing issues to `/reflect`.
  Change nothing without an issue. Continue independent work.
- Before starting, delegating or resuming, read the private issue for refusals. Record refusals and
  revised diagnoses there. Never repeat a denied transfer or its question. Keep independent work
  moving. Only authorized results for this change can complete pending checks.
- Export `EVAL_PROVIDER` (`claude` by default or `codex`) throughout. Before each call identify the
  provider and source. Review inputs, checkout and diff for each recipient including fallbacks.
  Record each step’s client. Retry transient errors on that client. A refusal grants no permission
  and proves no quota exhaustion. Never switch modes or clients to retry a denied transfer.
  Only confirmed exhaustion permits restarting an unfinished independent step in a fresh
  authorized `EVAL_FALLBACK` session. Without one preserve progress and name an available
  authorized `EVAL_PROVIDER`. Restart paired trials together (§5).
- If this session did the failed work, give a fresh agent only the issue number for independent
  diagnosis. Compare expectations with outcomes using the issue, work records, logs and available
  local history (Claude `~/.claude/projects/`). Never edit sessions or history. Challenge every
  explanation until a specific edit or check would prevent similar failures.
- Trace each level through policy to goal in `requirements/`. Identify breaches, inadequate rules
  and omissions. Matching “Behind it” entries identify causes. Document omissions via
  `/system-analyst`. The human confirms unstated intent.
- Stage a reviewed `<name>.public.json` containing exactly three nonempty strings `cause`,
  `behaviour` and `criteria`. Use synthetic data and preserve every requirement. Fix missing or
  invalid briefs locally. Before editing run `tools/evals/unseen.py --write <name>.public.json`.
  Keep reports, quotes, attachments and trial logs local. Only runners already authorized for
  those data may substitute `--private-inputs <issue.md>`, attach `--evidence <file>` in that mode
  or send trial logs with `--private-inputs --why <original file>` for diagnosis on the original
  client and base. Flags grant no access.
  Use `--plan scripts` for scripts alone, `--plan texts` whenever instructions change. Omit for
  both if unsure. The committed diff determines required checks.

Keep copies and runs outside repositories in the human’s work folder or `$SELF_IMPROVE_WORK`.
Copy remote results there first. Before long runs update decisions, sources per part, measurements
and costs in the private repository for handoff.

### 2. One direction, and its hypothesis

Follow the human’s direction or the strongest evidence. Pursue one direction per iteration. File
other findings privately or comment on existing issues with project and quoted lines. Before runs
record old and proposed lines, expected improvement and protected outcomes with metrics, and failure
criteria.

- **The human decides** new or removed rules, departures from prior decisions and anything they
  would want to preview. Before release they choose all user-facing names, including those left by
  changed roles, for skills, commands, settings and editable files. Offer benefit-based names unused
  by the tool. Propose wording for correction. Give evidence and cost in two or three plain
  sentences so they can approve, defer or redirect.
- **You decide** what follows from evidence and prior decisions. Act and report before/after
  numbers. Evidence can change agent-chosen defaults. Human rules stand after edit gates regardless
  of measurement.
- **Fix obvious defects directly** (broken examples, links, inconsistencies). Prefer the file
  matching human decisions. If neither matches, ask about direction. Apply gates 1–3, adding gate 4
  and the `AGENTS.md` comparison only for changed rule meanings.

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

Use one client for both revisions and judges. Preserve records. Only confirmed quota exhaustion
allows switching. Restart both sides on an authorized client with
`unseen.py --cases-from <original client>`. Transfer only authorized inputs, never verdicts.

**Agent behaviour.** Run `tools/evals/evals.py <cases>` (see its header) on messages or steps. Keep
actual failures verbatim and nearby controls in private `evals/*.json`. Known cases establish
reproduction alone. Each new reproduction must fail before the change. Controls must pass on both
revisions. Compare with `--against <before>` and read failed transcripts before trusting grades. The
authorized runner records the full suite on the merged commit with `--record`, adding `--resume`
after interruption. Keep passing cases. If access is missing, leave the check pending without asking
in chat or sending private cases.

**Generalization.** Rerun `tools/evals/unseen.py` on the commit with identical inputs and mode.
Remove `--write` and any `--plan` with its value. Merge waits for a pass. Another model writes the
cases for both versions from the cause alone. Never read them. On failure revisit the cause and
compare on fresh cases.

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
  tree and rerun checks on the new head. Verify merge and issue closure. Regression runs in the
  background. Continue independent work. On release request, run `tools/release.sh --guide` on the
  updated base. Follow it, publish via `tools/release.sh <notes.md>` and verify the guidance. Resume
  missing checks on that commit. Fix failures and check the new commit. Keep private state current.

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
