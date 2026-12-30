Setting the task loop up. Do these steps in order, and only those whose result is missing. Every
command runs from the project's root. Never copy `review/lib/`, and never write inside
`CodingStandards/`.

1. **Who writes to git**: the line `- Who writes to git: …` of `AGENTS.md`, "How the code is made".
   What the user already said is the answer. With none it is the full cycle, and it is not asked;
   where the base branch already holds `.review/land.conf`, its `LANDING` is the answer instead.
   Write the line, in a new `AGENTS.md` where there is none. Requirements, a plan and a tracker are
   not needed: the report offers `/new-project` for them. If comments are forbidden, use
   `/self-document` to express their meaning in names before removing them.
2. **The project's copies**, each file that is not there yet (below the full cycle the submodule is
   the user's to add):

   ```bash
   CodingStandards/templates/review/lib/setup-check.sh --link-skills
   mkdir -p .review .claude/agents
   cp -rn CodingStandards/templates/review/project/. .review/
   cp -n CodingStandards/templates/agents/*.md .claude/agents/
   cp -n CodingStandards/templates/agents/agents.conf .claude/
   for f in decisions/findings decisions/tasks decisions/escalations eval/golden; do
     touch ".review/$f.jsonl"
   done
   chmod +x .review/gates.sh .review/e2e.sh
   for line in .review/runs/ .review/current-task.json; do
     grep -qxF "$line" .gitignore 2>/dev/null || echo "$line" >> .gitignore
   done
   ```
3. **The checks**, `.review/gates.sh`: one command each for `build`, `test`, `format`, `lint` and
   `arch` (the architecture rules written as tests), from the build files and the Tech Stack of
   `AGENTS.md`. For Kotlin Multiplatform: `./gradlew :composeApp:compileKotlinMetadata
   :composeApp:linkDebugFrameworkIosSimulatorArm64 :androidApp:assembleDebug`,
   `./gradlew :composeApp:allTests :androidApp:testDebugUnitTest`, ktlintCheck, detekt, Konsist
   tests. A check never rewrites the tree, and one with nothing to run is no check. Run the file
   until each check works or is reported as unfilled, with the reason. In an empty project build the
   smallest runnable example and its test as the first task, then fill and run the checks before
   landing it. Ask before adding a dependency.
4. **The end-to-end tests**, `.review/e2e.sh`, the same way, from the examples in it. An app with no
   such test yet still gets the command, and its first task writes the first test. After
   implementing the iOS harness, test it with stub device and build tools in a disposable copy. Run
   it directly for `ios` with an empty report directory and each of two simulated IDs in
   `E2E_IOS_UDID`. Check the build targets only that ID and a missing ID exits 75 without selecting
   the other. If any installed iPhone is compatible, add a line `# E2E_IOS_UDID: any-iphone` to the
   verified harness. The default `auto` reserves a separate simulator of an available type. For a
   specific target set `E2E_IOS_TARGETED=yes` in `.review/land.conf` with compatible `E2E_IOS_MODEL`
   and `E2E_IOS_RUNTIME` identifiers from `xcrun simctl list -j`. Keep exclusive use until the
   harness passes both checks.
5. **`.review/land.conf`**: `LANDING` from the answer — the user commits `off`, the agent commits
   and publishes nothing `on`, up to the pushed branch `push`, up to the pull request `pr`, the full
   cycle `merge`, and there also `WITH_RECORDS=yes`. `ADVANCE`, asked: stop after each task, or go
   on without stops (`auto`, `ADVANCE_CATEGORIES=all`). `RISK_PATHS`; `E2E_PATHS`, every path the
   app is built from; `CHECKS_WAIT`, a little over what the project's checks take. The full cycle
   needs the repository on GitHub with its base branch, and `gh` logged in: where one is missing the
   level stays `merge`, the setup ends here, and the report says first what is missing.
6. **Claude permissions** (skip for Codex). For the full cycle run
   `python3 CodingStandards/templates/review/lib/permissions.py --install` in each clone. After the
   full cycle is committed, `CodingStandards/update.sh` installs them too. Commit the settings and
   `.review/command-guard.py`. Restart Claude after setup. Resolve any remaining local conflicts
   without removing unrelated protections. Below the full cycle use the permissions from
   `templates/review/project/settings.example.json` in `.claude/settings.json`.
7. **The first commit.** At the full cycle it is yours: the setup's files on a branch, a pull
   request, the checks green, a squash merge, the checkout moved to the updated base branch. Then
   protect that branch on the host — changes only through a pull request, the loop's statuses
   required, squash only; a free plan of GitHub has no protection for a private repository, and the
   report says so. Below the full cycle the commit is the user's.
8. **Run `setup-check.sh` again**, until it names nothing, or only what step 3 or 4 reported as
   unfilled or the user's commit.
9. **Report**: first what the user has to do, then each check and the end-to-end tests with their
   commands or why one is unfilled, the risk paths, the paths that run the end-to-end tests. A
   setting is told by what it does: "the agent merges a finished task once its checks pass", not
   `LANDING=merge`.
