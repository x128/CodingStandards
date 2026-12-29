"""Run independent parts of the loop self-test on private copies of their inputs."""
from collections import Counter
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
from selftest_context import INPUT_ROOTS, assertion_sites, context, receipt, tree_key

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
        if not any(line.strip() and not line.lstrip().startswith("#") for line in selftest_context.shell_lines(body)):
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
    (root / "run-group").write_bytes(program.encode("utf-8"))
    return launcher


def fingerprint(root, launcher, environment):
    shared = Path(selftest_context.__file__).read_text()
    return tree_key(root, sorted(root.iterdir()), shared, launcher, environment, worker_copy=True)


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
    pending = {group for group in jobs if any(
        (cache / (group + suffix)).exists() for suffix in (".pending", ".unprepared"))}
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


def remember_time(cache, group, seconds):
    """Timing is a scheduling hint only. Never change a verdict if it cannot be saved."""
    try:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            sample = Path(tmp) / "seconds"
            sample.write_text(str(seconds))
            os.replace(sample, cache / (group + ".seconds"))
    except OSError as error:
        print(f"Timing unavailable for {group}: {error}", file=sys.stderr)


def run_groups(order, workers, parent, cache, environment, acquire):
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
            try:
                result = attempt(group, parent, cache, environment, key, acquire)
            except Exception as error:
                print(f"FAIL  {group}: {error}", file=sys.stderr, flush=True)
                result = False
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


def bind_iterations(script):
    """Pass the actual loop inputs down the call chain without changing line numbers or $?."""
    program = script.read_bytes().decode("utf-8")
    iterations = {}
    required = list(assertion_sites(program, paths=True, iterations=iterations))
    active = {frame for group in required for path in group for frame in path if isinstance(frame, int)}
    lines = selftest_context.shell_lines(program)
    for line in active.intersection(iterations):
        inputs = iterations[line]
        fields = []
        for index, (var, _) in enumerate(inputs[0]):
            values = [row[index][1] for row in inputs]
            if any("\t" in value or "\n" in value for value in values):
                raise ValueError(f"unsupported loop input on line {line}")
            field = "${" + var + "}"
            if any(value.startswith("$PWD/") for value in values):
                field = '${' + var + '/#"$PWD"\\//\\$PWD/}'
            fields.append(field)
        prefix = '__test_inputs="${__test_inputs-}\t' + "\t".join(fields) + '" '
        original = lines[line - 1]
        command = selftest_context.pipeline_command(original)
        lines[line - 1] = original[:len(original) - len(command)] + prefix + command
    # The parent cannot observe a child's shell variable. Mirror every
    # counter update into a file shared by this group, on the same line so
    # BASH_LINENO and the original status checks remain valid.
    for index, line in enumerate(lines):
        if "FAILURES" not in line or line.lstrip().startswith("#"):
            continue
        if line.strip() == "FAILURES=0" or line.lstrip().startswith('[ "$FAILURES" -eq 0 ]'):
            continue
        if not re.fullmatch(r"FAILURES=\$\(\(\s*FAILURES\s*\+\s*1\s*\)\)", line.strip()):
            raise ValueError(f"unrecognised failure accounting at line {index + 1}")
        lines[index] = line.rstrip() + '; : >"$WORK/assertion-failed" || exit 1\n'
    script.write_bytes("".join(lines).encode("utf-8"))
    return required


def missing_assertions(required, work):
    log = work / "assertions"
    seen = Counter()
    if log.is_file():
        for record in selftest_context.shell_lines(log.read_bytes().decode("utf-8")):
            frames, *values = record.removesuffix("\n").split("\t")
            path = tuple(reversed([int(n) for n in frames.split(":") if n != "0"])) + tuple(values)
            seen[path] += 1
    missing = []
    for group in required:
        for path in sorted(group):
            if seen[path]:
                seen[path] -= 1
                break
        else:
            missing.append(sorted(group))
    return missing


def attempt(group, parent, cache, environment, key, acquire):
    """Return the input key on contention, otherwise the completed verdict."""
    root, work = parent / group, parent / (group + "-work")
    if key is None:
        # A preparation failure precedes any input key. Keep it separate from
        # incomplete executions, even when the next attempt finds a cached pass.
        unprepared = cache / (group + ".unprepared")
        try:
            launcher = prepare(group, root)
            key = fingerprint(root, launcher, environment)
        except Exception:
            unprepared.touch()
            raise
        unprepared.unlink(missing_ok=True)
    record = cache / f"{group}-{key}"
    with record.with_suffix(".lock").open("a") as lock, ExitStack() as slots:
        if STOP.is_set():
            return False
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return key
        if record.is_file() and record.read_bytes() == key.encode():
            print(f"── {group}: identical inputs passed earlier", flush=True)
            return True
        # Only the process doing new work needs a shared slot.
        if not slots.enter_context(acquire(STOP)):
            return False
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
        # Binding only writes the instrumented script once analysis succeeds.
        # An unknown inventory still owes the complete, original execution.
        try:
            required = bind_iterations(root / "run-group")
        except ValueError as error:
            required = None
            print(f"── {group}: cannot verify coverage ({error}), running uncached", flush=True)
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
            print(f"FAIL  {group}: no complete pass", flush=True)
            return False
        if (work / "assertion-failed").exists():
            print(f"FAIL  {group}: a recorded assertion failed", flush=True)
            return False
        if required is None:
            print(f"UNVERIFIED  {group}: finished without proof of coverage", flush=True)
            return False
        missing = missing_assertions(required, work)
        if missing:
            print(f"FAIL  {group}: assertions did not run at run-group lines {missing}", flush=True)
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
    environment, group_environment = selftest_context.contexts()
    parts = pieces()[1]
    jobs = sections(parts)
    expected = set(jobs)
    order = tuple(schedule(jobs, cache, parts["fixtures"]))
    if not expected or len(order) != len(expected) or set(order) != expected:
        print("FAIL  schedule must include each declared group exactly once", file=sys.stderr)
        return 1
    workers = runpy.run_path(str(ROOT / "tools/check_workers.py"))
    if not run_groups(order, workers["capacity"](), parent, cache, group_environment, workers["worker"]):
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



if __name__ == "__main__":
    sys.exit(main())
