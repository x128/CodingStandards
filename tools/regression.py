"""Queue merged commits, run in a private checkout and publish no data."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and sys.argv[1:2] == ["worker"]:
    ROOT = Path.cwd()
PYTHON = [sys.executable, "-B"]
CHECKS = {"providers": [*PYTHON, "tools/evals/test_providers.py"],
          "notes": [*PYTHON, "tools/test_release_notes.py"],
          "loop": ["templates/review/lib/selftest.sh"],
          "delivery": [*PYTHON, "tools/whole-way.py", "--full"],
          "updates": ["tools/acts.sh"]}


def git(*args):
    return sp.check_output(["git", *args], cwd=ROOT, text=True).strip()


def save(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        json.dump(data, out)
    os.replace(out.name, path)


def verify_cases(at, revision, log):
    # This path only consumes results. It has no authority to transmit private cases.
    try:
        name = git("config", "--get", "standards.issues").split("/")[-1]
    except sp.CalledProcessError:
        return False
    cases = common.parent.parent / name / "evals"
    if not cases.is_dir():
        return False
    return sp.run([*PYTHON, "tools/evals/evals.py", str(cases), "--standards", revision,
                   "--recorded", str(cases / "results")], cwd=at, stdout=log,
                  stderr=sp.STDOUT).returncode == 0


def current(at, folder, name, revision):
    passed = folder / (name + ".ok")
    if not passed.exists() or passed.read_text() != revision:
        return False
    if name != "updates":
        return True
    try:
        projects = sp.check_output(["tools/acts.sh", "--inputs"], cwd=at)
        return bool(projects) and projects == (folder / "projects").read_bytes()
    except (OSError, sp.CalledProcessError):
        return False


def run(revision):
    folder = store / revision
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        at = Path(tmp) / "standards"
        git("worktree", "add", "--quiet", "--detach", str(at), revision)
        try:
            def check(item):
                name, command = item
                passed = folder / (name + ".ok")
                if current(at, folder, name, revision):
                    return True
                passed.unlink(missing_ok=True)
                if name == "updates":
                    command = [*command, "--record-inputs", str(folder / "projects")]
                with (folder / (name + ".log")).open("w") as log:
                    result = sp.run(command, cwd=at, stdout=log, stderr=sp.STDOUT)
                if result.returncode:
                    return False
                passed.write_text(revision)
                return True

            with (folder / "behavior.log").open("w") as log:
                results = {"behavior": verify_cases(at, revision, log)}
            save(folder / "result.json", results)
            with ThreadPoolExecutor(max_workers=3) as pool:
                results.update(zip(CHECKS, pool.map(check, CHECKS.items())))
            save(folder / "result.json", results)
            return all(results.values())
        finally:
            git("worktree", "remove", "--force", str(at))


def verify(revision):
    folder = store / revision
    missing = [key for key in CHECKS if not current(ROOT, folder, key, revision)]
    if not verify_cases(ROOT, revision, sp.DEVNULL):
        missing.append("behavior")
    if missing:
        sys.exit(f"Regression incomplete for {revision}: {', '.join(missing)}. "
                 f"See {folder}. Keep independent work moving. Do not request private data in chat.")


def queue(revision):
    # The child keeps this lock across the quiet period and the run, even after the
    # temporary merge checkout goes away. A crash makes the same commit retryable.
    with (store / "queue.lock").open("a") as lock, (store / (revision + ".lock")).open("a") as job:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"Regression already queued or running for {revision}")
            return
        if pending.exists():
            previous = json.loads(pending.read_text())[0]
            if previous != revision:
                status = sp.run(["git", "merge-base", "--is-ancestor", revision, previous],
                                cwd=ROOT).returncode
                if status == 0:
                    return
                if status != 1:
                    sys.exit("Cannot compare queued commits. The previous request is unchanged.")
        ticket = [revision, time.time_ns()]
        with tempfile.NamedTemporaryFile(dir=store, suffix=".py", delete=False) as copy:
            copy.write(Path(__file__).read_bytes())
        try:
            with (store / "worker.log").open("a") as log:
                sp.Popen([*PYTHON, copy.name, "worker", str(ticket[1])], cwd=common.parent,
                         stdin=sp.DEVNULL, stdout=log, stderr=sp.STDOUT, start_new_session=True,
                         pass_fds=(job.fileno(),))
        except OSError:
            Path(copy.name).unlink(missing_ok=True)
            raise
        save(pending, ticket)
    print(f"Regression queued for {revision}. Results in {store / revision}")


def worker(ticket):
    time.sleep(60)
    # Wait outside the queue and worker locks. Process exit also releases the batch.
    batch = os.environ.get("STANDARDS_LANDING", "")
    if batch.startswith("landing-") and Path(batch).name == batch:
        try:
            with (common / batch).open("rb") as handle:
                fcntl.flock(handle, fcntl.LOCK_SH)
        except FileNotFoundError:
            pass  # The stack finished during the quiet period.
    with (store / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with (store / "queue.lock").open("a") as gate:
            fcntl.flock(gate, fcntl.LOCK_SH)
            if not pending.exists():
                return False
            revision, latest = json.loads(pending.read_text())
        if ticket == latest:
            try:
                os.nice(10)
            except PermissionError:
                pass
            return run(revision)
    return True


if __name__ == "__main__":
    os.umask(0o077)
    common = (ROOT / git("rev-parse", "--git-common-dir")).resolve()
    store = common / "regression"
    store.mkdir(exist_ok=True)
    pending = store / "pending.json"
    action, target = sys.argv[1:]
    if action == "worker":
        if Path(__file__).resolve().parent == store:
            Path(__file__).unlink()
        sys.exit(0 if worker(int(target)) else 1)
    revision = git("rev-parse", "--verify", target + "^{commit}")
    if action == "queue":
        queue(revision)
    elif action == "verify":
        verify(revision)
    else:
        sys.exit("usage: regression.py queue|verify <revision>")
