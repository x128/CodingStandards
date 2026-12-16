# Measuring a change on whole projects

For a change whose effect shows only in code that agents build or refactor under the standards. What
agents do on a message or at a step is measured by the cases of `tools/evals/`, at a small part of
the cost. The paths `tools/` and `workflows/` here are inside `templates/self-improve/`.

All projects live in the work folder; the human's projects are never touched, and a copy of one is
used only by `tools/acts.sh` or when the human asks. On such a copy, the tools of
`templates/self-improve/` do not work (they build Kotlin on the JVM): use the project's own build
and tests, `/loss-check` and blind judges.

**The project.** A new one each iteration, so the rules are not tuned to one codebase: another
domain, about 2 500 lines of main code, business rules with numbers, failures of storage and of a
network service, a background job, a few screens. A spec agent writes what the builders get
(`PRODUCT.md` with everything the product owner said, `docs/libraries.md`, `CLAUDE.md`) and, apart
from it, the hidden material: `acceptance.md` (about 25 scenarios with exact texts and numbers),
`rules.md` (about 30 business rules), `changes.md` (two or three changes of rules), and a script
that computes the expected numbers. A second agent computes them on its own and lists every
ambiguity, which is fixed before anything is built. `templates/self-improve/example/` is such a
spec, with a small platform library in `templates/self-improve/platform/`.

**Setup.** `tools/setup.sh <work folder>` checks the jars of `tools/jars.txt`, builds the platform
library and copies the tools; `tools/make-project.sh` makes each project folder with its own copy of
the standards of its arm (the standards folder is its third argument); `tools/refresh-standards.sh`
puts a fresh copy into an existing project before a refactoring. The copy leaves out this skill,
`templates/self-improve/`, and every line and section that names them; if the name is left anywhere,
the script fails. Projects are `p1`, `p2`, ... in a folder of the iteration inside the work folder,
where `scan_transcripts.py` finds them; which arm each is, is written outside the project folders.
Scripts remove folders with `rm -rf "${DIR:?}"`.

**The arms:** the standards before the change (A) against after it (B), from the same start and with
the same number of rounds.
- Build: a planner, then fresh engineers, one epic per sitting (`workflows/build.js`); two projects
  per arm when the difference is expected to be small.
- Refactor: a reviewer lists where the code departs from the standards, fresh engineers work through
  the list (`workflows/refactor.js`), round after round; quality must hold or improve from round to
  round. Before measuring, check that the reviewer's list cites a changed line; if none does, the
  change was not tested: say so and stop.
- The assignments add only these rules of the measurement:
  - every one: work only in the project folder, ignore notes of other projects, no network, no git,
    nobody can be asked, `PRODUCT.md` stays as the owner wrote it;
  - a build: 6 to 9 epics of comparable size, one per sitting, the build and the lint pass after
    each; a plan that turns out wrong is corrected;
  - a refactoring: it keeps the behaviour, the entry points of screens and background jobs, the
    public functions of the ViewModels with their state and event types, and what the tests check;
    the build passes after every item and the lint at the end; what would wait for the human is an
    item, or is marked "not done", with its reason, except a decision of the requirements the change
    alters or one the standards ask to record (each noted where the standards put it) and work still
    to do (a task in the tracker and the plan); what a removed comment said that belongs in a commit
    message goes into the item; an item no rule asks for, or that made the code worse, is undone; a
    test removed or loosened is named; where an item's way breaks the rule it cites, the rule wins;
    notes on the standards go under their own heading; a sitting stops before an item too large for
    what is left of it;
  - a change of `changes.md`: only the requirements it alters, the code, its tests and what the
    standards ask to record.
- A run cut off is not resumed when its branches ran in parallel: read where each project stopped
  from its `TASK_TRACKER.md`, or its `REFACTORING.md` in a refactoring, and start a new run of only
  the unfinished parts (`skipPlan`, `skipReview`, `firstSitting` in the workflows).

**The measures** (`workflows/measure.js`, `workflows/loss.js`, scripts in `tools/`):
- behaviour: testers write the hidden scenarios as tests through the screens; rerun them yourself
  (`run-extra.sh`); when code below the screens changes later, adapt the tests only in how they
  build objects and fakes, and prove with `adapted_checks.py` that no check changed;
- where the rules are: the rule locator puts each rule of `rules.md` at a file, line and layer and
  lists its copies; `check_locator.py` checks every quote;
- lint and size: `lint-project.sh` (comments, CRAP), `count_code.py`;
- nothing lost: every comment a refactoring removed is traced (`removed_comments.py`,
  `loss_parts.py`, `workflows/loss.js`, `loss_report.py`; above about 300, a sample);
  `trace_summary.py` counts where each meaning is now; both arms get the same comments and the same
  prompt;
- maintenance: a fresh agent makes each change of `changes.md` on A and on B; `change_report.py`
  counts files and layers touched and lists the failing scenarios; any but the changed rule's own is
  a regression;
- blind judges: two per pair, each version read first once, only `src/`; they are the same model as
  the authors, so they decide nothing alone, and what they say one version tells and the other does
  not is a list of things to check;
- isolation: `scan_transcripts.py` lists every agent that read hidden material, another project or a
  folder of the human.
