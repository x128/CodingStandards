#!/usr/bin/env bash
#
# acts.sh — whether what the standards promise the owner acts in the owner's projects once they
# update. Each project beside this repository that runs the loop is copied, the copy is updated
# as its owner does it, and every promise below is tried there. It must act at once, or the
# update must name the task that makes it act, and it must act after that task. A promise that
# does neither is silent, and release.sh releases nothing then.
#
# A promise is the owner's sentence and a function that tries it with the settings the project
# has. A release that changes what the loop's scripts do adds the one it brings.
#
# Usage: tools/acts.sh [<revision of the standards>]     default: HEAD
# Reads the projects, writes only into its own temporary folder; runs no build and no test
# of theirs.
# Exit:  0 — every promise acts or is named; 1 — one is silent, or there is nothing to show it on

set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
main="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)" || exit 1
inputs=""
if [ "${1:-}" = --inputs ]; then
  inputs=only
  shift
elif [ "${1:-}" = --record-inputs ]; then
  inputs="$2"
  shift 2
  : >"$inputs" || exit 1
fi
revision="$(git rev-parse --verify "${1:-HEAD}^{commit}")" || exit 1
work="$(mktemp -d)" || exit 1
trap 'rm -rf "$work"' EXIT
export GIT_LFS_SKIP_SMUDGE=1 GIT_TERMINAL_PROMPT=0

PROMISES=(merges area notices first ends evaluations repeats delivery)
promise_repeats="a review limit prompts diagnosis and never decides for the owner"
do_repeats() { return 1; }
try_repeats() (
  LIB_DIR="$PWD/CodingStandards/templates/review/lib"
  . "$LIB_DIR/common.sh"
  runs="$(jq -nc '[0,1,2 | {epoch:0, run:tostring, work:tostring, reviewed:true,
    accepted:[(if . == 1 then 20,10 elif . == 2 then 15 else 10 end) as $line |
      {file:"a", line:$line, category:"bug", quote:($line|tostring)}]}]')"
  task_reading "$runs" '[]' 5 | jq -e '.stop == "finding" and .whose == "stuck"' &&
    task_reading "$(echo "$runs" | jq '.[-1].epoch = 1')" '[]' 5 |
      jq -e '.stop == null and .came_back[0].row == 3'
)
promise_delivery="full Claude delivery names and repairs missing permissions in the copy"
try_delivery() (
  [ -f .claude/settings.json ] && grep -q '^LANDING=merge' .review/land.conf || exit 0
  python3 CodingStandards/templates/review/lib/permissions.py
)
do_delivery() {
  grep -qF 'permissions.py --install' "$1" &&
    python3 CodingStandards/templates/review/lib/permissions.py --install
}

promise_evaluations="the installed evaluator supports Claude and Codex and checks disputed readings offline"
do_evaluations() { return 1; }
try_evaluations() (
  python3 -B CodingStandards/tools/evals/test_providers.py
)

promise_merges="an update goes through the loop up to its merge, with nothing to do by hand"
do_merges() { return 1; }
# The commit of the update, as a pull request of its own: publish.sh finds nothing in it outside
# the scope that update.sh names.
try_merges() (
  LIB_DIR="$PWD/CodingStandards/templates/review/lib"
  . "$LIB_DIR/common.sh"
  echo '{"scope": ["CodingStandards", ".claude/*", ".agents/*"]}' >"$work/update.json"
  outside="$(pull_request_outside_scope "$(cat "$work/before-update")" "$work/update.json")" \
    && [ -z "$outside" ] || { echo "   outside: $outside" >&2; exit 1; }
)

promise_area="a small change is tested on its area alone, with nothing to set"
# The tasks the update names for it, done in short where it did name them.
do_area() {
  ! grep -qF "run the tests that E2E_TESTS names" "$1" \
    || printf '\n: "${E2E_TESTS:-}"\n' >>.review/e2e.sh
  ! grep -qF "write into qa/test-cases.md" "$1" || { mkdir -p qa \
    && echo '- **TC-001 It opens.** Open the app: it opens. — e2e: `A.opens`' >>qa/test-cases.md; }
}
try_area() (
  . CodingStandards/templates/review/lib/common.sh
  git update-ref refs/e2e/whole/1-1 "$(git rev-parse 'HEAD^{tree}')"
  paths="$(read_conf .review/land.conf E2E_PATHS "")"
  file="$(git ls-files | inside_globs "${paths:-*}" | sed 's/^/	/' \
    | grep -vE "$NO_APP_CODE" | head -n 1 | cut -c2-)"
  [ -n "$file" ] && echo "// one line more" >>"$file" || exit 1
  extent="$(e2e_extent .review/land.conf "$(work_tree_id)")"
  git checkout -q -- "$file"
  [ "$(jq -r .extent <<<"$extent")" = area ]
)

promise_notices="a loop that stands still or repeats a question notices it and files why"
do_notices() { return 1; }
try_notices() (
  hook="$(sed -n '/^hooks:/,/^---/s/^ *command: //p' .claude/skills/next/SKILL.md | head -n 1)"
  jq -cn --arg at "$(($(date +%s) - 20000))" '{type: "assistant", timestamp: ($at | tonumber
    | todate), message: {content: "Run the sixth review?"}}' >"$work/session.jsonl"
  [ -n "$hook" ] && jq -n --arg record "$work/session.jsonl" '{transcript_path: $record}' \
    | CLAUDE_PROJECT_DIR="$PWD" bash -c "$hook" | grep -q "runs /reflect" \
    && [ -f .claude/skills/reflect/SKILL.md ] \
    && [ -x CodingStandards/templates/review/lib/standards-issue.sh ]
)

promise_first="work whose end-to-end tests are red goes back, and no model is paid to review it"
do_first() { return 1; }
# The project's own settings, its harness answering in place of the devices: a red end-to-end test
# after green checks starts no reviewer, and the same test green starts one. Without a pull
# request, which a copy cannot open.
try_first() (
  asked="$work/reviewer-asked" && rm -f "$asked"
  sed -i.was -e '/^LANDING=/d' -e '/^E2E_LOCK=/d' .review/land.conf && rm -f .review/land.conf.was
  printf '%s\n' LANDING=on E2E_LOCK=off >>.review/land.conf
  printf '#!/usr/bin/env bash\necho %s >"$1"\n' \
    "'{\"test\":{\"status\":\"pass\",\"blocking\":true,\"command\":\"true\",\"output\":\"\"}}'" \
    >.review/gates.sh
  harness() {
    cat >.review/e2e.sh <<HARNESS
#!/usr/bin/env bash
mkdir -p "\$2"
echo "<testsuite name='\$1'><testcase classname='A' name='opens'>$1</testcase></testsuite>" \\
  >"\$2/it.xml"
exit $2
HARNESS
  }
  mkdir -p qa && echo '- **TC-001 It opens.** Open the app: it opens. — e2e: `A.opens`' \
    >qa/test-cases.md
  harness "<failure message='red'/>" 1
  git add -A && git commit -q -m harness
  file="$(. CodingStandards/templates/review/lib/common.sh
    paths="$(read_conf .review/land.conf E2E_PATHS "")"
    git ls-files | inside_globs "${paths:-*}" | sed 's/^/	/' | grep -vE "$NO_APP_CODE" | head -n 1 | cut -c2-)"
  [ -n "$file" ] && echo "// one line more" >>"$file" || exit 1
  lib=CodingStandards/templates/review/lib
  export REVIEWER_CMD="touch $asked; echo '{\"findings\":[]}' #"
  "$lib/autotests.sh" >"$work/first.log" 2>&1
  red=$?
  "$lib/review.sh" >>"$work/first.log" 2>&1 && exit 1
  [ "$red" = 7 ] && [ ! -e "$asked" ] || exit 1
  harness "" 0
  "$lib/autotests.sh" >>"$work/first.log" 2>&1 && "$lib/review.sh" >>"$work/first.log" 2>&1 \
    && [ -e "$asked" ]
)

promise_ends="what the loop started here is ended by its own script, never looked for by a name"
do_ends() { return 1; }
# A process recorded as started by this copy is ended by stop.sh, one that nobody recorded goes
# on, and the skill of the loop names the command.
try_ends() (
  lib=CodingStandards/templates/review/lib
  sleep 300 &
  recorded=$!
  sleep 300 &
  other=$!
  trap 'kill "$recorded" "$other" 2>/dev/null' EXIT
  "$lib/stop.sh" --started "$recorded" >"$work/ends.log" 2>&1 \
    && "$lib/stop.sh" >>"$work/ends.log" 2>&1 || exit 1
  wait "$recorded" 2>/dev/null
  ! kill -0 "$recorded" 2>/dev/null && kill -0 "$other" 2>/dev/null \
    && grep -q 'stop\.sh' .claude/skills/next/SKILL.md
)

if [ "$inputs" != only ]; then
  git clone -q --bare --shared "$main" "$work/standards.git" \
  && git -C "$work/standards.git" update-ref refs/heads/released "$revision" \
  && git -C "$work/standards.git" symbolic-ref HEAD refs/heads/released || exit 1
fi
at_once=0 after_task=0 silent=0 projects=0
for project in "$main"/../*/; do
  base="$(git -C "$project" for-each-ref --sort=-committerdate --count=1 \
    --format='%(objectname)' 'refs/heads/main' 'refs/heads/master' 'refs/remotes/*/main' \
    'refs/remotes/*/master' 2>/dev/null)"
  [ -n "$base" ] && git -C "$project" cat-file -e "$base:.review/e2e.sh" 2>/dev/null \
    && before="$(git -C "$project" rev-parse -q --verify "$base:CodingStandards")" || continue
  if [ "$inputs" = only ]; then
    printf '%s\0%s\0' "$project" "$base" || exit 1
    continue
  elif [ -n "$inputs" ]; then
    printf '%s\0%s\0' "$project" "$base" >>"$inputs" || exit 1
  fi
  copy="$work/copy"
  rm -rf "$copy" && git clone -q --shared --no-checkout "$project" "$copy" 2>/dev/null \
    && cd "$copy" && git checkout -q --detach "$base" && rm -rf CodingStandards \
    && git clone -q --shared "$work/standards.git" CodingStandards \
    && git -C CodingStandards checkout -q --detach "$before" || exit 1
  git config user.name acts && git config user.email acts@example.com
  projects=$((projects + 1))
  echo "── $(basename "$project")"
  # A revision with no update.sh is moved by hand first, as README.md says.
  [ -x CodingStandards/update.sh ] || git -C CodingStandards checkout -q --detach "$revision"
  CodingStandards/update.sh >"$work/said" 2>&1 \
    || { echo "   the update fails:"; tail -n 3 "$work/said"; silent=$((silent + 1)); continue; }
  git rev-parse HEAD >"$work/before-update"
  git add -A && git commit -q --allow-empty -m update
  for name in "${PROMISES[@]}"; do
    promise="promise_$name"
    if [ "$name" = area ] && grep -q '^# E2E_TESTS cannot: ' .review/e2e.sh; then
      echo "   the project says that it cannot: ${!promise}"
    elif "try_$name" 2>/dev/null; then
      at_once=$((at_once + 1)) && echo "   acts: ${!promise}"
    elif "do_$name" "$work/said" && git add -A && git commit -q --allow-empty -m task \
        && "try_$name" 2>/dev/null; then
      after_task=$((after_task + 1)) && echo "   acts after the task the update names: ${!promise}"
    else
      silent=$((silent + 1)) && echo "   SILENT — does not act, and nothing says so: ${!promise}"
    fi
  done
done
[ "$inputs" != only ] || exit 0
echo "Tried on copies of $projects project(s): $at_once promise(s) act at once, $after_task after"\
" the task the update names, $silent silent."
[ "$projects" -gt 0 ] && [ "$silent" -eq 0 ]
