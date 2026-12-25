#!/usr/bin/env bash
#
# .review/gates.sh — Layer 0: deterministic gates.
#
# THIS FILE BELONGS TO YOUR PROJECT, NOT TO THE SUBMODULE.
# Copied once from CodingStandards/templates/review/project/ into your repo's
# .review/, then edited freely — an update of the standards (update.sh) carries the
# template's changes in and keeps your lines.
#
# It and e2e.sh beside it are the only language-specific files in the pipeline: fill in
# the five slots at the bottom for your stack, and e2e.sh, and nothing else changes
# between projects.
#
# Usage:   .review/gates.sh [output-path]
# Writes:  JSON gate results (default .review/runs/latest/gates.json): each gate's
#          status, command, output, seconds and summary line
# Exit:    0 — all blocking gates passed
#          1 — a blocking gate failed
#
# What a gate's command finds in its environment:
#   REVIEW_BASE   the commit the change under review starts from: the merge base with
#                 the base branch on a pull request (LANDING=pr and merge), the merge
#                 base with <ref> for autotests.sh --base <ref>, HEAD otherwise. A
#                 gate that looks at the change alone — the formatting of the changed
#                 files, the comments added — measures it from there: on a pull request
#                 whose work is all committed, HEAD shows no change, and the gate would
#                 check nothing and pass.
#   GATE_SUMMARY  a file the command may write one line to — the tests run, the
#                 warnings — shown with the gate's result on the pull request.
#
# Requires: jq >= 1.6

set -uo pipefail

OUT="${1:-.review/runs/latest/gates.json}"
mkdir -p "$(dirname "$OUT")"

RESULTS_FILE="$(mktemp)"
trap 'rm -f "$RESULTS_FILE"' EXIT
export REVIEW_BASE="${REVIEW_BASE:-HEAD}"
BLOCKING_FAILURE=0
MAX_OUTPUT_CHARS=4000

# run_gate <slot> <blocking:yes|no> <command...>
run_gate() {
  local slot="$1" blocking="$2"
  shift 2
  local command="$*"
  local log_file status started seconds summary

  log_file="$(mktemp)"
  GATE_SUMMARY="$(mktemp)"
  export GATE_SUMMARY
  printf '── gate %-7s %s\n' "$slot" "$command" >&2

  started="$(date +%s)"
  if eval "$command" >"$log_file" 2>&1; then
    status="pass"
  else
    status="fail"
    if [ "$blocking" = "yes" ]; then
      BLOCKING_FAILURE=1
    fi
  fi

  seconds=$(($(date +%s) - started))
  summary="$(head -1 "$GATE_SUMMARY")"
  printf '   %s%s\n' "$status" "${summary:+ — $summary}" >&2

  jq -n \
    --arg slot "$slot" \
    --arg status "$status" \
    --arg command "$command" \
    --argjson blocking "$([ "$blocking" = "yes" ] && echo true || echo false)" \
    --rawfile output "$log_file" \
    --argjson maxChars "$MAX_OUTPUT_CHARS" \
    --argjson seconds "$seconds" \
    --arg summary "$summary" \
    '{
       key: $slot,
       value: {
         status: $status,
         blocking: $blocking,
         command: $command,
         output: (if ($output | length) > $maxChars
                  then ($output | .[(length - $maxChars):])
                  else $output end),
         seconds: $seconds,
         summary: (if $summary == "" then null else $summary end)
       }
     }' >>"$RESULTS_FILE"

  rm -f "$log_file" "$GATE_SUMMARY"
}

# ---------------------------------------------------------------------------
# The five slots. Replace the commands; keep the slot names.
# The commands of one stack are in CodingStandards/templates/review/lib/setup.md, step 3.
# ---------------------------------------------------------------------------

# 1. build — does it compile / typecheck?
run_gate build yes "echo 'TODO: build command' && false"

# 2. test — do the tests pass?
run_gate test yes "echo 'TODO: test command' && false"

# 3. format — is it formatted canonically?
run_gate format yes "echo 'TODO: format check command' && false"

# 4. lint — any known-bad patterns?
run_gate lint yes "echo 'TODO: lint command' && false"

# 5. arch — do the architecture rules hold? Write these as ordinary unit tests
#    if the stack has no dedicated tool. See architecture.md.
run_gate arch yes "echo 'TODO: architecture rule tests' && false"

# In a batch copy, REVIEW_OUTPUTS points to disposable storage. Keep evidence elsewhere.
# Redirect generated files before running tools. Leave existing files and links alone.
#   : "${REVIEW_OUTPUTS:?use normal project paths outside a batch}"
#   out="$(mktemp -d "$REVIEW_OUTPUTS/build.XXXXXXXX")" || exit 1
#   cmake -S . -B "$out/build" && cmake --build "$out/build"
#   ./gradlew --project-cache-dir "$out/.gradle" test
# In each Gradle project's build.gradle.kts, also redirect build output by project:
#   System.getenv("REVIEW_OUTPUTS")?.let { layout.buildDirectory.set(file("$it/gradle/${project.path}")) }
# For Node, stage the inputs your script needs, including sources and test fixtures:
#   mkdir "$out/js" && cp package.json package-lock.json test.js "$out/js/"
#   (cd "$out/js" && npm ci && node test.js)
# A project without REVIEW_OUTPUTS keeps its usual paths.
#
# Examples (delete the stubs above and uncomment what fits):
#
# Kotlin / KMP (modules composeApp and androidApp, kmp.md)
#   run_gate build yes  "./gradlew :composeApp:compileKotlinMetadata "\
# ":composeApp:linkDebugFrameworkIosSimulatorArm64 :androidApp:assembleDebug"
#   run_gate test  yes  "./gradlew :composeApp:allTests :androidApp:testDebugUnitTest"
#   run_gate format yes "./gradlew ktlintCheck"
#   run_gate lint  yes  "./gradlew detekt && "\
# "! grep -rnE --include='*.kt' --exclude-dir=build '(^|[[:space:]])(//|/[*])' . "\
# "| grep -viE '// (arrange|act|assert|given|when|then)\$'"
#     (the grep fails the gate on any comment but the test markers, clean-code.md "Comments";
#      add "| grep -v '<pattern>'" for a license header the license requires and for each kind of
#      comment that the project allows; where it allows comments, drop the grep)
#   run_gate arch  yes  "./gradlew :architecture:test"
#
# Swift
#   run_gate build yes  "swift build"
#   run_gate test  yes  "swift test"
#   run_gate format yes "swift-format lint --recursive Sources"
#   run_gate lint  yes  "swiftlint --strict && "\
# "! grep -rnE --include='*.swift' --exclude-dir=.build '(^|[[:space:]])(//|/[*])' . "\
# "| grep -v 'swiftlint:' | grep -viE '// (arrange|act|assert|given|when|then)\$'"
#   run_gate arch  yes  "swift test --filter ArchitectureTests"
#
# TypeScript
#   run_gate build yes  "npx tsc --noEmit"
#   run_gate test  yes  "npx vitest run"
#   run_gate format yes "npx prettier --check ."
#   run_gate lint  yes  "npx eslint ."
#   run_gate arch  yes  "npx depcruise --validate src"
#
# Rust
#   run_gate build yes  "cargo check --all-targets"
#   run_gate test  yes  "cargo test"
#   run_gate format yes "cargo fmt --check"
#   run_gate lint  yes  "cargo clippy --all-targets -- -D warnings"
#   run_gate arch  yes  "cargo test --test architecture"
#
# Go
#   run_gate build yes  "go build ./..."
#   run_gate test  yes  "go test ./..."
#   run_gate format yes "test -z \"\$(gofmt -l .)\""
#   run_gate lint  yes  "golangci-lint run"
#   run_gate arch  yes  "go-arch-lint check"
#
# Python
#   run_gate build yes  "mypy src"
#   run_gate test  yes  "pytest -q"
#   run_gate format yes "ruff format --check ."
#   run_gate lint  yes  "ruff check ."
#   run_gate arch  yes  "lint-imports"

# ---------------------------------------------------------------------------

jq -s 'from_entries' "$RESULTS_FILE" >"$OUT"
cat "$OUT"

exit "$BLOCKING_FAILURE"
