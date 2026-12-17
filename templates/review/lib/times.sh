#!/usr/bin/env bash
#
# times.sh — where the time of a task went: for each stage of the loop how often it ran, how
# often it was red or gave no result, how long it took, and how much of that it waited for a
# device. The description of a pull request shows the same table (pr-post.sh body). It reads
# .review/runs of this copy of the project only, and writes nothing.
#
# Usage, from the project root:
#   times.sh <task-id>    # one task
#   times.sh              # every task together, runs with no task included
#
# autotests.sh, review.sh and land.sh record each stage as it ends, in stages.jsonl of its run
# (common.sh, stage_took). A /qa takes from `started` to `time` of its qa.json. A task id used again
# after a landing is summed up as one task.

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$LIB_DIR/common.sh"
names_next_step

[ $# -le 1 ] && [ "${1:-}" != --help ] && [ "${1:-}" != -h ] || {
  echo "usage: times.sh [<task-id>]" >&2
  exit 1
}
[ -d .review/runs ] || { echo "no .review/runs here: run it from the project root" >&2; exit 1; }
TIMES="$(stage_times "${1:-}")" || { echo "the times could not be read" >&2; exit 1; }
# A dash of one byte: an awk that counts bytes lines the columns up all the same.
times_table "$TIMES" | sed 's/^| //; s/ |$//; s/—/-/g' | grep -v '^|---' \
  | awk -F' [|] ' '
      { rows[NR] = $0 }
      NF > 1 { for (i = 1; i <= NF; i++) if (length($i) > width[i]) width[i] = length($i) }
      END { for (n = 1; n <= NR; n++) {
              count = split(rows[n], cells, / [|] /); line = ""
              for (i = 1; i <= count; i++)
                line = line (i == count ? cells[i] : sprintf("%-" (width[i] + 2) "s", cells[i]))
              print line } }'

# What the tests of the area alone saved, and what they let through, for each set of the
# settings that decide it (e2e_extent, area_noted): a whole set's usual time, for each run that
# it did not take, less what that run took; and the tests a whole set found red outside the
# area named. A test that fails at times by itself (flaky.jsonl) is no miss.
[ $# -eq 0 ] && [ -s "$(shared_records)/area.jsonl" ] || exit 0
FLAKY="$(jq -sc '[.[].test]' .review/decisions/flaky.jsonl 2>/dev/null)"
jq -rs --argjson flaky "${FLAKY:-[]}" '
  def minutes: . / 60 | round;
  def usual: sort | if . == [] then null else .[(length / 2 | floor)] end;
  ([.[] | select(.extent == "whole" and .status == "pass") | .seconds] | usual) as $whole
  | "", "End-to-end tests by the area:",
    (group_by([.after, .estimate, .second])[]
     | [.[] | select(.extent == "area")] as $area
     | ([.[].missed[]] - $flaky | unique) as $missed
     | "  WHOLE_SET_AFTER=\(.[0].after) AREA_ESTIMATE=\(.[0].estimate) AREA_SECOND=\(.[0].second): "
       + "\([.[].task] | unique | length) task(s), \(map(.seconds) | add | minutes) min",
       "    area alone: \($area | length) run(s), \([$area[].seconds] | add // 0 | minutes) min"
       + (if $whole == null or $area == [] then ""
          else ", saved about "
               + "\(($whole * ($area | length) - ([$area[].seconds] | add)) | minutes) min"
          end)
       + "; whole set: \(length - ($area | length)) run(s)",
       "    found by a whole set outside the area: "
       + (if $missed == [] then "nothing" else $missed | join(", ") end))' \
  "$(shared_records)/area.jsonl"
