"""A batch gets one next version, measured from a published stable release."""
import re
import subprocess
import sys


def parse(text):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", text):
        sys.exit(f"Invalid release version {text!r}")
    return tuple(map(int, text.split(".")))


def check(last, version, current=None):
    if not last.startswith("v"):
        sys.exit("No published stable version found")
    old = parse(last[1:])
    major, minor, patch = old
    following = {(major, minor, patch + 1), (major, minor + 1, 0), (major + 1, 0, 0)}
    number = parse(version)
    if current is not None:
        pending = parse(current)
        if number == old == pending:
            return  # No release requested yet.
        if pending in following and number < pending:
            sys.exit(f"Keep the pending version {current} or increase its scope")
    if number not in following:
        choices = ", ".join(".".join(map(str, v)) for v in sorted(following))
        sys.exit(f"After {last}, use {choices} according to scope. Keep one number for the batch.")


if __name__ == "__main__":
    repo, version, *base = sys.argv[1:]
    tag = subprocess.check_output(["gh", "release", "view", "--repo", repo,
                                   "--json", "tagName", "--jq", ".tagName"], text=True).strip()
    check(tag, version, *base)
    print(tag)
