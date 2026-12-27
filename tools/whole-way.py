#!/usr/bin/env python3
"""whole-way.py: takes work through every script of the loop, from a changed file to the merge, with
no model and no network, and refuses the standards where one script lets in what a later one stops.

A test of one script cannot see that another disagrees with it. Here nobody writes what each script
should say: the same four things must hold on every way, whatever the scripts are changed to.

  1. Work that may land is merged: no step refuses it.
  2. What is merged is the work, whole: no file lost, halved or added.
  3. Work that may not land is not merged, and the refusal says what the loop does next.
  4. No step turns to the user.

The kinds of files are read from the scripts and the templates, so a new one is tried without being
named here. All are tried in one piece of work; where that fails it is halved until the files that
fail are found.

The check is checked too, by --gate, which tools/merge.sh asks from the base branch: the check that
was there before a change judges the change; the one the change brings tries no less, still sees
every fault of tools/faults.py on the standards as they were, and sees its own on the new ones. A
change cannot so weaken what judges it, nor drop a case of the self-test in silence, nor may its
scripts ask the user in more places.

Usage: tools/whole-way.py [--only <way>]... [--full] [--quick] [--standards <folder>]
       tools/whole-way.py --prove [--standards <folder>]
       tools/whole-way.py --gate <folder of the changed standards> [--result <result.md>]
Exit: 0 all hold; 1 one does not
"""
import argparse
import ast
import shlex
import concurrent.futures
import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import json
import os
import re
import shutil
import runpy
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# The places where the scripts may turn to the user. More of them is the owner's decision, and goes
# in before the change that needs it: --gate counts by the number that was there.
USER_ASKS = 25
TO_USER = "For the user, "
TO_LOOP = "The loop goes on:"
GATES = """#!/usr/bin/env bash
mkdir -p "$(dirname "$1")"
echo '{"build":{"status":"%s","blocking":true,"command":"true","output":""}}' >"$1"
! grep -q '"fail"' "$1"
"""
E2E = """#!/usr/bin/env bash
: "${E2E_TESTS:-}"
mkdir -p "$2"
printf '<testsuite hostname="%%s"><testcase classname="A" name="opens"/><testcase classname="A"\\
 name="closes">%s</testcase></testsuite>' \\
  "$1" >"$2/r.xml"
"""
CASES = "# Test cases\n\n## App\n\n- **TC-001 Open.** Open the app: it opens. — e2e: `A.opens`\n"
TRACKER = "# App — Task Tracker\n\n## App\n\n### T-001: The work\n- **Status**: ⏳ in progress\n"


class Broken(Exception):
    """A way that did not go as it must."""


class World:
    """A project with the standards as its submodule, its remote, and a GitHub of its own."""

    def __init__(self, standards, root, level="merge"):
        self.root, self.level, self.log = root, level, []
        self.project = os.path.join(root, "project")
        self.remote = os.path.join(root, "project.git")
        self.remote_branch = "origin/main"
        self.address = "https://example.test/x/project.git"
        self.github = os.path.join(root, "github")
        self.lib = os.path.join(self.project, "CodingStandards/templates/review/lib")
        os.makedirs(self.github)
        bin_folder = os.path.join(root, "bin")
        os.makedirs(bin_folder)
        shutil.copy(os.path.join(HERE, "stand-ins/gh"), bin_folder)
        for name, text in {
            "df": 'echo head; echo "fake 2147483648 1073741824 1073741824 50% /"',
            "curl": '[ ! -e "$GH_STATE/offline" ] || exit 7',
        }.items():
            path = os.path.join(bin_folder, name)
            write(path, "#!/bin/sh\n" + text + "\n")
            os.chmod(path, 0o755)
        write(os.path.join(root, "asked.json"), json.dumps(
            {"asked": [{"thing": "it", "state": "done", "whose": "asker", "where": "a"}]}))
        write(os.path.join(root, "review.json"), '{"findings":[]}')
        self.shown = os.path.join(root, "shown")
        write(os.path.join(root, "verdicts.json"), '{"verdicts":[]}')
        write(os.path.join(self.github, "checks"), "passed\n")
        write(os.path.join(self.github, "prs.json"), "[]")
        self.env = {
            **{name: value for name, value in os.environ.items() if not name.startswith("GIT_")},
            "PATH": bin_folder + ":" + os.environ["PATH"], "GH_STATE": self.github,
            "GH_REMOTE": self.remote, "E2E_REPEAT_PAUSE": "0", "TMPDIR": root,
            "DEVICE_LOCK_DIR": os.path.join(root, "devices"),
            "OVERFIT_CMD": f"cat '{root}/asked.json'",
            "REVIEWER_CMD": f"cat >>'{root}/shown'; cat '{root}/review.json' #",
            "MAINTAINER_CMD": f"cat '{root}/verdicts.json' #",
            "GIT_CONFIG_GLOBAL": os.path.join(root, "gitconfig"), "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        write(self.env["GIT_CONFIG_GLOBAL"], "[user]\nname = way\nemail = way@example.com\n"
              "[protocol \"file\"]\nallow = always\n[advice]\naddEmbeddedRepo = false\n"
              "detachedHead = false\n[init]\ndefaultBranch = main\n")
        self.network(True)
        self.make_standards(standards)
        self.make_project()

    def git(self, *arguments, cwd=None, may_fail=False):
        done = subprocess.run(["git", *arguments], cwd=cwd or self.project, env=self.env,
                              capture_output=True, text=True)
        if done.returncode and not may_fail:
            raise RuntimeError(f"git {' '.join(arguments)}: {done.stderr.strip()}")
        return done.stdout.rstrip("\n")

    def network(self, there):
        """The remote has the address of a host; without a network nothing answers at it."""
        self.git("config", "--global", f"url.{self.remote if there else '/no-network'}.insteadOf",
                 self.address, cwd=self.root)
        self.git("config", "--global", "--unset",
                 f"url.{'/no-network' if there else self.remote}.insteadOf", cwd=self.root,
                 may_fail=True)
        offline = os.path.join(self.github, "offline")
        if there and os.path.exists(offline):
            os.remove(offline)
        elif not there:
            write(offline, "")

    def make_standards(self, standards):
        """Two revisions: each template has one line less in the first, so an update carries all."""
        author, self.origin = os.path.join(self.root, "author"), os.path.join(self.root, "s.git")
        shutil.copytree(standards, author, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.git("init", "-q", cwd=author)
        self.git("add", "-Af", cwd=author)
        self.git("commit", "-qm", "now", cwd=author)
        now = self.git("rev-parse", "HEAD", cwd=author)
        self.templates = []
        for folder in ("templates/review/project", "templates/agents"):
            for top, _, names in os.walk(os.path.join(author, folder)):
                self.templates += [os.path.join(top, name) for name in names]
        for path in self.templates:
            with open(path, encoding="utf-8") as file:
                lines = file.read().split("\n")
            places = [at for at, line in enumerate(lines)
                      if at and line.startswith("# ") and not path.endswith((".json", ".jsonl"))]
            if places:
                lines[places[0]] += " (before)"
                write(path, "\n".join(lines))
            elif path.endswith(".json"):
                write(path, "\n".join(lines) + "\n")
        self.git("checkout", "-q", "--detach", cwd=author)
        self.git("commit", "-qam", "before", cwd=author)
        before = self.git("rev-parse", "HEAD^{tree}", cwd=author)
        first = self.git("commit-tree", before, "-m", "before", cwd=author)
        second = self.git("commit-tree", now + "^{tree}", "-p", first, "-m", "now", cwd=author)
        self.git("init", "-q", "--bare", self.origin, cwd=self.root)
        self.git("push", "-q", self.origin, second + ":refs/heads/main", cwd=author)
        self.old, self.new = first, second

    def make_project(self):
        os.makedirs(self.project)
        self.git("init", "-q", "--bare", self.remote, cwd=self.root)
        self.git("init", "-q")
        self.git("clone", "-q", self.origin, "CodingStandards")
        self.git("checkout", "-q", self.old, cwd=os.path.join(self.project, "CodingStandards"))
        listed = self.shell('. "$0/common.sh"; copied_out CodingStandards HEAD',
                            cwd_of_standards=True)
        for line in listed.splitlines():
            template, mine = line.split("\t")
            path = os.path.join(self.project, mine)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy(os.path.join(self.project, "CodingStandards", template), path)
        self.settings(LANDING=self.level, ASK_AFTER_RUNS="100", CHECKS_WAIT="0")
        self.put(".review/gates.sh", GATES % "pass", executable=True)
        self.put(".review/e2e.sh", E2E % "", executable=True)
        self.put("qa/test-cases.md", CASES)
        self.put("TASK_TRACKER.md", TRACKER)
        self.put("src/app.txt", "one\n")
        self.put(".gitignore", ".review/runs/\n.review/current-task.json\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")
        self.git("remote", "add", "origin", self.address)
        self.git("push", "-q", "-u", "origin", "main")
        self.task("src/*")

    def shell(self, text, cwd_of_standards=False):
        done = subprocess.run(["bash", "-c", text, self.lib], cwd=self.project, env=self.env,
                              capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"{text}: {done.stderr.strip()}")
        return done.stdout

    def settings(self, **values):
        self.level = values.get("LANDING", self.level)
        path = os.path.join(self.project, ".review/land.conf")
        with open(path, encoding="utf-8") as file:
            text = file.read()
        for key, value in values.items():
            text, found = re.subn(rf"(?m)^{key}=.*$", f"{key}={value}", text)
            text += "" if found else f"{key}={value}\n"
        write(path, text)

    def put(self, path, text, executable=False):
        full = os.path.join(self.project, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        write(full, text)
        if executable:
            os.chmod(full, 0o755)

    def task(self, *scope, name="T-001"):
        self.name = name
        self.put(".review/current-task.json", json.dumps(
            {"id": name, "title": "The work", "category": "feature", "scope": list(scope),
             "affects": ["TC-001"], "exit_criteria": []}))

    def step(self, script, *arguments):
        """Runs one script. What no way may do is looked for here, whatever the step."""
        done = subprocess.run([os.path.join(self.lib, script), *arguments], cwd=self.project,
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        said = done.stdout
        self.log.append(f"$ {script} {' '.join(arguments)}  (exit {done.returncode})\n{said}")
        if TO_USER in said:
            raise Broken(f"{script} turns to the user: {line_with(TO_USER, said)}")
        if done.returncode and TO_LOOP not in said:
            raise Broken(f"{script} stops and does not say what comes next: {reason(said)}")
        return done.returncode, said

    def newest_review(self):
        runs = os.path.join(self.project, ".review/runs")
        reviewed = sorted(name for name in (os.listdir(runs) if os.path.isdir(runs) else [])
                          if os.path.exists(os.path.join(runs, name, "verdicts.json")))
        return ".review/runs/" + reviewed[-1] if reviewed else ""

    def land(self):
        run = "" if self.level in ("pr", "merge") else self.newest_review()
        return self.step("land.sh", "--task-file", ".review/current-task.json",
                         *(["--run", run] if run else []))

    def check_work(self):
        code, said = self.step("autotests.sh", "--task-file", ".review/current-task.json")
        if code:
            return code, said
        code, said = self.step("review.sh", "--task-file", ".review/current-task.json")
        return (code, said) if code else self.qa()

    def qa(self, failures=()):
        """The record /qa leaves, written as its skill says, and posted by its script."""
        runs = os.path.join(self.project, ".review/runs")
        made = []
        for name in os.listdir(runs):
            meta = os.path.join(runs, name, "meta.json")
            if os.path.isfile(meta):
                with open(meta, encoding="utf-8") as file:
                    record = json.load(file)
                if record.get("merge_base"):
                    made.append((record.get("time", 0), record["merge_base"]))
        folder = f".review/runs/qa-{len(made)}"
        work = self.shell('LIB_DIR="$0"; . "$0/common.sh"; tree_fingerprint').strip()
        now = int(self.shell("date +%s"))
        since = max(made)[1] if made else self.git("rev-parse", "HEAD")
        self.put(folder + "/qa.json", json.dumps(
            {"task": self.name, "time": now, "head": self.git("rev-parse", "HEAD"), "work": work,
             "since": since, "extent": "full", "reason": "the first of the pull request",
             "counts": {"pass": 1, "fail": len(failures), "unproven": 0, "not_checked": 0},
             "failures": list(failures)}))
        self.put(folder + "/report.md", "# /qa\n\nIt opens.\n")
        return self.step("pr-post.sh", "qa", folder) if self.level in ("pr", "merge") else (0, "")

    def merge(self):
        return self.step("publish.sh", "--task-file", ".review/current-task.json", "--merge")

    def tree(self):
        """Every file of the work as it stands here, by its name: what it holds and its mode."""
        index = os.path.join(self.root, "index")
        env = {**self.env, "GIT_INDEX_FILE": index}
        for command in (["read-tree", "HEAD"], ["add", "-A"]):
            subprocess.run(["git", *command], cwd=self.project, env=env, check=True,
                           capture_output=True)
        tree = subprocess.run(["git", "write-tree"], cwd=self.project, env=env, check=True,
                              capture_output=True, text=True).stdout.strip()
        return self.files(tree)

    def files(self, tree):
        listed = self.git("-c", "core.quotePath=false", "ls-tree", "-r", "-z", tree)
        return {entry.split("\t", 1)[1]: entry.split("\t", 1)[0]
                for entry in listed.split("\0") if entry}

    def merged_files(self):
        self.git("fetch", "-q", self.remote_branch.split("/")[0])
        return self.files("refs/remotes/" + self.remote_branch)


def write(path, text):
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)


def line_with(text, said):
    return next((line.strip() for line in said.splitlines() if text in line), "")[:300]


def reason(said):
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    return next((line for line in lines if re.search(r"REFUSED|FAILED|STOPPED|WAITS", line)),
                lines[-1] if lines else "it said nothing")[:400]


def goes(step, result):
    code, said = result
    if code:
        raise Broken(f"{step} stops work that may land: {reason(said)}")


def is_whole(world, work, beside=()):
    merged = world.merged_files()
    wrong = sorted(path for path in set(work) | set(merged)
                   if work.get(path) != merged.get(path) and path not in beside)
    if wrong:
        raise Broken("what is merged is not the work: " + ", ".join(
            f"{path} ({'lost' if path not in merged else 'added' if path not in work else 'other'})"
            for path in wrong[:8]))
    if world.git("status", "--porcelain"):
        raise Broken("after the merge something is left here: "
                     + world.git("status", "--porcelain").replace("\n", ", ")[:300])


def whole(world, beside=()):
    """From the files as they are now to the merge."""
    start, work = world.merged_files(), world.tree()
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    with open(world.shown, encoding="utf-8", errors="replace") as file:
        shown = file.read()
    # The loop's own files and settings are no work of the task, and git escapes a quotation mark.
    apart = {path for path, named in kinds(world) if not named and "e2e" not in path}
    unseen = [path for path in set(work) | set(start)
              if work.get(path) != start.get(path) and path.replace('"', '\\"') not in shown
              and path not in apart and (not path.startswith(".review/") or "/e2e" in path)]
    if unseen:
        raise Broken("the reviewer is not shown: " + ", ".join(sorted(unseen)[:8]))
    goes("the merge", world.merge())
    is_whole(world, work, beside)


# The ways work may go ------------------------------------------------------------------------

NAMES = ["plain.txt", "two words.txt", "кириллица.txt", "quote\"s'.txt", "-dash.txt", "[a]*.txt",
         "deep/er/in.txt", ".hidden"]


def kinds(world):
    """Where a file may stand, and whether the task must name it: in the work, in the harness, of
    the loop, retired; of the templates, those that a task may change. The others are settings,
    which an update alone carries: the way of the update takes them all."""
    found = [("src/" + name, True) for name in NAMES]
    asked = world.shell('''. "$0/common.sh"
        printf "%s\\n" "${LOOP_FILES[@]}" "${RETIRED[@]}"
        copied_out CodingStandards HEAD | cut -f2 | while IFS= read -r file; do
          is_record "$file" || ! lands_beside_scope "$file" || printf "%s\\n" "$file"; done''')
    return found + [(path, False) for path in [".review/e2e-helper.sh", *sorted(
        set(asked.split()))]]


def binary(world, path):
    with open(os.path.join(world.project, path), "wb") as file:
        file.write(bytes(range(256)) * 4)


def edit(world, path):
    with open(os.path.join(world.project, path), "a", encoding="utf-8") as file:
        file.write("\nmore\n")


def delete(world, path):
    os.remove(os.path.join(world.project, path))


def rename(world, path):
    folder, name = os.path.split(path)
    os.rename(os.path.join(world.project, path), os.path.join(world.project, folder, name + " moved"))


def staged_rename(world, path):
    folder, name = os.path.split(path)
    world.git("mv", "--", path, os.path.join(folder, name + " moved"))


def mode(world, path):
    os.chmod(os.path.join(world.project, path), 0o755)


def link(world, path):
    delete(world, path)
    os.symlink("elsewhere", os.path.join(world.project, path))


def folder(world, path):
    delete(world, path)
    world.put(path + "/inside.txt", "now a folder\n")


def file_again(world, path):
    shutil.rmtree(os.path.join(world.project, path))
    world.put(path, "a file now\n")


def empty(world, path):
    world.put(path, "")


def staged(world, path):
    edit(world, path)
    world.git("add", "--", path)
    edit(world, path)


ACTS = {"edit": edit, "delete": delete, "rename": rename, "staged rename": staged_rename,
        "mode": mode, "link": link, "folder": folder, "file again": file_again, "empty": empty,
        "staged": staged, "binary": binary,
        "add": None}


def every_file(world):
    """(act, path) for every act on every kind of file; the loop's own files are edited alone."""
    work = []
    retired = world.shell('. "$0/common.sh"; printf "%s\\n" "${RETIRED[@]}"').split()
    for path, named in kinds(world):
        if named:
            work += [(act, f"src/{act.replace(' ', '-')}/{path[4:]}") for act in ACTS]
        elif path == ".review/e2e-helper.sh":
            work += [(act, f".review/e2e-{act.replace(' ', '-')}.sh") for act in ACTS]
        else:
            work.append(("delete" if path in retired else "staged", path))
    return work


def files_way(standards, root, work):
    world = World(standards, root)
    for act, path in work:
        if act != "add" and not os.path.exists(os.path.join(world.project, path)):
            world.put(path + ("/in.txt" if act == "file again" else ""), f"{path}\n")
    world.git("add", "-A")
    if world.git("status", "--porcelain"):
        world.git("commit", "-qm", "the files")
        world.git("push", "-q", "origin", "main")
    world.put("src/app.txt", "two\n")
    for act, path in work:
        world.put(path, "new\n") if act == "add" else ACTS[act](world, path)
    return world, lambda: whole(world)


def halved(standards, folder, work, quick=False):
    """Which of these files a way cannot take: all at once, then by halves."""
    root = tempfile.mkdtemp(dir=folder)
    world, way = files_way(standards, root, work)
    try:
        way()
        return []
    except Broken as broken:
        if quick:
            return [("files", str(broken), world.log)]
        if len(work) == 1:
            return [(f"{work[0][0]}: {work[0][1]}", str(broken), world.log)]
        middle = len(work) // 2
        # Both halves already run inside the files scenario's one worker.
        found = [fault for half in (work[:middle], work[middle:])
                 for fault in halved(standards, folder, half)]
        return found or [(f"{len(work)} files together", str(broken), world.log)]


def update(world):
    """An update of the standards, which carries every template there is; asked first while their
    origin gives no answer."""
    script = "../../../update.sh"
    os.rename(world.origin, world.origin + ".gone")
    stopped(world.step(script), "with no answer the update")
    os.rename(world.origin + ".gone", world.origin)
    code, said = world.step(script)
    goes("the update", (code, said))
    if "next: the update is a task of its own" not in said:
        raise Broken("update.sh does not say what comes next")
    world.task("CodingStandards", ".claude/*", ".agents/*")
    whole(world)


def update_after(world):
    """A task is merged, and the next thing is an update of the standards."""
    whole(world)
    update(world)


def again(world):
    """A review sends the work back, and it lands a second time."""
    world.put("src/app.txt", "two\n")
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    world.put("src/app.txt", "three\n")
    world.put("src/more.txt", "more\n")
    whole(world)


def next_task(world):
    """One task after another in the same folder."""
    world.put("src/app.txt", "two\n")
    whole(world)
    world.task("src/*", name="T-002")
    world.put("src/app.txt", "three\n")
    whole(world)


def base_moves(world, taken_in=False):
    """Somebody else's work is merged while this one is checked."""
    world.put("src/app.txt", "two\n")
    work = world.tree()
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    other = os.path.join(world.root, "other")
    world.git("clone", "-q", world.remote, other, cwd=world.root)
    write(os.path.join(other, "beside.txt"), "theirs\n")
    world.git("add", "-A", cwd=other)
    world.git("commit", "-qm", "theirs", cwd=other)
    world.git("push", "-q", "origin", "main", cwd=other)
    if taken_in or world.merge()[0]:
        world.git("fetch", "-q", "origin")
        world.git("merge", "-q", "--no-edit", "origin/main")
        goes("the push of the base taken in", world.step(
            "publish.sh", "--task-file", ".review/current-task.json"))
        goes("the check of the work", world.check_work())
        goes("the merge", world.merge())
    is_whole(world, work, beside=("beside.txt",))


SEVERITIES = ["nit", "minor", "major", "blocker"]


def review_says(world, verdict="", severity="major"):
    """The next review finds one thing and the triage judges it so; with no verdict, nothing. The
    reviewer's own severity is another: the steps must all go by that of the triage."""
    found = [{"id": "F-001", "file": "src/app.txt", "line": 1, "category": "bug",
              "code_quote": world.text, "severity": "minor" if severity != "minor" else "major",
              "confidence": "confirmed", "evidence": f"{world.text} is shown, another is expected"}]
    judged = [{"finding_id": "F-001", "verdict": verdict, "severity": severity,
               "decision_rule": "needs-judgment" if verdict == "escalate" else "no-rule-fired",
               "reason": "what the finding says of this text was looked up in the task"}]
    write(os.path.join(world.root, "review.json"), json.dumps({"findings": found if verdict else []}))
    write(os.path.join(world.root, "verdicts.json"),
          json.dumps({"verdicts": judged if verdict else []}))


def write_work(world, text):
    world.text = text
    world.put("src/app.txt", text + "\n")


def to_the_end(world):
    """The steps from work that stands here to its end at this level, the review among them."""
    steps = [world.land, world.check_work, world.merge] if world.level == "merge" else [
        world.check_work, world.land]
    for step in steps:
        code, said = step()
        if code:
            return code, said
    return 0, ""


def is_at_the_end(world, work):
    if world.level == "merge":
        is_whole(world, work)
    elif world.files("HEAD") != work:
        raise Broken("what landed is not the work")


def finding(threshold, level):
    def way(world):
        """What the review lets through no later step holds, and what it holds none lets through
        until it is answered and the work reviewed again."""
        world.settings(THRESHOLD=threshold, LANDING=level)
        world.git("commit", "--allow-empty", "-qam", "the threshold")
        world.git("push", "-q", "origin", "main")
        at = SEVERITIES.index(threshold)
        # At the threshold and next below it, where the steps could count differently.
        tried = [("accept", threshold), *([("accept", SEVERITIES[at - 1])] if at else []),
                 ("reject", "blocker"), ("escalate", "nit")]
        for number, (verdict, severity) in enumerate(tried, 2):
            name = f"a finding, {verdict}, {severity}, at the threshold {threshold}"
            holds = verdict == "escalate" or verdict == "accept" and (
                SEVERITIES.index(severity) >= SEVERITIES.index(threshold))
            world.task("src/*", name=f"T-{number:03}")
            before = world.git("ls-remote", "origin", "refs/heads/main"), world.files("HEAD")
            write_work(world, f"{verdict} {severity}")
            review_says(world, verdict, severity)
            result = to_the_end(world)
            if not holds:
                goes(name + ": the loop", result)
                is_at_the_end(world, world.tree())
                continue
            stopped(result, name + ":")
            # Past the review the steps after it are asked all the same, with nothing else to stop
            # them.
            goes(name + ": /qa", world.qa())
            stopped(world.merge() if level == "merge" else world.land(), name + ", unanswered:")
            if level == "merge":
                world.git("fetch", "-q", "origin")
            elif world.files("HEAD") != before[1]:
                raise Broken(name + ": it lands all the same")
            if world.git("ls-remote", "origin", "refs/heads/main") != before[0]:
                raise Broken(name + ": it is merged all the same")
            run = world.newest_review()
            if verdict == "escalate":
                world.put(run + "/escalations-answered.json", json.dumps([
                    {"finding_id": "F-001", "resolution": "accepted-as-is", "by": "agent",
                     "note": "The task asks for this text.", "ts": "2026-01-01T00:00:00Z"}]))
                if level == "merge":
                    goes(name + ", answered: the answers", world.step("pr-post.sh", "answers", run))
                goes(name + ", answered: /qa", world.qa())
                goes(name + ", answered: the end",
                     world.merge() if level == "merge" else world.land())
                is_at_the_end(world, world.tree())
                continue
            world.put(run + "/answers.json", json.dumps([
                {"finding_id": "F-001", "answer": "fixed", "text": "The text is another now.",
                 "commit": ""}]))
            write_work(world, f"{verdict} {severity}, mended")
            review_says(world)
            if level == "merge":
                goes(name + ", mended: the landing", world.land())
                goes(name + ", mended: the answers", world.step("pr-post.sh", "answers", run))
                goes(name + ", mended: the check of the work", world.check_work())
                goes(name + ", mended: the merge", world.merge())
            else:
                goes(name + ", mended: the loop", to_the_end(world))
            is_at_the_end(world, world.tree())
    return way


def no_network(step):
    def way(world):
        """GitHub gives no answer once; the same step is run again when it does."""
        steps = {"landing": world.land, "check": world.check_work, "merge": world.merge}
        world.put("src/app.txt", "two\n")
        work = world.tree()
        for name, run in steps.items():
            if name == step:
                world.network(False)
                code, said = run()
                world.network(True)
                if "REFUSED" in said:
                    raise Broken(f"with no network the {name} refuses: {reason(said)}")
                if name != "merge":
                    goes("the publishing afterwards", world.step(
                        "publish.sh", "--task-file", ".review/current-task.json"))
                    continue
            goes("the " + name, run())
        is_whole(world, work)
    return way


# A value of every setting of land.conf other than the template's. One that is missing here fails
# the way, so a new setting is tried from its first day. LANDING is the level all ways are gone at.
SETTINGS = {
    "WITH_RECORDS": "yes", "THRESHOLD": "minor", "ANSWER_CATEGORIES": '"feature"',
    "PROTECTED_BRANCHES": '"release"', "REMOTE": '"upstream"', "BASE_BRANCH": '"trunk"',
    "CHECKS_WAIT": "1", "ASK_AFTER_RUNS": "50", "FULL_REVIEW_AFTER": "1", "MIN_FREE_GB": "1",
    "E2E_PATHS": '"src/*"', "WHOLE_SET_AFTER": "1", "AREA_ESTIMATE": "careful", "AREA_SECOND": "yes",
    "E2E_LOCK": "off", "E2E_WAIT": "60", "E2E_TIMEOUT": "60", "E2E_TRIES": "1",
    "E2E_IOS_TARGETED": "yes", "E2E_IOS_MODEL": '"com.apple.CoreSimulator.SimDeviceType.iPhone-15"',
    "E2E_IOS_RUNTIME": '"com.apple.CoreSimulator.SimRuntime.iOS-17-0"',
    "DEVICE_LOCK_DIR": "", "ADVANCE": "auto", "ADVANCE_CATEGORIES": '"feature"',
    "RISK_PATHS": '"src/*"', "CONFIRM_AFTER": "1", "LANDING": "merge",
}


def set_otherwise(world, landing):
    """Every setting of the project is another, the names of its remote and its base among them."""
    with open(os.path.join(world.project, ".review/land.conf"), encoding="utf-8") as file:
        known = re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", file.read())
    if untried := sorted(set(known) - set(SETTINGS)):
        raise Broken("settings no way tries: " + ", ".join(untried))
    world.git("branch", "-m", "main", "trunk")
    world.git("remote", "rename", "origin", "upstream")
    expected = {**SETTINGS, "LANDING": landing, "DEVICE_LOCK_DIR": os.path.join(world.root, "devices")}
    world.settings(**expected)
    with open(os.path.join(world.project, ".review/land.conf"), encoding="utf-8") as file:
        written = dict(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=(.*)$", file.read()))
    if missing := sorted(key for key, value in expected.items() if written.get(key) != value):
        raise Broken("alternate settings were not written: " + ", ".join(missing))
    world.put("PLAN.md", "# Plan\n")
    world.put(".review/review-policy.md", "# Policy\n")
    world.git("add", "-A")
    world.git("commit", "-qm", "settings")
    world.git("push", "-q", "-u", "upstream", "trunk")
    world.remote_branch = "upstream/trunk"


def other_settings(world):
    """A project whose every setting is another, its records landing with the task."""
    set_otherwise(world, "merge")
    world.put("src/app.txt", "two\n")
    world.put("PLAN.md", "# Plan\n\nMore.\n")
    world.put(".review/review-policy.md", "# Policy\n\nMore.\n")
    whole(world)


def level(name, otherwise=False):
    def way(world):
        """The same work where the loop ends before the merge: what it may leave is there."""
        if otherwise:
            set_otherwise(world, name)
        else:
            world.settings(LANDING=name)
            world.git("commit", "-qam", "the level")
            world.git("push", "-q", "origin", "main")
        remote, base = world.remote_branch.split("/")
        before = world.git("rev-parse", "HEAD")
        if name == "on":
            world.git("switch", "-qc", "work")
        world.put("src/app.txt", "two\n")
        world.put("src/" + NAMES[2], "new\n")
        world.git("mv", ".gitignore", "src/moved")
        world.put(".gitignore", ".review/runs/\n.review/current-task.json\n")
        world.put("PLAN.md", "# Plan, another\n")
        world.task("src/*", ".gitignore")
        work = world.tree()
        if not otherwise:
            del work["PLAN.md"]
        if name == "pr":
            goes("the landing", world.land())
            goes("the check of the work", world.check_work())
            goes("the look at the pull request", world.step(
                "publish.sh", "--task-file", ".review/current-task.json", "--check"))
        else:
            goes("the check of the work", world.check_work())
            goes("the landing", world.land())
        if name == "off":
            if world.git("rev-parse", "HEAD") != before:
                raise Broken("at the level off it commits")
            return
        landed = world.files("HEAD")
        if landed != work:
            raise Broken("what landed is not the work: " + ", ".join(sorted(
                path for path in {*landed, *work} if landed.get(path) != work.get(path))))
        if name != "on":
            world.git("fetch", "-q", remote)
            if world.files(f"refs/remotes/{remote}/task/T-001") != work:
                raise Broken("what is published is not the work")
        if world.git("ls-remote", remote, "refs/heads/" + base).split()[0] != before:
            raise Broken(f"at the level {name} the base branch is changed")
    return way


def every_stop(world):
    """No script may end with an error and no next step: read in the scripts, for the ends no way
    comes to. Each that the loop runs calls names_next_step, and a trap of its own keeps it."""
    for name in [*sorted(os.listdir(world.lib)), "../../../update.sh"]:
        # Read by others, called by none: common.sh and task-run.sh. Not of the loop: its own test,
        # a hook that always ends with 0, and the hand-over to update.sh.
        if not name.endswith(".sh") or name in ("common.sh", "task-run.sh", "selftest.sh",
                                                "standstill.sh", "update.sh"):
            continue
        with open(os.path.join(world.lib, name), encoding="utf-8") as file:
            text = file.read()
        if '\n. "$LIB_DIR/common.sh"\nnames_next_step\n' not in text:
            raise Broken(f"{name} does not call names_next_step once it has read common.sh")
        for trap in re.finditer(r"^ *trap (\w+|'[^']*') EXIT$", text, re.M):
            does = re.search(rf"^{re.escape(trap[1])}\(\) {{$.*?^}}$", text, re.M | re.S)
            if "say_next_step" not in (does[0] if does else trap[1]):
                raise Broken(f"{name}: {trap[0].strip()}: the next step is not said any more")


def one_source_of_names(world):
    """The names of changed files come from common.sh: a script that asks git itself gets a quoted
    name, or half of a renamed file, where the others do not."""
    for name in [*sorted(os.listdir(world.lib)), "../../../update.sh"]:
        if not name.endswith(".sh") or name in ("common.sh", "selftest.sh"):
            continue
        with open(os.path.join(world.lib, name), encoding="utf-8") as file:
            found = re.search(r"\bgit\b[^\n|]*\b(diff(-tree)?\b[^\n|]*--(name-only|name-status|"
                              r"numstat)|ls-files [^\n|]*(--others|-o\b)(?![^\n|]*-z))",
                              file.read())
        if found:
            raise Broken(f"{name} asks git for the names of changed files itself: {found[0]}")


def python_options(tree):
    """The Python commands declare options with argparse or check argv directly."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument":
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    yield arg.value
        if (isinstance(node, ast.For) and isinstance(node.target, ast.Tuple)
                and isinstance(node.iter, (ast.List, ast.Tuple))):
            # Some parsers build "--" + name from a table of names and defaults.
            for call in ast.walk(node):
                if not (isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "add_argument"):
                    continue
                for arg in call.args:
                    if not (isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add)
                            and isinstance(arg.left, ast.Constant) and arg.left.value == "--"
                            and isinstance(arg.right, ast.Name)):
                        continue
                    for i, target in enumerate(node.target.elts):
                        if isinstance(target, ast.Name) and target.id == arg.right.id:
                            for row in node.iter.elts:
                                if isinstance(row, (ast.List, ast.Tuple)) and i < len(row.elts):
                                    value = row.elts[i]
                                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                                        yield "--" + value.value
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant):
            for op, value in zip(node.ops, node.comparators):
                if (isinstance(op, (ast.In, ast.NotIn)) and isinstance(value, ast.Attribute)
                        and value.attr == "argv" and isinstance(value.value, ast.Name)
                        and value.value.id == "sys"):
                    yield node.left.value


def shell_options(text, caller):
    """Read argument case labels and comparisons, never mentions in calls or messages."""
    selectors = []
    position = r"\$(?:[1-9]|\{[1-9][0-9]*(?::-)?\})"
    message = None
    for line in text.splitlines():
        if message:
            if (line.lstrip("\t") if message["tabs"] else line) == message["end"]:
                message = None
            continue
        message = re.match(
            r"""\s*cat\s*<<(?P<tabs>-?)\s*(?P<quote>['"]?)(?P<end>\w+)(?P=quote)(?:\s|$)""", line)
        if message:
            continue
        try:
            words = shlex.split(line)
            words = words[:next((i for i, w in enumerate(words) if w.startswith("#")), len(words))]
        except ValueError:
            continue  # Incomplete shell lines do not declare options.
        if not words:
            continue
        if words[0] == "esac":
            if selectors:
                selectors.pop()
            continue
        if len(words) >= 3 and words[0] == "case" and words[2] == "in":
            selectors.append(words[1])
            words = words[3:]
        if selectors and words and ")" in words[0]:
            selector = selectors[-1]
            for label in words[0].partition(")")[0].split("|"):
                if selector.startswith("$SCRIPT:"):
                    prefix, colon, label = label.partition(":")
                    if not colon or prefix not in ("*", caller):
                        continue
                if selector.startswith("$#:"):
                    count, colon, label = label.partition(":")
                    if not colon or not count.isdecimal() or not int(count):
                        continue
                if re.fullmatch(position, selector.removeprefix("$SCRIPT:").removeprefix("$#:")):
                    yield label.removesuffix("=*")
        for i, word in enumerate(words[:-3]):
            if i and words[i-1] not in ("if", "elif", "!", "&&", "||", "while", "then", "{"):
                continue
            if word in ("[", "[[") and words[i+2] in ("=", "==", "!="):
                left, right = words[i+1], words[i+3]
                if re.fullmatch(position, left):
                    yield right
                if re.fullmatch(position, right):
                    yield left


def accepts_option(script, option):
    with open(script, encoding="utf-8") as file:
        source = file.read()
    if script.endswith(".py"):
        return option in python_options(ast.parse(source, filename=script))
    caller = os.path.basename(script)
    if option in shell_options(source, caller):
        return True
    for name in re.findall(r'(?m)^\s*(?:source|\.) +"\$LIB_DIR/([\w-]+\.sh)"', source):
        shared = os.path.join(os.path.dirname(script), name)
        if os.path.isfile(shared):
            with open(shared, encoding="utf-8") as file:
                if option in shell_options(file.read(), caller):
                    return True
    return False


# Retry instructions apply to all three steps, even in a paragraph naming none.
# Keep the expected callers independent of the implementations under test.
SHARED_ARGUMENTS = {
    ("--past-limit", "--because"): ("autotests.sh", "review.sh", "land.sh"),
}


def command_spans(text):
    """Keep wrapped inline commands and explicit links from a switch to its script."""
    fences = re.split(r"(?m)^[ \t]*```[^\n]*$", text)
    for block in fences[1::2]:
        for command in block.replace("\\\n", " ").splitlines():
            try:
                words = shlex.split(command, comments=True)
            except ValueError:
                continue
            if words[:1] == ["env"]:
                words = words[1:]
            while words and re.match(r"[a-zA-Z_]\w*=", words[0]):
                words = words[1:]
            if words and words[0] in ("bash", "python3"):
                words = words[1:]
            if words and re.fullmatch(r"[\w./-]+\.(?:sh|py)", words[0]):
                yield shlex.join(words)
    text = "\n\n".join(fences[::2])
    for paragraph in re.split(r"\n\s*\n|\n(?= *(?:[-*]|\d+\.) )", text):
        owner = None
        line = re.sub(r"\n[ \t]*", " ", paragraph)
        for span in re.findall(r"`([^`]+)`", line):
            if re.search(r"\b[\w-]+\.(?:sh|py)\b", span):
                yield span
                match = re.match(r"(?:python3 |bash )?([\w./-]+\.(?:sh|py))\b", span)
                owner = match[1] if match else None
            elif span.startswith(("/", "git ")):
                owner = None
            elif span.startswith("--"):
                flag = span.split()[0].partition("=")[0]
                if owner:
                    yield f"{owner} {flag}"
                else:
                    for arguments, callers in SHARED_ARGUMENTS.items():
                        if flag in arguments:
                            for caller in callers:
                                yield f"{caller} {flag}"
        for switch, script in re.findall(
                r"`(--[^`]+)` +(?:to|for|with) +`([^` ]+\.(?:py|sh))`", line):
            yield f"{script} {switch}"


def texts_name_what_is_there(world):
    """A command that a text for agents names is there, with the word after it and its options: a
    text that orders what the script refuses stops the work as a script does."""
    standards = os.path.join(world.project, "CodingStandards")
    texts = [os.path.join(standards, "AGENTS.md")]
    for folder in ("standards", ".agents/skills", "templates/agents", "templates/review/lib/prompts",
                   "templates/review/lib"):
        for top, _, names in os.walk(os.path.join(standards, folder)):
            texts += [os.path.join(top, name) for name in names if name.endswith(".md")
                      and (folder != "templates/review/lib" or top.endswith("/lib"))]
    wrong = []
    for text in sorted(texts):
        with open(text, encoding="utf-8") as file:
            spans = command_spans(file.read())
        for span in spans:
            try:
                words = shlex.split(span)
            except ValueError:
                # The span may be prose or an incomplete shell example.
                words = span.split()
            for index, word in enumerate(words):
                called = re.search(r"([\w-]+\.(?:sh|py))\b", word)
                if called:
                    before, name, said = word[:called.start()], called[1], words[index + 1:]
                    break
            else:
                wrong.append(f"{os.path.relpath(text, standards)} has an unreadable command `{span}`")
                continue
            places = [os.path.dirname(text), os.path.join(os.path.dirname(text), "scripts")] \
                if before.endswith("SKILL/") else [os.path.join(standards, "templates/review/project")] \
                if before.endswith(".review/") or name in ("gates.sh", "e2e.sh") else [
                    os.path.join(standards, place) for place in (
                        "templates/review/lib", "tools", "tools/evals", "", ".claude/hooks",
                        "templates/self-improve", "templates/self-improve/tools")] + [os.path.dirname(text)]
            script = next((os.path.join(place, name) for place in places
                           if os.path.isfile(os.path.join(place, name))), None)
            where = f"{os.path.relpath(text, standards)} names `{span}`"
            if not script:
                wrong.append(f"{where}, and there is no such script")
                continue
            # What a comment or a message says of an option is not the script taking it.
            with open(script, encoding="utf-8") as file:
                code = re.sub(r"(?m)^\s*#.*$|^.*\b(echo|printf|refuse|halt|turn|loop|stop)\b.*$",
                              "", file.read())
            for word in said:
                word = word.lstrip("[").removesuffix("]...").removesuffix("]")
                option = word.partition("=")[0]
                if option.startswith("--") and not accepts_option(script, option):
                    wrong.append(f"{where}, and {name} knows no {word}")
            if said and re.fullmatch(r"[a-z][a-z-]+", said[0]) and not re.search(
                    rf"[ (|:\"']{re.escape(said[0])}[)|\"' ]", code):
                wrong.append(f"{where}, and {name} knows no {said[0]}")
    if wrong:
        raise Broken("; ".join(wrong))


def records_stay(world):
    """The owner's files changed beside the task stay in the tree, and stop nothing."""
    world.put("PLAN.md", "# Plan\n")
    world.put("src/app.txt", "two\n")
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    goes("the merge", world.merge())
    if "PLAN.md" in world.merged_files():
        raise Broken("a file of the owner is merged without their word")
    if not os.path.exists(os.path.join(world.project, "PLAN.md")):
        raise Broken("a file of the owner is lost")


# The ways that must end before the merge -------------------------------------------------------

def stopped(result, step):
    if not result[0]:
        raise Broken(f"{step} lets it through")


def to_merge(world):
    """Goes on until a step stops it; what stops it is the result."""
    for run in (world.land, world.check_work, world.merge):
        code, said = run()
        if code:
            return code, said
    return 0, ""


def outside_scope(world):
    world.put("src/app.txt", "two\n")
    world.put("other/x.txt", "x\n")
    stopped(to_merge(world), "a file of another task:")


def setting_by_hand(world):
    world.put("src/app.txt", "two\n")
    world.settings(ASK_AFTER_RUNS="99")
    world.git("add", "-f", ".review/land.conf")
    goes("the landing", world.land())
    world.git("commit", "-qam", "T-001: a setting\n\nTask-Id: T-001")
    world.step("publish.sh", "--task-file", ".review/current-task.json")
    stopped(to_merge_after_landing(world), "a setting changed by hand:")


def past_the_loop(world):
    world.put("src/app.txt", "two\n")
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    world.put("src/app.txt", "three\n")
    world.git("commit", "-qam", "past the loop")
    stopped(world.merge(), "a commit the loop did not make:")


def to_merge_after_landing(world):
    for run in (world.check_work, world.merge):
        code, said = run()
        if code:
            return code, said
    return 0, ""


def before_review(world, what):
    stopped(to_merge(world), what)
    if any(entry.startswith("$ review.sh") for entry in world.log):
        raise Broken(f"{what} a review reads it all the same")


def red_gate(world):
    world.put("src/app.txt", "two\n")
    world.put(".review/gates.sh", GATES % "fail", executable=True)
    before_review(world, "a red check:")


def red_test(world):
    world.put("src/app.txt", "two\n")
    world.put(".review/e2e.sh", E2E % '<failure message=\\"no\\"/>', executable=True)
    before_review(world, "a red end-to-end test:")


def no_review(world):
    world.put("src/app.txt", "two\n")
    goes("the landing", world.land())
    stopped(world.merge(), "work nobody reviewed:")


def failed_qa(world):
    world.put("src/app.txt", "two\n")
    goes("the landing", world.land())
    goes("the check of the work", world.check_work())
    world.qa([{"case": "TC-001", "what": "it does not open"}])
    stopped(world.merge(), "work that failed /qa:")


def other_work(world):
    write(os.path.join(world.root, "asked.json"), json.dumps(
        {"asked": [{"thing": "it", "state": "missing", "whose": "asker", "where": "a"}]}))
    world.put("src/app.txt", "two\n")
    stopped(to_merge(world), "work that is not what was asked:")


WAYS = {
    "every stop names a next step": every_stop, "one source of names": one_source_of_names,
    "the texts name what is there": texts_name_what_is_there,
    **{f"the level {name}": level(name) for name in ("off", "on", "push", "pr")},
    **{f"the level {name}, other settings": level(name, True)
       for name in ("off", "on", "push", "pr")},
    "other settings": other_settings, "records stay": records_stay,
    "an update of the standards": update, "an update after a task": update_after, "a second landing": again, "two tasks": next_task,
    **{f"findings, {threshold}, {name}": finding(threshold, name)
       for threshold in SEVERITIES for name in ("merge", "push")},
    "the base moves": base_moves,
    "the base is taken in": lambda world: base_moves(world, taken_in=True),
    "no network at the landing": no_network("landing"),
    "no network at the check": no_network("check"), "no network at the merge": no_network("merge"),
    "stops: another task's file": outside_scope, "stops: a setting by hand": setting_by_hand,
    "stops: past the loop": past_the_loop, "stops: a red check": red_gate,
    "stops: a red test": red_test, "stops: no review": no_review,
    "stops: failed /qa": failed_qa, "stops: not what was asked": other_work,
}


# What happens between the steps is tried on a change that holds every act on every kind of file.
WITH_EVERY_FILE = ("an update after a task", "a second landing", "two tasks", "the base moves", "the base is taken in",
                   "no network at the landing", "no network at the check",
                   "no network at the merge")


def try_way(standards, folder, name):
    root = tempfile.mkdtemp(dir=folder)
    if name in WITH_EVERY_FILE:
        world = files_way(standards, root, every_file(World(
            standards, tempfile.mkdtemp(dir=folder))))[0]
    else:
        world = World(standards, root)
    before = world.merged_files()
    try:
        WAYS[name](world)
        if name.startswith("stops") and world.merged_files() != before:
            raise Broken("it is merged all the same")
        return []
    except Broken as broken:
        return [(name, str(broken), world.log)]


def check_workers():
    return runpy.run_path(os.path.join(HERE, "check_workers.py"))


def progress_for(directory, roots, report):
    """Bind even direct invocations to the actual snapshots, independent of the directory name."""
    if directory is None:
        return None
    digest = hashlib.sha256()
    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    def failed(error):
        raise error
    add(report.encode())
    add(sys.version.encode())
    for root in roots:
        add(b"root")
        for parent, directories, files in os.walk(root, onerror=failed):
            directories[:] = sorted(set(directories) - {".git", "__pycache__"})
            for name in sorted(directories + files):
                if name in {".git", "__pycache__"}:
                    continue
                path = Path(parent, name)
                add(os.fsencode(path.relative_to(root)))
                add(str(path.lstat().st_mode).encode())
                if path.is_symlink():
                    add(os.fsencode(os.readlink(path)))
                elif path.is_file():
                    add(path.read_bytes())
    Path(directory).mkdir(exist_ok=True)
    return Path(directory) / digest.hexdigest()


def checked(progress, phase, name, job, passed):
    """Store completed steps separately from the whole gate verdict."""
    if progress is None:
        return job()
    root = Path(progress)
    root.mkdir(exist_ok=True)
    identity = json.dumps([root.name, phase, name]).encode()
    record = root / hashlib.sha256(identity).hexdigest()
    if record.is_file() and record.read_bytes() == identity:
        print(f"Resuming: {phase} already passed: {name}", flush=True)
        return passed
    result = job()
    if result == passed:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
            out.write(identity)
        os.replace(out.name, record)
    return result


def try_all(standards, only=None, quick=False, progress=None):
    """Every way, side by side; what does not hold, as (what, why, the output of its steps)."""
    folder = os.path.realpath(tempfile.mkdtemp(prefix="whole-way-"))
    workers = check_workers()

    def run(name, job, *args):
        # A fault probe's --only --quick child runs inside its parent's slot.
        if quick and only and len(only) == 1 and workers["inherited"]():
            return job(*args)
        def execute():
            with workers["worker"]():
                return job(*args)
        return checked(progress, "base checker", name, execute, [])

    def files():
        sample = World(standards, tempfile.mkdtemp(dir=folder))
        return halved(standards, folder, every_file(sample), quick)

    try:
        with concurrent.futures.ThreadPoolExecutor(workers["capacity"]()) as pool:
            tries = {}
            if only is None or "files" in only:
                tries[pool.submit(run, "files", files)] = "files"
            for name in WAYS:
                if only is None or name in only:
                    tries[pool.submit(run, name, try_way, standards, folder, name)] = name
            found = []
            for done in concurrent.futures.as_completed(tries):
                result = done.result()
                print(f"{'ok  ' if not result else 'FAIL'}  {tries[done]}", flush=True)
                found += result
            return found
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def broken(standards, folder, fault):
    """A copy of the standards with one fault put back."""
    _, script, right, wrong = fault
    copy = tempfile.mkdtemp(dir=folder)
    shutil.copytree(standards, copy, symlinks=True, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".git", "__pycache__"))
    path = os.path.join(copy, "templates/review/lib", script)
    with open(path, encoding="utf-8") as file:
        text = file.read()
    if text.count(right) != 1:
        return None
    write(path, text.replace(right, wrong))
    return copy


# These two preflight checks read only the top-level shell scripts and update.sh.
# Run their injected faults on those exact inputs, with no synthetic project or git history.
SHELL_PROBES = {key for key, fn in WAYS.items() if fn in (every_stop, one_source_of_names)}


def shell_inputs(standards):
    lib = Path(standards, "templates/review/lib")
    paths = [Path(standards, "update.sh"), *sorted(lib.glob("*.sh"))]
    if any(path.is_symlink() or not path.is_file() for path in paths):
        return None
    return tuple((str(path.relative_to(standards)), path.read_bytes()) for path in paths)


def prove(standards, faults, check=os.path.abspath(__file__), progress=None, phase="faults",
          shared=None):
    """The faults that this copy of the check does not see when they are put back."""
    folder = os.path.realpath(tempfile.mkdtemp(prefix="whole-way-faults-"))

    workers = check_workers()

    inputs = shell_inputs(standards) if shared is not None else None

    def unseen(name):
        def execute():
            with workers["worker"]() as slot:
                return probe(name, slot.fileno())
        return checked(progress, phase, name, execute, None)

    def probe(name, fd):
        way, script, right, wrong = faults[name]
        if inputs and way in SHELL_PROBES and Path(script).name == script and script.endswith(".sh"):
            copy = Path(tempfile.mkdtemp(dir=folder))
            for path, data in inputs:
                (copy / path).parent.mkdir(parents=True, exist_ok=True)
                (copy / path).write_bytes(data)
            target = copy / "templates/review/lib" / script
            if not right or target.read_text().count(right) != 1:
                return "fault target is missing or ambiguous"
            target.write_text(target.read_text().replace(right, wrong))
            key = (way, tuple((path, (copy / path).read_bytes()) for path, _ in inputs))
            if key in shared:
                return None
            done = subprocess.run([sys.executable, check, "--standards", copy, "--shell-probe", way],
                                  capture_output=True, text=True)
            if done.returncode == 1 and done.stdout == f"FAIL  {way}\n":
                shared.add(key)
                return None
            return f"not seen on: {way} {done.stderr[-300:]}"
        copy = broken(standards, folder, faults[name])
        if copy is None:
            return "its text is not in the scripts any more: renew it in tools/faults.py"
        done = subprocess.run([sys.executable, check, "--standards", copy, "--only",
                               faults[name][0], "--quick"], capture_output=True, text=True,
                              pass_fds=(fd,), env=dict(os.environ, STANDARDS_PROBE_FD=str(fd)))
        seen = done.returncode == 1 and f"FAIL  {faults[name][0]}\n" in done.stdout
        return None if seen else f"not seen on: {faults[name][0]} {done.stderr[-300:]}"

    try:
        with concurrent.futures.ThreadPoolExecutor(workers["capacity"]()) as pool:
            missed = []
            for name, why in zip(faults, pool.map(unseen, faults)):
                print(f"{'FAIL' if why else 'ok  '}  seen when put back: {name}"
                      + (f" — {why}" if why else ""), flush=True)
                missed += [name] if why else []
            return missed
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def asks_of_user(standards):
    """How many places of the loop's scripts turn to the user."""
    lib, found = os.path.join(standards, "templates/review/lib"), 0
    for name in os.listdir(lib):
        if name.endswith((".sh", ".py")) and name != "selftest.sh":
            with open(os.path.join(lib, name), encoding="utf-8") as file:
                found += len(re.findall(r"(?:turn |^\s*|\" )user:[a-z-]+ \"", file.read(), re.M))
    return found


def load(path, name):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def same(one, other, name):
    with open(os.path.join(one, name), "rb") as first, open(os.path.join(other, name), "rb") as two:
        return (os.fstat(first.fileno()).st_mode == os.fstat(two.fileno()).st_mode
                and first.read() == two.read())


def cases_of(standards):
    """The cases of the scripts' own test, by what each says."""
    with open(os.path.join(standards, "templates/review/lib/selftest.sh"), encoding="utf-8") as file:
        return set(re.findall(r'^ *(?:check|holds|says|never_says) "([^"]+)"', file.read(), re.M))


def says_why(result, case):
    """Whether the result names the case with a reason after it: <case> — <three words or more>."""
    return re.search(re.escape(case) + r"\W*[—:-]\s*\w+(\W+\w+){2,}", result) is not None


def changed_ways(previous, candidate, ways):
    """Repeat only isolated scenario bodies and their callers. None means the full second pass."""
    def names(node):
        return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)} | {
            part.attr for part in ast.walk(node) if isinstance(part, ast.Attribute)}

    def split(path):
        with open(path, encoding="utf-8") as file:
            module = ast.parse(file.read(), path)
        # Indirect lookup can hide a second caller of a changed helper.
        if names(module) & {"globals", "locals", "vars", "eval", "exec", "__import__"}:
            return None
        # A computed attribute can resolve a scenario or helper by name. Allow only
        # static metadata reads used by the parser and the checker itself.
        metadata = {node.func for node in ast.walk(module)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "getattr" and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in {"attr", "type_params", "stdlib_module_names", "SHELL_PROBES"}}
        membership = {node.comparators[0] for node in ast.walk(module)
                      if isinstance(node, ast.Compare) and len(node.ops) == 1
                      and isinstance(node.ops[0], ast.In)}
        for node in ast.walk(module):
            if isinstance(node, ast.Name) and node.id == "getattr" and node not in metadata:
                return None
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                # Only direct module-level standard library imports have known bindings.
                modules = ([node.module] if isinstance(node, ast.ImportFrom)
                           else [alias.name for alias in node.names])
                if node not in module.body or any(
                        not name or name.split(".")[0] not in getattr(sys, "stdlib_module_names", ())
                        or name == "__main__" for name in modules):
                    return None
                if isinstance(node, ast.ImportFrom) and (node.level or node.module == "sys"):
                    return None
            if isinstance(node, ast.Attribute):
                if node.attr in {"__dict__", "__globals__", "f_globals", "import_module",
                                 "getmodule", "_getframe", "currentframe", "__getattribute__"}:
                    return None
                if node.attr == "modules" and node not in membership:
                    return None
        # Module self-reference lets a scenario dispatch by a computed name.
        if any("__name__" in {node.id for node in ast.walk(part) if isinstance(node, ast.Name)}
               for part in module.body if not isinstance(part, ast.If)):
            return None
        functions, imports, shared, order = {}, set(), [], []
        # Preserve execution order, including the position of declarations relative to
        # registry construction and main(). Only the import preamble may gain imports.
        preamble = True
        for index, part in enumerate(module.body):
            if index and not isinstance(part, (ast.Import, ast.ImportFrom)):
                preamble = False
            if isinstance(part, ast.If) and part is not module.body[-1]:
                return None
            if isinstance(part, ast.FunctionDef) and not (part.decorator_list or part.returns
                    or part.args.defaults or part.args.kwonlyargs or getattr(part, "type_params", ())
                    or any(arg.annotation for arg in ast.walk(part.args) if isinstance(arg, ast.arg))):
                if part.name in functions:
                    return None
                functions[part.name] = part
                order.append(("binding", part.name))
            elif (isinstance(part, ast.Assign) and len(part.targets) == 1
                  and isinstance(part.targets[0], ast.Name) and isinstance(part.value, ast.Dict)
                  and all(isinstance(item, (ast.Dict, ast.Tuple, ast.Constant, ast.Load))
                          for item in ast.walk(part.value))):
                key = part.targets[0].id
                if key in functions:
                    return None
                functions[key] = part
                order.append(("binding", key))
            elif (isinstance(part, ast.Import) and len(part.names) == 1
                  and not part.names[0].asname and part.names[0].name in sys.modules
                  and part.names[0].name in getattr(sys, "stdlib_module_names", ())):
                if not preamble or part.names[0].name in imports:
                    return None
                imports.add(part.names[0].name)
                order.append(("import", part.names[0].name))
            else:
                shared.append(part)
                order.append(("shared", ast.dump(part)))
        return functions, imports, shared, order

    old, new = split(previous), split(candidate)
    if not old or not new:
        return None
    left, before, common, original = old
    right, after, _, current = new
    if not before <= after:
        return None
    existing = set(original)
    if original != [entry for entry in current if entry[0] == "shared" or entry in existing]:
        return None
    changed = {k for k in right if k not in left or ast.dump(left[k]) != ast.dump(right[k])}
    added = after - before
    if added & (left.keys() | right.keys()) or not changed:
        return None
    changed.update(added)
    # A new binding must not shadow a builtin or any global the old code read.
    introduced = changed - left.keys()
    if any(introduced & names(node) for node in [*common, *left.values()]):
        return None
    # A name reaching setup, the runner, or a factory cannot be isolated by scenario.
    # Dispatch through a registry or another runner can hide any scenario as a callee.
    runners = {"main", "try_way", "try_all", "gate", "prove"}
    if any(names(fn) & (runners | {"WAYS", "SHELL_PROBES"}) for key, fn in right.items()
           if key not in runners):
        return None
    direct = {fn.__name__ for fn in ways.values() if fn.__name__ in left}
    while True:
        callers = {k for k, fn in right.items() if names(fn) & changed}
        if callers <= changed:
            break
        changed.update(callers)
    if changed & {"main", "try_way", "try_all", "halved", "gate", "prove", "broken"}:
        return None
    for part in common:
        if isinstance(part, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WAYS"
                                                for t in part.targets):
            # A bare function value is a direct scenario. Factories and lambdas are shared.
            if not isinstance(part.value, ast.Dict):
                return None
            for value in part.value.values:
                if isinstance(value, ast.Name) and value.id in direct:
                    continue
                if names(value) & changed:
                    return None
        elif names(part) & changed:
            return None
    selected = [key for key, fn in ways.items() if fn.__name__ in changed]
    return selected or None


def run_candidate(command, expected):
    """The base counts actual completed callbacks, independently of printed lines."""
    with tempfile.TemporaryDirectory() as tmp:
        receipt = Path(tmp, "completed.json")
        observer = Path(__file__).with_name("observe_checks.py").resolve()
        result = subprocess.run([command[0], "-B", observer, receipt, *command[1:]])
        if result.returncode or not receipt.is_file():
            return 1
        if json.loads(receipt.read_text()) != sorted(expected):
            print("Incomplete, failed or duplicate scenario results", flush=True)
            return 1
        return 0


def gate(change, result="", progress=None):
    """What speaks against the changed standards, for the check that was there before them."""
    here, against = os.path.dirname(HERE), []
    progress = progress_for(progress, (here, change), result)
    faults = load(os.path.join(HERE, "faults.py"), "mine").FAULTS
    its_faults = load(os.path.join(change, "tools/faults.py"), "its").FAULTS
    its_check = os.path.join(change, "tools/whole-way.py")
    print("── the ways, by the check as it was", flush=True)
    against += [f"{what}: {why}" for what, why, _ in try_all(change, None, False, progress)]
    def unchanged(name):
        return (os.path.isfile(os.path.join(here, name))
                and os.path.isfile(os.path.join(change, name)) and same(here, change, name))

    helper = "tools/check_workers.py"
    absent = all(not os.path.exists(os.path.join(root, helper)) for root in (here, change))
    runner_same = unchanged("tools/stand-ins/gh") and (absent or unchanged(helper))
    shared = None
    checker_changed = not runner_same or not unchanged("tools/whole-way.py")
    repeat = None
    if checker_changed:
        new = load(its_check, "new")
        gone = [name for mine, its in ((WAYS, new.WAYS), (ACTS, new.ACTS), (NAMES, new.NAMES))
                for name in mine if name not in its]
        if gone:
            against.append("the check tries less than before: " + ", ".join(gone))
        print("── the ways, by the changed check", flush=True)
        if not against and runner_same:
            repeat = changed_ways(os.path.join(HERE, "whole-way.py"), its_check, WAYS)
        if repeat:
            print(f"Repeat {len(repeat)} of {len(WAYS)+1} ways: {', '.join(repeat)}", flush=True)
        command = [sys.executable, its_check, "--standards", change]
        for name in repeat or ():
            command.extend(["--only", name])
        expected = repeat or ["files", *new.WAYS]
        if checked(progress, "candidate checker", expected, lambda: run_candidate(command, expected), 0):
            against.append("the changed check does not pass its own standards")
    # Even a fault-only edit must still catch the old mutation. An unchanged checker
    # already tries identical mutations on the candidate below.
    prior = faults if checker_changed else {
        key: fault for key, fault in faults.items() if its_faults.get(key) != fault}
    if not checker_changed or (repeat and not SHELL_PROBES.intersection(repeat)
                               and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES):
        shared = set()
    if prior:
        print("── the faults of before, by the changed check", flush=True)
        missed = prove(here, prior, its_check, progress, "base faults", shared)
        against += [f"the changed check does not see: {name}" for name in missed]
    # A fault goes only with its script.
    if gone := sorted(name for name in set(faults) - set(its_faults) if os.path.exists(
            os.path.join(change, "templates/review/lib", faults[name][1]))):
        against.append("faults are no longer looked for: " + ", ".join(gone))
    silent = sorted(case for case in cases_of(here) - cases_of(change) if not says_why(result, case))
    if silent:
        against.append("the self-test has lost cases; the result of the change names each with its "
                       "reason, <case> — <why>: " + "; ".join(silent))
    print("── the faults put back into the changed standards", flush=True)
    against += [f"a fault is not seen: {name}"
                for name in prove(change, its_faults, its_check, progress, "candidate faults", shared)]
    asks = asks_of_user(change)
    if asks > USER_ASKS:
        against.append(f"the scripts turn to the user in {asks} places, and may in {USER_ASKS}: a "
                       "new stop is the loop's own, and says what the loop does next")
    return against


def main():
    parser = argparse.ArgumentParser(usage=__doc__.split("Usage: ")[1].split("Exit:")[0])
    parser.add_argument("--standards", default=os.path.dirname(HERE))
    parser.add_argument("--only", action="append")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--prove", action="store_true")
    parser.add_argument("--gate")
    parser.add_argument("--result")
    parser.add_argument("--progress")
    parser.add_argument("--shell-probe", choices=sorted(SHELL_PROBES))
    options = parser.parse_args()
    standards = os.path.abspath(options.standards)
    if options.shell_probe:
        try:
            WAYS[options.shell_probe](SimpleNamespace(lib=os.path.join(standards, "templates/review/lib")))
        except Broken:
            print(f"FAIL  {options.shell_probe}")
            sys.exit(1)
        sys.exit(0)
    if options.prove:
        faults = load(os.path.join(standards, "tools/faults.py"), "faults").FAULTS
        sys.exit(1 if prove(standards, faults) else 0)
    if options.gate:
        result = ""
        if options.result:
            with open(options.result, encoding="utf-8") as file:
                result = file.read()
        against = gate(os.path.abspath(options.gate), result, options.progress)
        print("\n".join(f"AGAINST  {line}" for line in against) or "THE WHOLE WAY HOLDS")
        sys.exit(1 if against else 0)
    for name in options.only or ():
        if name != "files" and name not in WAYS:
            sys.exit(f"no such way: {name}; there are: files, {', '.join(WAYS)}")
    found = try_all(standards, options.only, options.quick)
    for what, why, log in found:
        print(f"\n{what}\n  {why}")
        if options.full:
            print("\n".join("    " + line for line in "\n".join(log).splitlines()))
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
