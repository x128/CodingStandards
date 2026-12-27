"""Run independent parts of the loop self-test on private copies of their inputs."""
import concurrent.futures
import fcntl
import hashlib
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import statistics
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


def schedule(jobs, cache, fixtures=""):
    """Prioritize unfinished groups, then long runs. Estimate new groups at the median."""
    known = {}
    for group in jobs:
        try:
            duration = float((cache / (group + ".seconds")).read_text())
        except (OSError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            known[group] = duration
    pending = {group for group in jobs if (cache / (group + ".pending")).exists()}
    typical = {}
    for retry in (True, False):
        times = [value for group, value in known.items() if (group in pending) == retry]
        typical[retry] = statistics.median(times) if times else 0
    definitions = re.compile(r"^[ \t]*([a-zA-Z_][\w-]*)\(\)", re.M)
    shared = set(definitions.findall(fixtures))

    def priority(group):
        # Without measurements, count calls to test helpers. Comments and
        # multi-line data can be large without adding any steps to the test.
        body = jobs[group]
        helpers = shared.union(definitions.findall(body))
        commands = re.findall(r"^[ \t]*([a-zA-Z_][\w-]*) ", body, re.M)
        calls = sum(word in helpers for word in commands)
        retry = group in pending
        return not retry, -known.get(group, typical[retry]), group not in known, -calls

    return sorted(jobs, key=priority)


def remember_time(cache, group, seconds):
    """Timing is a scheduling hint only. Never change a verdict if it cannot be saved."""
    try:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            sample = Path(tmp) / "seconds"
            sample.write_text(str(seconds))
            os.replace(sample, cache / (group + ".seconds"))
    except OSError as error:
        print(f"Timing unavailable for {group}: {error}", file=sys.stderr)


def run_groups(order, workers, parent, cache, environment):
    """Return busy jobs to the queue without occupying a worker or copying inputs again."""
    ready = dict.fromkeys(order)
    guard = threading.Lock()

    def worker():
        passed = True
        tried = set()
        while not STOP.is_set():
            with guard:
                if not ready:
                    return passed
                group = next((name for name in order if name in ready and name not in tried), None)
                if group is not None:
                    key = ready.pop(group)
            if group is None:
                tried.clear()
                STOP.wait(0.2)
                continue
            result = attempt(group, parent, cache, environment, key)
            if isinstance(result, str):
                # Skip this lock only for this worker's current scan. Other
                # workers can retry at the original rank as soon as they finish.
                tried.add(group)
                with guard:
                    ready[group] = result
            else:
                passed = passed and result
                tried.clear()
        return False

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda _: worker(), range(workers)))
    return all(results) and not ready and not STOP.is_set()


def run(group, parent, cache, environment):
    """Single-group callers need a verdict even when another checkout runs first."""
    key = None
    while not STOP.is_set():
        result = attempt(group, parent, cache, environment, key)
        if not isinstance(result, str):
            return result
        key = result
        if STOP.wait(0.2):
            break
    return False


def attempt(group, parent, cache, environment, key):
    """Return the input key on contention, otherwise the completed verdict."""
    root, work = parent / group, parent / (group + "-work")
    if key is None:
        launcher = prepare(group, root)
        key = fingerprint(root, launcher, environment)
    record = cache / f"{group}-{key}"
    with record.with_suffix(".lock").open("a") as lock:
        if STOP.is_set():
            return False
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return key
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
        seconds = time.monotonic() - started
        remember_time(cache, group, seconds)
        print(f"── {group}: passed in {seconds:.1f}s", flush=True)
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
    parts = pieces()[1]
    jobs = sections(parts)
    order = schedule(jobs, cache, parts["fixtures"])
    workers = min(8, max(3, (os.cpu_count() or 2) - 2))
    return 0 if run_groups(order, workers, parent, cache, environment) else 1



if __name__ == "__main__":
    sys.exit(main())
