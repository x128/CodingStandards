#!/usr/bin/env bash
# batch.sh regression: one full run on the merged base, shared by its worktrees.
# batch.sh red|green <review-dir> <finding-id> <failure-text> [--also path]... <test-command> [arguments...]: reproduce and
# retest the accepted findings with the same focused test, before landing the fix.
set -euo pipefail
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
. "$LIB_DIR/common.sh"
names_next_step

# Earlier reviews can change while later members are checked. Refresh only
# live GitHub decisions here, never the build or the local review.
refresh_member() {
  local repo=$1 pr=$2 sha=$3 wanted=$4 checks
  gh pr view "$pr" --repo "$repo" --json headRefOid,reviewDecision,isDraft,state |
    jq -e --arg sha "$sha" '.headRefOid == $sha and .state == "OPEN"
      and .isDraft == false and .reviewDecision != "CHANGES_REQUESTED"' >/dev/null || return 1
  gh_repo_api_list "$repo" "pulls/$pr/reviews" |
    jq -e '[.[] | select(.state=="APPROVED" or .state=="CHANGES_REQUESTED" or .state=="DISMISSED")]
      | group_by(.user.login // "") | all(last.state != "CHANGES_REQUESTED")' >/dev/null || return 1
  checks=$(gh pr checks "$pr" --repo "$repo" --json name,bucket) || return 1
  jq -e --argjson wanted "$wanted" '
    . as $seen | ($wanted | type=="array" and length>0)
    and all($wanted[]; . as $name | [$seen[] | select(.name==$name)] | last.bucket=="pass")
    and all(.[]; (.name | startswith("loop/")) or .bucket=="pass" or .bucket=="skipping")
    and (($wanted | index("loop/repair")) == null or all(.[]; .bucket!="fail" and .bucket!="cancel"))
  ' <<<"$checks" >/dev/null
}

case "${1:-}" in
  merge-stack)
    # The asynchronous endpoint merges the open stack through its requested head.
    # Check every member to be delivered against the complete group before submitting.
    checked=$("$LIB_DIR/batch.sh" check-stack "${@:2}")
    repository=$(jq -er '.repository | strings | select(length>0)' <<<"$checked")
    head=$(jq -er '.heads[-1] | strings | select(test("^[a-f0-9]{40}([a-f0-9]{24})?$"))' <<<"$checked")
    top=$(jq -er '.numbers[-1] | numbers | select(.>0 and floor==.)' <<<"$checked")
    path="pulls/$top/merge-async"
    response=$(gh_repo_api "$repository" "$path" --method PUT -f sha="$head" -f merge_action=default) || {
      echo "Submission unconfirmed. Inspect stack $2 before retrying." >&2; exit 75
    }
    for delay in 1 2 4 8; do
      [ "$(jq -er .status <<<"$response")" = pending ] || break
      uuid=$(jq -er '.details.uuid | strings | select(test("^[0-9a-fA-F-]+$"))' <<<"$response")
      echo "Stack $2 pending: $repository/$path/$uuid" >&2
      sleep "$delay"
      response=$(gh_repo_api "$repository" "$path/$uuid") || exit 75
    done
    case "$(jq -er .status <<<"$response")" in
      merged)
        incomplete=0
        for number in $(jq -er '.numbers[]' <<<"$checked"); do
          gh_repo_api "$repository" "pulls/$number" |
            jq -e --argjson proof "$checked" --argjson number "$number" '
              .merged == true and .number == $number and
              .head.sha == $proof.heads[($proof.numbers | index($number))]' >/dev/null || {
                echo "Merge reported. Verify PR #$number before recording delivery." >&2
                incomplete=1; continue
              }
          item=$(jq -ce --argjson n "$number" '.delivery[.numbers | index($n)]' <<<"$checked")
          # Save each confirmed PR independently, including when a sibling needs reconciliation.
          (
            cd "$(jq -er .folder <<<"$item")" || exit 1
            owe_after_merge "$(jq -er .task <<<"$item")" "$(jq -er .url <<<"$item")" \
              "$number" "$(jq -er .base <<<"$item")" "$(jq -c .items <<<"$item")"
          ) || { echo "PR #$number merged. Recover deferred checks with publish.sh." >&2; incomplete=1; }
        done
        [ "$incomplete" = 0 ] || exit 75
        if [ "${3:-}" = --through ]; then
          echo "Stack $2 merged through PR #$top. Refresh the remaining stack before delivery."
        else
          echo "Stack $2 merged. Reconcile each PR and run the outstanding post-merge checks."
        fi ;;
      pending|enqueued)
        echo "Stack $2 is pending or queued. Check the PRs before recording delivery." >&2; exit 75 ;;
      failed) jq -r '.details.message // "Stack merge failed"' <<<"$response" >&2; exit 1 ;;
      *) echo "Unknown merge result. Verify the stack before retrying." >&2; exit 75 ;;
    esac
    exit 0 ;;
  check-stack)
    number=${2:-}
    through=null
    if [[ ${3:-} == --through && ${4:-} =~ ^[1-9][0-9]*$ && $# -ge 6 ]]; then
      through=$4
      prefix=$5
      shift 5
    elif [[ $# -ge 4 && $3 != --through ]]; then
      shift 2
    else
      echo "Use batch.sh check-stack <number> [--through <last-PR> <tested-copy>] <member-worktree> ..." >&2
      exit 1
    fi
    [[ $number =~ ^[1-9][0-9]*$ ]] || exit 1
    group=$(pwd -P)
    complete=""
    delivery='[]'
    index=0
    for folder in "$@"; do
      member=$(cd "$folder" && pwd -P)
      proof=$(cd "$member" && "$LIB_DIR/publish.sh" --check --stack-proof \
        --task-file .review/current-task.json 3>&1 1>&2)
      identity=$(jq -ces --arg group "$group" --arg stack "$number" --argjson count "$#" \
        --argjson position "$index" --argjson through "$through" '
          select(length == 1) | .[0] | select(.group == $group and .stack == $stack
            and .index == $position and (.heads | length) == (.numbers | length)
            and (if $through == null then (.heads | length) == $count
                 else .numbers[$count - 1] == $through end))
          | del(.task,.index,.start,.target,.delivery)' <<<"$proof")
      if [ -n "$complete" ] && [ "$complete" != "$identity" ]; then
        echo "The shared result changed between PR checks." >&2; exit 1
      fi
      delivery=$(jq -ce --argjson previous "$delivery" --arg folder "$member" '
        .delivery | select((.task|length)>0 and (.url|length)>0 and (.base|length)>0
                            and (.items|type)=="array")
        | $previous + [. + {folder:$folder}]' <<<"$proof")
      complete=$identity
      index=$((index+1))
    done
    if [ "$through" != null ]; then
      head=$(jq -er --argjson n "$#" '.heads[$n-1]' <<<"$complete")
      tree=$(git rev-parse --verify "$head^{tree}")
      tested=$(jq -er '.run' <<<"$complete")
      "$LIB_DIR/batch.sh" check-prefix "$prefix" "$group" "$#" "$tree" "$tested" >&2
    fi
    repo=$(jq -er .repository <<<"$complete")
    for ((i=0; i<$#; i++)); do
      pr=$(jq -er --argjson i "$i" '.numbers[$i]' <<<"$complete")
      sha=$(jq -er --argjson i "$i" '.heads[$i]' <<<"$complete")
      wanted=$(jq -ce --argjson i "$i" '.[$i].wanted' <<<"$delivery")
      refresh_member "$repo" "$pr" "$sha" "$wanted" || {
        echo "Refresh reviews and checks for PR #$pr before merging the stack." >&2
        exit 75
      }
    done
    # Re-read the complete stack after the last PR check. A stale local receipt is insufficient.
    live=$("$LIB_DIR/batch.sh" verify-stack "$number" --member "$1")
    jq -ce --argjson delivery "$delivery" --argjson expected "$complete" --argjson count "$#" '
      .shared_build | del(.task,.index,.start,.target) | select(. == $expected)
      | .delivery=$delivery | .heads = .heads[:$count] | .numbers = .numbers[:$count]' <<<"$live"
    exit 0 ;;
  check-prefix)
    # A later fix may hide a failure in an earlier PR. Accept an existing direct
    # run on the shorter tree, never the receipt inherited from the whole stack.
    group_task=$3/.review/current-task.json
    from=$(jq -er .base "$group_task")
    cd "$2"
    task=$(abspath .review/current-task.json)
    jq -e --slurpfile group "$group_task" --argjson n "$4" '
      $group[0] as $g | ($n < ($g.members | length)) and
      (if $n == 1 then . == $g.members[0].task
       else .base == $g.base and .members == $g.members[:$n] end)' "$task" >/dev/null ||
      { echo "Check the selected tasks together from the same base." >&2; exit 1; }
    id=$(jq -er .id "$task")
    run=$(autotests_run_of "$id") || run=""
    if [ -z "$run" ] || ! jq -e --slurpfile full "$6" '
        .status == "pass" and .shared_build == null and ($full|length) == 1
        and ($full[0].status == "pass") and (.harness | type == "string" and length > 0)
        and .harness == $full[0].harness and (.platforms|type == "array")
        and ($full[0].platforms | type == "array" and length > 0)
        and (($full[0].platforms - .platforms) | length == 0)' \
        "$(run_e2e_record "$run")" >/dev/null; then
      echo "Run autotests.sh on the selected tasks in $PWD before merging." >&2; exit 1
    fi
    lack=$(autotests_lack "$run" "$task" "$from")
    [ -z "$lack" ] || { echo "Cannot deliver $id: $lack" >&2; exit 1; }
    actual=$(git rev-parse --verify 'HEAD^{tree}')
    changed=$(git status --porcelain)
    [[ $actual == "$5" && -z $changed ]] ||
      { echo "The tested copy must match the selected PRs exactly." >&2; exit 1; }
    exit 0 ;;
  verify-stack)
    if [[ $# == 4 && $2 == local && $3 == --member && -d $4 ]]; then
      [ "$(landing_level .review/land.conf)" = push ] || exit 1
      repository=$(git rev-parse --path-format=absolute --git-common-dir)
      identity=$(python3 -B "$LIB_DIR/shared_build.py" local-member "$4")
    else
      [[ ( $# == 2 || ( $# == 4 && $3 == --member && -d $4 ) ) && ${2:-} =~ ^[1-9][0-9]*$ ]] || {
        echo "Use batch.sh verify-stack <stack-number> [--member <worktree>]" >&2; exit 1
      }
      remote=$(resolve_remote .review/land.conf)
      base=$(resolve_base_branch .review/land.conf "$remote")
      repository=$(remote_repository "$remote")
      identity=$(gh_repo_api "$repository" "stacks/$2" |
        python3 -B "$LIB_DIR/shared_build.py" verify-stack "$2" "$base" "$remote" "${@:4}")
    fi
    task=$(abspath .review/current-task.json)
    group=$(jq -er '.id' "$task")
    from=$(jq -er '.base' "$task")
    run=$(autotests_run_of "$group") || run=""
    lack=$(autotests_lack "$run" "$task" "$from")
    if [ -n "$lack" ]; then
      echo "Cannot share tests for $group: $lack. Run autotests.sh on the group." >&2
      exit 1
    fi
    if [ "$#" = 4 ]; then
      record=$(run_e2e_record "$run")
      # A sibling can make a previously unmatched E2E_PATHS pattern valid.
      # Decide coverage again in the requesting worktree, before sharing.
      start=$(jq -er .start <<<"$identity")
      if (cd "$4" || exit 2
          change_reaches_app .review/land.conf "$start"); then
        jq -e --argjson member "$identity" \
          'any(.extent.required[]; .id == $member.task)' "$record" >/dev/null || {
            echo "Missing device coverage for this task in the shared run." >&2
            exit 1
          }
      elif [ "$?" != 1 ]; then
        exit 1
      fi
      jq -ce --argjson member "$identity" --arg repository "$repository" \
        --arg run "$record" --arg proof "$(git hash-object "$record")" '
        select(.status=="pass" and .shared_build==null and (.extent.required | type=="array"))
        | {status:"shared",task:$member.task,platforms,harness,marks,
           shared_build:($member + {repository:$repository,run:$run,proof:$proof})}' "$record"
    else
      echo "$identity"
      echo "Shared checks passed in $run for the complete stack. Keep each PR's review and gates."
    fi
    exit 0 ;;
  combine|route|without) exec python3 -B "$LIB_DIR/shared_build.py" "$@" ;;
esac

# batch.sh decide <joint-report.json> routes work only. Every PR keeps its own checks.
if [ "${1:-}" = decide ]; then
  if [ "${2:-}" = --help ]; then
    cat <<'GUIDE'
For joint checks run `batch.sh decide <joint-report.json>`. Keep every observed failure.
Supply `tasks` by ID with head, tested commit, checked flag, dependencies (`depends`) and PR
links (`links`, task IDs). Supply `failures` with task, head, test, critical, reason, fix and
followup. For unknown ownership list possible tasks in `candidates`. Supply `followups` by ID
with open flag and acceptance test IDs. Use the result to route work to individual PRs.
For a partial rerun list only tests actually checked again in each task’s `rechecked` array.
Use full commit IDs. The decision follows each task across worktrees. After a repair or changed
evidence rerun the decision for affected tasks. For each shared failure record the test ID as
`- Acceptance: <test>` in the open follow-up. Publication checks it and the PR reference.
Review still requires current evidence for that task. Record the
agreed severity and reason. Return only the task with a critical failure for repair. For a
confirmed noncritical failure with a known fix, open a small follow-up before merging. Include
the failing test in its acceptance criteria and link the issue from the PR. Related fixes may
share one issue. Use the tracker task ID or #number for a GitHub issue in this repository.
Verify the open issue and links again at merge. Never report a failure as green.
Keep missing checks, stale evidence, unresolved decisions or dependencies pending only where
affected. Recheck affected work after removing a task. Merge independent verified work promptly.
For a completed end-to-end run in a PR project with a file tracker, record each transferred
failure in the run's `e2e-transfers.json` array. Use the run's `task`, `fingerprint`, `platform`
and failed `test`, the confirmed `"critical": false`, its `reason`, known `fix` and open task ID
in `followup`. Record `- Acceptance: <platform> <test>` there. The PR lists those transfers.
GUIDE
    exit 0
  fi
  exec python3 "$LIB_DIR/batch_decisions.py" decide \
    "$(git rev-parse --git-common-dir)/joint-results" "${2:?provide the joint report}"
fi

config=.review/land.conf
head=$(git rev-parse HEAD)
die() { halt 1 "$1" loop "$2"; }

case "${1:-}" in
  copy|tidy) exec python3 -B "$LIB_DIR/copies.py" "$(device_lock_dir "$config")" "$@" ;;
esac
if [ "${1:-}" = regression ]; then
  run=".review/runs/batch-$head"
  shared="$(git rev-parse --git-common-dir)/batch-$head"
  if [ "$#" = 1 ]; then
    # Hold the lock across exec. Closing the process also releases it after interruption.
    python3 -c 'import fcntl, os, sys
lock = open(sys.argv[1], "a")
fcntl.flock(lock, fcntl.LOCK_EX)
os.set_inheritable(lock.fileno(), True)
os.execv(sys.argv[2], sys.argv[2:])' "$shared.lock" "$LIB_DIR/batch.sh" regression "$head"
    exit 0
  fi
  remote=$(resolve_remote "$config")
  base=$(resolve_base_branch "$config" "$remote")
  git fetch -q "$remote" "refs/heads/$base"
  [ "$head" = "$2" ] && [ "$head" = "$(git rev-parse FETCH_HEAD)" ] &&
    [ -z "$(git status --porcelain)" ] ||
    die "Regression needs a clean copy of the merged base" "use a clean worktree at $remote/$base"
  mkdir -p "$run"
  if [ -s "$shared" ]; then
    previous=$(cat "$shared")
    if [ -s "$previous/e2e.json" ] && jq -e --arg head "$head" \
         --slurpfile result "$previous/e2e.json" '.head == $head and .status == $result[0].status
           and (.status == "pass" or .status == "red") and $result[0].chosen != true' \
         "$previous/regression.json" >/dev/null 2>&1; then
      echo "Regression already ran on $head. Resume QA from $previous"
      jq -e '.status == "pass"' "$previous/regression.json" >/dev/null ||
        halt 2 "Regression failed on $head" loop "file each failure as new work and resume batch QA"
      exit 0
    fi
  fi
  code=0
  E2E_AGAIN=true "$LIB_DIR/e2e-gate.sh" run "$run" || {
    code=$?
    [ "$code" = 2 ] || exit "$code"
    echo "Record each regression as a new task before continuing."
  }
  jq -e --argjson code "$code" '
    .status == (if $code == 0 then "pass" else "red" end) and .chosen != true' "$run/e2e.json" >/dev/null
  [ "$head" = "$(git rev-parse HEAD)" ] && [ -z "$(git status --porcelain)" ] ||
    die "Work changed during regression" "check the changed base"
  jq --arg head "$head" '{head:$head,status}' "$run/e2e.json" >"$run/regression.json"
  echo "$PWD/$run" >"$shared.tmp"
  mv "$shared.tmp" "$shared"
  echo "Regression on $head: $run/e2e.json. Run /qa --full once on this base."
  [ "$code" = 0 ] || halt 2 "Regression failed on $head" loop "file each failure as new work and run batch QA"
  exit 0
fi

[ "$#" -ge 5 ] || die "Expected phase, review, finding, failure text and test" "name the focused test"
phase=$1
run=$2
id=$3
expected=$4
shift 4
findings=$(batch_findings "$run")
[[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] && [ -n "$expected" ] &&
  jq -e --arg id "$id" 'any(.[]; .finding_id == $id)' <<<"$findings" >/dev/null ||
  die "No such finding or missing failure text" "use an accepted finding and its expected diagnostic"
mkdir -p "$run/repairs"
prefix="$run/repairs/$id"
before=""
meta=$run/meta.json
task=$(jq -er .task_file "$meta")
batch_review "$run" "$task" || die "Not a batch review" "check the task and its review"
[ "$(jq -r .head "$meta")" = "$head" ] || die "Review head moved" "check the additional changes"
tree=$(work_tree_id)
reviewed=$(jq -er .work_tree "$meta")
args=$(printf '%s\0' "$expected" "$@" | sha256_stdin)
red=$prefix-red.json
also='[]'
while [ "${1:-}" = --also ]; do
  [ "$#" -ge 3 ] && [ -n "$2" ] || die "Missing repair file or test" "name each extra path before the command"
  also=$(jq -c --arg path "$2" '. + [$path]' <<<"$also")
  shift 2
done
test_path() {
  case "$1" in
    tests/*|test/*|*/tests/*|*/test/*|*/src/*Test/*|*Tests/*|test_*.*|*/test_*.*|*_test.*|*.test.*|*.spec.*|*Test.kt|*Tests.swift) return 0 ;;
    *) return 1 ;;
  esac
}
case "$phase" in
  red)
    : >"$prefix-green.json"
    : >"$prefix-red.json"
    # Only the test can change before reproduction. The test stays fixed afterwards.
    task_files_between "$reviewed" "$tree" | while IFS= read -r -d '' path; do
      test_path "$path" || die "Changed before reproduction: $path" "run the test on the reviewed code"
    done
    ;;
  green)
    : >"$prefix-green.json"
    jq -e --arg args "$args" --arg head "$head" '.args == $args and .head == $head' "$red" >/dev/null ||
      die "No matching failure" "reproduce with the same command"
    before=$(jq -er .tree "$red")
    # Declare supporting files before reproduction. Publication checks task scope
    # and independently checks the entire repair diff against the findings.
    files=$(jq -sc --argjson findings "$findings" --arg head "$head" '
      [$findings[].finding.file, (.[] | select(.head==$head) | .also[]?)] | unique' "$run"/repairs/*-red.json)
    [ "$before" != "$tree" ] || die "No repair" "fix the reproduced defect"
    task_files_between "$before" "$tree" | while IFS= read -r -d '' path; do
      # A finding on a test is reproduced by a separate check of that test.
      if test_path "$path" && ! jq -e --arg path "$path" 'any(.[]; .finding.file==$path)' \
          <<<"$findings" >/dev/null; then
        git cat-file -e "$before:$path" 2>/dev/null || continue
        die "Test changed: $path" "reproduce with the final test"
      fi
      jq -e --arg path "$path" 'index($path) != null' <<<"$files" >/dev/null ||
        die "Undeclared repair file: $path" "name supporting files with --also before reproduction"
    done
    ;;
  *) die "Unknown phase" "use red before the fix and green after it" ;;
esac
status=0
"$@" >"$prefix-$phase.log" 2>&1 || status=$?
cat "$prefix-$phase.log"
[ "$tree" = "$(work_tree_id)" ] && [ "$head" = "$(git rev-parse HEAD)" ] ||
  die "The test changed the work" "isolate its output and retry"
if [ "$phase" = red ]; then
  [ "$status" -gt 0 ] && [ "$status" -lt 126 ] &&
    grep -Fq -- "$expected" "$prefix-red.log" || die "Defect not reproduced" "check the failing test"
else
  [ "$status" = 0 ] || die "Repair failed" "fix the failing test case"
fi
jq -n --arg head "$head" --arg args "$args" --arg tree "$tree" --arg fingerprint "$(tree_fingerprint)" \
  --argjson also "$also" --arg id "$id" --arg before "$before" --argjson status "$status" \
  '{id:$id,also:$also,before:$before,head:$head,args:$args,tree:$tree,fingerprint:$fingerprint,status:$status}' \
  >"$prefix-$phase.json.tmp"
mv "$prefix-$phase.json.tmp" "$prefix-$phase.json"
