"""Assemble ready local task snapshots for one ordinary delivery. Never transfer verdicts."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys

LIB = Path(__file__).resolve().parent
TASK = Path(".review/current-task.json")


def require(ok, reason):
    if not ok:
        raise SystemExit(f"{reason}. Keep the source tasks separate or retry in a fresh copy.")


def git(folder, *args, data=None):
    return sp.run(["git", *args], cwd=folder, input=data, stdout=sp.PIPE,
                  check=True).stdout


def ref(folder, *args):
    return os.fsdecode(git(folder, *args)).strip()


def repository(folder):
    return (folder / ref(folder, "rev-parse", "--git-common-dir")).resolve()


def patch(folder, base, tree):
    return git(folder, "diff", "--binary", "--full-index", "--no-renames",
               "--no-ext-diff", "--no-textconv", base, tree, "--")


def member(folder, base, common):
    require(repository(folder) == common, "Different repository")
    task = json.loads((folder / TASK).read_text())
    branch = ref(folder, "branch", "--show-current")
    require(branch == "task/" + task["id"] and task.get("regression") == "after-merge",
            "Expected a ready task on its own branch")
    for key in ("exit_criteria", "scope", "affects"):
        require(isinstance(task.get(key), list) and (task[key] or key == "affects"), f"Check {key}")
    require(task.get("category") and not task.get("members"), "Incomplete or nested task")
    head = ref(folder, "rev-parse", "HEAD")
    require(ref(folder, "merge-base", base, head) == base, "Update the source branch first")
    require(not git(folder, "diff", "--name-only") and
            not git(folder, "ls-files", "--others", "--exclude-standard"), "Stage the finished work")
    tree = ref(folder, "write-tree")
    names = git(folder, "diff", "--no-renames", "--name-only", "-z", base, tree).split(b"\0")[:-1]
    require(names and not any(b"\n" in n or n.startswith(b".review/") for n in names),
            "Empty or incompatible change")
    # Use exactly the scope rules of land.sh, before combining the scopes.
    scoped = sp.run(["bash", "-c", 'source "$1/common.sh"; only_task_work',
                     "scope", str(LIB)], input=b"\n".join(names)+b"\n", stdout=sp.PIPE, check=True).stdout
    outside = sp.run(["bash", "-c", 'source "$1/common.sh"; outside_scope "$2"',
                      "scope", str(LIB), str(folder / TASK)], input=scoped, stdout=sp.PIPE, check=True).stdout
    require(scoped and not outside, f"Check scope of {branch}")
    return dict(task=task, branch=branch, head=head, tree=tree, paths=list(map(os.fsdecode, names)))


def combine(folders):
    here = Path.cwd()
    branch = ref(here, "branch", "--show-current")
    require(len(folders) >= 2 and branch.startswith("task/") and not TASK.exists()
            and not TASK.is_symlink() and not git(here, "status", "--porcelain"),
            "Use a clean new task branch with two or more ready worktrees")
    base = ref(here, "rev-parse", "HEAD")
    common = repository(here)
    members = [member(Path(f).resolve(), base, common) for f in folders]
    tasks = [m["task"] for m in members]
    require(len({branch, *(m["branch"] for m in members)}) == len(tasks)+1,
            "Duplicate task branch")
    require(len({t["category"] for t in tasks}) == 1, "Different review policies")
    criteria = []
    for t in tasks:
        for item in t["exit_criteria"]:
            prefix = t["id"] + ": "
            criteria.append(dict(item, text=prefix+item["text"]) if isinstance(item, dict)
                            else prefix+item)
    group = dict(id=branch[5:], title=" + ".join(t["id"]+" "+t["title"] for t in tasks),
                 category=tasks[0]["category"], regression="after-merge", exit_criteria=criteria,
                 scope=sorted({s for t in tasks for s in t["scope"]}),
                 affects=sorted({c for t in tasks for c in t["affects"]}),
                 base=base, members=members)
    paths = [path.casefold() for m in members for path in m["paths"]]
    require(len(paths) == len(set(paths)), "Overlapping files")
    delta = b"".join(patch(here, base, m["tree"]) for m in members)
    git(here, "apply", "--check", "--index", data=delta)
    require(delta and base == ref(here, "rev-parse", "HEAD")
            and branch == ref(here, "branch", "--show-current")
            and not git(here, "status", "--porcelain"), "Empty or changed candidate")
    require(not TASK.parent.is_symlink(), "Linked review directory")
    with TASK.open("x") as out:
        json.dump(group, out, indent=2)
    try:
        git(here, "apply", "--index", data=delta)
    except sp.CalledProcessError:
        TASK.unlink()
        raise
    print("Run land.sh, autotests.sh and review.sh on this candidate only. Check each member."
          " Merge the whole PR. Keep review repairs here. Never use a group pass for a subset.")


def route(key):
    members = json.loads(TASK.read_text())["members"]
    suspects = [m for m in members if key in m["paths"] or key in m["task"]["affects"]]
    print("Candidates only. Reproduce the failure on subsets, including interactions.")
    for m in suspects or members:
        print(m["branch"], m["tree"])


if __name__ == "__main__":
    try:
        if sys.argv[1] == "combine":
            combine(sys.argv[2:])
        elif len(sys.argv) == 3:
            route(sys.argv[2])
        else:
            sys.exit("batch.sh route <case-id-or-path>")
    except (OSError, ValueError, TypeError, KeyError, sp.CalledProcessError) as error:
        sys.exit(f"Cannot prepare or map the shared build: {error}. Keep source tasks separate.")
