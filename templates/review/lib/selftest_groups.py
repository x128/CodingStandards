"""Run independent parts of the loop self-test on private copies of their inputs."""
import concurrent.futures
from collections import deque
import fcntl
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import threading
import time
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
LIB = Path("templates/review/lib")
SCRIPT = LIB / "selftest.sh"
GROUPS = ("review", "publish", "setup", "update", "tools")
INPUTS = {
    "review": (),
    "publish": ("tools/stand-ins/gh",),
    "setup": ("templates/review/project", "templates/agents", "update.sh"),
    "update": ("update.sh", ".githooks", "VERSION"),
    "tools": ("tools/evals", "tools/merge.sh", "tools/scripts-key.sh", ".claude/hooks", "VERSION"),
}
STOP = threading.Event()


def pieces():
    chunks = re.split(r"^# suite: (\w+)\n", (ROOT / SCRIPT).read_text(), flags=re.M)
    if chunks[1::2] != ["fixtures", *GROUPS, "finish"]:
        raise ValueError("unexpected self-test sections")
    return chunks[0], dict(zip(chunks[1::2], chunks[2::2]))


def sections(parts):
    """Split only at declared project boundaries. Each worker gets its own fixtures."""
    jobs = {}
    for group in GROUPS:
        blocks = re.split(r"^# part: (\w+)\n", parts[group], flags=re.M)
        if len(blocks) == 1:
            jobs[group] = blocks[0]
            continue
        for name, body in zip(blocks[1::2], blocks[2::2]):
            key = group + "-" + name
            if key in jobs or not body.strip():
                raise ValueError(f"duplicate or empty self-test section: {key}")
            jobs[key] = blocks[0] + body
    return jobs


def prepare(group, root):
    launcher, parts = pieces()
    # Give each worker only the files under test. Setup scans the complete suite.
    suite = group.split("-")[0]
    excluded = [] if group == "setup" else ["selftest.sh"]
    if suite in ("review", "publish"):
        excluded.extend(["setup-check.sh", "setup.md", "pre-push", "permissions.py"])
    shutil.copytree(ROOT / LIB, root / LIB, symlinks=True,
                    ignore=shutil.ignore_patterns(*excluded))
    for name in INPUTS[suite]:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, target, symlinks=True)
        else:
            shutil.copy2(ROOT / name, target)
    program = ('set -uo pipefail\nLIB_DIR="$(cd "$(dirname "$0")/templates/review/lib" && pwd -P)" || exit 1\n'
               'WORK="$1"; shift\n' + parts["fixtures"] + sections(parts)[group] + parts["finish"] +
               'echo passed >"$WORK/finished"\n')
    (root / "run-group").write_text(program)
    return launcher


def fingerprint(root, launcher, environment):
    digest = hashlib.sha256()
    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    add(launcher.encode())
    add(environment.encode())
    for path in sorted(root.rglob("*")):
        add(os.fsencode(path.relative_to(root)))
        add(str(path.lstat().st_mode).encode())
        if path.is_symlink():
            add(os.fsencode(os.readlink(path)))
        elif path.is_file():
            add(path.read_bytes())
    return digest.hexdigest()


def run(group, parent, cache, environment, *, defer=False, key=None):
    root, work = parent / group, parent / (group + "-work")
    if key is None:
        launcher = prepare(group, root)
        key = fingerprint(root, launcher, environment)
    record = cache / f"{group}-{key}"
    with record.with_suffix(".lock").open("a") as lock:
        while not STOP.is_set():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if defer:
                    return key
                STOP.wait(0.2)
        else:
            return False
        if record.is_file() and record.read_bytes() == key.encode():
            print(f"── {group}: identical inputs passed earlier", flush=True)
            return True
        print(f"── {group}: running", flush=True)
        started = time.monotonic()
        interrupted = cache / (group + ".pending")
        interrupted.touch()
        work.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("SELFTEST_")}
        with subprocess.Popen(["bash", root / "run-group", work], cwd=work,
                              env=env, start_new_session=True) as result:
            while result.poll() is None:
                if STOP.wait(0.2):
                    try:
                        os.killpg(result.pid, signal.SIGTERM)
                        result.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(result.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    return False
        end = work / "finished"
        if STOP.is_set() or result.returncode or not end.is_file() or end.read_text() != "passed\n":
            print(f"FAIL  {group}: no complete pass", flush=True)
            return False
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            out.write(key.encode())
        os.replace(out.name, record)
        interrupted.unlink(missing_ok=True)
        print(f"── {group}: passed in {time.monotonic()-started:.1f}s", flush=True)
        return True


def main():
    if ROOT != Path(os.environ["SELFTEST_COPY"]) or (ROOT / ".git").exists():
        raise SystemExit("Run selftest.sh from the standards checkout")
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: STOP.set())
    parent = Path(sys.argv[1])
    target = os.environ.get("SELFTEST_PASS")
    cache = (Path(target).parent if target else parent) / "groups"
    cache.mkdir(parents=True, exist_ok=True)
    versions = [subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    environment = repr((platform.platform(), sys.version, versions, [
        (key, os.getenv(key)) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                          "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]))
    jobs = sections(pieces()[1])
    order = sorted(jobs, key=lambda group: (not (cache / (group + ".pending")).exists(),
                                            -len(jobs[group])))
    workers = min(8, max(3, (os.cpu_count() or 2) - 2))
    return 0 if schedule(order, parent, cache, environment, workers) else 1


def schedule(order, parent, cache, environment, workers):
    # A busy group keeps its private snapshot and rejoins the tail after a short delay.
    # Only the coordinator waits for retries. Each group has one outstanding attempt.
    waiting = deque((0, group, None) for group in order)
    active = {}
    passed = True
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        while waiting or active:
            if STOP.is_set():
                return False
            while waiting and len(active) < workers and waiting[0][0] <= time.monotonic():
                _, group, key = waiting.popleft()
                attempt = pool.submit(run, group, parent, cache, environment, defer=True, key=key)
                active[attempt] = group
            timeout = None
            if waiting and len(active) < workers:
                timeout = max(0, waiting[0][0] - time.monotonic())
            if not active:
                STOP.wait(timeout)
                continue
            done, _ = concurrent.futures.wait(active, timeout=timeout,
                                              return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                group = active.pop(future)
                try:
                    result = future.result()
                except Exception as error:
                    print(f"FAIL  {group}: {error}", file=sys.stderr, flush=True)
                    passed = False
                    continue
                if isinstance(result, str):
                    waiting.append((time.monotonic() + 0.2, group, result))
                elif not result:
                    passed = False
    return passed and not STOP.is_set()


if __name__ == "__main__":
    sys.exit(main())
