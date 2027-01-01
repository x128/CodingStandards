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


def project_ignores(source):
    """The executable is supplied separately. Keep every installed file,
    including names and modes of other tools, in the project history."""
    tools = Path(source) / "tools"
    def ignore(folder, names):
        removed = {".git", "__pycache__"}
        if Path(folder) == tools:
            removed.add("whole-way.py")
        return removed
    return ignore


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
                        ignore=project_ignores(standards))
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
                    report_during_failure(interrupt, report_exception, "files", earlier)
                raise
        found.append(combined)
        if errors:
            first = errors[0]
            report_during_failure(first, report_failures, found, True)
            for other in errors[1:]:
                report_during_failure(first, report_exception, "files", other)
            if isinstance(first, OSError) and hasattr(BaseException, "add_note"):
                details = ["".join(format_exception(error)) for error in errors[1:]]
                details.extend(f"{name}: {reason}\n{log}" for name, reason, log in found)
                report_during_failure(first, BaseException.add_note, first, "\n".join(details))
            raise first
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
        for top, _, names in checked_walk(os.path.join(standards, folder), optional=True):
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


def joint_decisions(world):
    red_test(world)
    records = list(Path(world.project, ".review/runs").glob("*/e2e.json"))
    if len(records) != 1:
        raise Broken("expected one recorded end-to-end failure")
    result = subprocess.run(
        ["bash", os.path.join(HERE, "test-joint-decisions.sh"), world.lib, world.root,
         records[0].parent], cwd=world.project, env=world.env, capture_output=True,
        text=True, timeout=120)
    if result.returncode:
        raise Broken("joint decisions failed: " + (result.stdout + result.stderr)[-600:])
    # A nested Python command cannot be identified by observing only the
    # parent shell process. Verify the actual wrong decision, not just an exit.
    fault = load(os.path.join(HERE, "faults.py"), "joint_fault").JOINT_FAULT
    with tempfile.TemporaryDirectory() as tmp:
        damaged = broken(str(Path(world.lib).parents[2]), tmp, fault)
        if not damaged:
            raise Broken("cannot inject the critical routing error")
        report = Path(world.root, "joint/report")
        for action, lib in (("repair", Path(world.lib)), ("review", Path(damaged, "templates/review/lib"))):
            project = Path(tmp, action)
            subprocess.run(["git", "init", "-q", project], env=world.env, check=True, timeout=15)
            trial = subprocess.run([lib / "batch.sh", "decide", report], cwd=project, env=world.env,
                                   capture_output=True, text=True, timeout=30)
            if trial.returncode:
                raise Broken("decision command did not run: " + trial.stderr[-400:])
            output = json.loads(trial.stdout)
            actions = {key: value["action"] for key, value in output["decisions"].items()}
            if (output["failures"] != json.loads(report.read_text())["failures"]
                    or actions != dict(A=action, B="review", C="review", X="hold")):
                raise Broken(f"expected {action} for the critical failure, got {actions}")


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
    "stops: joint failures": joint_decisions,
    "stops: failed /qa": failed_qa, "stops: not what was asked": other_work,
}


# What happens between the steps is tried on a change that holds every act on every kind of file.
WITH_EVERY_FILE = ("an update after a task", "a second landing", "two tasks", "the base moves", "the base is taken in",
                   "no network at the landing", "no network at the check",
                   "no network at the merge")


def try_way(standards, folder, name):
    if sys.flags.optimize:
        raise RuntimeError("whole-way requires Python assertions. Remove -O and PYTHONOPTIMIZE.")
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
    workers = load(os.path.join(HERE, "check_workers.py"), "workers")
    api = {"capacity": workers.capacity, "worker": workers.worker, "inherited": workers.inherited}
    if hasattr(workers, "sibling_busy"):
        api["sibling_busy"] = workers.sibling_busy
    if hasattr(workers, "run_during_base_check"):
        api["run_during_base_check"] = workers.run_during_base_check
    return api


def checked_walk(root, optional):
    def failed(error):
        # A project may omit a whole document tree. A partial scan
        # of an existing tree cannot establish which documents agree.
        if optional and isinstance(error, FileNotFoundError) and error.filename == root:
            return
        raise error
    return os.walk(root, onerror=failed)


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
    detail = str(error)
    announce(f"FAIL  check raised {type(error).__name__}: {name} — {detail}")


def snapshot_key(roots, report="", *, equivalent=None, ignore_content=(), added=()):
    """Identify the files copied to the fixture, including modes and symlink targets."""
    digest = hashlib.sha256()
    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    add(report.encode())
    add(sys.version.encode())
    for root in roots:
        add(b"root")
        for parent, directories, files in checked_walk(root, optional=False):
            directories[:] = sorted(set(directories) - {".git", "__pycache__"})
            for name in sorted(directories + files):
                if name in {".git", "__pycache__"}:
                    continue
                path = Path(parent, name)
                relative = path.relative_to(root)
                if relative in added and not path.is_symlink() and (path.is_file() or path.is_dir()):
                    continue
                add(os.fsencode(relative))
                add(str(path.lstat().st_mode).encode())
                if path.is_symlink():
                    add(os.fsencode(os.readlink(path)))
                elif path.is_file() and relative != equivalent and relative not in ignore_content:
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


def outside_project_probes(name):
    """The driver and standalone unit tests are not loaded by project probes."""
    # The gate compares the resolved definitions by key, including both
    # targets and replacement text. The project subprocess does not load
    # the inventory. Stored receipts still include the complete file.
    return name in {"integration_gate.py", "faults.py"} or bool(re.fullmatch(r"test_[a-zA-Z0-9_]+[.]py", name))


def trusted_probe_tools(base_tools, candidate, *, equivalent=None, ignore_units=False):
    """A different reader could consult files outside its own tools directory."""
    tools = Path(candidate) / "tools"
    omitted = set()
    for root in (Path(base_tools), tools):
        if not root.is_dir() or root.is_symlink():
            return False
        for parent, directories, files in checked_walk(root, optional=False):
            if any((Path(parent) / name).is_symlink() for name in directories + files):
                return False
            if ignore_units and Path(parent) == root:
                omitted.update(Path(name) for name in files
                               if outside_project_probes(name) and (root / name).is_file())
    return snapshot_key([tools], equivalent=equivalent, ignore_content=omitted) == snapshot_key(
        [base_tools], equivalent=equivalent, ignore_content=omitted)


def only_unit_tests_changed(base, candidate, *, scenario_file=None):
    """Project probes never load the comparison driver or discover Python unit tests.

    Only the content of existing standalone modules may differ. The complete
    inventory still checks names, modes, helpers, fixtures and the checker.
    No saved result uses this comparison.
    """
    base = Path(base)
    candidate = Path(candidate)
    omitted = set()
    if scenario_file is not None:
        # The planner already identified which scenarios changed. Text
        # probes retain both versions even when project probes can share.
        omitted.update((scenario_file, Path("README.md")))
    for root in (base, candidate):
        for parent, directories, files in checked_walk(root, optional=False):
            directories[:] = sorted(set(directories) - {".git", "__pycache__"})
            for name in directories + files:
                path = Path(parent, name)
                if (parent == str(root / "tools") and name in files
                        and outside_project_probes(name)):
                    if not path.is_file():
                        return False
                    omitted.add(path.relative_to(root))
                if (scenario_file is not None and path.parent == root / "standards"
                        and path.suffix == ".md" and name in files and path.is_file()):
                    omitted.add(path.relative_to(root))
                if not path.is_symlink():
                    continue
                if (path.parent != root / ".claude/skills"
                        or os.readlink(path) != f"../../.agents/skills/{name}"
                        or not path.is_dir()):
                    return False
    return (snapshot_key([base], ignore_content=omitted)
            == snapshot_key([candidate], ignore_content=omitted))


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


def report_during_failure(error, report, *args):
    """Keep collecting siblings and preserve the original exception if diagnostics fail."""
    try:
        report(*args)
    except Exception:
        if hasattr(BaseException, "add_note"):
            BaseException.add_note(error, "Failure diagnostics unavailable")


def completed(pool, names, run, history, phase, priority=(), deferred=None):
    """Submit prior failures first and report each result when ready."""
    ordered = sorted(names, key=lambda name: (not retry_hint(history, phase, name), name not in priority))
    pending = {pool.submit(run, name): name for name in ordered}
    errors = {}
    unreported = set(ordered)
    try:
        for future in concurrent.futures.as_completed(pending):
            name = pending[future]
            try:
                result = future.result()
            except BaseException as error:
                # Only defer signals stored by the worker. A signal in the
                # collecting thread must still reach its caller immediately.
                if not isinstance(error, Exception) and future.exception() is not error:
                    raise
                unreported.discard(name)
                errors[name] = error
                retry_hint(history, phase, name, True)
                report_during_failure(error, report_exception, name, error)
            else:
                retry_hint(history, phase, name, bool(result))
                unreported.discard(name)
                yield name, result
    except (KeyboardInterrupt, SystemExit):
        for name in unreported:
            retry_hint(history, phase, name, True)
        raise
    for name in names:
        if name in errors and not isinstance(errors[name], Exception):
            signal = errors[name]
            # An early exit supplies no check result. Keep the worker's
            # original signal intact until all siblings have reported.
            if isinstance(signal, SystemExit) and (signal.code is None or signal.code == 0):
                raise SystemExit(1) from signal
            raise signal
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
        sample = World(shared, tempfile.mkdtemp(dir=folder))
        return halved(shared, folder, every_file(sample), quick)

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
    ignore = (shutil.ignore_patterns(".git", "__pycache__") if fault[0] in SOURCE_PROBES
              else project_ignores(standards))
    shutil.copytree(standards, copy, symlinks=True, dirs_exist_ok=True, ignore=ignore)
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
    if lib.is_symlink():
        return None
    scripts = sorted(lib / name for name in os.listdir(lib)
                     if name.endswith(".sh") and name not in excluded)
    paths = [Path(standards, "update.sh"), *scripts]
    if any(path.is_symlink() or not path.is_file() for path in paths):
        return None
    return tuple((str(path.relative_to(standards)), path.read_bytes()) for path in paths)


def failed_controls(progress, phase, command, names, confirmed=None, history=None, allow_subset=True):
    """Reuse a full pass. On failure retain only individually confirmed controls."""
    passed = set()
    def execute():
        # Keep the original batch as part of each receipt. A failure on
        # another checkout or in another phase cannot authorize an omission.
        def individual(name, job):
            return checked(progress, phase + " completed", [names, name], job, True)
        if allow_subset and progress is not None:
            passed.update(name for name in names if individual(name, lambda: False))
        pending = [name for name in names if name not in passed]
        if not pending:
            return 0
        request = command
        if passed:
            request = command[:command.index("--only")] if "--only" in command else list(command)
            for name in pending:
                request.extend(["--only", name])
        priority = [name for name in pending if retry_hint(history, phase, name)]
        completed = set()
        try:
            status = run_candidate(request, pending, passed_controls=completed, confirmed=confirmed,
                                   priority=priority)
        except (KeyboardInterrupt, SystemExit):
            for name in pending:
                retry_hint(history, phase, name, name not in completed)
            for name in completed:
                individual(name, lambda: True)
            raise
        for name in pending:
            if not status or name in completed:
                retry_hint(history, phase, name, False)
                if status:
                    individual(name, lambda: True)
                    passed.add(name)
            else:
                retry_hint(history, phase, name, True)
        return status
    if checked(progress, phase, names, execute, 0):
        return set(names) - passed
    return set()


def prove(standards, faults, check=os.path.abspath(__file__), progress=None, phase="faults",
          shared=None, changed_probes=(), clean_ways=(), history=None, deferred=None,
          original_faults=None):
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
            announce("No passing control for: " + ", ".join(sorted(blocked)), flush=True)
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
                announce(f"{way}: using complete fixture: {type(error).__name__}: {error}", flush=True)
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
    # A successful source mutation already includes its pristine control.
    # Snapshot before workers start. Only an identical source fixture counts.
    verified = {(item[0], item[2]) for item in (shared or ())
                if len(item) == 4 and item[0] in SOURCE_PROBES}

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
                if inputs and (way, identity) in verified:
                    failed = False
                elif not inputs or way not in controls:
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
        if run_candidate(command, [way], fd, script, control,
                         (original_faults or {}).get(name) == faults[name]):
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


def literal_lines(source):
    """Preserve physical input where a blank or comment can be shell data.

    Never use a document delimiter to skip the ordinary inventory. For a
    multiline token, shlex consumes as many lines as needed in one pass.
    """
    lines = iter(source.split("\n"))
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "<<" in line and "<<<" not in line:
            match = re.search(r"<<(-?) *([\x22\x27]?)([A-Za-z_0-9]+)\2(?:\s|$)", line)
            yield line
            for body in lines:
                yield body
                if match and (body.lstrip("\t") if match[1] else body) == match[3]:
                    break
            continue
        try:
            shlex.split(line)
        except ValueError:
            if line.endswith(chr(92)) and "#" not in line and line[:-1].endswith((" ", "\t")):
                try:
                    shlex.split(line[:-1])
                    continue
                except ValueError:
                    pass
            yield line
            # Keep quote state without reparsing the accumulated body.
            # Only quote state matters. Treat hashes as ordinary characters
            # without changing the lexer or the source stored in the inventory.
            lexer = shlex.shlex(line.replace("#", "x"), posix=True)
            try:
                list(lexer)
            except ValueError:
                pass
            for body in lines:
                yield body
                if lexer.state not in ("'", '"'):
                    break
                lexer = shlex.shlex(lexer.state + body.replace("#", "x"), posix=True)
                try:
                    list(lexer)
                    break
                except ValueError:
                    continue


def cases_of(standards):
    """Report changed checks for review. Only the worker can certify execution."""
    source = Path(standards, "templates/review/lib/selftest.sh").read_bytes().decode("utf-8")
    helpers = {"check", "holds", "says", "never_says", "land", "review"}
    helpers.update(re.findall(r"^ *([\w-]+)\s*\(\)\s*\{", source, re.M))
    cases = {("multiline shell source",): [(None, ("<literal>", line))
                                             for line in literal_lines(source)]}
    # Nested substitutions have independent quote scopes. A physically
    # balanced line can leave an argument open across an apparent comment.
    if any("$(" in line and line.count('"') >= 2 and line.count("$(") > line.count(")")
           for line in source.split("\n")):
        cases[("nested shell input",)] = [
            (None, ("<physical>", index, line))
            for index, line in enumerate(source.split("\n"))
            if not line.strip() or "#" in line]
    if "LINENO" in source:
        cases[("line-sensitive program",)] = [(None, ("<physical>", source))]
    section = suite = "selftest"
    # A continuation inside a string or a here-document can change
    # execution. Only fold a complete shell prefix at a word boundary,
    # outside documents. Keep even a blank next line when uncertain.
    pending = ""
    continued = False
    for physical in source.split("\n"):
        raw, pending = pending + physical, ""
        if continued:
            cases.setdefault((section,), []).append((None, ("<continued>", physical)))
        continued = raw.endswith(chr(92))
        if continued and raw[:-1].endswith((" ", "\t")) and "#" not in raw and "<<" not in source:
            try:
                shlex.split(raw[:-1])
            except ValueError:
                pass
            else:
                pending = raw[:-1]
                continued = False
                continue
        line = raw.strip(" \t")
        # Match the worker's section syntax. Ordinary comments must
        # not split an ordered sequence into independent inventories.
        if re.fullmatch(r"# (?:suite|part): \w+", physical) and raw == physical:
            if line.startswith("# suite: "):
                section = suite = line[2:]
            elif section == "selftest" and (section,) not in cases:
                # A standalone fragment keeps its first label for diagnostics.
                section = line[2:]
            elif suite not in {"selftest", "suite: fixtures", "suite: finish"}:
                section = suite + "/" + line[2:]
        if not line or line.startswith("#"):
            continue
        try:
            # A # inside a shell word is data (notably the argument count).
            # Only discard a separate, unquoted comment after a check.
            # Strip comments only after complete, simple shell words.
            # shlex can split a quote-adjacent hash into a separate token.
            code, marker, _ = line.partition("#")
            if (marker and code.endswith((" ", "\t")) and
                    re.fullmatch(r"""(?:(?:[a-zA-Z0-9_./:=+-]+|"[^"\\$]*"|"\$\w+"|'[^']*')[ \t]+)+""",
                                 code) is not None):
                line = code.rstrip(" \t")
            tokens = shlex.split(line, posix=False)
            words = shlex.split(line)
            # Quoted shell words can touch. Keep their true argument boundaries
            # as well as quoting, which distinguishes expansion from literals.
            signature = tuple(tokens) + ("argv:", *words)
            # Shell expansions and compound expressions can use whitespace
            # as data. A word splitter alone cannot certify these edits.
            if re.search(r"[$][{(]|`|\[\[|\(\(", line):
                signature += ("<shell expression>", line)
        except ValueError:
            words, signature = [], ("<unparsed>", line)
        # Here documents can contain indentation-sensitive programs.
        indent = raw[:len(raw) - len(raw.lstrip(" \t"))]
        if any(ord(c) < 32 and c != "\t" for c in raw):
            signature = ("<control characters>", raw)
        # Bash requires a here-document terminator to occupy the line
        # exactly. Ignoring trailing whitespace can swallow later checks.
        trailing = raw[len(raw.rstrip(" \t")):]
        if trailing:
            signature += ("<trailing>" + trailing,)
        if indent:
            signature += ("<indent>" + indent,)
        i = 0
        while i < len(words) and re.match(r"^\w+=", words[i]):
            i += 1
        name = None
        if i + 1 < len(words) and words[i] in helpers and words[i+1] != "=":
            name = words[i+1]
        elif words[:1] == ["echo"] and len(words) > 1 and words[1].startswith("ok "):
            name = words[1][3:].strip()
        if name:
            counts = cases.setdefault(name, {})
            key = section, signature
            counts[key] = counts.get(key, 0) + 1
        cases.setdefault((section,), []).append((name, signature))
    return cases


def safe_addition(name, tokens):
    if not tokens:
        return False
    if not name:
        return False
    # holds executes its remaining arguments as a command in this shell.
    # An arbitrary command can exit or overwrite the accumulated failures.
    return (tokens[0] in {"check", "says", "never_says"}
            and not re.search(r"[;&|<>$`()]", " ".join(tokens)))


def lost_cases(before, after):
    """Allow added checks. Report missing calls by name and a changed flow once."""
    lost = {name for name, calls in before.items() if isinstance(name, str)
            and any(after.get(name, {}).get(call, 0) < n for call, n in calls.items())}
    yield from lost
    # A worker executes fixtures, suite setup, one part and the finish
    # block as a single shell program. Additions before a continuation
    # can change its inputs (including $? and PIPESTATUS).
    sections = {key[0] for key in before.keys() | after.keys() if isinstance(key, tuple)}
    continued = {"suite: fixtures"} | {name.split("/part: ")[0] for name in sections
                                       if "/part: " in name}
    if "suite: finish" in sections:
        continued.update(name for name in sections if name.startswith("suite: "))
    shared = {(name,) for name in continued}
    # A section comment cannot make inserted executable lines disappear.
    for key in after.keys() - before.keys():
        if key in shared or (isinstance(key, tuple) and any(not safe_addition(*row) for row in after[key])):
            yield key[0]
    for key, rows in before.items():
        if isinstance(key, str):
            continue
        # An inserted assertion may be the operand of an earlier shell
        # operator, even if the following statement never reads $?. Only
        # appended assertions leave the existing command sequence intact.
        revised = after.get(key, [])
        if key in shared and revised != rows:
            yield key[0]
            continue
        if revised[:len(rows)] == rows and all(
                safe_addition(*row) for row in revised[len(rows):]):
            continue
        names = {name for name, _ in rows if name}
        yield next(iter(names)) if len(names) == 1 else key[0]



def says_why(result, case):
    """Whether the result names the case with a reason after it: <case> — <three words or more>."""
    return re.search(re.escape(case) + r"\W*[—:-]\s*\w+(\W+\w+){2,}", result) is not None


def changed_ways(previous, candidate, ways, *, sharing=False):
    planner = runpy.run_path(str(Path(__file__).with_name("check_reach.py")))
    return planner["changed_ways"](previous, candidate, ways, SOURCE_PROBES, sharing=sharing)


def run_candidate(command, expected, probe_fd=None, target="", control="", original_fault=False, *,
                  control_fd=None,
                  passed_controls=None, confirmed=None, priority=()):
    """The base counts actual completed callbacks, independently of printed lines."""
    with tempfile.TemporaryDirectory() as tmp:
        receipt = Path(tmp, "completed.json")
        observer = Path(__file__).with_name("observe_checks.py").resolve()
        probe = probe_fd is not None
        options = dict(capture_output=True, text=True, pass_fds=(probe_fd,),
                       env=dict(os.environ, STANDARDS_PROBE_FD=str(probe_fd),
                                STANDARDS_PROBE_TARGET=target, STANDARDS_PROBE_CONTROL=control,
                                STANDARDS_PROBE_ORIGINAL=str(int(original_fault)))) if probe else {}
        if control_fd is not None:
            options.update(pass_fds=(control_fd,),
                           env=dict(os.environ, STANDARDS_PROBE_FD=str(control_fd)))
        if priority:
            options["env"] = dict(os.environ, STANDARDS_RETRY_FIRST="\n".join(priority))
        # Optimized Python drops assert statements before a callback runs.
        options.setdefault("env", os.environ.copy()).pop("PYTHONOPTIMIZE", None)

        def interrupted():
            if probe or passed_controls is None:
                return
            try:
                done = json.loads(receipt.with_suffix(".partial").read_text())
                if (isinstance(done, list) and all(isinstance(item, str) for item in done)
                        and len(set(done)) == len(done) and set(done) < set(expected)):
                    passed_controls.update(done)
            except (OSError, ValueError):
                pass
        try:
            result = subprocess.run([command[0], "-B", observer, receipt, *command[1:]], **options)
        except KeyboardInterrupt:
            interrupted()
            raise
        if result.returncode < 0:
            interrupted()
            return 1
        if probe and result.stderr:
            announce(result.stderr[-300:], diagnostic=True, flush=True)
        # An interrupted worker can leave no final record. An existing
        # record that cannot be read is an observer error, not a verdict.
        try:
            results = json.loads(receipt.read_text())
        except FileNotFoundError:
            if result.returncode:
                interrupted()
            return 1
        if (not isinstance(results, list) or len(results) not in ((2,) if probe else (2, 3))
                or not all(isinstance(part, list) and all(isinstance(n, str) for n in part)
                           for part in results)):
            return 1
        if len(results) == 3 and not probe:
            completed, failures, unfinished = results
        else:
            completed, failures = results
            unfinished = []
        if probe:
            # A stop can be detected inside the callback or by the runner's postcondition.
            return int(result.returncode != 1 or bool(completed) or failures != expected
                       or f"FAIL  {expected[0]}\n" not in result.stdout)
        # A reported scenario failure is different from a broken observer.
        # Only a complete partition of this batch identifies usable controls.
        # An interrupted callback can exit with its own positive status.
        # Only the observer's complete three-part record can explain that exit.
        reported = result.returncode == 1 or (result.returncode > 0 and bool(unfinished))
        if (passed_controls is not None and reported and (failures or unfinished)
                and sorted(completed + failures + unfinished) == sorted(expected)):
            passed_controls.update(completed)
            if confirmed is not None:
                confirmed.update(failures)
            return 1
        if result.returncode or failures or unfinished or completed != sorted(expected):
            announce("Incomplete, failed or duplicate scenario results", flush=True)
            return 1
    return 0


def gate(change, result="", progress=None, fault_cache=None, full=False, history=None):
    """What speaks against the changed standards, for the check that was there before them."""
    diagnostics, against, errors, failures = [], [], {}, []
    try:
        reasons = run_gate(change, result, progress, fault_cache, full, history, failures, diagnostics, against, errors)
    except Exception as error:
        errors.setdefault("gate", error)
        reasons = diagnostics + against + [f"{type(error).__name__}: {error}"]
    except BaseException as interrupt:
        report_during_failure(interrupt, report_failures, failures, full)
        for reason in diagnostics + against:
            report_during_failure(interrupt, announce, f"AGAINST  {reason}")
        raise
    if errors:
        first = next(iter(errors.values()))
        report_during_failure(first, report_failures, failures, full)
        for reason in reasons:
            report_during_failure(first, announce, f"AGAINST  {reason}")
        raise first
    return reasons


def run_gate(change, result, progress, fault_cache, full, history, failures, diagnostics, against, errors):
    # Resolve only the controller of this checkout. Never import it during
    # a scenario launch or from a candidate supplied to the comparison.
    driver = runpy.run_path(str(Path(__file__).with_name("integration_gate.py")))
    return driver["run_gate"](
        change, result, progress, fault_cache, full, history, failures, diagnostics, against, errors,
        HERE=HERE, USER_ASKS=USER_ASKS, ACTS=ACTS, NAMES=NAMES, WAYS=WAYS,
        SHELL_PROBES=SHELL_PROBES, SOURCE_PROBES=SOURCE_PROBES, TEXT_PROBES=TEXT_PROBES,
        announce=announce, asks_of_user=asks_of_user, cases_of=cases_of, changed_ways=changed_ways,
        check_workers=check_workers, failed_controls=failed_controls, fault_key=fault_key,
        load=load, lost_cases=lost_cases, only_unit_tests_changed=only_unit_tests_changed,
        progress_for=progress_for, prove=prove, reference_inputs=reference_inputs, same=same,
        says_why=says_why, shell_inputs=shell_inputs, snapshot_key=snapshot_key,
        trusted_probe_tools=trusted_probe_tools, try_all=try_all, verified_faults=verified_faults,
    )


def main():
    if sys.flags.optimize:
        raise RuntimeError("whole-way requires Python assertions. Remove -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(usage=__doc__.split("Usage: ")[1].split("Exit:")[0])
    parser.add_argument("--standards", default=os.path.dirname(HERE))
    parser.add_argument("--only", action="append")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--prove", action="store_true")
    parser.add_argument("--gate")
    parser.add_argument("--result", "--r", "--re")
    parser.add_argument("--progress")
    parser.add_argument("--fault-cache")
    parser.add_argument("--retry-history")
    parser.add_argument("--shell-probe", choices=sorted(SHELL_PROBES))
    parser.add_argument("--text-probe", choices=sorted(TEXT_PROBES))
    options = parser.parse_args()
    standards = os.path.abspath(options.standards)
    source_probe = options.shell_probe or options.text_probe
    if source_probe:
        if try_way(standards, None, source_probe):
            announce(f"FAIL  {source_probe}")
            sys.exit(1)
        sys.exit(0)
    if options.prove:
        faults = load(os.path.join(standards, "tools/faults.py"), "faults").FAULTS
        joint = try_all(standards, ["stops: joint failures"], SimpleNamespace(quick=False, full=True))
        report_failures(joint, True)
        sys.exit(1 if prove(standards, faults) or joint else 0)
    if options.gate:
        result = ""
        if options.result:
            with Path(options.result).open(encoding="utf-8") as file:
                result = file.read()
        against = gate(os.path.abspath(options.gate), result, options.progress, options.fault_cache,
                       options.full, options.retry_history)
        announce("\n".join(f"AGAINST  {line}" for line in against) or "THE WHOLE WAY HOLDS")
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
