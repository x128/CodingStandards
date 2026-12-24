"""One ordered check of trusted local changes. Only merge.sh lands a PR."""
import contextlib
import hashlib
import json
import os
import platform
import time
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def require(ok, why):
    if not ok:
        raise SystemExit(why)


def rev(name):
    return output("git", "rev-parse", "--verify", "--end-of-options", name)


def tree(name):
    return rev(name + "^{tree}")


@contextlib.contextmanager
def checkout(parent, name, commit):
    root = parent / name / "CodingStandards"
    root.parent.mkdir()
    subprocess.run(["git", "worktree", "add", "-q", "--detach", root, commit], cwd=ROOT, check=True)
    try:
        yield root
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", root], cwd=ROOT, check=True)


def early(root):
    lib = root / "templates/review/lib"
    world = SimpleNamespace(lib=str(lib), project=str(root.parent))
    ways = runpy.run_path(str(ROOT / "tools/whole-way.py"))
    faults = runpy.run_path(str(root / "tools/faults.py"))["FAULTS"]
    errors = []
    for name in ("every_stop", "one_source_of_names", "texts_name_what_is_there"):
        try:
            ways[name](world)
        except ways["Broken"] as error:
            errors.append(str(error))
    for name, (_, script, target, replacement) in faults.items():
        path = lib / script
        if not path.is_file() or not target or target == replacement or path.read_text().count(target) != 1:
            errors.append(f"{script}: cannot inject {name}")
    for error in errors:
        print("FAIL", root.parent.name, error)
    print(f"{root.parent.name}: {len(errors)} errors across 3 source checks and {len(faults)} fault targets")
    return not errors


def receipt(common, previous, head):
    folder = common / "unseen"
    name = tree(head)
    lines = (folder / name).read_text().splitlines()
    require(len(lines) == 2 and lines[0].strip() and lines[1] in ("provider=claude", "provider=codex")
            and (folder / lines[1].split("=")[1] / name).read_text().splitlines() == lines,
            f"{head}: missing or incomplete independent comparison")
    task = hashlib.sha256(Path(lines[0]).read_text().encode()).hexdigest()
    require(json.loads((folder / "steps" / name).read_text()) ==
            dict(base=tree(previous), tree=name, receipt=(folder / name).read_text(), task=task),
            f"{head}: comparison inputs changed")
    return task


def verify(base, heads, land):
    common = (ROOT / output("git", "rev-parse", "--git-common-dir")).resolve()
    steps = [base, *heads]
    for previous, head in zip(steps, heads):
        require(tree(previous) != tree(head) and rev(head) == head, f"Empty or unpinned step {head}")
        subprocess.run(["git", "merge-base", "--is-ancestor", previous, head], cwd=ROOT, check=True)
    if land:
        require(receipt(common, base, heads[0]) != receipt(common, heads[0], heads[1]), "Compare both tasks independently")
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        copies = [stack.enter_context(checkout(Path(tmp), str(i+1), h)) for i, h in enumerate(heads)]
        require(all([early(root) for root in copies]), "Repair the named step before integration")
        # Each runner checks the actual group contents and environment, even on a warm run.
        pending = common / "stack-pending"
        failed = pending.read_text() if pending.is_file() else ""
        for index in sorted(range(len(heads)), key=lambda i: str(i) != failed):
            head, root = heads[index], copies[index]
            pending.write_text(str(index))
            print("Checking", head, flush=True)
            subprocess.run([root / "templates/review/lib/selftest.sh"], cwd=root, check=True)
            require(rev(head + "^{tree}") == output("git", "-C", root, "write-tree")
                    and not output("git", "-C", root, "status", "--porcelain"), "Test changed its checkout")
            pending.unlink(missing_ok=True)


def gate(head, result):
    """Reuse only a complete base-owned full gate for these two trees and this result."""
    inputs = [tree("HEAD"), tree(head), Path(result).read_text(), platform.platform(), sys.version,
              [output(tool, "--version").splitlines()[0] for tool in ("git", "bash", "jq")],
              [os.getenv(key) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                           "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]]
    digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-gates"
    folder.mkdir(exist_ok=True)
    record = folder / digest
    require(not output("git", "status", "--porcelain"), "Check from a clean base")
    if record.is_file() and record.read_bytes() == digest.encode():
        print(f"{head}: identical integration passed earlier")
        return
    with tempfile.TemporaryDirectory() as tmp:
        archive = subprocess.check_output(["git", "archive", head], cwd=ROOT)
        subprocess.run(["tar", "xf", "-", "-C", tmp], input=archive, check=True)
        subprocess.run([sys.executable, "tools/whole-way.py", "--gate", tmp, "--result", result],
                       cwd=ROOT, check=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        out.write(digest.encode())
    os.replace(out.name, record)


def pull(number, head, branch, previous=None, expected_checks=False):
    fields = "headRefName,headRefOid,baseRefName,isCrossRepository,isDraft,state"
    fields += ",statusCheckRollup"
    for attempt in range(61):
        info = json.loads(output("gh", "pr", "view", number, "--json", fields))
        if previous and info["headRefOid"] == previous:
            time.sleep(2)
            continue
        require(info["headRefOid"] == head, f"PR {number} moved")
        checks = info["statusCheckRollup"]
        states = [item.get("conclusion") or item.get("state") or item.get("status") for item in checks]
        pending = set(states) - {"SUCCESS", "NEUTRAL", "SKIPPED"}
        require(pending <= {"EXPECTED", "QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED"},
                f"PR {number}: failed checks {pending}")
        if not pending and (checks or not expected_checks):
            break
        time.sleep(5)
    else:
        raise SystemExit(f"PR {number}: waiting for the checked head and its checks")
    require(info["state"] == "OPEN" and not info["isDraft"] and not info["isCrossRepository"]
            and info["headRefOid"] == head and info["baseRefName"] == branch
            and info["headRefName"] != branch, f"PR {number} changed or not ready")
    return info["headRefName"], bool(checks)


def tip(url, branch):
    return output("git", "ls-remote", "--exit-code", url, "refs/heads/" + branch).split()[0]


def land(root, base, head, branch, name, step):
    subprocess.run([root / "tools/merge.sh", *step], cwd=root, check=True,
                   env=dict(os.environ, STACK_BASE=base, STACK_HEAD=head,
                            STACK_BRANCH=branch, STACK_NAME=name))


def main(mode, *args):
    base = rev("HEAD")
    if mode == "--gate" and len(args) == 2:
        return gate(*args)
    if mode == "--check-stack" and len(args) in (1, 2):
        verify(base, [rev(arg + "^{commit}") for arg in args], False)
        return
    require(mode == "--stack" and len(args) == 8,
            "usage: merge.sh --check-stack rev [rev] | --stack PR SHA ISSUE RESULT PR SHA ISSUE RESULT")
    p, a, i, f, q, b, j, g = args
    require(all(x.isdecimal() and x == str(int(x)) for x in (p, q, i, j))
            and p != q and i != j and not Path(f).samefile(g)
            and all(Path(x).read_text().strip() for x in (f, g)), "Expected two distinct steps")
    branch = output("git", "symbolic-ref", "--short", "HEAD")
    url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
    require(not output("git", "status", "--porcelain") and tip(url, branch) == base, "Update the base")
    (first, _), (second, checks) = pull(p, a, branch), pull(q, b, branch)
    require(first != second, "Expected distinct branches")
    verify(base, [a, b], True)
    gate(a, f)
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "first", a) as root:
        subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate", b, Path(g).resolve()],
                       cwd=root, check=True)
    require(pull(p, a, branch)[0] == first and pull(q, b, branch)[0] == second, "Branches changed")
    land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()))
    merged = output("gh", "pr", "view", p, "--json", "mergeCommit", "-q", ".mergeCommit.oid")
    require(tip(url, branch) == merged and rev(merged + "^") == base and tree(merged) == tree(a)
            and pull(q, b, branch)[0] == second, "First PR merged. Recheck the second against the new base")
    # Integrate the squash without rewriting the reviewed branch or accepting a different tree.
    # The first tree is exactly the squash tree, even when both changes edit one line.
    joined = output("git", "commit-tree", tree(b), "-p", b, "-p", merged, "-m", "Integrate " + branch)
    require(tip(url, second) == b and tip(url, branch) == merged, "Branches moved")
    subprocess.run(["git", "push", url, joined + ":refs/heads/" + second], cwd=ROOT, check=True)
    require(pull(q, joined, branch, b, checks)[0] == second, "Second branch changed")
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
        land(root, merged, joined, branch, second, (q, j, Path(g).resolve()))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Stack stopped: {error}")
