#!/usr/bin/env bash
#
# number.sh case | task [count] prints one free identifier per line.
# Cases are UUIDs. Tasks reserve T-nnn across worktrees and known branches.
# Across machines tasks can still collide until a branch is published.
set -uo pipefail
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$LIB_DIR/common.sh"
names_next_step

count="${2-1}"
usage() { echo "usage: number.sh case | task [count]" >&2; exit 1; }
case "$#:${1:-}" in
  1:case|1:task) ;;
  2:case|2:task) [[ "$count" =~ ^[1-9][0-9]*$ ]] || usage ;;
  *) usage ;;
esac
TOP="$(git rev-parse --show-toplevel)" && cd "$TOP" || exit 1
if [ "$1" = case ]; then
  exec python3 -c 'import sys, uuid
for _ in range(int(sys.argv[1])):
    print("TC-u" + uuid.uuid4().hex)' "$count"
fi

if REMOTE="$(resolve_remote .review/land.conf)"; then
  git fetch -q "$REMOTE" "+refs/heads/*:refs/remotes/$REMOTE/*" 2>/dev/null || \
    echo "── $REMOTE could not be read: its branches are counted as last fetched" >&2
fi

# Read every branch through one Git process. A missing file produces a non-heading.
python3 - "$count" "$(numbers_file task)" <<'PY'
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


def headings(lines):
    for line in lines:
        match = re.match(rb"^### T-([0-9]+)", line)
        if match:
            yield int(match[1])


def taken(tracker, reservations):
    for item in git("worktree", "list", "--porcelain", "-z").split(b"\0"):
        if item.startswith(b"worktree "):
            path = Path(os.fsdecode(item[9:])) / tracker
            if path.is_file():
                with path.open("rb") as stream:
                    yield from headings(stream)
    tips = set(git("for-each-ref", "--format=%(objectname)", "refs/heads", "refs/remotes").splitlines())
    with tempfile.TemporaryFile() as queries:
        for tip in tips:
            queries.write(tip + b":" + os.fsencode(tracker) + b"\n")
        queries.seek(0)
        with subprocess.Popen(["git", "cat-file", "--batch"], stdin=queries,
                              stdout=subprocess.PIPE) as reader:
            yield from headings(reader.stdout)
            if reader.wait():
                sys.exit("Failed to read task headings")
    for path in reservations.iterdir():
        if re.fullmatch(r"T-[0-9]+", path.name):
            yield int(path.name[2:])


folder = Path(os.fsdecode(git("rev-parse", "--git-common-dir").rstrip(b"\n"))) / "loop-numbers"
folder.mkdir(exist_ok=True)
number = max(taken(sys.argv[2], folder), default=0)
left = int(sys.argv[1])
while left:
    number += 1
    task = f"T-{number:03d}"
    try:
        (folder / task).mkdir()
    except FileExistsError:
        continue
    print(task)
    left -= 1
PY
