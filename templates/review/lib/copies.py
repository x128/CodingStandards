"""Retire registered clean worktrees. Only the registered scratch directory is disposable."""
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
    parent = reuse(branch)
    if parent is None:
        parent = Path(tempfile.mkdtemp(prefix="review-copy-", dir=storage)).resolve()
        git("worktree", "add", "-qb", branch, str(parent / "work"), "HEAD")
        (parent / "outputs").mkdir()
    work = parent / "work"
    output = parent / "outputs"
    scratch = output / "scratch"
    scratch.mkdir(mode=0o700)
    record = dict(base=base, branch=branch, path=str(parent), parent=directory_id(parent),
                  work=directory_id(work), outputs=directory_id(output), scratch=directory_id(scratch))
    (index / parent.name).write_text(json.dumps(record))
    print(f"Copy: {work}\nDisposable builds and recordings: {scratch}")


def scratch_path():
    work = Path.cwd()
    parent = work.parent
    ticket = index / parent.name
    if not ticket.is_file() or not parent.name.startswith("review-copy-"):
        return
    record = json.loads(ticket.read_text())
    output = parent / "outputs"
    scratch = output / "scratch"
    if "scratch" not in record:
        return
    if (str(parent) != record["path"] or work.name != "work" or scratch.resolve() != scratch
            or any(directory_id(path) != record[key] for path, key in
                   [(parent, "parent"), (work, "work"), (output, "outputs"), (scratch, "scratch")])):
        raise ValueError("copy or scratch directory changed")
    print(scratch)


def submodules(work):
    return [row.split("\t", 1)[1] for row in git("ls-files", "-sz", cwd=work).split("\0")
            if row.startswith("160000 ")]


def module_changes(module):
    return (git("status", "--porcelain", "--untracked-files=all", "--ignored", cwd=module)
            or any(not row.startswith("H ") for row in git("ls-files", "-v", cwd=module).splitlines()))


def reuse(branch):
    # Git refuses to retire a populated submodule. Switch a clean copy with its pinned dependency.
    revision = git("rev-parse", "HEAD")
    if submodules(Path.cwd()) != ["CodingStandards"]:
        return None
    pin = git("rev-parse", revision + ":CodingStandards")
    for ticket in index.glob("review-copy-*"):
        if ticket.name.endswith(".tmp"):
            continue
        try:
            record = json.loads(ticket.read_text())
            if not record.get("idle"):
                continue
            parent = Path(record["path"])
            work = parent / "work"
            if parent.name != ticket.name or location(record) != work or check(record):
                continue
            module = work / "CodingStandards"
            if not (module / ".git").exists() or git("branch", "--show-current", cwd=module):
                continue
            if git("rev-parse", "HEAD", cwd=module) != pin:
                source = Path.cwd() / "CodingStandards"
                if not (source / ".git").exists() or source.resolve() != source:
                    continue
                # Copy only the locally available pin. Keep normal remote refs.
                git("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                    str(source), f"{pin}:refs/review/pins/{pin}", cwd=module)
            marker = parent / "retiring"
            marker.touch(exist_ok=False)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, sp.SubprocessError) as error:
            print(f"Skipped {ticket}: {error}", file=sys.stderr)
            continue
        try:
            if (busy(parent) or check(record) or any((parent / "outputs").iterdir())
                    or (parent / ".spent").exists()):
                continue
            git("switch", "--no-overwrite-ignore", "--recurse-submodules",
                "-qc", branch, revision, cwd=work)
            return parent
        finally:
            marker.unlink(missing_ok=True)
    return None


def location(record):
    parent = Path(record["path"])
    folder = record.get("retiring", "")
    if folder:
        if not folder.startswith(".retire-") or Path(folder).name != folder:
            raise ValueError("invalid retirement path")
        target = parent / folder / "work"
        if target.exists():
            return target
        # Git moves into an existing directory if another process claimed
        # the destination while we were restoring this worktree.
        nested = parent / "work" / "work"
        if nested.resolve() == nested and nested.is_dir() and directory_id(nested) == record["work"]:
            return nested
    return parent / "work"


def check(record, *, before_archive=False):
    parent = Path(record["path"])
    work = location(record)
    if (parent.resolve() != parent or directory_id(parent) != record["parent"]
            or work.is_symlink() or directory_id(work) != record["work"]
            or common(work) != repo):
        return "copy identity changed"
    if work.resolve() != work or work.parent == parent / "work":
        return f"restore destination occupied, copy at {work}"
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
                or git("rev-parse", "HEAD", cwd=module) != git("rev-parse", "HEAD:" + name, cwd=work)
                or git("rev-list", "--max-count=1", "--all", "--reflog", "--not", "--remotes",
                       "--glob=refs/review/pins/*", cwd=module)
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
    if ignored and (not before_archive or any(
            key != ".review/current-task.json" and not key.startswith(".review/runs/")
            for key in ignored.split("\0") if key)):
        return "other ignored files"
    # An external merge may not yet have produced its owed.json.
    listed = {json.loads(path.read_text())["pr_url"]
              for path in work.glob(".review/runs/after-merge-*/owed.json")}
    for qa in work.glob(".review/runs/*/qa.json"):
        if any(item.get("verdict") == "after_merge" for item in json.loads(qa.read_text()).get("items", [])):
            comment = qa.with_name("pr-comment.json")
            if not comment.exists() or json.loads(comment.read_text()).get("pr_url") not in listed:
                return "check post-merge evidence"
    if listed:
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
        reason = check(record, before_archive=True)
    size = int(sp.check_output(["du", "-sk", str(parent)]).split()[0])
    if reason:
        print(f"Kept {parent} ({size} KiB): {reason}")
        return
    work = location(record)
    # Let Git refuse changes made since the last check, including populated submodules.
    marker = parent / "retiring"
    marker.touch(exist_ok=True)
    try:
        # task-run checks the marker after publishing running.json. External
        # writers, including a terminal in the worktree, also keep the copy.
        if check(record, before_archive=True) or busy(parent):
            print(f"Kept {work} ({size} KiB): busy or changed during measurement")
            return
        # Host setup ignores both paths. Preserve their contents outside the
        # reusable tree, after checking outstanding work and before rechecking it.
        items = [work / ".review" / name for name in ("runs", "current-task.json")]
        if any(path.exists() for path in items):
            if (any(path.resolve() != path for path in items)
                    or git("ls-files", "--", ".review/runs", ".review/current-task.json", cwd=work)):
                raise ValueError("review records linked or tracked")
            archive = Path(tempfile.mkdtemp(prefix="review-evidence-", dir=parent.parent))
            print(f"Saved review evidence in {archive}")
            for path in items:
                if path.exists():
                    path.rename(archive / path.name)
            if check(record) or busy(parent):
                print(f"Kept {work}: changed or in use")
                return
        if (work / "CodingStandards/.git").exists() and submodules(work) == ["CodingStandards"]:
            output = parent / "outputs"
            if discard_scratch(parent, output, record) and not any(output.iterdir()):
                record["idle"] = True
                temp = ticket.with_suffix(".tmp")
                temp.write_text(json.dumps(record))
                temp.replace(ticket)
                print(f"Reusable {work} at its existing standards pin")
            return
        # Move away from the public build path before the final inspection. A writer
        # opening that old path cannot put data inside the copy Git will remove.
        if work.parent == parent:
            folder = Path(tempfile.mkdtemp(prefix=".retire-", dir=parent))
            record["retiring"] = folder.name
            temp = ticket.with_suffix(".tmp")
            temp.write_text(json.dumps(record))
            temp.replace(ticket)
            try:
                git("worktree", "move", str(work), str(folder / "work"))
            except sp.CalledProcessError:
                folder.rmdir()
                raise
            work = location(record)
        if busy(parent) or check(record):
            old = parent / "work"
            if not old.exists() and not old.is_symlink():
                git("worktree", "move", str(work), str(old))
                work.parent.rmdir()
                work = location(record)
            print(f"Kept {work}: changed or in use")
            return
        git("worktree", "remove", str(work))
        work.parent.rmdir()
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


def discard_scratch(parent, output, record):
    # Older tickets and other output files carry no disposal authority.
    scratch = output / "scratch"
    spent = parent / ".spent"
    if "scratch" in record and (scratch.exists() or spent.exists()):
        # Detach before deleting. Retry the detached tree after interruption.
        # A late writer to the original name gets a different directory.
        target = spent if spent.exists() else scratch
        if (target.is_symlink() or directory_id(target) != record["scratch"]
                or busy(parent) or not shutil.rmtree.avoids_symlink_attacks):
            print(f"Kept {target}: changed, unsafe or in use")
            return False
        if target == scratch:
            scratch.rename(spent)
        if spent.is_symlink() or directory_id(spent) != record["scratch"] or busy(spent):
            raise ValueError(f"scratch changed or in use: {spent}")
        shutil.rmtree(spent)
    return True


def finish(parent, ticket, record):
    if parent.resolve() != parent or directory_id(parent) != record["parent"]:
        print(f"Kept outputs in {parent}: in use or changed, originally {record['size']} KiB")
        return
    output = parent / "outputs"
    if output.exists():
        if output.is_symlink() or directory_id(output) != record["outputs"]:
            raise ValueError("output directory changed")
        if not discard_scratch(parent, output, record):
            return
        try:
            output.rmdir()
        except OSError:
            print(f"Kept {output}: still in use or not empty")
            return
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
            if record.get("idle"):
                work = location(record)
                size = int(sp.check_output(["du", "-sk", str(work)]).split()[0])
                print(f"Reserved for reuse: {work} ({size} KiB)")
                continue
            if not record.get("retired") and record["branch"] in branches:
                if git("branch", "--show-current") != record["base"]:
                    print(f"Kept {ticket}: run from the original base")
                    continue
                work = location(record)
                record["finished"] = git("rev-parse", "HEAD", cwd=work)
                reason = check(record, before_archive=True)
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
        except (ValueError, KeyError, TypeError, AttributeError, OSError, sp.SubprocessError) as error:
            print(f"Check {ticket}: {error}", file=sys.stderr)

    for ticket, record, reason in pending:
        try:
            tidy(ticket, record, reason)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, sp.SubprocessError) as error:
            print(f"Check {ticket}: {error}", file=sys.stderr)


if __name__ == "__main__":
    repo = common(Path.cwd())
    index = repo / "review-copies"
    if sys.argv[1:] == ["scratch"]:
        scratch_path()
        sys.exit(0)
    index.mkdir(exist_ok=True)
    with (index / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        main(*sys.argv[2:])
        if sys.argv[2] in ("tidy", "retry"):
            try:
                trim_idle(repo, Path(sys.argv[1]).resolve())
            except (OSError, KeyError, ValueError, sp.SubprocessError) as error:
                print(f"Check simulator caches: {error}", file=sys.stderr)
