#!/bin/bash -p
#
# scripts-key.sh <folder of the standards> — one word for the scripts as they stand there: the
# self-test keeps its pass under it, and merge.sh looks for that pass.

unset BASH_ENV ENV
exec python3 -B "$(dirname "$0")/selftest_context.py" --inputs "${1:?usage: scripts-key.sh <folder>}"
