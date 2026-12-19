#!/usr/bin/env bash
#
# promised.sh — whether a revision that would be released as a new minor or major version tries
# in the owner's projects what its scripts do anew: where the loop's scripts changed since the
# last release, tools/acts.sh changed too. release.sh asks it before it tags, and the merge of
# a change before it merges, so that the lack is seen while the change is still open.
#
# Usage: tools/promised.sh <tag of the last release> <revision> <VERSION of the revision>
# Exit: 0 — nothing is owed; 1 — a promise in tools/acts.sh is owed, and it says so

set -uo pipefail
[ $# -eq 3 ] || { echo "usage: tools/promised.sh <last tag> <revision> <version>" >&2; exit 1; }
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
before="$1" tag="v$3"
[ "${tag%.*}" = "${before%.*}" ] && exit 0
git diff --quiet "$before" "$2" -- update.sh templates/review/lib \
  ':(exclude)templates/review/lib/selftest.sh' && exit 0
git diff --quiet "$before" "$2" -- tools/acts.sh || exit 0
echo "the loop's scripts do something new since $before, and tools/acts.sh does not try it" >&2
exit 1
