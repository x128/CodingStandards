"""Check the material about to be published, without disclosing a match."""
import re
import subprocess
import sys
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", "--no-pager", "-c", "color.ui=false", *args],
                                   stderr=subprocess.DEVNULL)


def check(base, notes):
    repo = git("config", "--get", "standards.issues").strip()
    if not re.fullmatch(rb"[\w.-]+/[\w.-]+", repo):
        raise ValueError
    name = re.escape(repo.split(b"/")[1])
    match = re.compile(rb"(?<![a-z0-9])" + name + rb"(?![a-z0-9])", re.I).search
    base = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    for path in notes:
        if match(Path(path).read_bytes()):
            sys.exit("Publication text mentions the private tracker.")
    head = git("rev-parse", "--verify", "HEAD").decode().strip()
    if match(git("rev-parse", "--abbrev-ref", "HEAD")):
        sys.exit("Branch name mentions the private tracker.")
    for sha in git("rev-list", base + ".." + head).decode().splitlines():
        # Include resolved merge changes and intermediate commits, never deleted lines.
        show = ("show", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                "--diff-merges=first-parent", "--format=")
        paths = git(*show, "--name-only", "--diff-filter=AMT", "-z", sha)
        patch = git(*show, "--text", "--unified=0", "--output-indicator-new=+", sha)
        if match(paths) or match(git("show", "-s", "--format=%B", sha)) or any(
                match(line) for line in patch.split(b"\n")
                if line.startswith(b"+")):
            sys.exit(f"Check outgoing commit {sha[:12]} for a private tracker reference.")


if __name__ == "__main__":
    try:
        check(sys.argv[1], sys.argv[2:])
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
        sys.exit("Cannot check publication. Verify standards.issues, the base and input files.")
