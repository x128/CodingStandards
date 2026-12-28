"""Run independent parts of the loop self-test on private copies of their inputs."""
import concurrent.futures
from collections import deque
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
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
    chunks = re.split(r"^# suite: (\w+)\n", (ROOT / SCRIPT).read_text(), flags=re.M)
    if chunks[1::2] != ["fixtures", *GROUPS, "finish"]:
        raise ValueError("unexpected self-test sections")
    return chunks[0], dict(zip(chunks[1::2], chunks[2::2]))


def sections(parts):
    """Split only at declared project boundaries. Each worker gets its own fixtures."""
    def require_body(key, body):
        if not any(line.strip() and not line.lstrip().startswith("#") for line in body.splitlines()):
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
    program = ('set -uo pipefail\nLIB_DIR="$(cd "$(dirname "$0")/templates/review/lib" && pwd -P)" || exit 1\n'
               'WORK="$1"; shift\n' + parts["fixtures"] + sections(parts)[group] + parts["finish"] +
               'echo passed >"$WORK/finished"\n')
    (root / "run-group").write_text(program)
    return launcher


def fingerprint(root, launcher, environment):
    shared = Path(selftest_context.__file__).read_text()
    return tree_key(root, sorted(root.iterdir()), shared, launcher, environment, worker_copy=True)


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
    environment = context()
    jobs = sections(pieces()[1])
    order = sorted(jobs, key=lambda group: (not (cache / (group + ".pending")).exists(),
                                            -len(jobs[group])))
    workers = min(8, max(3, (os.cpu_count() or 2) - 2))
    if not order or not schedule(order, parent, cache, environment, workers):
        return 1
    if target:
        path = Path(target)
        line = receipt(path.name, environment).encode("ascii") + b"\n"
        with path.open("a+b") as output:
            fcntl.flock(output, fcntl.LOCK_EX)
            output.seek(0)
            if line not in output:
                output.write(line)
    return 0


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
