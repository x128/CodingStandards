"""Run independent parts of the loop self-test on private copies of their inputs."""
import concurrent.futures
from contextlib import ExitStack
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import runpy
import signal
import statistics
import threading
import time
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
import selftest_context
from selftest_context import INPUT_ROOTS, context, receipt, tree_key

LIB = Path("templates/review/lib")
SCRIPT = LIB / "selftest.sh"
GROUPS = ("review", "publish", "setup", "update", "tools")
STOP = threading.Event()


def pieces():
    if (ROOT / SCRIPT).resolve(strict=True) != ROOT.resolve() / SCRIPT:
        raise ValueError("expected local self-test program")
    chunks = re.split(r"^# suite: (\w+)\n", (ROOT / SCRIPT).read_bytes().decode("utf-8"), flags=re.M)
    if chunks[1::2] != ["fixtures", *GROUPS, "finish"]:
        raise ValueError("unexpected self-test sections")
    return chunks[0], dict(zip(chunks[1::2], chunks[2::2]))


def sections(parts):
    """Split only at declared project boundaries. Each worker gets its own fixtures."""
    def require_body(key, body):
        if not any(line.strip() and not line.lstrip().startswith("#") for line in body.split("\n")):
            raise ValueError(f"empty self-test section: {key}")

    for name in ("fixtures", "finish"):
        require_body(name, parts[name])
    jobs = {}
    for group in GROUPS:
        blocks = re.split(r"^# part: (\w+)\n", parts[group], flags=re.M)
        if len(blocks) == 1:
            require_body(group, blocks[0])
            jobs[group] = blocks[0]
            continue
        for name, body in zip(blocks[1::2], blocks[2::2]):
            key = group + "-" + name
            require_body(key, body)
            if key in jobs:
                raise ValueError(f"duplicate self-test section: {key}")
            jobs[key] = blocks[0] + body
    return jobs


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate self-test declaration")
    return fields


def inputs(suite):
    manifest = Path("templates/review/selftest-inputs.json")
    source = ROOT / manifest
    if source.resolve(strict=True) != ROOT.resolve() / manifest or not source.is_file():
        raise ValueError("expected local self-test suite declarations")
    declarations = json.loads(source.read_text(), object_pairs_hook=unique_fields)
    if set(declarations) != set(GROUPS):
        raise ValueError("invalid self-test suite declarations")
    entry = declarations[suite]
    if (set(entry) != {"files", "exclude"} or not isinstance(entry["files"], list)
            or not isinstance(entry["exclude"], list)
            or Path(__file__).name in entry["exclude"]
            or not all(re.fullmatch(r"[a-zA-Z0-9_.-]+", name) for name in entry["exclude"])):
        raise ValueError(f"invalid self-test inputs for {suite}")
    paths = []
    for name in entry["files"]:
        path = Path(name)
        if (not path.parts or path.parts[0] not in INPUT_ROOTS or ".." in path.parts
                or (ROOT / path).parent.resolve() != ROOT.resolve() / path.parent):
            raise ValueError(f"invalid self-test input: {name}")
        # Path drops a directory suffix. A regular file cannot satisfy that declaration.
        if name.endswith(("/", "/.")) and not (ROOT / path).is_dir():
            raise ValueError(f"expected a self-test directory: {name}")
        paths.append(path)
    roots = {LIB, *paths}
    if (len(roots) != len(paths) + 1 or any(roots.intersection(p.parents) for p in roots)
            or len(set(entry["exclude"])) != len(entry["exclude"])):
        raise ValueError(f"duplicate self-test input for {suite}")
    return paths, entry["exclude"]


def prepare(group, root):
    files, excluded = inputs(group.split("-")[0])
    launcher, parts = pieces()
    shutil.copytree(ROOT / LIB, root / LIB, symlinks=True,
                    ignore=shutil.ignore_patterns(*excluded))
    for name in files:
        target = root / name
        if target.parent.resolve() != root.resolve() / name.parent or target.is_symlink() or target.exists():
            raise ValueError(f"overlapping self-test input: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / name).is_symlink():
            shutil.copy2(ROOT / name, target, follow_symlinks=False)
        elif (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, target, symlinks=True)
        else:
            shutil.copy2(ROOT / name, target)
    write_program(root, parts, sections(parts)[group])
    return launcher


def write_program(root, parts, body):
    program = ('set -uo pipefail\nLIB_DIR="$(cd "$(dirname "$0")/templates/review/lib" && pwd -P)" || exit 1\n'
               'WORK="$1"; shift\n' + parts["fixtures"] + body + parts["finish"] +
               'echo passed >"$WORK/finished"\n')
    (root / "run-group").write_bytes(program.encode("utf-8"))


def fingerprint(root, launcher, environment):
    shared = Path(selftest_context.__file__).read_text()
    return tree_key(root, sorted(root.iterdir()), shared, launcher, environment, worker_copy=True)


def inventory(environment):
    """Fingerprint private worker inputs without executing any group."""
    keys = {}
    with tempfile.TemporaryDirectory() as folder:
        # Only the inventory shares copies. Test execution still gets a fresh
        # directory per group. Within a suite only the generated program differs.
        launcher, parts = pieces()
        for name, body in sections(parts).items():
            if STOP.is_set():
                raise InterruptedError("inventory interrupted")
            worker = Path(folder) / name.split("-")[0]
            if worker.exists():
                write_program(worker, parts, body)
            else:
                prepare(name, worker)
            keys[name] = fingerprint(worker, launcher, environment)
    return keys


def passed(record, key):
    return not record.is_symlink() and record.is_file() and record.read_bytes() == key.encode()


def outstanding(order, cache, environment, *, completed=None):
    """The launcher still runs even when all of its groups already passed."""
    # Do not pay for a dry run on a cold cache or a single job.
    try:
        # Timing samples, interrupted jobs and locks are not cached results.
        if len(order) < 2 or not any(
                path.name.rpartition("-")[0] in order and not path.suffix
                for path in cache.iterdir()):
            return order
        keys = inventory(environment)
        if set(keys) != set(order):
            return order
        pending = []
        verified = set()
        for name in order:
            if STOP.is_set():
                return order
            key = keys[name]
            record = cache / f"{name}-{key}"
            if not record.is_file() or (cache / (retry_prefix(environment) + name + ".unprepared")).exists():
                pending.append(name)
                continue
            with record.with_suffix(".lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pending.append(name)
                    continue
                if not passed(record, key):
                    pending.append(name)
                else:
                    verified.add(name)
        if completed is not None:
            completed.update(verified)
        return pending
    except Exception:
        # The normal path records individual preparation errors and runs siblings.
        return order


def retry_prefix(environment):
    # The launcher names the suite by its input digest or, for a temporary
    # cache, by the private copy. Direct callers may share a cache without either.
    identity = os.environ.get("SELFTEST_PASS") or os.environ.get("SELFTEST_COPY")
    if not identity:
        identity = tree_key(ROOT, sorted(p for p in ROOT.iterdir() if p.name in INPUT_ROOTS))
    return receipt(identity, environment) + "."


def retry_hint(path, pending):
    """Missing scheduling history cannot invalidate an independently verified result."""
    try:
        if pending:
            path.touch()
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def prepare_key(group, root, cache, environment):
    incomplete = cache / (retry_prefix(environment) + group + ".unprepared")
    try:
        launcher = prepare(group, root)
        key = fingerprint(root, launcher, environment)
    except Exception:
        retry_hint(incomplete, True)
        raise
    retry_hint(incomplete, False)
    return key


def schedule(jobs, cache, fixtures="", environment="", parent=None, prepared=None):
    """Prioritize unfinished groups, then long runs. Estimate new groups at the median."""
    known = {}
    for group in jobs:
        try:
            duration = float((cache / (group + ".seconds")).read_text())
        except (OSError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            known[group] = duration
    prefix = retry_prefix(environment)
    pending = {g for g in jobs if (cache / (prefix + g + ".unprepared")).exists()}
    # A previous failure only promotes the same prepared inputs. Keep each
    # snapshot for execution, including when a peer still owns the lock.
    candidates = {p.stem.rsplit(".", 1)[0] for p in cache.glob("*.pending")}
    for group in candidates.intersection(jobs) - pending:
        try:
            if parent is None or prepared is None:
                with tempfile.TemporaryDirectory() as tmp:
                    key = prepare_key(group, Path(tmp) / group, cache, environment)
            else:
                key = prepare_key(group, parent / group, cache, environment)
                prepared[group] = key
        except Exception as error:
            if prepared is not None:
                prepared[group] = error
            pending.add(group)
            continue
        if (cache / f"{group}.{key}.pending").exists():
            pending.add(group)
    typical = {}
    for retry in (True, False):
        times = [value for group, value in known.items() if (group in pending) == retry]
        typical[retry] = statistics.median(times) if times else 0
    definitions = re.compile(r"^[ \t]*([a-zA-Z_][\w-]*)\(\)", re.M)
    shared = set(definitions.findall(fixtures)) if len(known) < len(jobs) else set()

    def priority(group):
        # Without measurements, count calls to test helpers. Comments and
        # multi-line data can be large without adding any steps to the test.
        retry = group in pending
        if group in known:
            return not retry, -known[group], False, 0
        body = jobs[group]
        helpers = shared.union(definitions.findall(body))
        commands = re.findall(r"^[ \t]*([a-zA-Z_][\w-]*) ", body, re.M)
        calls = sum(word in helpers for word in commands)
        return not retry, -typical[retry], True, -calls

    return sorted(jobs, key=priority)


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


def remember_time(cache, group, seconds):
    """Timing is a scheduling hint only. Never change a verdict if it cannot be saved."""
    try:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            sample = Path(tmp) / "seconds"
            sample.write_text(str(seconds))
            os.replace(sample, cache / (group + ".seconds"))
    except OSError as error:
        announce(f"Timing unavailable for {group}: {error}", diagnostic=True)


def run_groups(order, workers, parent, cache, environment, acquire, prepared=None, *, completed=None):
    """Return busy jobs to the queue without occupying a worker or copying inputs again."""
    ready = {g: (prepared or {}).get(g) for g in order}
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
            try:
                if isinstance(key, Exception):
                    raise key
                result = attempt(group, parent, cache, environment, key, acquire)
            except Exception as error:
                announce(f"FAIL  {group}: {type(error).__name__}: {error}", diagnostic=True, flush=True)
                result = False
            if isinstance(result, str):
                # Skip this lock only for this worker's current scan. Other
                # workers can retry at the original rank as soon as they finish.
                tried.add(group)
                with guard:
                    ready[group] = result
            else:
                if result and completed is not None:
                    with guard:
                        completed.add(group)
                passed = passed and result
                tried.clear()
        return False

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda _: worker(), range(workers)))
    return all(results) and not ready and not STOP.is_set()


def run(group, parent, cache, environment, acquire):
    """Single-group callers need a verdict even when another checkout runs first."""
    key = None
    while not STOP.is_set():
        result = attempt(group, parent, cache, environment, key, acquire)
        if not isinstance(result, str):
            return result
        key = result
        if STOP.wait(0.2):
            break
    return False


def attempt(group, parent, cache, environment, key, acquire):
    """Return the input key on contention, otherwise the completed verdict."""
    root, work = parent / group, parent / (group + "-work")
    if key is None:
        key = prepare_key(group, root, cache, environment)
    record = cache / f"{group}-{key}"
    with record.with_suffix(".lock").open("a") as lock, ExitStack() as slots:
        if STOP.is_set():
            return False
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return key
        interrupted = cache / f"{group}.{key}.pending"
        if passed(record, key):
            retry_hint(interrupted, False)
            announce(f"── {group}: identical inputs passed earlier", flush=True)
            return True
        # Only the process doing new work needs a shared slot.
        if not slots.enter_context(acquire(STOP)):
            return False
        announce(f"── {group}: running", flush=True)
        started = time.monotonic()
        retry_hint(interrupted, True)
        work.mkdir()
        scratch = parent / (group + "-tmp")
        scratch.mkdir(mode=0o700)
        # A stable path does not imply stable user settings. Each group owns its home.
        home = scratch.resolve() / "home"
        claude = home / ".claude"
        claude.mkdir(mode=0o700, parents=True)
        env = dict(selftest_context.worker_environment(), TMPDIR=str(scratch.resolve()),
                   HOME=str(home), CLAUDE_CONFIG_DIR=str(claude), GIT_CONFIG_NOSYSTEM="1")
        with subprocess.Popen(["bash", root / "run-group", work], cwd=work,
                              env=env, umask=0o022, start_new_session=True) as result:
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
        if STOP.is_set() or result.returncode or not end.is_file() or end.read_bytes() != b"passed\n":
            announce(f"FAIL  {group}: no complete pass", flush=True)
            return False
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            out.write(key.encode())
        os.replace(out.name, record)
        retry_hint(interrupted, False)
        seconds = time.monotonic() - started
        remember_time(cache, group, seconds)
        announce(f"── {group}: passed in {seconds:.1f}s", flush=True)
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
    environment, group_environment = selftest_context.contexts()
    parts = pieces()[1]
    jobs = sections(parts)
    expected = set(jobs)
    prepared = {}
    order = tuple(schedule(jobs, cache, parts["fixtures"], group_environment, parent, prepared))
    if not expected or len(order) != len(expected) or set(order) != expected:
        announce("FAIL  schedule must include each declared group exactly once", diagnostic=True)
        return 1
    workers = runpy.run_path(str(ROOT / "tools/check_workers.py"))
    # Account for every declared group independently of which subset
    # the planner sends to the pool. Only verified hits or successes count.
    completed = set()
    pending = (outstanding(order, cache, group_environment, completed=completed)
               if os.getenv("SELFTEST_STACK") == "1" else order)
    if STOP.is_set():
        return 1
    if pending and not run_groups(pending, workers["capacity"](), parent, cache, group_environment,
                                  workers["worker"], prepared, completed=completed):
        return 1
    if STOP.is_set():
        return 1
    if completed != expected:
        announce(f"FAIL  incomplete group results: {sorted(expected ^ completed)}", diagnostic=True)
        return 1
    if target:
        path = Path(target)
        line = receipt(path.name, environment).encode("ascii") + b"\n"
        with path.open("a+b") as output:
            fcntl.flock(output, fcntl.LOCK_EX)
            if STOP.is_set():
                return 1
            output.seek(0)
            records = output.readlines()
            if line not in records:
                # A torn final record must neither absorb the new pass nor
                # become a valid pass for an earlier environment.
                if records and not records[-1].endswith(b"\n"):
                    output.write(b"!\n")
                output.write(line)
    return 0



if __name__ == "__main__":
    sys.exit(main())
