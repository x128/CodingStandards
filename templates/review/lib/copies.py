"""Reclaim only disposable worktrees the loop created and their private build outputs."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from simulator_cache import trim_idle


def git(*args, cwd=None):
    return sp.check_output(["git", *args], cwd=cwd, text=True).strip()


def common(path):
    return (path / git("rev-parse", "--git-common-dir", cwd=path)).resolve()


def directory_id(path):
    st = path.stat()
    return [st.st_dev, st.st_ino]


def start(branch):
    if branch.startswith("-") or git("check-ref-format", "--branch", branch) != branch:
        raise ValueError("use a literal branch name")
    base = git("symbolic-ref", "--short", "HEAD")
    storage = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "codingstandards"
    storage.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = Path(tempfile.mkdtemp(prefix="review-copy-", dir=storage)).resolve()
    work = parent / "work"
    git("worktree", "add", "-qb", branch, str(work), "HEAD")
    output = parent / "outputs"
    output.mkdir()
    record = dict(base=base, branch=branch, path=str(parent), parent=directory_id(parent),
                  work=directory_id(work), outputs=directory_id(output))
    (index / parent.name).write_text(json.dumps(record))
    print(f"Copy: {work}\nDisposable builds and recordings: {output}")


def submodules(work):
    return [row.split("\t", 1)[1] for row in git("ls-files", "-sz", cwd=work).split("\0")
            if row.startswith("160000 ")]


def module_changes(module):
    if git("status", "--porcelain", "--untracked-files=all", cwd=module):
        return True
    ignored = git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", cwd=module)
    for path in ignored.split("\0"):
        if not path:
            continue
        file = Path(path)
        if file.suffix != ".pyc" or file.parent.name != "__pycache__":
            return True
    return False


def generated(path):
    if not path or path == ".review/current-task.json":
        return True
    file = Path(path)
    if (file.name.startswith(".env") or file.suffix in (".key", ".pem", ".p12", ".keystore")
            or file.name in ("credentials", "local.properties", "gradle.properties")):
        return False
    if path.startswith(".review/runs/"):
        return True
    if file.parts[0] in (".gradle", ".kotlin", ".build", "DerivedData"):
        return True
    return any(part == "build" and child in ("bin", "outputs", "intermediates", "tmp", "generated",
               "kotlin", "reports", "classes", "libs", "test-results", "resources",
               "processedResources", "kotlinMultiplatformStructure", "xcode-frameworks")
               for part, child in zip(file.parts, file.parts[1:]))


def check(record):
    parent = Path(record["path"])
    work = parent / "work"
    if (parent.resolve() != parent or directory_id(parent) != record["parent"]
            or work.is_symlink() or directory_id(work) != record["work"]
            or common(work) != repo):
        return "copy identity changed"
    if work == Path.cwd() or work in Path.cwd().parents:
        return "current copy"
    for name in submodules(work):
        module = work / name
        if not (module / ".git").exists():
            if module.exists() and any(module.iterdir()):
                return "unknown submodule files"
            continue
        if (module.is_symlink() or module.resolve() != module
                or module_changes(module)
                or git("rev-list", "--max-count=1", "--all", "--reflog", "--not", "--remotes", cwd=module)
                or submodules(module)):
            return "submodule contains local state"
    if git("branch", "--show-current", cwd=work) != record["branch"]:
        return "branch changed"
    commit = git("rev-parse", "HEAD", cwd=work)
    if commit != record.get("finished"):
        return "head changed after QA"
    proof = Path(git("rev-parse", "--absolute-git-dir", cwd=work)) / "review-merged"
    if not (proof.is_file() and proof.read_text().strip() == commit):
        if sp.run(["git", "merge-base", "--is-ancestor", commit, "refs/heads/" + record["base"]]).returncode:
            return "merge not confirmed"
    if git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none", cwd=work):
        return "local changes"
    if any(
            row.startswith("S ") or row[0].islower() for row in git("ls-files", "-v", cwd=work).splitlines() if row):
        return "unchecked files"
    if list(work.glob(".review/runs/*/running.json")):
        return "run still active"
    ignored = git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", cwd=work)
    if not all(map(generated, ignored.split("\0"))):
        return "other ignored files"
    if any(work.glob(".review/runs/after-merge-*/owed.json")):
        pending = sp.check_output(
            ["bash", "-c", 'LIB_DIR="$1"; . "$1/common.sh" && after_merge_unsettled',
             "check", str(Path(__file__).resolve().parent)], cwd=work)
        if pending.strip():
            return "check post-merge evidence"
    output = parent / "outputs"
    if output.is_symlink() or directory_id(output) != record["outputs"]:
        return "output directory changed"
    return ""


def tidy(ticket, record, reason=None):
    parent = Path(record["path"])
    if ticket.name != parent.name or not parent.name.startswith("review-copy-"):
        raise ValueError("unrecognized copy")
    if record.get("retired"):
        finish(parent, ticket, record)
        return
    if reason is None:
        reason = check(record)
    size = int(sp.check_output(["du", "-sk", str(parent)]).split()[0])
    if reason:
        print(f"Kept {parent} ({size} KiB): {reason}")
        return
    work = parent / "work"
    # Git refuses even a pristine initialized submodule without this option. Never
    # retry a failed remove with it. Validate the entire copy again after measurement.
    options = ["--force"] if submodules(work) else []
    marker = parent / "retiring"
    marker.touch(exist_ok=True)
    try:
        # task-run checks the marker after publishing running.json. External
        # writers, including a terminal in the worktree, also keep the copy.
        if check(record) or busy(parent):
            print(f"Kept {work} ({size} KiB): busy or changed during measurement")
            return
        git("worktree", "remove", *options, str(work))
        record.update(retired=True, size=size)
        temp = ticket.with_suffix(".tmp")
        temp.write_text(json.dumps(record))
        temp.replace(ticket)
    finally:
        marker.unlink(missing_ok=True)
    finish(parent, ticket, record)


def busy(parent):
    result = sp.run(["lsof", "-nP", "-t", "+D", str(parent)], capture_output=True, timeout=30)
    return result.returncode != 1 or bool(result.stdout or result.stderr)


def finish(parent, ticket, record):
    if parent.resolve() != parent or directory_id(parent) != record["parent"] or busy(parent):
        print(f"Kept outputs in {parent}: in use or changed, originally {record['size']} KiB")
        return
    output = parent / "outputs"
    if output.exists():
        if output.is_symlink() or directory_id(output) != record["outputs"]:
            raise ValueError("output directory changed")
        shutil.rmtree(output)
    parent.rmdir()
    ticket.unlink()
    print(f"Retired {parent} ({record['size']} KiB)")


def main(action, *branches):
    if action == "copy" and len(branches) == 1:
        main("retry")
        start(branches[0])
        return
    if not (action == "retry" and not branches or action == "tidy" and branches):
        raise ValueError("batch.sh copy <new-branch> | tidy <finished-branch>...")
    pending = []
    # Record the whole finished batch before reclaiming anything. A later run
    # can retry a busy copy, never a new commit or a reused branch name.
    for ticket in index.glob("review-copy-*"):
        if ticket.name.endswith(".tmp"):
            continue
        try:
            record = json.loads(ticket.read_text())
            if not record.get("retired") and record["branch"] in branches:
                if git("branch", "--show-current") != record["base"]:
                    print(f"Kept {ticket}: run from the original base")
                    continue
                work = Path(record["path"]) / "work"
                record["finished"] = git("rev-parse", "HEAD", cwd=work)
                reason = check(record)
                if reason in ("", "run still active"):
                    temp = ticket.with_suffix(".tmp")
                    temp.write_text(json.dumps(record))
                    temp.replace(ticket)
                pending.append((ticket, record, reason))
            elif record.get("finished") or record.get("retired"):
                pending.append((ticket, record, None))
            elif action == "tidy":
                parent = Path(record["path"])
                if parent.resolve() == parent and directory_id(parent) == record["parent"]:
                    size = int(sp.check_output(["du", "-sk", str(parent)]).split()[0])
                    print(f"Kept {parent} ({size} KiB): {record['branch']} outside finished batch")
        except (ValueError, KeyError, OSError, sp.SubprocessError) as error:
            print(f"Check {ticket}: {error}", file=sys.stderr)

    for ticket, record, reason in pending:
        try:
            tidy(ticket, record, reason)
        except (ValueError, KeyError, OSError, sp.SubprocessError) as error:
            print(f"Check {ticket}: {error}", file=sys.stderr)


if __name__ == "__main__":
    repo = common(Path.cwd())
    index = repo / "review-copies"
    index.mkdir(exist_ok=True)
    with (index / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        main(*sys.argv[2:])
        if sys.argv[2] in ("tidy", "retry"):
            try:
                trim_idle(repo, Path(sys.argv[1]).resolve())
            except (OSError, KeyError, ValueError, sp.SubprocessError) as error:
                print(f"Check simulator caches: {error}", file=sys.stderr)
