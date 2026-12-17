#!/usr/bin/env bash
#
# scripts-key.sh <folder of the standards> — one word for the scripts as they stand there: the
# self-test keeps its pass under it, and merge.sh looks for that pass.

cd "${1:?usage: scripts-key.sh <folder>}" || exit 1
find templates tools .claude update.sh -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum \
  | shasum | cut -d' ' -f1
