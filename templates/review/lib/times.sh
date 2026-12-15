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
# review.sh and land.sh record each stage as it ends, in stages.jsonl of its run (common.sh,
# stage_took). A /qa takes from `started` to `time` of its qa.json. A task id used again after
# a landing is summed up as one task.

set -uo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$LIB_DIR/common.sh"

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
