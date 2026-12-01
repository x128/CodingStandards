# Tripsplit

Shared expenses of people who travel together. Kotlin on the JVM.

## Standards
Follow `CodingStandards/standards/clean-code.md` Follow `CodingStandards/standards/kotlin.md` Follow
`CodingStandards/standards/architecture.md` Follow `CodingStandards/standards/testing.md` Follow
`CodingStandards/standards/requirements.md` Follow `CodingStandards/workflows/planning-guide.md`
Follow `CodingStandards/workflows/execution-guide.md`

## Project
- What to build: `PRODUCT.md`, everything the product owner said. The product owner cannot be asked.
  Where a standard tells you to ask the owner, take the answer from `PRODUCT.md`, or decide yourself
  and record the decision where the standards say: in the requirement it is about, or under "How the
  code is made" in `AGENTS.md`.
- Requirements: `requirements/` · How the code is made: `AGENTS.md` · Plan: `PLAN.md` · Tasks:
  `TASK_TRACKER.md`. The whole of `PRODUCT.md` is the first release: nothing in it is put off.
- Package: `app.tripsplit`
- Sources: `src/main/kotlin` · Tests: `src/test/kotlin`. The name of every test class ends in
  `Test`.
- Build and run all tests: `./build.sh`. A task is not done until it passes. The script uses tools
  that lie outside the project folder; that is as it should be.
- What the project can use: `docs/libraries.md`. Nothing else is available.
- Lint: `./lint.sh`. It fails on a comment in `src` other than the test markers `// Arrange`,
  `// Act`, `// Assert` or `// Given`, `// When`, `// Then` (clean-code.md, "Comments"; a kind that
  "Comments in the code" allows is listed as a grep pattern in `comment-allowed.txt`), and on a
  function whose CRAP score is above 8 (clean-code.md, "One Thing per Function"; an exception
  recorded under "How the code is made" is listed as `Class.function` in `crap-exceptions.txt`). A
  task is not done until `./build.sh` and `./lint.sh` pass.
- This is Kotlin on the JVM only. There is no Android, iOS, Compose, Koin, SQLDelight or Voyager.
  Where a standard names one of them, apply the rule with what this project has: constructors and
  plain Kotlin in place of Koin, `lib.ui.ViewModel` in place of an Android or Voyager ViewModel,
  `lib.store` in place of SQLDelight. A screen is its ViewModel with its state and its events.
- Review is delegated. When the exit criteria of a task are met and `./build.sh` passes, mark the
  task done in `TASK_TRACKER.md` and take the next one. Nobody commits: there is no git here, do not
  run git.
