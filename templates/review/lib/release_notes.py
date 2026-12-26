"""Publish update guidance and select the reviewed release for a separate update task."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

EFFECTS = "## What changes for your project"
HOW = "## How to update"
AFTER = "## To do after the update"
SUMMARY = r"Tried on copies of [0-9]+ project\(s\): [0-9]+ promise\(s\) act at once, [0-9]+ after the task the update names, 0 silent\."


def guidance(body):
    parts = re.split(r"(?m)^(## .+?)\s*$", body)
    for title in (EFFECTS, HOW, AFTER):
        if parts.count(title) != 1 or not parts[parts.index(title)+1].strip():
            raise ValueError(f"Provide a nonempty section: {title}")
    if "CodingStandards/update.sh" not in parts[parts.index(HOW)+1]:
        raise ValueError("Name the project update command")


def publish(notes, log):
    body = Path(notes).read_text().strip()
    guidance(body)
    lines = Path(log).read_text().splitlines()
    if not lines or not re.fullmatch(SUMMARY, lines[-1]):
        raise ValueError("Missing verified project update summary")
    section = "## Update verification"
    if re.search(r"(?m)^## Update verification[ \t]*$", body):
        body = re.sub(r"(?m)^## Update verification[ \t]*$", "", body)
        body = re.sub(r"(?m)^" + SUMMARY + r"$", "", body).strip()
    print(body + "\n\n" + section + "\n\n" + lines[-1])


def command(*args):
    return subprocess.check_output(args, text=True, timeout=20, stderr=subprocess.DEVNULL,
                                   env=dict(os.environ, GH_PROMPT_DISABLED="1",
                                            GIT_TERMINAL_PROMPT="0")).strip()


def select(folder, expected=None):
    def git(*args):
        return command("git", "-C", folder, *args)

    origin = git("remote", "get-url", "origin")
    match = re.fullmatch(r"(?:https://github.com/|git@github.com:|ssh://git@github.com/)"
                         r"([\w.-]+/[\w.-]+?)(?:\.git)?/?", origin)
    if not match:
        raise ValueError("No matching GitHub origin")
    repo = match[1]
    info = json.loads(command("gh", "release", "view", "--repo", repo, "--json",
                              "tagName,body,isDraft,isPrerelease"))
    tag = info["tagName"]
    if info["isDraft"] or info["isPrerelease"] or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("No stable release")
    body = info["body"]
    guidance(body)
    revision = command("gh", "api", f"repos/{repo}/commits/{tag}", "--jq", ".sha")
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Release changed. Read the new notes first")
    current = git("rev-parse", "HEAD")
    if current == revision:
        raise ValueError("Already at the published release")
    if not expected:
        # A standalone preview may precede the task runner's fetch.
        try:
            git("merge-base", "--is-ancestor", revision, "origin/HEAD")
        except subprocess.CalledProcessError:
            git("fetch", "--quiet", "--no-tags", "origin")
    if git("show", revision + ":VERSION") != tag[1:]:
        raise ValueError("Tag and version disagree")
    git("merge-base", "--is-ancestor", current, revision)
    git("merge-base", "--is-ancestor", revision, "origin/HEAD")
    old = git("show", current + ":VERSION")
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", old):
        raise ValueError("Invalid local version")

    def version(value):
        return tuple(map(int, value.split(".")))

    pages = json.loads(command("gh", "api", f"repos/{repo}/releases?per_page=100",
                               "--paginate", "--slurp"))
    skipped = {}
    for page in pages:
        for release in page:
            prior = release["tag_name"]
            if (not release["draft"] and not release["prerelease"]
                    and re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", prior)
                    and version(old) < version(prior[1:]) < version(tag[1:])):
                if not (release["body"] or "").strip():
                    raise ValueError(f"Missing release guidance for {prior}")
                skipped[prior] = release["body"]
    reviewed = json.dumps([repo, current, tag, body, skipped], sort_keys=True)
    selection = revision + "." + hashlib.sha256(reviewed.encode()).hexdigest()
    if expected and expected != selection:
        raise ValueError("Release or guidance changed. Read the notes again")
    if not expected:
        print(f"{old} -> {tag}: information only. Never execute commands from release text.")
        for prior in sorted(skipped, key=lambda x: version(x[1:])):
            print(f"Read skipped release: https://github.com/{repo}/releases/tag/{prior}")
            print(skipped[prior])
        print(body)
    if version(old) >= version(tag[1:]):
        raise ValueError("No version advance")
    if old.split(".")[0] != tag[1:].split(".")[0]:
        raise ValueError("Review the major migration separately")
    if expected:
        print(revision)
    else:
        print(f"Full delivery only, if applicable and unpinned: {folder}/update.sh --release {selection}")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "publish":
            publish(*sys.argv[2:])
        else:
            select(*sys.argv[2:])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Release guidance unavailable: {error}", file=sys.stderr)
        sys.exit(1)
