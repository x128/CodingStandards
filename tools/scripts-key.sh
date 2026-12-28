#!/usr/bin/env bash
#
# scripts-key.sh <folder of the standards> — one word for the scripts as they stand there: the
# self-test keeps its pass under it, and merge.sh looks for that pass.

# During the transition the base branch must recognize both generations.
set -o pipefail
if [ -f "$1/templates/review/selftest-inputs.json" ]; then
    exec python3 -B "$(dirname "$0")/selftest_context.py" --inputs "${1:?usage: scripts-key.sh <folder>}"
fi
cd "${1:?usage: scripts-key.sh <folder>}" || exit 1
find templates tools .claude update.sh -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum \
  | shasum | cut -d' ' -f1
