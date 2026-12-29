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
import fnmatch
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
from threading import Lock
from traceback import format_exception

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


class Snapshot:
    """One immutable input per try_all. Only the completed bare history is copied to workers."""

    def __init__(self, source, folder):
        self.source, self.folder = source, folder
        self.lock = Lock()
        self.history = None

    def copy_to(self, world):
        with self.lock:
            if self.history is None:
                root = tempfile.mkdtemp(dir=self.folder)
                self.history = world.build_history(self.source, root)
            origin, old, new = self.history
        destination = os.path.join(world.root, "s.git")
        shutil.copytree(origin, destination, symlinks=True)
        return destination, old, new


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
        if isinstance(standards, Snapshot):
            self.origin, self.old, self.new = standards.copy_to(self)
        else:
            self.origin, self.old, self.new = self.build_history(standards, self.root)

    def build_history(self, standards, root):
        """Two revisions: each template has one line less in the first, so an update carries all."""
        author, origin = os.path.join(root, "author"), os.path.join(root, "s.git")
        shutil.copytree(standards, author, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.git("init", "-q", cwd=author)
        self.git("add", "-Af", cwd=author)
        self.git("commit", "-qm", "now", cwd=author)
        now = self.git("rev-parse", "HEAD", cwd=author)
        templates = []
        for folder in ("templates/review/project", "templates/agents"):
            for top, _, names in os.walk(os.path.join(author, folder)):
                templates += [os.path.join(top, name) for name in names]
        for path in templates:
            with Path(path).open(encoding="utf-8") as file:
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
        self.git("init", "-q", "--bare", origin, cwd=root)
        # Only the disposable receiver must stay still once the push returns.
        # Neither the source configuration nor the workers' copies are modified.
        self.git("push", "-q", "--receive-pack=git -c receive.autogc=false receive-pack",
                 origin, second + ":refs/heads/main", cwd=author)
        return origin, first, second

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
        with Path(path).open(encoding="utf-8") as file:
            text = file.read()
        for key, value in values.items():
            text, found = re.subn(rf"(?m)^{key}=.*$", f"{key}={value}", text)
            text += "" if found else f"{key}={value}\n"
        write(path, text)

    def write_work(self, text):
        self.text = text
        self.put("src/app.txt", text + "\n")

    def push_upstream(self, remote, branch):
        self.git("push", "-q", "-u", remote, branch)
        self.remote_branch = f"{remote}/{branch}"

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
                with Path(meta).open(encoding="utf-8") as file:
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
    with Path(path).open("w", encoding="utf-8") as file:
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
    with Path(world.shown).open(encoding="utf-8", errors="replace") as file:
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
    with Path(world.project, path).open("wb") as file:
        file.write(bytes(range(256)) * 4)


def edit(world, path):
    with Path(world.project, path).open("a", encoding="utf-8") as file:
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


def staged(world, *paths):
    for path in paths:
        edit(world, path)
    world.git("--literal-pathspecs", "add", "--", *paths)
    for path in paths:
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


def apply_actions(world, work):
    # Generated cases each own a path. Keep sequential semantics for repeated paths.
    work = list(work)
    independent = len({path for _, path in work}) == len(work)
    batch = []
    for act, path in work:
        if independent and act == "staged":
            batch.append(path)
        elif act == "add":
            world.put(path, "new\n")
        else:
            ACTS[act](world, path)
    if batch:
        ACTS["staged"](world, *batch)


def prepare_files(world, work):
    for act, path in work:
        if act != "add" and not os.path.exists(os.path.join(world.project, path)):
            world.put(path + ("/in.txt" if act == "file again" else ""), f"{path}\n")
    world.git("add", "-A")
    if world.git("status", "--porcelain"):
        world.git("commit", "-qm", "the files")
        world.git("push", "-q", "origin", "main")
    world.put("src/app.txt", "two\n")
    apply_actions(world, work)


def files_way(standards, root, work):
    world = World(standards, root)
    prepare_files(world, work)
    return world, lambda: whole(world)


def halved(standards, folder, work, quick=False):
    """Which of these files a way cannot take: all at once, then by halves."""
    root = tempfile.mkdtemp(dir=folder)
    world, way = files_way(standards, root, work)
    try:
        way()
        return []
    except Broken as broken:
        # A failed mutation is already identified. Only real failures need
        # bisection. Run the initial check in the same mode as its control.
        if quick or check_workers()["inherited"]():
            return [("files", str(broken), world.log)]
        if len(work) == 1:
            return [("files", f"{work[0][0]}: {work[0][1]}: {broken}", world.log)]
        middle = len(work) // 2
        # Both halves already run inside the files scenario's one worker.
        found, errors = [], []
        combined = ("files", f"{len(work)} files together: {broken}", world.log)
        for half in (work[:middle], work[middle:]):
            try:
                found.extend(halved(standards, folder, half))
            except (Exception, SystemExit) as error:
                errors.append(error)
            except BaseException as interrupt:
                report_during_failure(interrupt, report_failures, found + [combined], True)
                for earlier in errors:
                    report_during_failure(interrupt, announce, f"files: {earlier}")
                raise
        found.append(combined)
        if errors:
            report_failures(found, True)
            for other in errors[1:]:
                announce(f"files: {other}", flush=True)
            if isinstance(errors[0], OSError):
                details = ["".join(format_exception(error)) for error in errors]
                details.extend(f"{name}: {reason}\n{log}" for name, reason, log in found)
                raise RuntimeError("\n".join(details)) from errors[0]
            raise errors[0]
        return found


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


def take_in_base(world):
    base_moves(world, taken_in=True)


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
            world.write_work(f"{verdict} {severity}")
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
            world.write_work(f"{verdict} {severity}, mended")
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
    with Path(world.project, ".review/land.conf").open(encoding="utf-8") as file:
        known = re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", file.read())
    if untried := sorted(set(known) - set(SETTINGS)):
        raise Broken("settings no way tries: " + ", ".join(untried))
    world.git("branch", "-m", "main", "trunk")
    world.git("remote", "rename", "origin", "upstream")
    expected = {**SETTINGS, "LANDING": landing, "DEVICE_LOCK_DIR": os.path.join(world.root, "devices")}
    world.settings(**expected)
    with Path(world.project, ".review/land.conf").open(encoding="utf-8") as file:
        written = dict(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=(.*)$", file.read()))
    if missing := sorted(key for key, value in expected.items() if written.get(key) != value):
        raise Broken("alternate settings were not written: " + ", ".join(missing))
    world.put("PLAN.md", "# Plan\n")
    world.put(".review/review-policy.md", "# Policy\n")
    world.git("add", "-A")
    world.git("commit", "-qm", "settings")
    world.push_upstream("upstream", "trunk")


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


STOP_EXCLUDED = ("common.sh", "task-run.sh", "selftest.sh", "standstill.sh", "update.sh")
NAMES_EXCLUDED = ("common.sh", "selftest.sh")


def every_stop(world):
    """No script may end with an error and no next step: read in the scripts, for the ends no way
    comes to. Each that the loop runs calls names_next_step, and a trap of its own keeps it."""
    for name in [*sorted(os.listdir(world.lib)), "../../../update.sh"]:
        # Read by others, called by none: common.sh and task-run.sh. Not of the loop: its own test,
        # a hook that always ends with 0, and the hand-over to update.sh.
        if not name.endswith(".sh") or name in STOP_EXCLUDED:
            continue
        with Path(world.lib, name).open(encoding="utf-8") as file:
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
        if not name.endswith(".sh") or name in NAMES_EXCLUDED:
            continue
        with Path(world.lib, name).open(encoding="utf-8") as file:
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


def shell_options(text, caller, commands):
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
                    if colon and commands is not None and selector in ("$#:$1", "$#:${1}", "$#:${1:-}"):
                        commands.add((count, label))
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


def option_sources(source):
    return re.findall(r'(?m)^\s*(?:source|\.) +"\$LIB_DIR/([\w-]+\.sh)"', source)


def accepts_option(script, option):
    source = Path(script).read_text(encoding="utf-8")
    if script.endswith(".py"):
        return option in python_options(ast.parse(source, filename=script))
    caller = os.path.basename(script)
    if option in shell_options(source, caller, None):
        return True
    for name in option_sources(source):
        shared = os.path.join(os.path.dirname(script), name)
        if os.path.isfile(shared):
            if option in shell_options(Path(shared).read_text(encoding="utf-8"), caller, None):
                return True
    return False


# Retry instructions apply to all three steps, even in a paragraph naming none.
# Keep the expected callers independent of the implementations under test.
SHARED_ARGUMENTS = {
    ("--past-limit", "--because"): ("autotests.sh", "review.sh", "land.sh"),
}


def document_commands(text):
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
                yield shlex.join(words), None
    text = "\n\n".join(fences[::2])
    for paragraph in re.split(r"\n\s*\n|\n(?= *(?:[-*]|\d+\.) )", text):
        owner = None
        line = re.sub(r"\n[ \t]*", " ", paragraph)
        for span in re.findall(r"`([^`]+)`", line):
            if re.search(r"\b[\w-]+\.(?:sh|py)\b", span):
                yield span, None
                match = re.match(r"(?:python3 |bash )?([\w./-]+\.(?:sh|py))\b", span)
                owner = match[1] if match else None
            elif span.startswith(("/", "git ")):
                owner = None
            elif span.startswith("--"):
                flag = span.split()[0].partition("=")[0]
                if owner:
                    yield f"{owner} {flag}", None
                else:
                    yield None, flag
        for switch, script in re.findall(
                r"`(--[^`]+)` +(?:to|for|with) +`([^` ]+\.(?:py|sh))`", line):
            yield f"{script} {switch}", None


def command_spans(text):
    for span, flag in document_commands(text):
        if span is not None:
            yield span
        else:
            for arguments, callers in SHARED_ARGUMENTS.items():
                if flag in arguments:
                    for caller in callers:
                        yield f"{caller} {flag}"


def reference_texts(standards):
    texts = [os.path.join(standards, "AGENTS.md")]
    for folder in ("standards", ".agents/skills", "templates/agents", "templates/review/lib/prompts",
                   "templates/review/lib"):
        for top, _, names in os.walk(os.path.join(standards, folder)):
            texts += [os.path.join(top, name) for name in names if name.endswith(".md")
                      and (folder != "templates/review/lib" or top.endswith("/lib"))]
    return texts


def texts_name_what_is_there(world):
    """A command that a text for agents names is there, with the word after it and its options: a
    text that orders what the script refuses stops the work as a script does."""
    standards = str(Path(world.lib).parents[2])
    texts = reference_texts(standards)
    wrong = []
    for text in sorted(texts):
        spans = command_spans(Path(text).read_text(encoding="utf-8"))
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
            code = re.sub(r"(?m)^\s*#.*$|^.*\b(echo|printf|refuse|halt|turn|loop|stop)\b.*$",
                          "", Path(script).read_text(encoding="utf-8"))
            for word in said:
                word = word.lstrip("[").removesuffix("]...").removesuffix("]")
                option = word.partition("=")[0]
                if option.startswith("--") and not accepts_option(script, option):
                    wrong.append(f"{where}, and {name} knows no {word}")
            if said and re.fullmatch(r"[a-z][a-z-]+", said[0]):
                commands = set()
                if script.endswith(".sh") and "$#:" in code:
                    list(shell_options(code, name, commands))
                # A partial dispatcher does not own every command.
                patterns = [count for count, pattern in commands if fnmatch.fnmatchcase(said[0], pattern)]
                if patterns:
                    known = any(fnmatch.fnmatchcase(str(len(said)), count) for count in patterns)
                else:
                    known = re.search(rf"""[ (|:"']{re.escape(said[0])}[)|"' ]""", code)
                if not known:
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


STOP_WAY = "every stop names a next step"
NAMES_WAY = "one source of names"
TEXT_WAY = "the texts name what is there"
WAYS = {
    STOP_WAY: every_stop, NAMES_WAY: one_source_of_names,
    TEXT_WAY: texts_name_what_is_there,
    **{f"the level {name}": level(name) for name in ("off", "on", "push", "pr")},
    **{f"the level {name}, other settings": level(name, True)
       for name in ("off", "on", "push", "pr")},
    "other settings": other_settings, "records stay": records_stay,
    "an update of the standards": update, "an update after a task": update_after, "a second landing": again, "two tasks": next_task,
    **{f"findings, {threshold}, {name}": finding(threshold, name)
       for threshold in SEVERITIES for name in ("merge", "push")},
    "the base moves": base_moves,
    "the base is taken in": take_in_base,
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
    if name in SHELL_PROBES or name in TEXT_PROBES:
        # The same source assertions run against clean and deliberately broken inputs.
        try:
            WAYS[name](SimpleNamespace(lib=os.path.join(standards, "templates/review/lib"),
                                       project=os.path.dirname(standards)))
            return []
        except Broken as broken:
            return [(name, str(broken), [])]
    world = World(standards, tempfile.mkdtemp(dir=folder))
    if name in WITH_EVERY_FILE:
        prepare_files(world, every_file(world))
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


def checked_walk(root):
    def failed(error):
        raise error
    return os.walk(root, onerror=failed)


def snapshot_key(roots, report=""):
    """Identify the files copied to the fixture, including modes and symlink targets."""
    digest = hashlib.sha256()
    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    add(report.encode())
    add(sys.version.encode())
    for root in roots:
        add(b"root")
        for parent, directories, files in checked_walk(root):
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
    return digest.hexdigest()


def progress_for(directory, roots, report):
    if directory is None:
        return None
    Path(directory).mkdir(exist_ok=True)
    return Path(directory) / snapshot_key(roots, report)


def fault_key(root, checker, faults):
    # The fixture is a complete copy. The candidate runs the probes and the
    # trusted base observes them. A report affects the gate, not these probes.
    return snapshot_key([root, HERE, Path(checker).parent], json.dumps(faults, sort_keys=True))


def trusted_probe_tools(base_tools, candidate):
    """A different reader could consult files outside its own tools directory."""
    tools = Path(candidate) / "tools"
    for root in (Path(base_tools), tools):
        if not root.is_dir() or root.is_symlink():
            return False
        for parent, directories, files in checked_walk(root):
            if any((Path(parent) / name).is_symlink() for name in directories + files):
                return False
    return snapshot_key([tools]) == snapshot_key([base_tools])


def verified_faults(cache, key):
    if not cache:
        return False
    record = Path(cache) / key
    return record.is_file() and not record.is_symlink() and record.read_bytes() == key.encode()


def checked(progress, phase, name, job, passed):
    """Store completed steps separately from the whole gate verdict."""
    if progress is None:
        return job()
    root = Path(progress)
    root.mkdir(exist_ok=True)
    identity = json.dumps([root.name, phase, name]).encode()
    record = root / hashlib.sha256(identity).hexdigest()
    if record.is_file() and record.read_bytes() == identity:
        announce(f"Resuming: {phase} already passed: {name}", flush=True)
        return passed
    result = job()
    if result == passed:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
            out.write(identity)
        os.replace(out.name, record)
    return result


def retry_hint(history, phase, name, failed=None):
    """Hints can only change order, never membership or proof of a pass."""
    if not history:
        return False
    key = hashlib.sha256(json.dumps([phase, name]).encode()).hexdigest()
    marker = Path(history) / ("retry-" + key)
    try:
        if failed is None:
            return marker.is_file()
        if failed:
            marker.parent.mkdir(exist_ok=True, parents=True)
            marker.touch(exist_ok=False)
        else:
            marker.unlink(missing_ok=True)
    except OSError:
        return False


def announce(message, *, diagnostic=False, flush=True):
    """Losing a progress stream must not interrupt the underlying checks."""
    try:
        if diagnostic or sys.stdout is None:
            print(message, file=sys.stderr, flush=flush)
        else:
            print(message, flush=flush)
    except (OSError, ValueError):
        try:
            if diagnostic:
                print(message, flush=True)
            else:
                print(message, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass


def report_exception(name, error):
    detail = " ".join(str(error).splitlines())[:300]
    announce(f"FAIL  check raised: {name} — {detail}", flush=True)


def report_during_failure(error, report, *args):
    """Keep collecting siblings and preserve the original exception if diagnostics fail."""
    try:
        report(*args)
    except Exception:
        if hasattr(BaseException, "add_note"):
            BaseException.add_note(error, "Failure diagnostics unavailable")


def worker_result(name, future):
    try:
        return future.result()
    except SystemExit as error:
        # Even a zero exit from a worker produces no check result.
        raise RuntimeError(f"{name} exited without a result: {error}") from error


def completed(pool, names, run, history, phase, priority=(), deferred=None):
    """Submit prior failures first and report each result when ready."""
    ordered = sorted(names, key=lambda name: (not retry_hint(history, phase, name), name not in priority))
    pending = {pool.submit(run, name): name for name in ordered}
    errors = {}
    for future in concurrent.futures.as_completed(pending):
        name = pending[future]
        try:
            result = worker_result(name, future)
        except BaseException as error:
            # Only defer signals stored by the worker. A signal in the
            # collecting thread must still reach its caller immediately.
            if not isinstance(error, Exception) and future.exception() is not error:
                raise
            errors[name] = error
            retry_hint(history, phase, name, True)
            report_during_failure(error, report_exception, name, error)
        else:
            retry_hint(history, phase, name, bool(result))
            yield name, result
    for name in names:
        if name in errors and not isinstance(errors[name], Exception):
            raise errors[name]
    if errors and deferred is not None:
        deferred.update((name, errors[name]) for name in names if name in errors)
    elif errors:
        # Retry priority changes the schedule, never the first error reported to the caller.
        raise next(errors[name] for name in names if name in errors)


def report_failures(found, full):
    for what, why, log in found:
        announce(f"\n{what}\n  {why}", flush=True)
        if full:
            announce("\n".join("    " + line for line in "\n".join(log).splitlines()), flush=True)


def try_all(standards, only=None, quick=False, progress=None, history=None):
    """Every way, side by side; what does not hold, as (what, why, the output of its steps)."""
    # Observers forward exactly three arguments. Keep accepting a bare quick flag.
    deferred = quick.errors if isinstance(quick, SimpleNamespace) and hasattr(quick, "errors") else None
    full = isinstance(quick, SimpleNamespace) and quick.full
    if isinstance(quick, SimpleNamespace):
        quick = quick.quick
    folder = os.path.realpath(tempfile.mkdtemp(prefix="whole-way-"))
    workers = check_workers()
    if isinstance(only, str):
        only = [only]

    def run(name, job, *args):
        # A fault probe's single-scenario child runs inside its parent's slot.
        if only and len(only) == 1 and workers["inherited"]():
            return job(*args)
        def execute():
            with workers["worker"]():
                return job(*args)
        return checked(progress, "base checker", name, execute, [])

    def files():
        try:
            sample = World(shared, tempfile.mkdtemp(dir=folder))
            return halved(shared, folder, every_file(sample), quick)
        except OSError as error:
            raise RuntimeError(f"files: {error}") from error

    try:
        with concurrent.futures.ThreadPoolExecutor(workers["capacity"]()) as pool:
            names = [name for name in ("files", *WAYS) if only is None or name in only]
            projects = set(names) - SHELL_PROBES - TEXT_PROBES
            multiple = len(projects) > 1 or projects.intersection(("files", *WITH_EVERY_FILE))
            shared = Snapshot(standards, folder) if multiple else standards

            def scenario(name):
                if name == "files":
                    return run(name, files)
                source = shared if name in projects else standards
                return run(name, try_way, source, folder, name)

            priority = set(os.environ.get("STANDARDS_RETRY_FIRST", "").splitlines())
            results = {}
            def ordered_failures():
                return [item for name in names for item in results.get(name, ())]

            try:
                for name, result in completed(pool, names, scenario, history, "base checker", priority, deferred):
                    announce(f"{'ok  ' if not result else 'FAIL'}  {name}", flush=True)
                    results[name] = result
            except BaseException as error:
                report_during_failure(error, report_failures, ordered_failures(), full)
                raise
            return ordered_failures()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def broken(standards, folder, fault):
    """A copy of the standards with one fault put back."""
    _, script, right, wrong = fault
    copy = tempfile.mkdtemp(dir=folder)
    shutil.copytree(standards, copy, symlinks=True, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".git", "__pycache__"))
    path = Path(copy, "templates/review/lib", script)
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(Path(copy).resolve()):
        return None
    text = path.read_text(encoding="utf-8")
    if text.count(right) != 1:
        return None
    write(path, text.replace(right, wrong))
    return copy


# These two preflight checks read only the top-level shell scripts and update.sh.
# Run their injected faults on those exact inputs, with no synthetic project or git history.
SHELL_PROBES = {STOP_WAY, NAMES_WAY}


TEXT_PROBES = {TEXT_WAY}
SOURCE_PROBES = TEXT_PROBES | SHELL_PROBES


def reference_inputs(standards, faults, presence=None):
    """Snapshot agent texts, candidate paths for the commands they name and option sources."""
    root = Path(standards)
    paths = {Path(path) for path in reference_texts(standards)}
    folders = {root / place for place in ("templates/review/lib", "templates/review/project",
               "tools", "tools/evals", "", ".claude/hooks", "templates/self-improve",
               "templates/self-improve/tools")}
    names, inspected = set(), set()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            return None
        folders.update((path.parent, path.parent / "scripts"))
        for span, flag in document_commands(path.read_text(encoding="utf-8")):
            if flag is not None:
                for callers in SHARED_ARGUMENTS.values():
                    names.update(callers)
                    inspected.update(callers)
                continue
            try:
                words = shlex.split(span)
            except ValueError:
                words = span.split()
            for index, word in enumerate(words):
                if called := re.search(r"([\w-]+\.(?:sh|py))\b", word):
                    names.add(called[1])
                    if words[index+1:]:
                        inspected.add(called[1])
                    break
    if any(folder.is_symlink() for folder in folders):
        return None
    # Keep shadowing candidates too. A new file earlier in the search changes resolution.
    scripts = {folder / name for folder in folders for name in names}
    contents = set(paths)
    mutations = {}
    for way, script, right, wrong in faults.values():
        if way in TEXT_PROBES:
            if Path(script).name != script:
                return None
            target = root / "templates/review/lib" / script
            scripts.add(target)
            mutations.setdefault(target, []).append((right, wrong))
    for script in scripts:
        if script.is_symlink():
            return None
        if not script.is_file():
            continue
        paths.add(script)
        if script.name not in inspected and script not in mutations:
            continue
        contents.add(script)
        if script.suffix == ".sh":
            source = script.read_text(encoding="utf-8")
            versions = [source, *(source.replace(a, b) for a, b in mutations.get(script, []))]
            for version in versions:
                for name in option_sources(version):
                    shared = script.parent / name
                    if shared.is_symlink():
                        return None
                    if shared.is_file():
                        paths.add(shared)
                        contents.add(shared)
    snapshot = tuple((str(path.relative_to(root)), path.read_bytes()) for path in sorted(paths))
    if presence is not None:
        # Even bare commands must be readable as UTF-8 before sharing a result.
        bare = {str(path.relative_to(root)) for path in paths - contents}
        for name, data in snapshot:
            if name in bare:
                data.decode("utf-8")
        presence.update(bare)
    return snapshot


def shell_inputs(standards, way):
    lib = Path(standards, "templates/review/lib")
    excluded = STOP_EXCLUDED if way == STOP_WAY else NAMES_EXCLUDED
    paths = [Path(standards, "update.sh"), *(p for p in sorted(lib.glob("*.sh")) if p.name not in excluded)]
    if any(path.is_symlink() or not path.is_file() for path in paths):
        return None
    return tuple((str(path.relative_to(standards)), path.read_bytes()) for path in paths)


def failed_controls(progress, phase, command, names, confirmed=None, history=None):
    """Reuse a full pass. On failure retain only individually confirmed controls."""
    passed = set()
    def execute():
        priority = [name for name in names if retry_hint(history, phase, name)]
        status = run_candidate(command, names, passed_controls=passed, confirmed=confirmed,
                               priority=priority)
        for name in names:
            if not status or name in passed:
                retry_hint(history, phase, name, False)
            elif confirmed and name in confirmed:
                retry_hint(history, phase, name, True)
        return status
    if checked(progress, phase, names, execute, 0):
        return set(names) - passed
    return set()


def prove(standards, faults, check=os.path.abspath(__file__), progress=None, phase="faults",
          shared=None, changed_probes=(), clean_ways=(), history=None, deferred=None):
    """The faults that this copy of the check does not see when they are put back."""
    # A Broken on an already broken fixture proves nothing. Reuse scenarios
    # already green with this checker on this tree. Group missing controls
    # by scenario, even when several mutations exercise the same one.
    needed = sorted({fault[0] for fault in faults.values()} - SHELL_PROBES - TEXT_PROBES
                    - set(clean_ways))
    blocked = set()
    if needed:
        command = [sys.executable, check, "--standards", standards]
        for way in needed:
            command.extend(["--only", way])
        blocked = failed_controls(progress, phase + " clean", command, needed, set(), history)
        if blocked:
            print("No passing control for: " + ", ".join(sorted(blocked)), flush=True)
    folder = os.path.realpath(tempfile.mkdtemp(prefix="whole-way-faults-"))

    workers = check_workers()

    sources = {}
    presence = {}
    if shared is not None:
        for way in {fault[0] for fault in faults.values()}:
            if way in changed_probes:
                continue
            try:
                if way in SHELL_PROBES:
                    sources[way] = shell_inputs(standards, way)
                elif way in TEXT_PROBES:
                    presence[way] = set()
                    sources[way] = reference_inputs(standards, faults, presence[way])
            except Exception as error:
                # The small copy is optional. Fall through to the complete
                # fixture for this probe and preserve the other diagnostics.
                print(f"{way}: using complete fixture: {error}", flush=True)
                progress = None

    def unseen(name):
        if faults[name][0] in blocked:
            return "no passing control for this probe"
        def execute():
            with workers["worker"]() as slot:
                return probe(name, slot.fileno())
        return checked(progress, phase, name, execute, None)

    # The first call can fail independently of the mutation. Check a pristine
    # first call in its own process, once per identical source fixture.
    locks = {way: Lock() for way in SOURCE_PROBES}
    controls = {}

    def probe(name, fd):
        way, script, right, wrong = faults[name]
        inputs = sources.get(way)
        if inputs and Path(script).name == script and (
                script.endswith(".sh") or way in TEXT_PROBES and script.endswith(".py")):
            copy = Path(tempfile.mkdtemp(dir=folder)) / "CodingStandards"
            for path, data in inputs:
                (copy / path).parent.mkdir(parents=True, exist_ok=True)
                (copy / path).write_bytes(data)
            target = copy / "templates/review/lib" / script
            if not target.is_file() or not right or target.read_text().count(right) != 1:
                return "fault target is missing or ambiguous"
            target.write_text(target.read_text().replace(right, wrong))
            # Source probes certify the clean control and the mutation together.
            # The same broken text can come from different pristine scripts.
            names_only = presence.get(way, ())
            identity = tuple((path, None if path in names_only else data) for path, data in inputs)
            key = (way, script, identity, target.read_bytes())
            if key in shared:
                return None
            options = ["--shell-probe" if way in SHELL_PROBES else "--text-probe", way]
        else:
            key = None
            copy = broken(standards, folder, faults[name])
            if copy is None:
                return "its text is not in the scripts any more: renew it in tools/faults.py"
            # Project probes already passed their separate pristine controls.
            # World commits the entire copy to git, so compare the actual
            # mutated trees, including modes and links, not just the script.
            if (shared is not None and way not in changed_probes
                    and way not in SHELL_PROBES | TEXT_PROBES):
                key = (way, script, snapshot_key([copy]))
                if key in shared:
                    return None
            options = ["--only", way]
        command = [sys.executable, check, "--standards", copy, *options]
        control = ""
        if way in SHELL_PROBES | TEXT_PROBES:
            # Give the same callback a pristine control in the same disposable run.
            clean = Path(tempfile.mkdtemp(dir=folder)) / "CodingStandards"
            shutil.copytree(copy, clean, symlinks=True)
            relative = Path("templates/review/lib") / script
            shutil.copyfile(Path(standards) / relative, clean / relative)
            control = str(clean)
            baseline = [sys.executable, check, "--standards", clean, *options]
            with locks[way]:
                if not inputs or way not in controls:
                    # The complete-fixture fallback uses --only, which acquires
                    # a worker unless it inherits the slot we already hold.
                    slot = {} if inputs else {"control_fd": fd}
                    failed = run_candidate(baseline, [way], **slot)
                    if inputs:
                        controls[way] = failed
                else:
                    failed = controls[way]
                if failed:
                    return "failure on the pristine first call"
        if run_candidate(command, [way], fd, script, control):
            return f"not seen on: {way}"
        if key is not None:
            shared.add(key)
        return None

    try:
        with concurrent.futures.ThreadPoolExecutor(workers["capacity"]()) as pool:
            missed = set()
            for name, why in completed(pool, faults, unseen, history, phase, deferred=deferred):
                announce(f"{'FAIL' if why else 'ok  '}  seen when put back: {name}"
                      + (f" — {why}" if why else ""), flush=True)
                if why:
                    missed.add(name)
            return [name for name in faults if name in missed]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def asks_of_user(standards):
    """How many places of the loop's scripts turn to the user."""
    lib, found = os.path.join(standards, "templates/review/lib"), 0
    for name in os.listdir(lib):
        if name.endswith((".sh", ".py")) and name != "selftest.sh":
            with Path(lib, name).open(encoding="utf-8") as file:
                found += len(re.findall(r"(?:turn |^\s*|\" )user:[a-z-]+ \"", file.read(), re.M))
    return found


def load(path, name):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except SystemExit as error:
        raise RuntimeError(f"{name} exited during import: {error}") from error
    return module


def same(one, other, name):
    with Path(one, name).open("rb") as first, Path(other, name).open("rb") as two:
        return (os.fstat(first.fileno()).st_mode == os.fstat(two.fileno()).st_mode
                and first.read() == two.read())


def assertion_command(line, lines):
    """Fold argument separators but retain literal spaces and quoted newlines."""
    quote, escaped, parts = "", False, []
    while line:
        for char in line:
            if escaped:
                if char == "\n":
                    parts.pop()
                else:
                    # Keep an escape and its byte together, including literal blanks.
                    parts[-1] += char
                escaped = False
                continue
            if char == "\\" and quote != "'":
                escaped = True
            elif quote:
                if char == quote:
                    quote = ""
            elif char in ("'", '"'):
                quote = char
            elif char == "\n":
                if parts and parts[-1] == " ":
                    parts.pop()
                return "".join(parts)
            elif char in " \t":
                if not parts or parts[-1] == " ":
                    continue
                char = " "
            parts.append(char)
        line = next(lines, "")
    return "".join(parts)


def site_command(lines, number, documents):
    """A physical assertion can start inside a continued shell substitution."""
    start = number - 1
    command = assertion_command(lines[start], iter(lines[start + 1:]))
    try:
        shlex.split(command)
    except ValueError:
        # A closing quote on this row belongs to an earlier line. Rebuild
        # only a recorded continuation, never skip an unparseable assertion.
        while start and lines[start - 1].endswith("\\\n"):
            start -= 1
        for first, rows in documents.items():
            if first <= start < first + len(rows):
                start = first - 1
                break
        if start == number - 1:
            raise
        command = assertion_command(lines[start], iter(lines[start + 1:]))
        shlex.split(command)
    return command


def observed_sites(lines, conditions, preparations, sites, proofs, context, inactive, documents, loop_headers, loop_body, scoped, bindings):
    """Keep the producers of shell values, including conditional writes and aliases."""

    invocation = context["shell_invocation"]
    reads = re.compile(r"\$(?:\{[#!]?)?([A-Za-z_]\w*|[?!])")
    positional_read = re.compile(r"\$(?:[1-9@*#]|\{[#!]?(?:[1-9][0-9]*|[@*#]))")
    writes = re.compile(r"(?:^|[;&|]\s*)([A-Za-z_]\w*)(\+?=)")

    # Repeated observations of a file need separate evidence of the
    # commands that produced it. The last writer alone cannot distinguish
    # two identical invocations from one reused result.
    # Match an entire shell word before removing quotes, including adjacent parts.
    word = r"""(?:\$\([^()]*\)|[^\s"'\\;&|<>()]|\\.|"(?:[^"\\]|\\.)*"|'[^']*')+"""
    redirect = re.compile(r"(>[>|]?)[ \t]*(" + word + ")")
    assignment = re.compile(r"[A-Za-z_]\w*=(" + word + ")")

    def protect_literals(token):
        # shlex removes quotes but does not expand variables. Preserve
        # literal dollars and backticks before resolving shell aliases.
        if "$" in token or "`" in token:
            def protect(match):
                text = match[0]
                if text.startswith('"'):
                    return re.sub(r"\\(.)", lambda m: {"$": "\0D", "`": "\0B"}.get(
                        m[1], m[0]), text)
                return text.replace("$", "\0D").replace("`", "\0B")
            token = re.sub(r"""'[^']*'|"(?:[^"\\]|\\.)*"|\\.""", protect, token)
        return token

    def unquote(token):
        if not any(c in token for c in ("'", '"', "\\")):
            return token
        token = protect_literals(token)
        parts = shlex.split(token)
        return parts[0] if parts else token

    # Array indices and substring bounds can also use positional or special parameters.
    parameter = r"\$\{[#!]?(?:\w+|[@*#$?!-])"

    def arithmetic_writes(expression):
        # Look ahead without consuming the subscript. Both the array and
        # a nested assignment to its index may affect a later assertion.
        for left, right in re.findall(
                r"(?=(?:\+\+|--)\s*([a-zA-Z_]\w*)|\b([a-zA-Z_]\w*)\s*(?:\[[^\]]*\]\s*)?"
                r"(?:\+\+|--|(?:<<|>>|[-+*/%&|^])?=(?!=)))", expression):
            yield left or right

    def arithmetic(text):
        # Inspect the original expansion before tokenization replaces it
        # with one numeric word. Shell variable names need no dollar here.
        # let evaluates each operand after shell quoting, including
        # single-quoted expressions and names without a dollar sign.
        if "[[" in text and re.search(r"-(?:eq|ne|gt|lt|ge|le)\b", text):
            yield text
        if "let" in text:
            try:
                words = list(context["shell_words"](text))
            except ValueError:
                words = text.split()
            evaluating = False
            for word in words:
                if re.fullmatch(r"[);&|]+", word):
                    evaluating = False
                elif evaluating:
                    yield word
                elif word == "let":
                    evaluating = True
        if not any(marker in text for marker in ("((", "[", "${")):
            return
        active = re.sub(r"'[^']*'|\\.", " ", text)
        # Bash evaluates indices and both slice bounds in the current shell.
        # Keep the whole expression for nested indices and assignments.
        for match in re.finditer(parameter + r"(?:\[|:(?![-+=?]))([^}]*)", active):
            yield match[1]
        for match in re.finditer(r"(?:^|[\s;(])\w*\[(.*?)\]\+?=", active):
            yield match[1]
        for match in re.finditer(r"\$\[|\$?\(\(", active):
            opening, closing = ("[", "]") if match[0] == "$[" else ("(", ")")
            depth = 1 if opening == "[" else 2
            for i in range(match.end(), len(active)):
                depth += (active[i] == opening) - (active[i] == closing)
                if not depth:
                    yield active[match.end():i]
                    break
            else:
                yield active[match.end():]

    def truncation_guard(name, args):
        """Can this command prevent a later > from replacing an existing file?"""
        if name not in ("set", "shopt"):
            return False
        for i, arg in enumerate(args):
            if arg == "--":
                break
            if "$" in arg or "`" in arg:
                return True
            if name == "set" and re.fullmatch(r"-[a-zA-Z]*C[a-zA-Z]*", arg):
                return True
            if arg == "noclobber" and i:
                if name == "set":
                    return args[i-1].startswith("-") and args[i-1].endswith("o")
                flags = "".join(option[1:] for option in args[:i] if option.startswith("-"))
                return "s" in flags and "o" in flags
        return False

    def shell_writes(text, fallback, calls):
        """Collect possible variable writes and helper calls, including compound lines."""
        for expression in arithmetic(text):
            yield from arithmetic_writes(expression)
        # Default-value expansions can assign even inside a command argument.
        if "${" in text:
            active = re.sub(r"'[^']*'|\\.", "", text)
            yield from re.findall(r"\$\{([a-zA-Z_]\w*):?=", active)
        assigned = re.compile(r"([a-zA-Z_]\w*)(?:\[.*?\])?\+?=")
        try:
            words = list(context["shell_words"](text))
        except ValueError:
            words = fallback
        command = []
        stream = iter([*words, ";"])
        for word in stream:
            if re.fullmatch(r"[<>]+&?|&>>?|>\|", word):
                if command and (command[-1].isdecimal() or re.fullmatch(r"\{\w+\}", command[-1])):
                    command.pop()
                next(stream, None)
                continue
            # Bash groups adjacent punctuation. A compact case arm,
            # fallthrough or compound list can start another writer.
            if not re.fullmatch(r"[);&|]+", word):
                command.append(word)
                continue
            args, command = command, []
            while args:
                if args[0] in ("!", "then", "do", "if", "elif", "else", "while", "until", "{"):
                    args = args[1:]
                elif args[0] == "holds" and len(args) >= 3:
                    # holds consumes its label, then executes the predicate in
                    # the caller's shell. Its writes outlive the assertion.
                    args = args[2:]
                elif args[0] == "not" and "not" in bodies:
                    args = args[1:]
                elif args[0] in ("command", "builtin", "time"):
                    args = args[1:]
                    while args and args[0] in ("--", "-p"):
                        args = args[1:]
                elif match := assigned.match(args[0]):
                    yield match[1]
                    args = args[1:]
                else:
                    break
            if not args:
                continue
            name, *args = args
            if name in ("eval", "source", ".") or "$" in name or "`" in name:
                # The command itself can execute arbitrary assignments
                # in the current shell. No previous value is proven stable.
                yield from observed_names
            if name in bodies:
                calls.add((name, tuple(args)))
            # These builtins affect subsequent commands even when their
            # arguments never mention an environment variable or directory.
            if name in ("cd", "pushd", "popd", "umask", "ulimit", "exec",
                        "trap", "alias", "unalias", "enable", "hash", "eval", "source", "."):
                yield "<process>"
            if truncation_guard(name, args):
                yield "<noclobber>"
            if name in ("set", "shift"):
                yield "@"
            if name == "[[" and "=~" in args:
                yield "BASH_REMATCH"
            elif name in ("cd", "pushd", "popd"):
                yield from ("PWD", "OLDPWD", "DIRSTACK")
            elif name == "dirs" and "-c" in args:
                yield "DIRSTACK"
            elif name == "getopts":
                yield from ("OPTIND", "OPTARG")
            elif name == "select":
                yield "REPLY"
            # Variable-name operands undergo index evaluation after quoting.
            indexed = args if name in ("unset", "read", "declare", "typeset", "local", "export",
                                       "readonly") else []
            if name == "printf" and args and args[0].startswith("-v"):
                indexed = args[1:2] if args[0] == "-v" else [args[0][2:]]
            for operand in indexed:
                if match := re.match(r"[a-zA-Z_]\w*\[(.*)\]", operand):
                    yield from arithmetic_writes(match[1])
            if name == "printf":
                if args and args[0].startswith("-v"):
                    yield from (args[1:2] if args[0] == "-v" else [args[0][2:]])
                    args = args[2:] if args[0] == "-v" else args[1:]
                if args[:1] == ["--"]:
                    args = args[1:]
                # Bash %n assigns a count. Repeated formats and dynamic
                # conversions can select more than one output operand.
                if args and re.search(r"%[^a-zA-Z%]*n|[$`]", args[0]):
                    yield from args[1:]
            elif name in ("read", "mapfile", "readarray", "unset", "getopts"):
                if name in ("read", "mapfile", "readarray"):
                    yield "REPLY" if name == "read" else "MAPFILE"
                if name == "read":
                    for arg in args:
                        if match := re.fullmatch(r"-[ers]*a(.+)", arg):
                            yield match[1]
                yield from args
            elif name in ("for", "select"):
                yield from args[:1]
            elif name in ("let", "(("):
                yield from arithmetic_writes(" ".join(args))
            elif name in ("export", "declare", "typeset", "readonly", "local"):
                if name == "readonly" or any(re.fullmatch(r"-\w*r\w*", arg) for arg in args):
                    for arg in args:
                        if not arg.startswith("-"):
                            yield "<readonly>" + arg.partition("=")[0]
                if name == "export" or any(re.fullmatch(r"-\w*x\w*", arg) for arg in args):
                    for arg in args:
                        if not arg.startswith("-"):
                            yield "<export>" + arg.partition("=")[0]
                for arg in args:
                    if match := assigned.match(arg):
                        yield match[1]
                    elif not arg.startswith("-") and ("$" in arg or "`" in arg):
                        # Expansion may construct any part of the name or
                        # even supply a complete assignment as one word.
                        yield from observed_names

    producers = {}
    consumers = {}
    # Consume the parser before reading the definitions it collected.
    sites = list(sites)
    definitions = {row for rows in bindings.values() for row in rows}
    bodies = {}
    for helper, group in proofs.items():
        bodies[helper] = tuple(line for key, defs in group if key == helper
                               for body in defs for line in body)
    # The proof includes possible references in arguments. Only follow
    # actual calls for their side effects, not words occurring in labels.
    effects = {}
    def reads_status(command):
        try:
            tokens = iter(context["shell_words"](command))
            if context["effective_command"](tokens) not in {"exit", "return"}:
                return False
            operands = list(tokens)
            if operands[:1] == ["--"]:
                operands = operands[1:]
            # Only a single literal status proves independence from $?.
            return len(operands) != 1 or not operands[0].isdecimal()
        except ValueError:
            return True

    def helper_text(name):
        if name not in bodies:
            return ""
        if name not in effects:
            used = set()
            implicit_status = False
            pending = {name}
            while pending:
                current = pending.pop()
                used.add(current)
                state = context["ShellContext"]()
                for line in bodies[current]:
                    for _, command in context["command_sites"](line, state):
                        implicit_status = implicit_status or reads_status(command)
                        child = invocation(command)
                        if child in bodies and child not in used:
                            pending.add(child)
            effects[name] = "; ".join(line for key in sorted(used) for line in bodies[key])
            # Treat a bare exit or return like an explicit status read,
            # including through nested calls and commands that consume their result.
            if implicit_status:
                effects[name] += "; $?"
            # A leading local declaration sets $? inside the function.
            # Later checks of a command it runs do not read the caller's exit.
            starts = [body[0].strip() if body else "" for key, defs in proofs[name]
                      if key == name for body in defs]
            if starts and all(line.startswith("local ") and not line.endswith(chr(92))
                              and not re.search(r"\$[({?]|[`;&|]", line) for line in starts):
                effects[name] = re.sub(r"\$(?:\?|\{\?\})", " ", effects[name])
        return effects[name]

    def helper_effects(text):
        # A helper can be any command in a conditional list. Bind each
        # invocation separately so two calls can write different targets.
        for _, command in context["command_sites"](text, context["ShellContext"]()):
            name = invocation(command)
            body = helper_text(name)
            if not body:
                continue
            if redirect.search(body) or re.search(r"\$\{?[1-9]", body):
                try:
                    args = shlex.split(command)
                except ValueError:
                    args = []
                if args and args[0] == name:
                    def positional(match):
                        index = int(match[1] or match[2])
                        return args[index] if index < len(args) else match[0]
                    body = re.sub(r"\$([1-9])|\$\{([1-9]\d*)\}", positional, body)
            yield body

    # Cache syntax, not effects. The same helper may fill different variables.
    helper_writes = {}
    observed_names = set(reads.findall("\n".join(lines)))

    observed_names.add("@")

    # A nameref may be rebound or scoped inside a helper. Keep writes
    # conservative in scripts with indirect assignment.
    indirect = any(re.search(r"\b(?:declare|typeset|local)\s+(?:-\w+\s+)*-\w*n", line)
                   for line in lines)

    def bind(word, args):
        def replace(m):
            position = int(m[1] or m[2])
            return args[position - 1] if position <= len(args) else m[0]
        return re.sub(r"\$([1-9])|\$\{([1-9]\d*)\}", replace, word)

    def destinations(text, fallback):
        calls = set()
        yield from shell_writes(text, fallback, calls)
        pending = [(name, args, frozenset()) for name, args in calls]
        while pending:
            name, args, parents = pending.pop()
            if name in parents:
                yield from observed_names
                continue
            if name not in helper_writes:
                nested = set()
                targets = {var for line in bodies[name]
                           for var in shell_writes(line, line.split(), nested)}
                # A function can replace its positional parameters. Keep
                # unresolved destinations conservative even for nested calls.
                rebound = any(re.search(r"\b(?:shift|set|eval|source)\b", line)
                              for line in bodies[name])
                helper_writes[name] = targets, nested, rebound
            targets, nested, rebound = helper_writes[name]
            if rebound or any(arg in ("$@", "$*") for arg in args):
                args = ()
            for target in targets:
                yield bind(target, args)
            for child, operands in nested:
                pending.append((child, tuple(bind(arg, args) for arg in operands), parents | {name}))

    next_line = 1
    values = {}
    statements = {}

    def directory_outputs(text):
        # The sandbox can already contain the destination directory.
        # Keep both the direct path and each source basename beneath it.
        if "cp" not in text and "mv" not in text:
            return
        args = None
        try:
            for word in context["shell_words"](protect_literals(text) + " ;"):
                if re.fullmatch(r"[;&|()<>]+", word):
                    if args and len(args) >= 2:
                        for source in args[:-1]:
                            yield source, args[-1], recursive
                    args = None
                elif args is None:
                    if word.rsplit("/", 1)[-1] in ("cp", "mv"):
                        args, literal = [], False
                        recursive = word.rsplit("/", 1)[-1] == "mv"
                elif word == "--" and not literal:
                    literal = True
                elif literal or not word.startswith("-"):
                    args.append(word)
                elif word in ("--recursive", "--archive") or (
                        not word.startswith("--") and any(c in word for c in "rRa")):
                    recursive = True
        except ValueError:
            return

    def copied_file(text):
        # A two-operand copy replaces its destination. Keep the source
        # provenance, but do not inherit an older file at the destination.
        if not re.match(r"^(cp|mv)\s", text):
            return None
        try:
            words = shlex.split(protect_literals(context["executable_text"](text)))
        except ValueError:
            return None
        while len(words) > 1 and words[1] in {"--", "-f", "-p"}:
            words.pop(1)
        if len(words) == 3 and not words[1].startswith("-"):
            return words[1:]

    aliases = {}


    cwd = "."
    previous = None
    directory_stack = []
    uncertain_cwd = False

    def change_directory(words, simple):
        if not simple or not words or words[0] not in ("cd", "pushd", "popd"):
            return previous, cwd, True
        if words == ["popd"] and directory_stack:
            target = directory_stack.pop()
        elif words == ["cd", "-"] and previous is not None:
            target = previous
        elif len(words) == 2 and words[0] != "popd" and not words[1].startswith("-"):
            target = path_key(words[1])
            if any(ch in target for ch in "$`*?[~"):
                return previous, cwd, True
            if words[0] == "pushd":
                directory_stack.append(cwd)
            target = os.path.normpath(target)
        else:
            return previous, cwd, True
        return cwd, target, False

    def path_key(path, *, relative=True):
        # Normalize lexical spellings only. Resolving .. or symlinks on the
        # checker host would depend on a different working directory.
        # An absolute directory captured by an assignment keeps its
        # origin across cd. NUL cannot occur in a shell filename and
        # distinguishes this anchor from an ordinary relative variable.
        if "$" in path or "`" in path:
            def expand(match):
                name = match[1] or match[2]
                if name in aliases:
                    return aliases[name]
                if not uncertain_cwd:
                    if name == "PWD":
                        return "\0A" + cwd
                    if name == "OLDPWD" and previous is not None:
                        return "\0A" + previous
                return match[0]
            if not uncertain_cwd and ("$(pwd)" in path or "`pwd`" in path):
                path = path.replace("$(pwd)", "\0A" + cwd).replace("`pwd`", "\0A" + cwd)
            path = re.sub(r"\$([A-Za-z_]\w*)|\$\{([A-Za-z_]\w*)\}", expand, path)
        if relative and path.startswith("\0A"):
            path = path[2:]
        elif relative and cwd != "." and not path.startswith("/"):
            path = cwd + "/" + path
        if "/" not in path and "${" not in path:
            return path
        path = re.sub(r"\$\{([A-Za-z_]\w*)\}(?![A-Za-z_0-9])", r"$\1", path)
        return str(Path(path))

    def paths_in(text):
        # Use the same token boundaries on both sides of the data flow.
        # Also retain embedded references in helper and predicate expressions.
        paths = {path_key(unquote(p)) for p in re.findall(word, text)}
        paths.update(path_key(p) for p in re.findall(r"[\w$./{}-]+", text))
        return paths

    def read_names(text):
        yield from reads.findall(text)
        if positional_read.search(text):
            yield "@"
        if "${" not in text:
            return
        # The referenced variable can only be resolved at run time.
        if "${!" in text:
            yield from values
        # Indexed subscripts and slice offsets accept bare arithmetic names.
        for expression in re.findall(parameter + r"(?:\[|:(?![-+=?]))([^}]*)", text):
            yield from re.findall(r"\b[A-Za-z_]\w*", expression)

    # A writer can reach the same file through a hard link or a symlink.
    # Retain possible aliases across conditional replacements. Never inspect
    # the checkout filesystem, which need not match the test sandbox.
    links = context["LinkedPaths"]()

    def related(paths):
        result = set(paths)
        for path in paths:
            result.update(links.aliases(path))
        return result

    def remember_links(text):
        if "ln" not in text:
            return
        # A link can appear in any arm of a list or a wrapped command.
        # Keep each simple command separate, including adjacent operators.
        tokens = context["shell_words"](protect_literals(text))
        names = None
        try:
            for word in tokens:
                if re.fullmatch(r"[;&|()<>]+", word):
                    names = None
                elif names is None:
                    if word == "ln" or word.endswith("/ln"):
                        names, symbolic, literal = [], False, False
                elif word == "--" and not literal:
                    literal = True
                elif word.startswith("-") and not literal:
                    symbolic |= "s" in word
                else:
                    names.append(path_key(word))
                    if len(names) >= 2:
                        source, destination = names[0], names[-1]
                        if not symbolic:
                            links.join(source, destination)
                        else:
                            target = Path(destination).parent / source
                            links.join(path_key(str(target), relative=False), destination)
                            links.join(os.path.normpath(target), destination)
        except ValueError:
            # Partial shell fragments can end inside quotes.
            return

    directory_snapshots = []
    copied_roots = set()
    changed_paths = set()
    transfer_cache = {}
    replaced_after = {}

    def record_transfer(source, destination, recursive, sources, start):
        source_key = path_key(source)
        target = possible_write(destination, start)
        child = possible_write(str(Path(destination) / Path(source_key).name), start)
        pending.setdefault(child, set()).update(sources)
        if not recursive:
            return
        # The destination may be new, an existing directory, or the
        # directory receiving the contents of source/. Keep the command
        # even for files that existed before this test started.
        roots = {child}
        if source.endswith(("/.", "/")) or source_key not in producers:
            roots.add(target)
        # Snapshot before recording the new tree. A later modification
        # of the source must not retroactively change the destination.
        prefix = "" if source_key == "." else source_key.rstrip("/") + "/"
        unknown = any(c in source_key for c in "$`*?[")
        snapshot = {}
        fallback = set(sources)
        if unknown:
            # All earlier snapshots already contribute to an unknown
            # source. Only paths written since the previous transfer can
            # add a new producer outside those snapshots.
            for _, _, prior, files in directory_snapshots:
                fallback.update(prior)
                for origin in files.values():
                    fallback.update(origin)
            for name in changed_paths:
                fallback.update(pending.get(name, ()))
                fallback.update(producers.get(name, ()))
            changed_paths.clear()
        else:
            for mapping in (pending, producers):
                for name, origin in mapping.items():
                    if name.startswith(prefix):
                        suffix = name[len(prefix):]
                        if suffix and not suffix.startswith(("/", "../")) and suffix != "..":
                            snapshot.setdefault(suffix, set()).update(origin)
        transfer_cache.clear()
        copied_roots.update(roots)
        directory_snapshots.append((roots, prefix, fallback, snapshot))

    def transferred_inputs(path):
        # Trace only observed paths backwards. Materializing both possible
        # directory layouts at every copy doubles the tree at each step.
        paths = {path}
        for index in range(len(directory_snapshots), 0, -1):
            paths.difference_update(replaced_after.get(index, ()))
            if not paths:
                break
            roots, prefix, fallback, snapshot = directory_snapshots[index - 1]
            earlier = set()
            for root in roots:
                target = "" if root == "." else root.rstrip("/") + "/"
                for name in paths:
                    if not name.startswith(target):
                        continue
                    suffix = name[len(target):]
                    if not suffix or suffix.startswith(("/", "../")) or suffix == "..":
                        continue
                    yield from fallback
                    yield from snapshot.get(suffix, ())
                    earlier.add(prefix + suffix)
            paths.update(earlier)
            # Many copies into the same directory can also branch in
            # reverse. Above a linear number of candidate paths, retain
            # every possible earlier writer rather than expand them.
            if len(paths) > 1 + 2 * len(directory_snapshots):
                for _, _, prior, files in directory_snapshots:
                    yield from prior
                    for origin in files.values():
                        yield from origin
                return

    def shell_pattern(path):
        # Keep fixed edges but allow all expansions of syntax that fnmatch
        # cannot interpret like Bash. Never expand ranges on the host.
        if "{" in path and "}" in path and ("," in path or ".." in path):
            path = path.partition("{")[0] + "*" + path.rpartition("}")[2]
        if "[" in path and "]" in path and (path.count("[") > 1 or "[^" in path or
                                            "-" in path.partition("[")[2].rpartition("]")[0]):
            path = path.partition("[")[0] + "*" + path.rpartition("]")[2]
        return path

    def inputs(text):
        result = set()
        # A command substitution inherits shell variables, including those
        # not exported. It may inspect all of them without any $name syntax.
        if re.search(r"\$\((?!\()|`", text):
            result.update(prior_writes)
        for key in re.findall(r"(?:^|\s)-(?:v|R)\s+['\"]?([A-Za-z_]\w*)", text):
            result.update(values.get(key, ()))
        paths = paths_in(text)
        # Match against the recorded outputs, never the checker host's files.
        for operand in tuple(paths):
            pattern = shell_pattern(operand)
            if "*" in pattern or "?" in pattern or ("[" in pattern and "]" in pattern):
                for known in (producers, pending):
                    paths.update(fnmatch.filter(known, pattern))
        for path in related(paths):
            result.update(producers.get(path, ()))
            result.update(pending.get(path, ()))
            if directory_snapshots and ("." in copied_roots or "/" in copied_roots or
                                        ("/" in path and any(path[:m.start()] in copied_roots
                                                             for m in re.finditer("/", path)))):
                if path not in transfer_cache:
                    transfer_cache[path] = set(transferred_inputs(path))
                result.update(transfer_cache[path])
        for name in read_names(text):
            result.update(values.get(name, ()))
        # Bash evaluates each referenced value again as arithmetic, so
        # even a literal may name another variable at evaluation time.
        for expr in arithmetic(text):
            if not re.search(r"[A-Za-z_]", expr):
                continue
            # A simple numeric read with a sole literal definition cannot
            # indirectly name any other variable. Keep its definition.
            simple = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*(?:[+-]\s*[0-9]+)?\s*\)?", expr)
            sources = values.get(simple[1], ()) if simple else ()
            if len(sources) == 1 and not indirect:
                definition = statements.get(next(iter(sources)), ())
                if len(definition) == 1 and re.fullmatch(simple[1] + r"=[+-]?\d+", definition[0]):
                    result.update(sources)
                    continue
            result.update(prior_writes)
            break
        if re.search(parameter + r"(?:\[(?![*@]\]\})|:(?![-+=?]))", text):
            result.update(prior_writes)
        return result

    # For opaque commands, an operand may be an output even when Bash
    # sees no redirect. Reads never consume provenance. Only a proven
    # replacement separates later consumers from an earlier writer.
    assertions = set(sites)
    pending = {}
    uncertain = {}
    all_outputs = set()
    changed_outputs = set()

    def output_sources():
        # A dynamic reader may see every file. Combine only changed entries
        # until an overwrite can retire an earlier source.
        for key in changed_outputs:
            all_outputs.update(producers.get(key, ()))
            all_outputs.update(pending.get(key, ()))
        changed_outputs.clear()
        return all_outputs


    def record_alias(key, origins):
        if "$" in key or "`" in key:
            name = key.rsplit("/", 1)[-1]
            if "$" in name or "`" in name:
                name = None
            uncertain.setdefault(name, {}).setdefault(key, set()).update(origins)

    def alias_inputs(paths, readers):
        # Exact paths already follow replacements in producers and pending.
        # Other possible aliases remain live across every observation.
        names = {path.rsplit("/", 1)[-1] for path in paths}
        names.add(None)
        result = set()
        # Aliasing is symmetric. A computed input may read a literal output,
        # including one produced before the first observation of this name.
        for reader in readers:
            if "$" not in reader and "`" not in reader:
                continue
            leaf = reader.rsplit("/", 1)[-1]
            any_leaf = "$" in leaf or "`" in leaf
            if any_leaf:
                result.update(output_sources())
                break
            for outputs in (producers, pending):
                for key, origins in outputs.items():
                    if key.rsplit("/", 1)[-1] == leaf:
                        result.update(origins)
        for name in names:
            for target, origins in uncertain.get(name, {}).items():
                if target not in paths:
                    result.update(origins)
                    result.update(producers.get(target, ()))
                    result.update(pending.get(target, ()))
        return result

    def possible_write(path, start):
        key = path_key(path)
        changed_paths.add(key)
        changed_outputs.add(key)
        links.observe(key)
        record_alias(key, {start})
        # A descendant write can create ancestors or change a directory listing.
        # Keep this effect separate from overwrites of the descendant itself.
        parent = key
        while "/" in parent:
            parent = parent.rsplit("/", 1)[0]
            if parent:
                changed_paths.add(parent)
                changed_outputs.add(parent)
                pending.setdefault(parent, set()).add(start)
        # Brace expansion runs before globbing and can create several
        # operands, including nested alternatives and large ranges. Bound
        # the analysis by known paths, never enumerate the expansion.
        pattern = shell_pattern(key)
        if any(c in pattern for c in "*?["):
            # Expansion may write several existing files. Each subsequent
            # observation needs its own edge to the original action.
            for path in consumers.keys() | pending.keys():
                if fnmatch.fnmatchcase(path, pattern):
                    changed_paths.add(path)
                    changed_outputs.add(path)
                    pending.setdefault(path, set()).add(start)
        return key

    helper_operands = {}

    def possible_outputs(body):
        # Like top-level commands, helpers can write via ordinary program
        # operands. Tokenize each distinct expansion once, keeping the
        # call and its input provenance for every later observation.
        if body not in helper_operands:
            try:
                words = list(context["shell_operands"](protect_literals(body)))
            except ValueError:
                words = body.split()
            paths = set(words)
            paths.update(word.partition("=")[2] for word in words if "=" in word)
            helper_operands[body] = paths - {""}
        return helper_operands[body]

    # Shell options can change the outcome even if every command is identical.
    # Preserve the sequence, including conditional switches and resets.
    settings = set()
    # Word splitting, globbing, locale and executable lookup are implicit
    # inputs. A helper can alter them without naming them in the assertion.
    environment = re.compile(r"(?:IFS|GLOBIGNORE|LC_\w+|LANG|PATH|CDPATH|POSIXLY_CORRECT)")
    integer_declaration = re.compile(
        r"\b(?:declare|typeset|local)\s+(?:-\w+\s+)*-\w*i\w*(?=\s|$)")
    exported = set()
    inherited = set()
    integer_targets = set()
    protected_names = set()
    prior_writes = set()
    compound_status = []
    closers = {"{": "}", "(": ")", "if": "fi", "case": "esac",
               "for": "done", "while": "done", "until": "done", "select": "done"}

    def indirect_arithmetic(statement):
        # Bash evaluates the contents of a variable as another expression.
        # Only a single literal integer definition rules out a hidden write.
        for expression in arithmetic(statement):
            for operand in re.finditer(r"\b([A-Za-z_]\w*)\b(?!\s*(?:\[|=(?!=)))", expression):
                name = operand[1]
                sources = values.get(name, ())
                if len(sources) != 1:
                    return True
                definition = statements.get(next(iter(sources)), ())
                if len(definition) != 1 or not re.fullmatch(name + r"=[+-]?\d+", definition[0]):
                    return True
        return False

    option = re.compile(r"(?<![\w.-])(?:set\s+[+-][a-zA-Z]|shopt\s+[+-])")
    continuation = re.compile(r"(?:\|&?|&&)\s*(?:#.*)?$")
    def changes_settings(statement):
        # Shell words can consist of adjacent quoted and unquoted fragments.
        return option.search(statement.translate(str.maketrans("", "", "'\"\\")))

    def changes_reach(statement, *, helper=False):
        # Even a successful early return can bypass every later observation.
        # Keep the originating predicate and any inputs to the jump.
        if not re.search(r"exit|return|exec", statement.translate(str.maketrans("", "", "'\"\\"))):
            return False
        try:
            for _, cmd in context["command_sites"](statement, context["ShellContext"]()):
                tokens = iter(context["shell_words"](cmd))
                command = context["effective_command"](tokens)
                if command == "exec":
                    return True
                if command == "exit" or (command == "return" and not helper):
                    # An explicit failure already has its own obligation.
                    # Successful termination instead changes later reach.
                    code = next(tokens, "")
                    if not code.isdecimal() or not int(code) % 256:
                        return True
            return False
        except ValueError:
            return True

    transfers = {}
    noclobber = False
    descriptor_paths = set()
    access_changes = {}
    def access_sources(path):
        if not access_changes:
            return set()
        result = set(access_changes.get(None, ()))
        if "$" in path or chr(96) in path:
            for changed in access_changes.values():
                result.update(changed)
        else:
            for name in related({path}):
                result.update(access_changes.get(name, ()))
                for parent in Path(name).parents:
                    result.update(access_changes.get(str(parent), ()))
        return result

    for number in sites:
        command = site_command(lines, number, documents)
        guards = conditions.get(number, ())
        if preparations.get(number):
            guards += (preparations[number],)
        while next_line < number:
            start = next_line
            text = lines[start - 1].strip()
            next_line += 1
            # A function declaration succeeds without running its body.
            if start in definitions:
                statements[start] = ("function declaration",)
                values["?"] = {start}
                if compound_status:
                    compound_status[-1][1].add(start)
                continue
            if start in inactive or not text or text.startswith("#"):
                continue
            while text.endswith(chr(92)) and next_line < number:
                text = text[:-1] + lines[next_line - 1].rstrip()
                next_line += 1
            # A pipe or conditional operator joins physical lines into one
            # producer of the next status, through blank and comment lines.
            while continuation.search(text) and next_line < number:
                part = lines[next_line - 1].strip()
                next_line += 1
                if part and not part.startswith("#"):
                    text += "\n" + part
            guard_lines = tuple(part for group in conditions.get(start, ()) for part in group)
            # Input lines belong to the producer, never to the shell's command stream.
            document = documents.get(next_line - 1, ())
            payload = tuple(repr(row) for _, row in document)
            statements[start] = guard_lines + (text,) + payload
            # holds runs its predicate in the current shell. Only the predicate,
            # never the assertion label, can name a destination.
            predicate = re.match(r"holds\s+" + word + r"\s+(.+)", text, re.S)
            effect = predicate[1] if predicate else text
            body = "; ".join(helper_effects(effect))
            if (changes_settings(text) or changes_settings(body)
                    or changes_reach(text) or changes_reach(body, helper=True)):
                settings.update(inputs(" ".join(guard_lines) + " " + text))
                settings.add(start)
                if body:
                    statements[start] += (body,)
            sources = inputs(" ".join(guard_lines) + " " + redirect.sub("", text)) | {start}
            sources.update(inputs(redirect.sub("", body)))
            # Record jumps separately from iteration counts. Adding a jump
            # can bypass a producer even though its text has not changed.
            control = set()
            for header in loop_body.get(start, ()):
                control.update(transfers.get(header, ()))
                if re.search(r"\b(?:break|continue|return|exit)\b", text):
                    transfers.setdefault(header, set()).add(start)
            sources.update(control)
            if any(marker in text or marker in body for marker in ("$(", "`")):
                sources.update(inherited)
            for literal, row in document:
                if not literal:
                    for variable in read_names(re.sub(r"\\[\\$`]", "", row)):
                        sources.update(values.get(variable, ()))
            copied = copied_file(effect)
            if start not in assertions or predicate:
                executable = protect_literals(context["executable_text"](effect))
                try:
                    command_words = shlex.split(executable)
                except ValueError:
                    command_words = text.split()
                # A condition's command name is not an output file operand.
                while command_words and command_words[0] in ("while", "until", "if", "elif", "!"):
                    command_words = command_words[1:]
                operands = command_words[1:]
                if any(c in text for c in ";&|()<>"):
                    try:
                        operands = list(context["shell_operands"](executable))
                    except ValueError:
                        pass
                remember_links(executable)
                remember_links(body)
                # Changes to mode, ownership or flags can make even forced
                # redirection fail. Preserve the affected prior writers.
                for fragment in (executable, body):
                    if not re.search(r"\b(?:chmod|chown|chgrp|chflags|setfacl)\b", fragment):
                        continue
                    for key in paths_in(fragment):
                        if any(c in key for c in "$*?[" + chr(96)):
                            key = None
                        access_changes.setdefault(key, set()).update(sources)
                for fragment in (executable, body):
                    for transfer in directory_outputs(fragment):
                        record_transfer(*transfer, sources, start)
                if body:
                    statements[start] = guard_lines + (text,) + payload + (body,)
                    for operand in possible_outputs(body):
                        target = possible_write(operand, start)
                        producers.setdefault(target, set()).update(sources)
                literal = False
                # Echo writes to stdout, not to paths named by its data.
                # Preserve operands of other commands in a compound list.
                stdout_only = (command_words[:1] == ["echo"] and "echo" not in bodies
                               and not re.search(r"[;&|()`]", executable.replace(
                                   "$(pwd)", "").replace("`pwd`", "")))
                # The null builtin evaluates a numeric expansion but never
                # treats the result as an output path. Redirections and shell
                # variable writes are tracked separately.
                null_arithmetic = ":" not in bodies and re.fullmatch(
                    r':\s+("?)(?:\$\(\([\w +*/%=!<>&|^-]+\)\))\1', text)
                # Read-only predicates can share a search pattern without
                # writing that pattern to a file. A shell function overriding
                # the command name still has its own effects.
                readers = {"test", "[", "true", "false", "printf", "read", "grep", "cat"}
                if (predicate and invocation(effect) in readers
                        and invocation(effect) not in bodies and not re.search(r"[;&|()<>]", effect)):
                    operands = []
                for arg in (() if copied or stdout_only or null_arithmetic else operands):
                    if not literal and arg == "--":
                        literal = True
                        continue
                    # A program can accept key=path without leading dashes.
                    # Retain both interpretations for ordinary filenames.
                    if literal or not arg.startswith("-"):
                        pending.setdefault(possible_write(arg, start), set()).update(sources)
                    if not literal and (value := arg.partition("=")[2]):
                        pending.setdefault(possible_write(value, start), set()).update(sources)
            # A possible overwrite does not erase the previous producer.
            # Only a plain unconditional command can establish replacement.
            simple = re.sub(r"'[^'>]*'" + "|" + r'"[^">\\`]*"', "word", text)
            may_skip = start in loop_body or bool(guard_lines)
            plain_write = not uncertain_cwd and not may_skip and not re.search(
                r"""[;&|(){}#`'"\\]|^(?:if|elif|while|until|case|for|then|else|do)\b""", simple.replace(">|", ">"))
            if copied:
                source, target = copied
                target = possible_write(target, start)
                sources = inputs(" ".join((*guard_lines, source))) | {start} | control
                sources.update(alias_inputs({path_key(source)}, [path_key(source)]))
                record_alias(target, sources)
                # A copy or move may fail before touching its destination.
                # A plain command proves neither existence nor readability
                # of the source. Keep earlier writers for that outcome.
                sources.update(producers.get(target, ()))
                changed_outputs.add(target)
                producers[target] = sources
                consumers[target] = 0
            # Persistent descriptors outlive the command that opened them.
            # A duplicate may survive a close, so retain every possible target.
            # Even a child can write an inherited descriptor without shell syntax.
            if descriptor_paths:
                for target in descriptor_paths:
                    pending.setdefault(target, set()).update(sources)
                changed_outputs.update(descriptor_paths)
            for fragment in (effect, body):
                if re.search(r"(?:^|[\s;&|])exec\s+(?:\d+|\{\w+\})?>", fragment):
                    for _, target in redirect.findall(fragment):
                        descriptor_paths.add(possible_write(unquote(target), start))
            outputs = redirect.findall(text) + redirect.findall(body)
            for index, (operator, path) in enumerate(outputs):
                path = possible_write(unquote(path), start)
                if path == "/dev/null":
                    continue
                consumers[path] = 0
                # Under noclobber a failed > leaves the old contents
                # intact. Only >| explicitly forces truncation.
                truncates = operator == ">|" or (operator == ">" and not noclobber)
                # Bash opens redirects left to right. A preceding open
                # can fail before truncation, even for an unconditional echo.
                first_output = index == 0 and "<" not in simple.partition(">")[0]
                access = access_sources(path)
                sources.update(access)
                if truncates and first_output and plain_write and not body and not access:
                    if path in pending or path in producers:
                        all_outputs.clear()
                        changed_outputs.update(pending)
                        changed_outputs.update(producers)
                    pending.pop(path, None)
                    if directory_snapshots:
                        replaced_after.setdefault(len(directory_snapshots), set()).add(path)
                        transfer_cache.pop(path, None)
                    producers[path] = set()
                producers.setdefault(path, set()).update(sources)
                record_alias(path, sources)
            # Bash builtins can replace a variable without assignment syntax.
            # Retain earlier sources too, since the write may be conditional.
            if start in assertions:
                command_words = text.split()
            targets = set(destinations(text, command_words))
            if (plain_write and not body and start not in scoped and
                    command_words in (["set", "+C"], ["set", "+o", "noclobber"],
                                      ["shopt", "-uo", "noclobber"], ["shopt", "-ou", "noclobber"])):
                noclobber = False
            elif "<noclobber>" in targets:
                noclobber = True
                settings.add(start)
            if "DIRSTACK" in targets and "PWD" in targets:
                previous, cwd, uncertain_cwd = change_directory(
                    command_words, plain_write and not body and start not in scoped)
            if indirect_arithmetic(text):
                targets.update(observed_names)
            # Arithmetic attributes turn even literal strings into variable
            # lookups, recursively. Keep prior definitions for such writes.
            for statement in (text, body):
                if integer_declaration.search(statement.translate(str.maketrans("", "", "'\"\\"))):
                    settings.add(start)
                    integer_targets.update(targets)
                    integer_targets.update(re.findall(r"\b[A-Za-z_]\w*", statement))
            if targets:
                if integer_targets.intersection(targets) or (integer_targets and indirect):
                    sources.update(prior_writes)
                prior_writes.add(start)
            for target in targets:
                if target.startswith("<readonly>"):
                    key = target[len("<readonly>"):].partition("[")[0]
                    for item in (key,) if key.isidentifier() else observed_names:
                        protected_names.add(item)
                        values[item] = values.get(item, set()) | sources
                if target.startswith("<export>"):
                    key = target[len("<export>"):]
                    exported.add(key)
                    inherited.update(sources)
                    inherited.update(values.get(key, ()))
                    if body and body not in statements[start]:
                        statements[start] += (body,)
            for target in targets:
                variable = target.partition("[")[0]
                if variable in exported:
                    inherited.update(sources)
                if variable == "<process>" or environment.fullmatch(variable):
                    settings.update(sources)
                    if body and body not in statements[start]:
                        statements[start] += (body,)
                possible = observed_names if indirect or "$" in variable or "`" in variable else (variable,)
                for key in possible:
                    if key == "@" or key.isidentifier():
                        aliases.pop(key, None)
                        values[key] = values.get(key, set()) | sources
            # Subshells share files but their shell assignments do not
            # replace the caller's variables, even under nested groups.
            local_scope = start in scoped
            for match in writes.finditer(text):
                name, operator = match.groups()
                # Shell assignment captures the old value before replacing the name.
                # A rejected assignment keeps the earlier value and its producer.
                match_path = None if name in protected_names else assignment.fullmatch(text)
                if match_path and not may_skip and not local_scope and not ("'" in text and "$" in text):
                    aliases[name] = path_key(unquote(match_path[1]), relative=False)
                else:
                    aliases.pop(name, None)
                value = sources
                if not match_path or operator == "+=" or may_skip or local_scope:
                    value = value | values.get(name, set())
                values[name] = value
            # Bash supplies the previous command's final argument and status implicitly.
            # A closing delimiter returns the group's result. Branches may
            # skip the last textual command, so keep all candidate producers.
            token = re.match(r"(?:!\s+)?([(){\}]|\w+)", text)
            keyword = token[1] if token else ""
            if keyword in closers and not re.search(
                    r"(?:^|[\s;])" + re.escape(closers[keyword]) + r"(?:$|[\s;])", text):
                compound_status.append((closers[keyword], set()))
            if compound_status:
                compound_status[-1][1].update(sources)
            status_sources = sources
            if keyword in closers.values():
                if compound_status and compound_status[-1][0] == keyword:
                    status_sources = compound_status.pop()[1]
                else:
                    status_sources = set(statements)
                if compound_status:
                    compound_status[-1][1].update(status_sources)
            values["_"] = sources
            values["?"] = values["PIPESTATUS"] = status_sources
            if text.endswith("&"):
                values["!"] = sources
        references = inputs(command) | settings
        # A guard can read inputs through its callees even when the
        # assertion itself has no arguments naming those inputs.
        for block in conditions.get(number, ()):
            for fragment in block:
                for body in helper_effects(fragment):
                    references.update(inputs(body))
        # A jump can skip the assertion itself, even without an intermediate write.
        for header in loop_body.get(number, ()):
            references.update(transfers.get(header, ()))
        # A final closing keyword returns the compound command's
        # status. The command itself has not yet been consumed here.
        if ("final shell status" in preparations.get(number, ()) and compound_status
                and command.split(None, 1)[:1] == [compound_status[-1][0]]):
            references.update(compound_status[-1][1])
        # An exit or return without an operand reads the previous
        # status exactly as an explicit "$?" does, including after fi.
        if reads_status(command):
            references.update(values.get("?", ()))
        words = shlex.split(command)
        direct = invocation(command)
        # A plain shell test reads its explicit operands. A child process
        # can inspect all exported values without naming them in the script.
        if not (words[2:3] in (["test"], ["["]) and direct == "holds"
                and not ({"test", "[", direct} & bodies.keys())
                and "$(" not in command and "`" not in command):
            references.update(inherited)
        observed = [command, *(line for group in guards for line in group)]
        for helper in {direct, *words[2:]} & bodies.keys():
            body = helper_text(helper)
            # A helper can read a default file without naming it at the call.
            # Only substitute a known positional argument of the direct call.
            def default(match):
                index = int(match[1])
                if helper == direct and words[0] == direct and index < len(words):
                    arg = words[index]
                    if arg and ("$" not in arg or "/" in arg):
                        return arg
                return match[2]
            body = re.sub(r"\$\{([1-9]\d*):-([^{}]*)\}", default, body)
            references.update(inputs(body))
            observed.append(redirect.sub("", body))
        # Identify another read of the same result without an
        # intervening producer. Unrelated later writes start afresh.
        paths = related(paths_in(" ".join(observed)))
        for path in paths & pending.keys():
            references.update(pending[path])
        observed_files = paths & consumers.keys()
        # Only known scalar tests are independent of possible file aliases.
        # A computed operator or a compound expression may inspect a file.
        operands = words[3:-1] if words[2:3] == ["["] else words[3:]
        if operands[:1] == ["!"]:
            operands = operands[1:]
        builtin = len(words) >= 3 and words[2] not in bodies
        constant = builtin and len(words) == 3 and words[2] in ("true", "false", ":")
        scalar = (builtin and words[2:3] in (["test"], ["["])
                  and not ("$(" in command or "`" in command)
                  and ((len(operands) == 2 and operands[0] in ("-n", "-z"))
                       or (len(operands) == 3 and operands[1] in ("=", "==", "!="))))
        if (observed_files or paths & pending.keys() or direct in ("says", "never_says")
                or (direct == "holds" and not (constant or scalar))):
            # Reads do not consume a possible alias. Repeated reads and
            # copies can all depend on the same variable-directed write.
            readers = [] if scalar or constant else [path_key(arg) for arg in words[2:]]
            for fragment in observed[1:]:
                readers.extend(path_key(unquote(arg)) for arg in re.findall(word, fragment)
                               if re.search(r"\$[a-zA-Z_{]|`", arg))
            references.update(alias_inputs(paths, readers))
        for path in sorted(observed_files):
            consumers[path] += 1
            guards += ((f"read {path} {consumers[path]}",),)
        for group in guards:
            references.update(inputs(" ".join(group)))
        # Inside a literal loop the iteration key already carries each
        # input, including multiplicity. After done the last value matters.
        references.difference_update(loop_headers.get(number, ()))
        if references:
            guards += (tuple(text for i in sorted(references) for text in statements[i]),)
        yield number, command, guards


def cases_of(standards, memo=None):
    """Count complete assertion commands, including repeated labels and continued lines."""
    cases = {}
    program = Path(standards, "templates/review/lib/selftest.sh").read_bytes().decode("utf-8")
    # The parser and helper definitions are those of this gate. Reuse
    # only a complete inventory for the exact text within this comparison.
    if memo is not None and program in memo:
        return memo[program]
    context = runpy.run_path(str(Path(__file__).with_name("selftest_context.py")))
    # LINENO is an implicit arithmetic input. Record the original physical lines
    # before compact legacy loops are expanded, without pinning ordinary checks.
    location = re.compile(r"\bLINENO\b")
    positions = tuple(f"{i} {line.strip()}" for i, line in enumerate(context["shell_lines"](program), 1)
                      if not line.lstrip().startswith("#") and location.search(line))
    # BASH_LINENO observes the caller. Receipt output records the call chain
    # for the current run but does not choose which assertions execute.
    recorder = 'printf \'%s%s\\n\' "${BASH_LINENO[*]}" "${__test_inputs-}" >>"$WORK/assertions" || exit 1'
    caller_sensitive = any("BASH_LINENO" in line and not line.lstrip().startswith("#")
                           and line.strip() != recorder for line in context["shell_lines"](program))
    # Any active source line may be a caller, including a nested helper whose
    # outer invocation did not move. Capture the layout before normalising it.
    callers = tuple(f"{i} {line.strip()}" for i, line in enumerate(context["shell_lines"](program), 1)
                    if line.strip() and not line.lstrip().startswith("#")) if caller_sensitive else ()
    # Only suites predating receipts used echo as a check. A migration back
    # to display-only output within a receipt-enabled suite loses evidence.
    if not re.search(r"(?m)^\s*assertion_passed\s*\(\)", program):
        # Legacy suites used compact literal loops around checking helpers.
        # Only expand a single plain call with literal arguments. The ordinary
        # loop inventory then retains each iteration, including duplicates.
        compact = re.compile(r"(?m)^([ \t]*)(for [A-Za-z_]\w* in(?: [\w./-]+)+; do) "
                             r"([A-Za-z_][\w.:+-]*(?: [\w./-]+)*); done[ \t]*$")
        program = compact.sub(r"\1\2\n\1  \3\n\1done", program)
        program = re.sub(r'(?m)^([ \t]*)echo "ok    ', r'\1assertion_passed "', program)
    lines = context["shell_lines"](program)
    conditions = {}
    proofs = {}
    bindings = {}
    iterations = {}
    preparations = {}
    inactive = set()
    documents = {}
    loop_headers = {}
    loop_body = {}
    scoped = set()
    arm_commands = {}
    final_checks = set()
    sites = context["assertion_sites"](program, proofs, bindings=bindings, arm_commands=arm_commands, iterations=iterations, inactive=inactive, documents=documents,
                                       final_checks=final_checks,
                                       loop_headers=loop_headers, loop_body=loop_body, scoped=scoped,
                                       preparations=preparations, conditions=conditions)
    for number, statement in arm_commands.items():
        lines[number - 1] = statement + "\n"
    # A space separates every pair of fragments, so a name cannot span
    # their boundary. Only retain names with bodies in this inventory.
    guard_helpers = {}
    quoting = str.maketrans("", "", "'\"\\")

    def possible_helpers(fragment):
        if fragment not in guard_helpers:
            # Keep literal names and candidates made from adjacent shell
            # fragments, including commands inside a quoted substitution.
            names = set(re.findall(r"[\w.:+-]+", fragment))
            unquoted = fragment.translate(quoting)
            if unquoted != fragment:
                names.update(re.findall(r"[\w.:+-]+", unquoted))
            guard_helpers[fragment] = proofs.keys() & names
        return guard_helpers[fragment]

    for number, command, guards in observed_sites(
            lines, conditions, preparations, sites, proofs, context, inactive, documents, loop_headers, loop_body, scoped, bindings):
        line = lines[number - 1]
        match = re.match(r'\s*[\w.:+-]+ "([^"]+)"', line)
        label = match[1] if match else command
        if "final shell status" in preparations.get(number, ()) and command == "fi":
            label = "exit status of final if"
        if "final shell status" in preparations.get(number, ()) and command == "done":
            label = "exit status of final loop"
        # Conditions, positional predicates and substitutions can all decide
        # the outcome. Include reachable helper bodies for each of them.
        references = {context["shell_invocation"](line)}
        for guard in guards:
            for fragment in guard:
                references.update(possible_helpers(fragment))
        if "$(" in command or "`" in command:
            references.update(possible_helpers(command))
        references.update(shlex.split(command)[2:])
        references.update(re.findall(r"(?:\$\(|`)\s*([\w.:+-]+)", command))
        roots = tuple(sorted(references.intersection(proofs)))
        helpers = ()
        # Bash resolves a predicate at execution, including inside wrappers.
        # Keep the definition boundary relative to this call, never its line
        # number. Comments and unrelated definitions cannot change the key.
        if roots:
            visible = {}
            pending = {name: bodies for key in roots for name, bodies in proofs[key]}
            while pending:
                name, bodies = pending.popitem()
                if name in visible:
                    continue
                branches = tuple(conditions.get(row, ()) for row in bindings[name] if row < number)
                visible[name] = (branches, bodies)
                for branch in branches:
                    for guard in branch:
                        for fragment in guard:
                            for key in possible_helpers(fragment):
                                pending.update(proofs[key])
            helpers = (roots, tuple(sorted(visible.items())))
        if positions and location.search(str((command, guards, helpers))):
            guards += (positions,)
        if caller_sensitive and "BASH_LINENO" in str((command, guards, helpers)):
            guards += (callers,)
        if helpers or guards:
            command = (guards, helpers, command)
        if number in iterations:
            command = (command, iterations[number].pop())
        assertions = cases.setdefault(label, {})
        assertions[command] = assertions.get(command, 0) + 1
        if number in final_checks:
            # Preserve the execution and its effect on shell success separately.
            # None cannot be a loop iteration. Adding this obligation does not
            # displace the ordinary execution when comparing in reverse.
            assertions[command, None] = 1
    if memo is not None:
        memo[program] = cases
    return cases


def lost_cases(before, after):
    for case, assertions in before.items():
        current = after.get(case, {})
        if any(current.get(command, 0) < count for command, count in assertions.items()):
            yield case


def uncovered_cases(before, after):
    """Match renames one-to-one. Keep helpers, guards, inputs and multiplicity."""
    def identity(command, label):
        if isinstance(command, str):
            # A predicate passed to holds can read the caller's local name
            # through Bash dynamic scope. Its label is part of the input.
            if command.split(None, 1)[0] not in {
                    "assertion_passed", "check", "says", "never_says"}:
                return command
            return re.sub(r'^(\s*[\w-]+ )"' + re.escape(label) + '"(?= |$)',
                          r'\1""', command, count=1)
        if isinstance(command[-1], str):
            guards, helpers, call = command
            # A local function can read any argument, even when it shares
            # the name of a legacy display-only interface.
            if helpers:
                return command
            normalized = identity(call, label)
            # Direct successes also occur in their captured if/else block.
            guards = tuple(tuple(normalized if text == call else text for text in block)
                           for block in guards)
            return (guards, helpers, normalized)
        return (identity(command[0], label), command[1])

    # Only new executions are available for a rename. An unchanged
    # sibling cannot do double duty for a deleted assertion.
    available = {}
    for case, commands in after.items():
        for command, count in commands.items():
            extra = count - before.get(case, {}).get(command, 0)
            if extra > 0:
                key = identity(command, case)
                available[key] = available.get(key, 0) + extra
    for case in lost_cases(before, after):
        for command, count in before[case].items():
            missing = count - after.get(case, {}).get(command, 0)
            if missing > 0:
                key = identity(command, case)
                if available.get(key, 0) < missing:
                    yield case
                    break
                available[key] -= missing


def says_why(result, case):
    """Whether the result names the case with a reason after it: <case> — <three words or more>."""
    return re.search(re.escape(case) + r"\W*[—:-]\s*\w+(\W+\w+){2,}", result) is not None


def changed_ways(previous, candidate, ways, *, sharing=False):
    planner = runpy.run_path(str(Path(__file__).with_name("check_reach.py")))
    return planner["changed_ways"](previous, candidate, ways, SOURCE_PROBES, sharing=sharing)


def run_candidate(command, expected, probe_fd=None, target="", control="", *, control_fd=None,
                  passed_controls=None, confirmed=None, priority=()):
    """The base counts actual completed callbacks, independently of printed lines."""
    with tempfile.TemporaryDirectory() as tmp:
        receipt = Path(tmp, "completed.json")
        observer = Path(__file__).with_name("observe_checks.py").resolve()
        probe = probe_fd is not None
        options = dict(capture_output=True, text=True, pass_fds=(probe_fd,),
                       env=dict(os.environ, STANDARDS_PROBE_FD=str(probe_fd),
                                STANDARDS_PROBE_TARGET=target, STANDARDS_PROBE_CONTROL=control)) if probe else {}
        if control_fd is not None:
            options.update(pass_fds=(control_fd,),
                           env=dict(os.environ, STANDARDS_PROBE_FD=str(control_fd)))
        if priority:
            options["env"] = dict(os.environ, STANDARDS_RETRY_FIRST="\n".join(priority))
        result = subprocess.run([command[0], "-B", observer, receipt, *command[1:]], **options)
        if probe and result.stderr:
            print(result.stderr[-300:], file=sys.stderr, flush=True)
        if not receipt.is_file():
            return 1
        completed, failures = json.loads(receipt.read_text())
        if probe:
            # A stop can be detected inside the callback or by the runner's postcondition.
            return int(result.returncode != 1 or bool(completed) or failures != expected
                       or f"FAIL  {expected[0]}\n" not in result.stdout)
        # A reported scenario failure is different from a broken observer.
        # Only a complete partition of this batch identifies usable controls.
        if (passed_controls is not None and result.returncode == 1 and failures
                and sorted(completed + failures) == sorted(expected)):
            passed_controls.update(completed)
            if confirmed is not None:
                confirmed.update(failures)
            return 1
        if result.returncode or failures or completed != sorted(expected):
            print("Incomplete, failed or duplicate scenario results", flush=True)
            return 1
    return 0


def gate(change, result="", progress=None, fault_cache=None, full=False):
    """What speaks against the changed standards, for the check that was there before them."""
    diagnostics, against, errors = [], [], {}
    try:
        reasons = run_gate(change, result, progress, fault_cache, full, diagnostics, against, errors)
    except Exception as error:
        errors.setdefault("gate", error)
        reasons = diagnostics + against + [str(error)]
    except BaseException as interrupt:
        for reason in diagnostics + against:
            report_during_failure(interrupt, announce, f"AGAINST  {reason}")
        raise
    if errors:
        first = next(iter(errors.values()))
        for reason in reasons:
            report_during_failure(first, announce, f"AGAINST  {reason}")
        raise first
    return reasons


def run_gate(change, result, progress, fault_cache, full, diagnostics, against, errors):
    here = os.path.dirname(HERE)
    inventory_unknown = False
    try:
        memo = {}
        before, after = cases_of(here, memo), cases_of(change, memo)
        uncovered = sorted(uncovered_cases(before, after))
        if uncovered:
            diagnostics.append("restore missing self-test checks or their original inputs: " + "; ".join(uncovered))
        silent = sorted(case for case in lost_cases(before, after)
                        if case not in uncovered and not says_why(result, case))
        if silent:
            diagnostics.append("the self-test has lost cases; the result of the change names each with its "
                           "reason, <case> — <why>: " + "; ".join(silent))
    except Exception as error:
        # Comparison only authorizes reuse. Its failure must not stop
        # independent checks. Interrupts still propagate to the caller.
        diagnostics.append(f"self-test coverage unverified: {error}")
        progress = fault_cache = None
        inventory_unknown = True
    finally:
        memo.clear()
        before = after = None
    asks = asks_of_user(change)
    if asks > USER_ASKS:
        diagnostics.append(f"the scripts turn to the user in {asks} places, and may in {USER_ASKS}: a "
                       "new stop is the loop's own, and says what the loop does next")
    # Only the explanation above depends on the report. The outer decision
    # still binds its exact bytes. Share work only for identical input trees
    # under the runtime-specific cache owned by the base.
    inputs = None
    try:
        if progress and fault_cache:
            inputs = snapshot_key([here, change])
            record = Path(fault_cache) / ("inputs-" + inputs)
            if record.is_file() and record.read_bytes() == inputs.encode():
                print("These trees passed earlier. Rechecked the report.", flush=True)
                return diagnostics
        # stack.py scopes its scratch folder to the runtime and both Git trees.
        # Reuse the snapshot already computed above. Standalone callers retain
        # their own report-specific namespace.
        if inputs:
            progress = Path(progress) / inputs
            progress.mkdir(parents=True, exist_ok=True)
        else:
            progress = progress_for(progress, (here, change), result)
    except Exception as error:
        diagnostics.append(f"fixture snapshot unavailable: {error}")
        inventory_unknown = True
        progress = fault_cache = None
    faults = load(os.path.join(HERE, "faults.py"), "mine").FAULTS
    its_faults = load(os.path.join(change, "tools/faults.py"), "its").FAULTS
    its_check = os.path.join(change, "tools/whole-way.py")
    print("── the ways, by the check as it was", flush=True)
    mode = SimpleNamespace(quick=False, full=full, errors=errors)
    failures = list(try_all(change, None, mode, progress, fault_cache))
    failures.extend((name, str(error), []) for name, error in errors.items())
    failed = {name for name, _, _ in failures}
    confirmed = set()
    against += [f"{what}: {why}" for what, why, _ in failures]
    def unchanged(name):
        return (os.path.isfile(os.path.join(here, name))
                and os.path.isfile(os.path.join(change, name)) and same(here, change, name))

    helper = "tools/check_workers.py"
    absent = all(not os.path.exists(os.path.join(root, helper)) for root in (here, change))
    runner_same = unchanged("tools/stand-ins/gh") and (absent or unchanged(helper))
    shared = None
    original = Path(HERE, "whole-way.py")
    repeat = None
    share_probes = False
    checker_changed = (inventory_unknown or not runner_same
                       or original.stat().st_mode != Path(its_check).stat().st_mode)
    if not checker_changed and original.read_bytes() != Path(its_check).read_bytes():
        try:
            repeat = changed_ways(original, its_check, WAYS, sharing=True)
            share_probes = repeat is not None
            if not share_probes:
                # A changed input reader can invalidate mutation sharing without
                # affecting which ordinary scenarios need another execution.
                repeat = changed_ways(original, its_check, WAYS) or None
        except Exception as error:
            # Planning is optional. Do not lose independent failure reports
            # or grant any cached credit when the planner itself failed.
            diagnostics.append(f"repeat analysis failed: {error}")
            progress = fault_cache = None
        checker_changed = repeat != []
    if checker_changed:
        new = load(its_check, "new")
        gone_callbacks = [name for mine, its in ((WAYS, new.WAYS), (ACTS, new.ACTS), (NAMES, new.NAMES))
                for name in mine if name not in its]
        if gone_callbacks:
            against.append("the check tries less than before: " + ", ".join(gone_callbacks))
        print("── the ways, by the changed check", flush=True)
        if gone_callbacks or failed - {"files", *WAYS}:
            repeat = None
        if repeat:
            print(f"Repeat {len(repeat)} of {len(WAYS)+1} ways: {', '.join(repeat)}", flush=True)
        command = [sys.executable, its_check, "--standards", change]
        for name in repeat or ():
            command.extend(["--only", name])
        expected = repeat or ["files", *new.WAYS]
        # A selective pass supplies no new verdict on the omitted controls.
        inherited = failed - set(expected)
        confirmed.update(inherited)
        failed = failed_controls(progress, "candidate checker", command, expected, confirmed, fault_cache)
        if failed:
            against.append("the changed check does not pass its own standards: " + ", ".join(sorted(failed)))
        failed |= inherited
    # A fault goes only with its script.
    if gone := sorted(name for name in set(faults) - set(its_faults) if os.path.exists(
            os.path.join(change, "templates/review/lib", faults[name][1]))):
        diagnostics.append("faults are no longer looked for: " + ", ".join(gone))
    # An unattributed failure leaves the entire batch unverified.
    clean = {"files", *(new.WAYS if checker_changed else WAYS)}
    # A removed original scenario is still a known failure. Report it
    # without treating unrelated, retained controls as unverified.
    if failed - clean - set(WAYS):
        return diagnostics + against
    clean -= failed
    # Missing callbacks are already reported. Independent controls still count.
    absent_ways = set(WAYS) - set(new.WAYS) if checker_changed else set()
    # Even a fault-only edit must still catch the old mutation. An unchanged checker
    # already tries identical mutations on the candidate below.
    # Comparisons of probe inputs only justify omissions. Losing one
    # requires both complete batches, without shared or cached verdicts.
    full_batches = checker_changed
    try:
        if not full_batches:
            same_shell = {way for way in SHELL_PROBES if (old := shell_inputs(here, way)) is not None
                          and old == shell_inputs(change, way)}
            old_text = reference_inputs(here, faults)
            same_text = old_text is not None and old_text == reference_inputs(change, faults)
        same_fixture = snapshot_key([here]) == snapshot_key([change])
        old_key = fault_key(here, its_check, faults) if fault_cache and trusted_probe_tools(HERE, change) else None
        new_key = fault_key(change, its_check, its_faults)
    except Exception as error:
        diagnostics.append(f"probe inventory unverified: {error}")
        full_batches = True
        same_fixture = False
        old_key = new_key = None
        progress = fault_cache = None
        repeat = None
    # A previous successful candidate often becomes the next base. Retain the
    # earlier result only for that same fixture and pair of checker versions.
    prior = faults if full_batches else {
        key: fault for key, fault in faults.items()
        if its_faults.get(key) != fault or not unchanged("templates/review/lib/" + fault[1])
        or (fault[0] in SHELL_PROBES and fault[0] not in same_shell)
        or (fault[0] in TEXT_PROBES and not same_text)
        or (fault[0] not in SHELL_PROBES | TEXT_PROBES and not same_fixture)}
    if absent_ways:
        prior = {key: fault for key, fault in prior.items() if fault[0] not in absent_ways}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in absent_ways}
    if failed:
        # Source probes carry their own controls. An interrupted batch
        # supplies none for projects. Recover only the controls needed to
        # diagnose mutations, never the overall verdict or a known failure.
        unavailable = failed
        if checker_changed:
            targets = {fault[0] for fault in its_faults.values()}
            if same_fixture:
                targets.update(fault[0] for fault in prior.values())
            needed = (failed & targets) - confirmed - SHELL_PROBES - TEXT_PROBES
            unavailable = set(confirmed)
            for name in sorted(needed):
                isolated = [sys.executable, its_check, "--standards", change, "--only", name]
                if failed_controls(progress, "isolated control", isolated, [name], set(), fault_cache):
                    unavailable.add(name)
                else:
                    clean.add(name)
        if same_fixture:
            prior = {key: fault for key, fault in prior.items() if fault[0] not in unavailable}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in unavailable}
    # The same base can serve many independent PRs. Bind its exact subset
    # to the entire fixture, fault definitions and both checker versions.
    # A subset must never become evidence for the full set.
    batch_key = None
    if prior and old_key and fault_cache:
        batch_key = hashlib.sha256(json.dumps(["base-faults", old_key, sorted(prior)]).encode()).hexdigest()
    def published():
        return batch_key and (verified_faults(fault_cache, old_key)
                              or verified_faults(fault_cache, batch_key))

    if published():
        print("Previous fixture passed these fault probes with this checker", flush=True)
        prior = {}
    if not full_batches or (repeat and share_probes
                               and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES
                               and new.TEXT_PROBES == TEXT_PROBES):
        shared = set()
    separate = set(repeat or ())
    # A partial plan touching source readers already verifies their
    # input contract. Both batches use the candidate reader. prove compares
    # pristine inputs and the mutated target before sharing a result.
    if shared is not None:
        separate.difference_update(SOURCE_PROBES)
        # Only paired probes can share a result. When the target is identical
        # but the trees differ, the mutation cannot remove that difference.
        paired = {(way, script) for way, script, *_ in prior.values()} & {
            (way, script) for way, script, *_ in its_faults.values()}
        reusable = {way for way, script in paired if way not in SHELL_PROBES | TEXT_PROBES
                    and (same_fixture or not unchanged("templates/review/lib/" + script))}
        separate.update(way for way, *_ in (*prior.values(), *its_faults.values())
                        if way not in SHELL_PROBES | TEXT_PROBES and way not in reusable)
    def probes(root, batch, phase, controls, reason):
        errors = {}
        try:
            missed = prove(root, batch, its_check, progress, phase, shared, separate, controls,
                           fault_cache, errors)
        except Exception as error:
            errors.setdefault("batch", error)
        else:
            against.extend(f"{reason}: {name}" for name in missed)
        for name, error in errors.items():
            mode.errors.setdefault(phase, error)
            against.append(f"{phase}: {name}: {error}")

    # Different candidates can share exactly the same base probes. Keep all
    # candidate work independent. A lock alone never supplies a passing result.
    def candidate():
        announce("── the faults put back into the changed standards")
        probes(change, its_faults, "candidate faults", clean, "a fault is not seen")
    deferred = (prior and batch_key and progress
                and check_workers()["run_during_base_check"](fault_cache, batch_key, progress,
                                                              candidate, published))
    # Publication may have raced acquisition of the base claim.
    if prior and published():
        prior = {}
    if prior:
        announce("── the faults of before, by the changed check")
        probes(here, prior, "base faults", clean if same_fixture else (), "the changed check does not see")
    if not deferred:
        candidate()
    if not diagnostics and not against and fault_cache and progress:
        # Only stack.py publishes this staged receipt after the clean-tree check.
        if inputs != snapshot_key([here, change]) or new_key != fault_key(change, its_check, its_faults):
            against.append("candidate changed during fault checks")
        else:
            if prior and batch_key:
                (progress.parent / "base-faults").write_text(batch_key)
            (progress.parent / "candidate-faults").write_text(new_key)
            (progress.parent / "verified-inputs").write_text(inputs)
    return diagnostics + against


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
    parser.add_argument("--fault-cache")
    parser.add_argument("--shell-probe", choices=sorted(SHELL_PROBES))
    parser.add_argument("--text-probe", choices=sorted(TEXT_PROBES))
    options = parser.parse_args()
    standards = os.path.abspath(options.standards)
    source_probe = options.shell_probe or options.text_probe
    if source_probe:
        if try_way(standards, None, source_probe):
            print(f"FAIL  {source_probe}")
            sys.exit(1)
        sys.exit(0)
    if options.prove:
        faults = load(os.path.join(standards, "tools/faults.py"), "faults").FAULTS
        sys.exit(1 if prove(standards, faults) else 0)
    if options.gate:
        result = ""
        if options.result:
            with Path(options.result).open(encoding="utf-8") as file:
                result = file.read()
        against = gate(os.path.abspath(options.gate), result, options.progress, options.fault_cache, options.full)
        print("\n".join(f"AGAINST  {line}" for line in against) or "THE WHOLE WAY HOLDS")
        sys.exit(1 if against else 0)
    for name in options.only or ():
        if name != "files" and name not in WAYS:
            sys.exit(f"no such way: {name}; there are: files, {', '.join(WAYS)}")
    mode = SimpleNamespace(quick=options.quick, full=options.full)
    found = try_all(standards, options.only, mode)
    report_failures(found, options.full)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
