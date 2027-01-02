# Templates

This repo is consumed as a git submodule at `CodingStandards/` in the host
project. **Nothing here is edited in place** — edits inside a submodule get
overwritten on update and leak into every other project.

So the review pipeline is split by ownership:

```
templates/
├── review/
│   ├── lib/        RUNS FROM THE SUBMODULE — never copy, never edit
│   └── project/    COPY ONCE into <host>/.review/ — yours to edit forever
├── agents/         COPY into <host>/.claude/agents/ — the roles; agents.conf into <host>/.claude/
├── self-improve/   never copied into a project that is measured: "Self-improve" below
└── qa/             the form of <host>/qa/test-cases.md
```

The rule: **shared and identical everywhere → `lib/`. Project-specific → copied out.** Improvements
reach a project with `CodingStandards/update.sh` ([README](../README.md#updating-the-standards)).
Each run of `review.sh` fetches the origin of the submodule, and when the submodule is behind it
says so in its first line: by how many commits, and which of the files copied out changed there; the
review goes on. With no network it says nothing.

## Install

Run `/next --init`, or follow [setup.md](./review/lib/setup.md), which `setup-check.sh` prints
while a part is missing.

What that gets you, and what still needs your judgment:

1. **Fill in `.review/gates.sh`** — the five slots (`build`, `test`, `format`, `lint`, `arch`) — and
   `.review/e2e.sh`, the end-to-end tests of each platform. They are the only files that know what
   language the project is written in. The commands of one stack are in setup.md; the examples of
   `e2e.sh` are in the file.
2. **Run `.review/gates.sh`** until every slot reports honestly. Do not leave `TODO` stubs — a gate
   that cannot run is worse than no gate — nor the stub of `.review/e2e.sh`, which never passes.
3. **Replace the example rules in `.review/review-policy.md`** with your own. `R-001` (perf needs a
   measurement) is worth keeping; `R-002`–`R-004` are shape examples. Do not restate the built-in
   decision rules as policy — the file explains why.
4. **Choose the client** for review and the checks of standards issues. Export `EVAL_PROVIDER`
   (`claude` by default, or `codex`). Claude uses the model and effort in `.claude/agents.conf`. For
   Codex set `CODEX_REVIEWER` and `CODEX_MAINTAINER` in the same file (model and optional effort,
   CLI defaults when absent). Its reviewer gets numbered source and can search the tree for symbols.
   Its maintainer gets only the handoff. Check CLI flags against installed versions. Set
   `EVAL_FALLBACK` to the other client only if it may read the same evidence and take over an
   unfinished call on confirmed quota exhaustion. Each review keeps attempts in `providers.jsonl`.
   `REVIEWER_CMD` and `MAINTAINER_CMD` replace their respective calls, including any fallback.
5. **Set `LANDING` in `.review/land.conf`** from the answer to "Who writes to git".
6. **Install Claude permissions** with
   `python3 CodingStandards/templates/review/lib/permissions.py --install` for full delivery. Below
   it use `review/project/settings.example.json`. `/next --init` covers steps 1, 5 and 6.

Run it from the project root. `/next` writes the task file itself; for a manual pass, start from the
template:

```bash
cp .review/task.example.json .review/current-task.json   # then fill in id, scope, exit_criteria
CodingStandards/templates/review/lib/autotests.sh --task-file .review/current-task.json
CodingStandards/templates/review/lib/review.sh --task-file .review/current-task.json   # once green
```

Requires `jq` >= 1.6 and `git` >= 2.23, and `gh` at `LANDING=pr` and `merge`. The task file must
live under `.review/` — the scripts refuse otherwise, because that is the only directory outside
the tree fingerprint, the end-to-end harness apart.

## Overriding a shared file

`review.sh` prefers `.review/<path>` over its own copy. To customize one prompt:

```bash
mkdir -p .review/prompts
cp CodingStandards/templates/review/lib/prompts/reviewer.md .review/prompts/
```

Prefer contributing the fix back here — an override is a fork you now maintain.
Project-specific *content* (rules, examples) belongs in
`.review/review-policy.md`, which is already loaded into the maintainer's context
and needs no override.

## What ships here

| File | Owner | Purpose |
|------|-------|---------|
| `review/lib/autotests.sh` | submodule | The gate before the review: `.review/gates.sh`, then the end-to-end tests of the work; repeats nothing that is green on the same work |
| `review/lib/review.sh` | submodule | One review pass, of the code alone: diff → reviewer → quote verification → triage → filtered output; refuses without green autotests of the same work |
| `review/lib/task-run.sh` | submodule | What the two above share: arguments, the task and its stops, the disk, the change they look at, the record of a run |
| `review/lib/land.sh` | submodule | The only thing that commits a task; refuses unless eight conditions hold — at `pr` and `merge` three, before the review — and calls `publish.sh` at `LANDING=push`, `pr` and `merge` |
| `review/lib/publish.sh` | submodule | The only thing that pushes a task, opens or merges its pull request; publishes only what landings made, never a protected branch; merges with squash once the merge contract holds |
| `review/lib/pr-post.sh` | submodule | The only thing that writes on a task's pull request apart from opening and merging it: statuses, the review with its findings and verdicts, answers, replies to people, the `/qa` report, the description; and reads what people wrote that is not settled (`comments`) and the work as it is (`work`) |
| `review/lib/e2e-gate.sh` | submodule | The end-to-end tests: runs `.review/e2e.sh` once per platform the tree ships, or records that the change does not reach the app, and writes the result the review and the landing read; not overridable |
| `review/lib/common.sh` | submodule | Tree fingerprint, fail-closed counts, config read as data, branch, remote and base branch, the conditions `land.sh` and `publish.sh` share |
| `review/lib/selftest.sh` | submodule | `autotests.sh`, `review.sh`, `land.sh`, `publish.sh`, `pr-post.sh` and the root's `update.sh` on throwaway repositories with fixed answers; run after changing any of them, the schemas or the decision rules |
| `review/lib/setup-check.sh` | submodule | Whether the loop is set up, over the whole set it needs to run, naming each part that is missing; `/next` runs it before task work |
| `review/lib/setup.md` | submodule | The steps of the setup, which `setup-check.sh` prints while a part is missing |
| `review/lib/update.sh` | submodule | Hands over to `update.sh` at the root of the standards, for the revisions that kept the update here |
| `review/lib/simulators.py` | submodule | Counts active and reserved iOS devices once per UDID. Shuts down only owned simulators on release or expiry |
| `review/lib/simulator_cache.py` | submodule | Trims old caches on idle project simulators |
| `review/lib/copies.py` | submodule | Retires clean worktrees or reuses them with the current standards pin. Archives review evidence and deletes registered scratch data. Keeps other outputs |
| `review/lib/device.sh` | submodule | The hold on a platform for a check that drives a device by hand: take, record a device as booted or a simulator as created, switch off or delete what this copy recorded, release, and who holds each platform |
| `review/lib/run-owned.py` | submodule | Registers a private process group before starting a launcher that may exit before its workers |
| `review/lib/stop.sh` | submodule | Ends the runs of the autotests and the review that this copy of the project started: the process each run recorded, a process a check recorded with `--started`, and those that descend from it, never one found by a name |
| `review/lib/number.sh` | submodule | The number of a new case or task, one that no branch and no copy of the project has: `case` or `task`; at `pr` and `merge` `land.sh` and `publish.sh` refuse a number that is taken |
| `review/lib/standstill.sh` | submodule | A hook that `/next` and the skill that changes the standards carry: tells a session that it stood still for hours, or asked the same the third time |
| `review/lib/standards-issue.sh` | submodule | Files an issue about the standards in the private repository that the git setting `standards.issues` names |
| `review/lib/as-asked.py` | submodule | Before a merge: a model that saw neither the conversation nor the report looks for each thing the task asks for in the change and the code; `publish.sh` merges nothing without it |
| `review/lib/overfit.py` | submodule | The gate against a change of the standards that fits one case: a model that saw no conversation names other situations of the cause; `standards-issue.sh` files nothing without it |
| `review/lib/times.sh` | submodule | Where the time of a task went: each stage of the loop, how often it ran and was red, how long it took and waited for a device; the description of a pull request shows the same. With no task: what testing the area alone saved and missed, by settings |
| `review/lib/export-version.sh` | submodule | One version of the project into a folder of its own, by reading git only — for `/qa` replays and comparisons |
| `review/lib/triage.py` | submodule | The user answers findings, in the terminal or in the browser |
| `review/lib/prompts/reviewer.md` | submodule | Reviewer contract: quote, evidence, confidence, silence-is-valid |
| `review/lib/prompts/maintainer.md` | submodule | Triage decision rules and worked examples |
| `review/lib/schemas/*.json` | submodule | Findings and verdicts schemas — the enforcement mechanism |
| `review/project/gates.sh` | project | Layer 0 — the five deterministic gates, per stack |
| `review/project/e2e.sh` | project | The end-to-end tests of one platform, leaving JUnit XML that `autotests.sh` counts; exits 75 when its device is not there; the stub never passes |
| `review/project/review-policy.md` | project | The maintainer's rubric; grows with every disagreement |
| `review/project/land.conf` | project | Landing and advancing switches |
| `review/project/task.example.json` | project | Task contract format: scope and exit criteria |
| `review/project/escalations-answered.example.json` | project | How the answer to an escalation is recorded |
| `review/project/settings.example.json` | project | The permissions the setup adds to `.claude/settings.json` below the full cycle |
| `review/project/answers.example.json` | project | How the answer to a finding is recorded, for the pull request |
| `review/project/decisions/` | project | Decision log format (training data) |
| `review/project/eval/` | project | The format of the golden set: your verdicts, which `/policy --eval` runs the maintainer against |
| `qa/test-cases.example.md` | project | The format of the project's `qa/test-cases.md`: every case of the product, walked by `/qa` or run by an end-to-end test |
| `agents/agents.conf` | project | The model and effort of each role |
| `agents/reviewer.md` | project | Reviewer subagent, least-privilege tools |
| `agents/maintainer.md` | project | Maintainer subagent; in a task it writes to git only through land.sh, publish.sh and pr-post.sh |

## Self-improve

`self-improve/` holds the tools of `/self-improve`. `tools/setup.sh` copies them into the work
folder, and the projects that are measured run that copy:

```
self-improve/
├── tools/          setup, build, lint, CRAP, counts, loss tracing, checks of quotes and transcripts
├── workflows/      build, refactor, measure, loss — Claude Code workflow scripts
├── platform/       a small library the example project builds on, and the test runner
└── example/        a finished project spec: what the builders get, the hidden scenarios and rules
```

It is never copied into a project that is being measured, because it holds the hidden scenarios.
`tools/make-project.sh` leaves it and `.agents/skills/self-improve/` out of the copy of the
standards that a project gets, with the root's `tools/` and `.claude/`, the self-test, this section
and every other line that names them.
