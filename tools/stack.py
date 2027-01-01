"""One ordered check of trusted local changes. Only merge.sh lands a PR."""
import ast
import contextlib
import errno
import fcntl
import functools
import hashlib
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import stat
import time
from pathlib import Path
import subprocess
import sys
import tempfile
from preflight import early

ROOT = Path(__file__).resolve().parents[1]


@functools.lru_cache(maxsize=1)
def local_names():
    return subprocess.check_output(["git", "rev-parse", "--local-env-vars"],
                                   cwd=ROOT, text=True).splitlines()


def git_environment():
    env = os.environ.copy()
    for key in local_names():
        env.pop(key, None)
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def output(*args):
    env = git_environment() if args[0] == "git" else None
    return subprocess.check_output(args, cwd=ROOT, text=True, env=env).strip()


def require(ok, why):
    if not ok:
        raise SystemExit(why)


def rev(name):
    return output("git", "--no-replace-objects", "rev-parse", "--verify", "--end-of-options", name)


def tree(name):
    return rev(name + "^{tree}")


def unpack(commit, destination):
    """Read the actual Git blobs, without checkout filters or archive substitutions."""
    def git_bytes(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, input=data,
                                       env=git_environment())

    listing = git_bytes("ls-tree", "-rz", commit)
    require(listing.endswith(b"\0"), "Missing or incomplete Git tree")
    entries = []
    for row in listing[:-1].split(b"\0"):
        header, name = row.split(b"\t", 1)
        mode, kind, oid = header.split()
        require(kind == b"blob" and mode in (b"100644", b"100755", b"120000"),
                f"Unsupported entry: {name!r}")
        entries.append((mode, oid, os.fsdecode(name)))
    request = b"".join(oid + b"\n" for _, oid, _ in entries)
    blobs = io.BytesIO(git_bytes("cat-file", "--batch", data=request))
    for mode, oid, name in entries:
        actual, kind, size = blobs.readline().split()
        require((actual, kind) == (oid, b"blob"), f"Unexpected Git object for {name}")
        content = blobs.read(int(size))
        require(len(content) == int(size) and blobs.read(1) == b"\n", f"Incomplete blob: {name}")
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts, f"Bad Git path: {name}")
        parent = Path(destination)
        for part in relative.parts[:-1]:
            parent /= part
            require(not parent.is_symlink(), f"Linked directory: {parent}")
            parent.mkdir(exist_ok=True)
        path = parent / relative.name
        if mode == b"120000":
            path.symlink_to(os.fsdecode(content))
        else:
            with path.open("xb") as stream:
                stream.write(content)
            path.chmod(0o755 if mode == b"100755" else 0o644)
    require(not blobs.read(1), "Unexpected trailing Git data")


@contextlib.contextmanager
def checkout(parent, name, commit):
    root = parent / name / "CodingStandards"
    root.parent.mkdir()
    subprocess.run(["git", "--no-replace-objects", "worktree", "add", "-q", "--detach",
                    "--no-checkout", root, commit], cwd=ROOT, check=True, env=git_environment())
    try:
        # Keep a real worktree for receipts, but use the same bytes as admission.
        output("git", "--no-replace-objects", "-C", root, "read-tree", commit)
        unpack(commit, root)
        yield root
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", root], cwd=ROOT, check=True,
                       env=git_environment())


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


SOURCE_CHECKS = (Path("tools/preflight.py"), Path("tools/whole-way.py"))


def changed_source_check(root, reference=ROOT):
    return any((root / path).read_bytes() != (reference / path).read_bytes()
               for path in SOURCE_CHECKS)


def check_successors(roots):
    # After each squash, merge.sh applies that predecessor's rules to the next PR.
    # Check this transition before publishing any part of the chain.
    for previous, current in zip(roots, roots[1:]):
        if ((previous / "tools/faults.py").is_file()
                and changed_source_check(previous) and changed_source_check(current, previous)):
            subprocess.run([sys.executable, "-B", previous / "tools/preflight.py", current],
                           cwd=previous, check=True)


def check_revised_rules(root):
    # The suite receipt excludes documentation checked by the source rules.
    # early() already applied the original rules to every checkout.
    if changed_source_check(root):
        subprocess.run([sys.executable, "-B", root / "tools/preflight.py", root],
                       cwd=root, check=True)


def source_checks(roots, common, run, revisions, *, origin=None, base=None):
    """Check revised source rules separately. Never let this stand for a suite pass."""
    if not any(map(changed_source_check, roots)):
        return
    # A previous squash can replace the checker that wrote these records.
    # Recheck source files only, without turning a suite pass into source evidence.
    if origin != base and output("git", "diff", "--name-only", origin, base, "--",
                                 "tools/stack.py", "tools/selftest_context.py"):
        for root in roots[:-1]:
            check_revised_rules(root)
        return
    folder = common / "stack-source-checks"
    if run:
        folder.mkdir(exist_ok=True)
    require(len(roots) == len(revisions), "Missing source check revision")
    for root, revision in zip(roots[:-1], revisions[:-1]):
        # A later squash may replace the base's source rules. Keep evidence
        # for every lower step, including one that restores the original rules.
        key = tree(revision)
        expected = output(sys.executable, "-B", ROOT / "tools/selftest_context.py", key)
        require(key and expected, "Missing source check identity")
        record = folder / key
        if run:
            check_revised_rules(root)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
                out.write(expected.encode())
            os.replace(out.name, record)
        else:
            require(record.is_file() and not record.is_symlink()
                    and record.read_bytes() == expected.encode(), "Missing stack source check")


def same_runner(before, after):
    """Compare Python programs as data. Never load a candidate runner."""
    if before == after:
        return True
    try:
        # Parsing alone accepts invalid scopes and unbound control flow.
        compile(after, "runner", "exec", dont_inherit=True)
        return ast.dump(ast.parse(before)) == ast.dump(ast.parse(after))
    except (SyntaxError, ValueError, RecursionError):
        return False


def launcher_program(prefix):
    """Only documentation after the base launcher's final exit is inert."""
    program, end, notes = prefix.rpartition(b"\nexit 0\n")
    if end and b"# suite:" not in notes and all(not line.strip() or line.lstrip().startswith(b"#")
                   for line in notes.split(b"\n")):
        return program + end
    return prefix


def group_runner(roots):
    """Use only the base runner. Changed execution machinery needs its own full run."""
    lib = Path("templates/review/lib")
    runner = lib / "selftest_groups.py"
    for path in (runner, Path("tools/selftest_context.py"), Path("tools/scripts-key.sh"),
                 *SOURCE_CHECKS):
        if not (ROOT / path).is_file():
            return None
        original = (ROOT / path).read_bytes()
        if any((root / path).is_symlink() or not (root / path).is_file()
               or (root / path).stat().st_mode & 0o111 != (ROOT / path).stat().st_mode & 0o111
               or (path == runner and not same_runner(original, (root / path).read_bytes()))
               or (path != runner and path not in SOURCE_CHECKS and (root / path).read_bytes() != original)
               for root in roots):
            return None
    script = lib / "selftest.sh"
    launcher = None
    for root in (ROOT, *roots):
        path = root / script
        if not path.is_file() or path.is_symlink() or not os.access(path, os.X_OK):
            return None
        prefix, marker, _ = path.read_bytes().partition(b"\n# suite: fixtures\n")
        prefix = launcher_program(prefix)
        if not marker or (launcher is not None and prefix != launcher):
            return None
        launcher = prefix
    workers = Path("tools/check_workers.py")
    if (ROOT / workers).exists():
        for root in roots:
            if ((root / workers).is_symlink() or not (root / workers).is_file()
                    or (root / workers).read_bytes() != (ROOT / workers).read_bytes()):
                return None
    spec = importlib.util.spec_from_file_location("groups", ROOT / runner)
    groups = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(groups)
    return groups


def check_ranges(roots):
    """Keep contiguous runs understood by the base checker. Isolate other launchers."""
    if len(roots) == 1 or group_runner(roots) is not None:
        yield range(len(roots))
        return
    start = 0
    for i, root in enumerate(roots):
        if group_runner([root]) is None:
            if start < i:
                yield range(start, i)
            yield range(i, i + 1)
            start = i + 1
    if start < len(roots):
        yield range(start, len(roots))


def launch_identity(root):
    """Used only for ordering. Never authorize a check or import candidate code."""
    root = root.resolve()
    lib = root / "templates/review/lib"
    paths = (lib / "selftest.sh", lib / "selftest_groups.py",
             root / "tools/selftest_context.py", root / "tools/scripts-key.sh")
    try:
        if any(path.resolve() != path or not path.is_file() for path in paths):
            return None
        prefix, marker, _ = paths[0].read_bytes().partition(b"\n# suite: fixtures\n")
        if marker:
            return (prefix, *(p.read_bytes() for p in paths[1:]))
    except OSError:
        pass
    return None


def execution_order(roots, spans, retry):
    """Prime the shared group results at the tip of each inherited launcher.

    Earlier launchers still execute their own guards. Their workers need only
    the groups not covered at the tip. Admission and publication stay ordered.
    """
    order = []
    first = 0
    while first < len(spans):
        end = first + 1
        if len(spans[first]) == 1 and end < len(spans) and len(spans[end]) == 1:
            identity = launch_identity(roots[spans[first].start])
            while (identity and end < len(spans) and len(spans[end]) == 1
                   and launch_identity(roots[spans[end].start]) == identity):
                end += 1
        order.append(spans[end - 1])
        order.extend(spans[first:end - 1])
        first = end
    return sorted(order, key=lambda span: retry not in span)


def inventory(groups, root, environment):
    # The base runner validates each revision's declarations and fingerprints
    # the files actually supplied. A manifest is data, never imported code.
    groups.ROOT = root
    return groups.inventory(environment)


def supplement(groups, root, missing, cache, env):
    cache.mkdir(parents=True, exist_ok=True)
    groups.ROOT = root
    print("Additional checks", root.parent.name, *missing, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        jobs = groups.sections(groups.pieces()[1])
        selected = {n: jobs[n] for n in missing}
        if hasattr(groups, "retry_prefix"):
            order = groups.schedule(selected, cache, environment=env)
        else:
            order = groups.schedule(selected, cache)
        if hasattr(groups.selftest_context, "contexts"):
            workers = groups.runpy.run_path(str(ROOT / "tools/check_workers.py"))
            capacity, options = workers["capacity"](), (workers["worker"],)
        else:
            capacity, options = os.cpu_count() or 1, ()
        require(groups.run_groups(order, min(len(order), capacity),
                                  Path(tmp), cache, env, *options), "Intermediate group failed")


def retry_interrupted(groups, root, common, marker, check, index):
    """Retry this revision before checking an appended tip, even if a sibling ran."""
    try:
        requested = set(marker.read_text().splitlines())
    except FileNotFoundError:
        return
    if not requested:
        check(index)
        return
    groups.ROOT = root
    interrupted = [name for name in groups.sections(groups.pieces()[1]) if name in requested]
    if interrupted:
        contexts = getattr(groups.selftest_context, "contexts", None)
        env = contexts()[1] if contexts else groups.context()
        supplement(groups, root, interrupted, common / "selftest/groups", env)
    marker.unlink(missing_ok=True)


def recorded_pass(common, key):
    record = common / "selftest" / key
    if not key or record.is_symlink() or not record.is_file():
        return False
    expected = output(sys.executable, "-B", ROOT / "tools/selftest_context.py", key)
    return bool(expected and (expected + "\n").encode() in record.read_bytes().splitlines(True))


def has_full_pass(root, common):
    try:
        return recorded_pass(common, output(ROOT / "tools/scripts-key.sh", root))
    except (OSError, subprocess.CalledProcessError):
        # The first revision can repair a broken input in the base.
        return False


def confirmed_inputs(groups, common, environment, origin):
    """Recover only identical group inputs from a full pass of the pinned base."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        unpack(origin, root)
        if group_runner([root]) is None or not has_full_pass(root, common):
            return {}
        try:
            return inventory(groups, root, environment)
        except (OSError, ValueError):
            # A changed declaration can repair invalid inputs in the base.
            return {}


def stack_groups(roots, common, *, origin, run, failed="", markers=()):
    """Require exact evidence for every step, including inputs inherited from the base."""
    groups = group_runner(roots)
    if not groups:
        return False
    contexts = getattr(groups.selftest_context, "contexts", None)
    env = contexts()[1] if contexts else groups.context()
    cache = common / "selftest/groups"
    final = inventory(groups, roots[-1], env)
    if not final:
        return False

    def passed(name, key):
        path = cache / f"{name}-{key}"
        return path.is_file() and not path.is_symlink() and path.read_bytes() == key.encode()

    if not all(passed(name, key) for name, key in final.items()):
        require(has_full_pass(roots[-1], common), "Missing tip group evidence")
    if run:
        cache.mkdir(exist_ok=True)
    baseline = None
    for index in sorted(range(len(roots)-1), key=lambda i: str(i) != failed):
        root = roots[index]
        keys = inventory(groups, root, env)
        # A part can disappear before the tip. Require its own result here,
        # without repeating unrelated parts or demanding it from earlier steps.
        if not keys:
            return False
        missing = [name for name in keys if final.get(name) != keys[name] and not passed(name, keys[name])]
        if missing and baseline is None:
            baseline = confirmed_inputs(groups, common, env, origin)
        if baseline:
            missing = [name for name in missing if baseline.get(name) != keys[name]]
        if missing and has_full_pass(root, common):
            missing = []
        if missing and run:
            markers[index].write_text("\n".join(missing))
            supplement(groups, root, missing, cache, env)
        require(all(passed(n, keys[n]) for n in missing), "Missing intermediate group evidence")
        if run:
            markers[index].unlink(missing_ok=True)

    return True


def verify(base, heads, land, *, required=None):
    # Only automatic self-tests may drop successors beyond the requested PR.
    if required is None or land:
        required = len(heads)
    require(0 < required <= len(heads), "Missing requested revision")
    common = (ROOT / output("git", "rev-parse", "--git-common-dir")).resolve()
    steps = [base, *heads]
    for i, (previous, head) in enumerate(zip(steps, heads)):
        require(rev(head) == head, f"Unpinned step {head}")
        try:
            subprocess.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor",
                            previous, head], cwd=ROOT, check=True)
        except subprocess.CalledProcessError as error:
            if error.returncode != 1 or i < required:
                raise
            print("Stopping before stale successor", head, flush=True)
            heads = heads[:i]
            break
        if tree(previous) == tree(head):
            require(i >= required, f"Empty required step {head}")
            print("Stopping before empty successor", head, flush=True)
            heads = heads[:i]
            break
    if land:
        chain_receipts(common, base, heads)
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        copies = []
        for i, h in enumerate(heads):
            root = stack.enter_context(checkout(Path(tmp), str(i+1), h))
            if not early(root):
                require(i >= required, "Repair the named step before integration")
                print("Stopping before successor that failed preflight", h, flush=True)
                heads = heads[:i]
                break
            if copies:
                try:
                    check_successors([copies[-1], root])
                except subprocess.CalledProcessError:
                    if i < required:
                        raise
                    print("Predecessor rejected optional successor", h, flush=True)
                    heads = heads[:i]
                    break
            copies.append(root)
        steps = [base, *heads]
        # A launcher change can split this chain today and disappear after a squash.
        # Source rules see the entire tree, including files outside the suite key.
        if len(copies) > 1:
            source_checks(copies, common, True, heads)
        # Each runner checks the actual group contents and environment, even on a warm run.
        retries = common / "stack-retries"
        retries.mkdir(exist_ok=True)
        # Appending a step cannot change the failing prefix. A new base
        # or a different predecessor can, even if the last head is identical.
        markers = [retries / hashlib.sha256(json.dumps(steps[:end]).encode()).hexdigest()
                   for end in range(2, len(steps) + 1)]


        def unchanged(index):
            root = copies[index]
            require(tree(heads[index]) == output("git", "-C", root, "write-tree")
                    and not output("git", "-C", root, "status", "--porcelain"),
                    "Test changed its checkout")

        def check(index):
            head, root = heads[index], copies[index]
            markers[index].write_text("")
            print("Checking", head, flush=True)
            env = dict(os.environ)
            env["SELFTEST_STACK"] = "1" if len(heads) > 1 else ""
            subprocess.run([root / "templates/review/lib/selftest.sh"], cwd=root, env=env, check=True)
            unchanged(index)
            markers[index].unlink(missing_ok=True)

        retry = next((i for i, marker in enumerate(markers) if marker.is_file()), -1)
        spans = list(check_ranges(copies))
        # During publication every landed prefix becomes the admission checker.
        # A different runner cannot validate the original runner's group records
        # for the remaining tail. Prepare those missing full receipts up front.
        if land and len(spans) > 1:
            boundary = next(i for i, root in enumerate(copies) if group_runner([root]) is None)
            spans = [span for span in spans if span.stop <= boundary]
            spans.extend(range(i, i + 1) for i in range(boundary, len(copies)))
        for span in execution_order(copies, spans, retry):
            segment = copies[span.start:span.stop]
            local = str(retry - span.start) if retry in span else ""
            if retry in span[:-1]:
                retry_interrupted(group_runner(segment), copies[retry], common, markers[retry],
                                  check, retry)
            tip = span[-1]
            if len(span) > 1 and tip != retry and has_full_pass(copies[tip], common):
                check_revised_rules(copies[tip])
                print("Verified tip", heads[tip], flush=True)
                unchanged(tip)
            else:
                check(tip)
            if len(span) == 1:
                continue
            if stack_groups(segment, common, origin=base, run=True, failed=local,
                            markers=markers[span.start:span.stop]):
                for index in span[:-1]:
                    unchanged(index)
            else:
                for index in sorted(span[:-1], key=lambda i: i != retry):
                    check(index)


def checkout_stamp(root):
    """Notice writes to the disposable checkout even when the child is killed."""
    def failed(error):
        raise error

    files = {}
    for parent, directories, names in os.walk(root, onerror=failed):
        directories[:] = [name for name in directories if name != "__pycache__"]
        for name in directories + names:
            path = Path(parent, name)
            info = path.lstat()
            # Cache creation can change directory timestamps. File replacement,
            # edits, link changes and mode changes must invalidate partial work.
            files[path] = (info.st_ino, info.st_mode, None if stat.S_ISDIR(info.st_mode)
                           else info.st_ctime_ns)
    return files


def retry_history(folder, execution, inputs, pull_number, change_root=None):
    """Order failing checks first across fixes. Never share completion records."""
    if pull_number:
        change = ["pull", pull_number]
    else:
        # Only a matching comparison identifies a local task across revisions.
        path = folder.parent / "unseen" / "steps" / inputs[2]
        try:
            step = json.loads(path.read_text())
        except (OSError, ValueError, RecursionError):
            step = None
        task = step.get("task") if isinstance(step, dict) else None
        if not (isinstance(task, str) and len(task) == 64
                and all(c in "0123456789abcdef" for c in task)
                and step.get("base") == inputs[1] and step.get("tree") == inputs[2]):
            return folder / (execution + ".partial") / "retries"
        change = ["task", task]
    key = hashlib.sha256(json.dumps([*inputs[:2], change, *inputs[4:]]).encode()).hexdigest()
    history = folder / (execution + ".partial") / "retries" / key
    latest = folder / ("retry-" + key + ".latest")
    try:
        previous = latest.read_text() if latest.is_file() else ""
        if previous != execution:
            if len(previous) == 64 and all(c in "0123456789abcdef" for c in previous):
                pending = folder / (previous + ".partial") / "retries" / key
                # Standalone checks qualify even an explicit shared history by the
                # actual inputs. Only the same task may carry hints to a new pair.
                def markers(path):
                    return [p.name for p in path.glob("retry-*")
                            if re.fullmatch(r"retry-[0-9a-f]{64}", p.name)
                            and not p.is_symlink() and p.is_file()]

                def snapshots(path):
                    return [p for p in path.glob("*") if re.fullmatch("[0-9a-f]{64}", p.name)
                            and not p.is_symlink() and p.is_dir()]

                if any(p.is_symlink() for root in (history, pending)
                       for p in (root, root.parent, root.parent.parent)):
                    return history
                scopes = snapshots(pending)
                target = history
                names = markers(pending) if not scopes else []
                if len(scopes) == 1 and change_root is not None:
                    names = markers(scopes[0])
                    if names:
                        import runpy
                        key_of = runpy.run_path(str(ROOT / "tools/whole-way.py"))["snapshot_key"]
                        target = history / key_of([ROOT, change_root])
                # A return to a previous revision must replace, not combine,
                # the priorities from two visits. Leave completion records alone.
                if target.is_symlink():
                    return history
                for scope in [history, *snapshots(history)]:
                    for name in markers(scope):
                        if scope != target or name not in names:
                            (scope / name).unlink(missing_ok=True)
                if names:
                    target.mkdir(parents=True, exist_ok=True)
                    for name in names:
                        if not os.path.lexists(target / name):
                            (target / name).touch(exist_ok=False)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
                out.write(execution.encode())
            os.replace(out.name, latest)
    except (OSError, UnicodeError, subprocess.CalledProcessError):
        pass  # An unavailable hint never changes the verdict.
    return history


def gate(head, result, expected=None, pull_number=None):
    """Reuse only a complete base-owned full gate for these two trees and this result."""
    base, head = rev("HEAD"), rev(head + "^{commit}")
    require(expected is None or base == expected, "The checked base changed")
    result = Path(result).absolute()
    report = result.read_bytes()
    require(report.strip(), "Expected a nonempty result")
    implicit_codex = not os.getenv("EVAL_PROVIDER") and bool(os.getenv("CODEX_THREAD_ID"))
    inputs = [implicit_codex, tree(base), tree(head), hashlib.sha256(report).hexdigest(), platform.platform(), sys.version,
              [output(tool, "--version").splitlines()[0] for tool in ("git", "bash", "jq")],
              [os.getenv(key) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                           "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]]
    digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-gates"
    folder.mkdir(exist_ok=True)
    record = folder / digest
    def clean_base():
        require(rev("HEAD") == base and not output("git", "status", "--porcelain"),
                "The base changed during integration")

    def current_report():
        require(result.read_bytes() == report, "The result changed during integration")

    # A retry can arrive while another session is checking the same inputs.
    # Different reports for the same trees share execution, never publication.
    execution = hashlib.sha256(json.dumps(inputs[:3] + inputs[4:]).encode()).hexdigest()
    with (folder / (execution + ".lock")).open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        clean_base()
        current_report()
        with tempfile.TemporaryDirectory() as tmp:
            change = Path(tmp) / "change"
            change.mkdir()
            unpack(head, change)
            import runpy
            has_link = runpy.run_path(str(Path(__file__).with_name("integration_gate.py")))["has_link"]
            linked = has_link(ROOT) or has_link(change)
            if not linked and record.is_file() and record.read_bytes() == digest.encode():
                print(f"{head}: identical integration passed earlier")
                return
            original = checkout_stamp(change)
            snapshot = Path(tmp) / "result.md"
            snapshot.write_bytes(report)
            progress = folder / (execution + ".partial")
            # Scope reusable fault results to the same runtime as the full gate.
            runtime = hashlib.sha256(json.dumps([inputs[0], *inputs[4:]]).encode()).hexdigest()
            cache = folder / ("faults-" + runtime)
            history = retry_history(folder, execution, inputs, pull_number, change)
            receipts = [(progress / "base-faults", ""), (progress / "candidate-faults", ""),
                        (progress / "verified-inputs", "inputs-")]
            for staged, _ in receipts:
                staged.unlink(missing_ok=True)
            try:
                subprocess.run([sys.executable, "tools/whole-way.py", "--gate", change,
                                "--result", snapshot, "--progress", progress,
                                "--fault-cache", cache, "--retry-history", history], cwd=ROOT, check=True)
            finally:
                try:
                    clean_base()
                    require(checkout_stamp(change) == original, "The candidate changed during integration")
                except BaseException:
                    if progress.exists():
                        shutil.rmtree(progress)
                    raise
                # A changed report invalidates publication only. The checker
                # used its own snapshot and the same two clean trees.
                current_report()
            if linked:
                return
            for staged, prefix in receipts:
                if not staged.is_file():
                    continue
                key = staged.read_text()
                require(len(key) == 64 and all(c in "0123456789abcdef" for c in key),
                        "Invalid integration receipt")
                cache.mkdir(exist_ok=True)
                os.replace(staged, cache / (prefix + key))
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            out.write(digest.encode())
        os.replace(out.name, record)
        shutil.rmtree(progress, ignore_errors=True)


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


def land(root, base, head, branch, name, step, upper="", chain=None):
    subprocess.run([root / "tools/merge.sh", *step], cwd=root, check=True,
                   env=dict(os.environ, STACK_BASE=base, STACK_HEAD=head,
                            STACK_BRANCH=branch, STACK_NAME=name, STACK_UPPER=upper,
                            STACK_CHAIN=json.dumps(chain) if chain else "",
                            STACK_ISSUES=chain["tracker"] if chain else ""))


def native_stack(repo, number):
    found = json.loads(output("gh", "api", f"repos/{repo}/stacks?pull_request={number}"))
    current = [item["number"] for item in found if item["open"]]
    require(len(current) <= 1, "Ambiguous stack membership")
    return current[0] if current else None


def native_pair(repo, branch, base, lower, upper):
    """Both reviewed steps must be the first two open members, in that order."""
    stack = native_stack(repo, lower[0])
    require(stack == native_stack(repo, upper[0]), "The two PRs belong to different stacks")
    if stack is None:
        return None
    chain = json.loads(output("gh", "api", f"repos/{repo}/stacks/{stack}"))
    opened = [p for p in chain["pull_requests"] if p["state"] == "open"]
    numbers = [str(p["number"]) for p in opened]
    require(chain["number"] == stack and chain["open"] and chain["base"]["ref"] == branch
            and len(opened) >= 2 and len(numbers) == len(set(numbers)), "Stack changed")
    for pr, expected in zip(opened, (lower, upper)):
        require((str(pr["number"]), pr["head"]["ref"], pr["head"]["sha"]) == expected
                and (pr["base"]["ref"], pr["base"]["sha"]) == (branch, base),
                "Reviewed PRs no longer match the bottom of the stack")
        _, branch, base = expected
    return stack


def merge_pr(number, head, base, repo, target=None):
    """Submit only the verified bottom step. GitHub would include every open predecessor."""
    key = hashlib.sha256(f"{repo}/{number}".encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-merges"
    folder.mkdir(exist_ok=True)
    record = folder / key
    # Keep one inode even when the previous operation failed and its record is gone.
    with record.with_suffix(".lock").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f"Another process is checking PR {number}")
        return submit(number, head, base, repo, target, record)


def submit(number, head, base, repo, target, record):
    def api(path, *args):
        return json.loads(output("gh", "api", f"repos/{repo}/{path}", *args))

    path = f"pulls/{number}"
    pr = api(path)
    require(str(pr["number"]) == number and pr["head"]["sha"] == head
            and (target is None or pr["base"]["ref"] == target), "PR changed")
    if pr["merged"]:
        return  # merge.sh still checks the exact parent and tree before closing the issue.
    require(pr["state"] == "open" and not pr["draft"] and pr["base"]["sha"] == base,
            "PR is not ready or its base moved")
    endpoint = path + "/merge-async"
    inputs = f"{head}\n{base}\n{pr['base']['ref']}\n"

    def remember(request):
        with tempfile.NamedTemporaryFile("w", dir=record.parent, delete=False) as marker:
            marker.write(inputs + request + "\n")
        os.replace(marker.name, record)

    expected = json.loads(os.environ.get("STACK_CHAIN") or "null")
    request = None
    recovering = record.exists()
    if recovering:
        # A previous PUT can still be active. A known request is only polled.
        fields = record.read_text().splitlines()
        require(fields[:3] == [head, base, pr["base"]["ref"]]
                and (len(fields) == 4 and fields[3] or len(fields) == 3 and expected),
                f"Unknown merge outcome. Reconcile PR {number} and {record} before retrying.")
        if len(fields) == 4:
            request = fields[3]
    if request:
        reply = {"status": "enqueued" if request == "@queue" else "pending"}
    else:
        stack = native_stack(repo, number)
        # With no UUID, repeat only the SHA-bound async operation after checking
        # the same chain again. A pending operation returns its details on 409.
        require(not recovering or stack is not None, "Cannot recover outside the checked stack")
        if expected:
            require(output("git", "config", "--get", "standards.issues") == expected["tracker"],
                    "The issue tracker changed")
            require(stack == expected["id"] or (stack is None and len(expected["steps"]) == 1),
                    "The checked stack changed")
        if stack is None:
            subprocess.run(["gh", "pr", "merge", number, "--repo", repo, "--squash",
                            "--match-head-commit", head], cwd=ROOT, check=True, stdout=sys.stderr)
            return "standalone"
        require(pr["head"]["repo"]["full_name"] == repo, "Unexpected stack fork")
        chain = api(f"stacks/{stack}")
        opened = [p for p in chain["pull_requests"] if p["state"] == "open"]
        require(chain["open"] and opened and str(opened[0]["number"]) == number
                and sum(str(p["number"]) == number for p in opened) == 1
                and opened[0]["head"]["sha"] == head and opened[0]["base"]["sha"] == base
                and chain["base"]["ref"] == pr["base"]["ref"], "Check the bottom of the stack first")
        if expected:
            prefix = opened[:len(expected["steps"])]
            require([[str(row["number"]), row["head"]["sha"]] for row in prefix] == expected["steps"]
                    and all((child["base"]["sha"], child["base"]["ref"]) ==
                            (parent["head"]["sha"], parent["head"]["ref"])
                            for parent, child in zip(prefix, prefix[1:])), "The checked chain changed")
        latest = api(path)
        require(latest["base"]["ref"] == pr["base"]["ref"] and latest["base"]["sha"] == base
                and latest["head"]["sha"] == head and not latest["draft"]
                and latest["state"] == "open" and not latest["merged"], "PR moved during checks")
        if not recovering:
            # Install a complete marker exclusively, even if a different caller
            # reached submission after our first read. Never replace its ticket.
            with tempfile.NamedTemporaryFile("w", dir=record.parent) as marker:
                marker.write(inputs)
                marker.flush()
                try:
                    os.link(marker.name, record)
                except OSError as error:
                    if error.errno not in (errno.ENOTSUP, errno.EPERM, errno.ENOSYS):
                        raise
                    with record.open("x") as exclusive:
                        exclusive.write(inputs)
        try:
            result = subprocess.run(["gh", "api", f"repos/{repo}/{endpoint}", "--method", "PUT",
                                     "-f", "sha=" + head, "-f", "merge_method=squash", "-F",
                                     "bypass_rules=false"], cwd=ROOT, text=True, capture_output=True)
            if result.returncode:
                if any(f"(HTTP {code})" in result.stderr for code in (400, 403, 404, 422)):
                    if not recovering:
                        record.unlink()
                    raise SystemExit(result.stderr.strip())
                if "(HTTP 409)" not in result.stderr:
                    result.check_returncode()
            reply = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.CalledProcessError):
            reply = None
        if reply is not None and reply["status"] == "pending":
            details = reply["details"]
            require(details["expected_head_sha"] == head, "Unexpected merge target")
            if result.returncode:
                require(details.get("merge_method") == "squash"
                        and details.get("bypass_rules") is False
                        and details.get("merge_action") == "default",
                        "Existing merge request has different options")
            request = details["uuid"]
            require(isinstance(request, str) and request and request.replace("-", "").isalnum(),
                    "Invalid merge request identifier")
            remember(request)
    if reply is not None:
        if reply["status"] == "pending":
            for attempt in range(60):
                time.sleep(2)
                reply = api(endpoint + "/" + request)
                if reply["status"] != "pending":
                    break
        if reply["status"] == "enqueued":
            # The async operation ends at queue admission. Follow the actual PR,
            # including after a timeout, without making another merge request.
            remember("@queue")
            for attempt in range(60):
                current = api(path)
                require(current["head"]["sha"] == head and current["base"]["ref"] == pr["base"]["ref"],
                        "Queued PR changed")
                if current["merged"]:
                    return
                require(current["state"] == "open" and not current["draft"], "Queued PR stopped")
                time.sleep(2)
            raise SystemExit(f"PR {number} still unconfirmed after queue admission. Retry to check it.")
        if reply["status"] == "failed":
            record.unlink(missing_ok=True)
        require(reply["status"] == "merged", f"Check merge status before retrying: {reply}")
    final = api(path)
    require(final["merged"] and final["head"]["sha"] == head
            and final["base"]["ref"] == pr["base"]["ref"],
            f"Merge unconfirmed. Reconcile PR {number} and {record} before retrying.")


def retargeted(url, number, branch, name, old, merged, checks):
    """Accept a host rewrite only after rechecking the new commit and all its checks."""
    for attempt in range(30):
        info = json.loads(output("gh", "pr", "view", number, "--json", "headRefOid,baseRefName"))
        new = info["headRefOid"]
        if new != old and info["baseRefName"] == branch:
            subprocess.run(["git", "fetch", "-q", url, new], cwd=ROOT, check=True)
            require(output("git", "merge-base", merged, new) == merged and tree(new) == tree(old),
                    "The retargeted PR does not match the reviewed change")
            require(pull(number, new, branch, expected_checks=checks)[0] == name, "Branch changed")
            return new
        time.sleep(2)
    return None


def link(numbers, *, checked=None):
    require(len(numbers) >= 2 and len(set(numbers)) == len(numbers)
            and all(n.isascii() and n.isdecimal() and not n.startswith("0") for n in numbers),
            "Give distinct PR numbers from bottom to top")
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")

    def get(path, *args):
        return json.loads(output("gh", "api", f"repos/{repo}/{path}", *args))

    def identity(pr):
        return pr["number"], pr["base"]["ref"], pr["head"]["ref"], pr["head"]["sha"]

    pulls = [get("pulls/" + n) for n in numbers]
    expected = [identity(pr) for pr in pulls]
    require(all(pr["state"] == "open" and pr["head"]["repo"]["full_name"] == repo
                and str(pr["number"]) == n for n, pr in zip(numbers, pulls)), "Expected local open PRs")
    if checked is not None:
        project, parent, revision, members = checked
        require(repo == project and len(members) == len(pulls), "Stack destination changed")
        for pr, (name, _, head) in zip(pulls, members):
            require(not pr["draft"] and (pr["base"]["ref"], pr["base"]["sha"]) == (parent, revision)
                    and (pr["head"]["ref"], pr["head"]["sha"]) == (name, head),
                    "Checked stack changed before linking")
            parent, revision = name, head
    branches = [expected[0][1], *(p[2] for p in expected)]
    require(len(set(branches)) == len(branches) and branches[:-1] == [p[1] for p in expected],
            "Each PR must target its predecessor's branch")

    def membership():
        found = [s for n in numbers for s in get("stacks?pull_request=" + n) if s["open"]]
        if not found:
            return None, 0
        stack = found[0]["number"]
        require(all(s["number"] == stack for s in found), "PRs belong to different stacks")
        current = get(f"stacks/{stack}")
        members = [identity(p) for p in current["pull_requests"] if p["state"] == "open"]
        require(current["open"] and members and members == expected[:len(members)],
                "Stack order or commits changed. Inspect the complete chain.")
        return stack, len(members)

    stack, count = membership()
    if checked is not None:
        require(count in (0, len(numbers)), "Refusing to extend a different stack")
    if count < len(numbers):
        path = f"stacks/{stack}/add" if stack else "stacks"
        fields = [arg for n in numbers[count:] for arg in ("-F", "pull_requests[]=" + n)]
        created = get(path, "--method", "POST", *fields)
        stack, count = membership()
        require(stack == created["number"] and count == len(numbers), "Stack not confirmed")
    print(f"https://github.com/{repo}/stack/{stack}")
    return stack


def confirmed_squash(url, branch, number, base, head, current):
    info = json.loads(output("gh", "pr", "view", number, "--json",
                             "state,headRefOid,baseRefName,mergeCommit"))
    merged = (info.get("mergeCommit") or {}).get("oid")
    require(info["state"] == "MERGED" and info["headRefOid"] == head
            and info["baseRefName"] == branch and merged and merged == current,
            "The original PR does not confirm this merge")
    subprocess.run(["git", "fetch", "-q", url, merged], cwd=ROOT, check=True)
    require(output("git", "show", "-s", "--format=%P", merged) == base
            and tree(merged) == tree(head), "Unexpected squash parent or contents")
    return merged


def close_late(merged, tracker, issue, result):
    require(output("git", "config", "--get", "standards.issues") == tracker,
            "The issue tracker changed")
    state = output("gh", "issue", "view", issue, "--repo", tracker, "--json", "state", "-q", ".state")
    require(state in ("OPEN", "CLOSED"), "Issue state not confirmed")
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "landed", merged) as root:
        subprocess.run([sys.executable, "-B", root / "tools/regression.py", "queue", merged],
                       cwd=root, check=True)
        if state == "CLOSED":
            return
        subprocess.run([root / "templates/review/lib/standards-issue.sh", "--close", issue,
                        Path(result).resolve()], cwd=root, check=True, env=dict(os.environ, STACK_ISSUES=tracker))


def next_native(url, branch, q, b, j, g, second, merged, checks, saved):
    joined = retargeted(url, q, branch, second, b, merged, checks)
    require(joined, "Wait for GitHub to finish updating the remaining stack")
    saved.with_suffix(".joined").write_text(json.dumps([merged, joined]))
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
        land(root, merged, joined, branch, second, (q, j, Path(g).resolve()))


def remember_checks(saved, base, second, checks, tracker):
    """Preserve the strongest check requirement seen for these immutable inputs."""
    if saved.is_file():
        parent, name, previous, issues = json.loads(saved.read_text())
        require((parent, name, issues) == (base, second, tracker), "Stack inputs changed")
        require(not previous or checks, "Previously observed checks are missing")
        if previous == checks:
            return
    with tempfile.NamedTemporaryFile("w", dir=saved.parent, delete=False) as tmp:
        json.dump([base, second, checks, tracker], tmp)
    os.replace(tmp.name, saved)


def recovery_parent(local, current, original, saved):
    """Only the verified starting point or a confirmed step may be checked out."""
    if local not in (original, current):
        joined = saved.with_suffix(".joined")
        require(joined.is_file() and json.loads(joined.read_text())[0] == local,
                "Unexpected local base")
    return original


@contextlib.contextmanager
def landing(common):
    """Only workers spawned by this stack wait for its last successful merge."""
    with tempfile.NamedTemporaryFile(dir=common, prefix="landing-") as batch:
        fcntl.flock(batch, fcntl.LOCK_EX)
        previous = os.environ.get("STANDARDS_LANDING")
        os.environ["STANDARDS_LANDING"] = Path(batch.name).name
        try:
            yield
        finally:
            if previous is None:
                del os.environ["STANDARDS_LANDING"]
            else:
                os.environ["STANDARDS_LANDING"] = previous


def check_lower(base, head, upper, work):
    """Reconstruct evidence at admission without giving the lower tree a whole-suite pass."""
    common = (ROOT / output("git", "rev-parse", "--git-common-dir")).resolve()
    remaining = upper.split(",")
    upper = remaining[-1]
    require(head == os.environ.get("STACK_HEAD") and base == os.environ.get("STACK_BASE")
            and base == rev("HEAD") and rev(upper + "^{commit}") == upper, "Stack changed")
    subprocess.run(["git", "merge-base", "--is-ancestor", head, upper], cwd=ROOT, check=True)
    for parent, child in zip([head, *remaining], remaining):
        require(rev(child + "^{commit}") == child and output("git", "merge-base", parent, child) == parent,
                "Invalid stack ancestry")
    chain_receipts(common, base, [head, *remaining])
    top = work / "upper"
    top.mkdir()
    unpack(upper, top)
    # A later edit can hide a failure in a middle step. Read its evidence
    # without running any tests or recording a new pass during admission.
    roots = [work / "change"]
    for index, revision in enumerate(remaining[:-1]):
        middle = work / f"intermediate-{index}"
        middle.mkdir()
        unpack(revision, middle)
        roots.append(middle)
    roots.append(top)
    # Use the same boundaries as verify. A shared segment still needs its own
    # tip pass. Each incompatible step follows the standalone rule.
    previous = None
    with contextlib.suppress(subprocess.CalledProcessError):
        previous = output(ROOT / "tools/scripts-key.sh", work / "base")
    chain = json.loads(os.environ.get("STACK_CHAIN") or "{}")
    origin = chain.get("origin", base)
    if origin != base:
        require(rev(origin + "^{commit}") == origin and output("git", "merge-base", origin, base) == origin,
                "Invalid original stack base")
    source_checks(roots, common, False, [head, *remaining], origin=origin, base=base)
    for span in check_ranges(roots):
        segment = roots[span.start:span.stop]
        if len(span) > 1 and stack_groups(segment, common, origin=origin, run=False):
            previous = full_pass(segment[-1], common, None)
        else:
            for root in segment:
                previous = full_pass(root, common, previous)


def full_pass(root, common, previous):
    key = output(ROOT / "tools/scripts-key.sh", root)
    require(key, "Missing script identity")
    if key != previous:
        require(recorded_pass(common, key), "Missing individual stack pass")
    return key


def chain_receipts(common, base, heads):
    proofs = [receipt(common, parent, head) for parent, head in zip([base, *heads], heads)]
    require(len(set(proofs)) == len(heads), "Compare each task independently")


def native_members(repo, url, stack, branch, base, steps, previous):
    """Match the entire remaining prefix, including host rewrites after a squash."""
    if stack is None:
        require(all(native_stack(repo, row[0]) is None for row in steps),
                "A branch already belongs to a stack")
        opened = [json.loads(output("gh", "api", f"repos/{repo}/pulls/{row[0]}")) for row in steps]
    else:
        info = json.loads(output("gh", "api", f"repos/{repo}/stacks/{stack}"))
        opened = [p for p in info["pull_requests"] if p["state"] == "open"]
        require(info["number"] == stack and info["open"] and info["base"]["ref"] == branch
                and len(opened) >= len(steps), "Stack changed or still updating")
    members = []
    for pr, (number, old, _, _), seen in zip(opened, steps, previous):
        name, head = pr["head"]["ref"], pr["head"]["sha"]
        require(str(pr["number"]) == number and (pr["base"]["ref"], pr["base"]["sha"])
                == (branch, base), "Stack order or parent changed")
        if seen:
            require(name == seen[0], "Reviewed branch changed")
        else:
            require(head == old, "Original revision changed")
        if head != old:
            require(re.fullmatch(r"[a-f0-9]{40,64}", head), "Invalid host commit")
            subprocess.run(["git", "fetch", "-q", url, head], cwd=ROOT, check=True)
        require(tree(head) == tree(old) and output("git", "merge-base", base, head) == base,
                "Rewritten change differs from the checked tree")
        actual, checks = pull(number, head, branch, expected_checks=bool(seen and seen[1]))
        require(actual == name, "Branch changed")
        members.append([name, checks, head])
        branch, base = name, head
    require(len(members) == len(steps) == len({row[0] for row in members}), "Repeated branch")
    return members


def long_stack(base, args):
    steps = [args[i:i+4] for i in range(0, len(args), 4)]
    for column in (0, 2):
        values = {row[column] for row in steps}
        require(len(values) == len(steps) and all(re.fullmatch("[1-9][0-9]*", v) for v in values),
                "Expected distinct PRs and issues")
    reports = [Path(row[3]).resolve() for row in steps]
    branch = output("git", "symbolic-ref", "--short", "HEAD")
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
    tracker = output("git", "config", "--get", "standards.issues")
    require(not output("git", "status", "--porcelain"), "Update the base")
    common = ROOT / output("git", "rev-parse", "--git-common-dir")
    identity = [repo, url, branch, [row[:3] for row in steps]]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    folder = common / "stack-continuations" / key
    folder.mkdir(parents=True, exist_ok=True)
    state = folder / "chain.json"

    def save(destination=state):
        with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
            json.dump(record, tmp)
        os.replace(tmp.name, destination)

    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        snapshots = [folder / f"{n}.md" for n in range(len(steps))]
        pending = folder / "preparing.json"
        fresh = not state.exists() and (not pending.exists() or all(p.exists() for p in reports))
        if fresh:
            require(len({(p.stat().st_dev, p.stat().st_ino) for p in reports}) == len(steps)
                    and all(p.is_file() and p.read_bytes().strip() for p in reports), "Invalid reports")
            require(tip(url, branch) == base, "Update the base")
            stack = native_stack(repo, steps[0][0])
            members = native_members(repo, url, stack, branch, base, steps, [None]*len(steps))
            # Persist the complete input atomically before materializing any report.
            payload = [p.read_bytes() for p in reports]
            record = dict(base=base, tracker=tracker, stack=stack, members=members, done=[],
                          sources=list(map(str, reports)), payload=[data.hex() for data in payload],
                          reports=[hashlib.sha256(data).hexdigest() for data in payload])
            save(pending)
        else:
            record = json.loads((state if state.exists() else pending).read_text())
            # Only recover a missing original at its recorded path. A replacement
            # or an invalid snapshot must still fail the checks below.
            for index, name in enumerate(record.get("sources", [])):
                if str(reports[index]) == name and not reports[index].exists():
                    reports[index] = snapshots[index]
            if not state.exists():
                # A saved input is not a successful check. Revalidate the chain before retrying.
                require(record["base"] == base == tip(url, branch), "Update the base")
                current_stack = native_stack(repo, steps[0][0])
                require(record["stack"] in (None, current_stack), "Stack changed")
                record["stack"] = current_stack
                require(record["members"] == native_members(repo, url, record["stack"], branch,
                                                             base, steps, [None]*len(steps)),
                        "Members changed")
        require(record["tracker"] == tracker, "Unexpected tracker")

        def cleanup():
            pending.unlink(missing_ok=True)
            for path in snapshots:
                path.unlink(missing_ok=True)

        if len(record["done"]) == len(steps):
            cleanup()
            return
        if not state.exists():
            for path, data in zip(snapshots, record.pop("payload", [])):
                if fresh or not path.exists():
                    partial = path.with_suffix(".part")
                    partial.write_bytes(bytes.fromhex(data))
                    os.replace(partial, path)

        def check_reports():
            require(record["reports"] == [hashlib.sha256(p.read_bytes()).hexdigest() for p in snapshots]
                    and all(a.read_bytes() == b.read_bytes() for a, b in zip(reports, snapshots)),
                    f"Reports changed. Original reports in {folder}")

        check_reports()
        if not state.exists():
            heads = [row[1] for row in steps]
            verify(base, heads, True)
            gate(heads[0], snapshots[0], base)
            for index in range(1, len(steps)):
                with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "parent", heads[index-1]) as root:
                    subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate",
                                    heads[index], snapshots[index]], cwd=root, check=True)
            check_reports()
            if record["stack"] is None:
                require(tip(url, branch) == base, "Update the base")
                record["stack"] = link([row[0] for row in steps],
                                       checked=(repo, branch, base, record["members"]))
                require(record["stack"] is not None and
                        record["members"] == native_members(repo, url, record["stack"], branch,
                                                            base, steps, record["members"]),
                        "Cannot confirm the checked chain after linking")
            save()
            pending.unlink(missing_ok=True)
        while len(record["done"]) < len(steps):
            i = len(record["done"])
            parent = (record["done"] or [record["base"]])[-1]
            number, original, issue, _ = steps[i]
            name, checks, head = record["members"][i]
            current = tip(url, branch)
            # If HEAD advanced during an interruption, confirm that exact squash
            # before any further side effect, including delayed issue closure.
            require(base in [record["base"], *record["done"]] or
                    (current != parent and base == current), "Unexpected local base")
            if current == parent:
                if i and len(steps)-i == 1:
                    head = retargeted(url, number, branch, name, original, parent, checks)
                    require(head, "Waiting for final branch update")
                    record["members"][i][2] = head
                else:
                    record["members"][i:] = native_members(repo, url, record["stack"], branch,
                                                            parent, steps[i:], record["members"][i:])
                    name, checks, head = record["members"][i]
                remaining = [row[2] for row in record["members"][i:]]
                require(i or remaining == [s[1] for s in steps], "Original revision changed")
                chain_receipts(common, parent, remaining)
                save()
                with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", parent) as root:
                    check_reports()
                    land(root, parent, head, branch, name, (number, issue, snapshots[i]),
                         ",".join(remaining[1:]),
                         dict(id=record["stack"], tracker=tracker, origin=record["base"],
                              steps=[[s[0], h] for s, h in zip(steps[i:], remaining)]))
                current = tip(url, branch)
            merged = confirmed_squash(url, branch, number, parent, head, current)
            require(tree(merged) == tree(original), "Merged tree changed")
            check_reports()
            close_late(merged, tracker, issue, snapshots[i])
            record["done"].append(merged)
            save()
        cleanup()


def select_chain(rows, number, base):
    """Walk both ways from one PR. Never choose between competing children."""
    by_number = {row["number"]: row for row in rows}
    require(len(by_number) == len(rows) and number in by_number,
            "Incomplete PR list or requested PR no longer open")
    by_head = {}
    children = {}
    for row in rows:
        by_head.setdefault(row["headRefName"], []).append(row)
        children.setdefault(row["baseRefName"], []).append(row)
    chain = [by_number[number]]
    seen = {number}

    def include(row):
        require(row["number"] not in seen, "Cycle in open PRs")
        seen.add(row["number"])

    while chain[0]["baseRefName"] != base:
        parents = by_head.get(chain[0]["baseRefName"], [])
        require(len(parents) == 1, "Missing or ambiguous predecessor, refresh the branch chain")
        include(parents[0])
        chain.insert(0, parents[0])
    while True:
        candidates = children.get(chain[-1]["headRefName"], [])
        if len(candidates) != 1:
            for parent in chain:
                paths = children.get(parent["headRefName"], [])
                if len(paths) > 1:
                    print("Fork after PR", parent["number"], "— check each path through PRs",
                          *(child["number"] for child in paths))
            return chain
        include(candidates[0])
        chain.append(candidates[0])


def open_chain(number, base=None):
    repo = json.loads(output("gh", "repo", "view", "--json", "nameWithOwner,defaultBranchRef"))
    fields = "number,headRefName,headRefOid,baseRefName,isCrossRepository"
    rows = json.loads(output("gh", "pr", "list", "--repo", repo["nameWithOwner"],
                             "--state", "open", "--limit", "1001", "--json", fields))
    require(len(rows) < 1001, "Incomplete PR list, cannot determine the stack")
    default = repo["defaultBranchRef"]["name"]
    chain = select_chain([row for row in rows if row["isCrossRepository"] is False],
                         number, default)
    if base:
        url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
        require(tip(url, default) == base, "Refresh the default branch before checking the stack")
        for row in chain:
            sha = row["headRefOid"]
            require(re.fullmatch("[0-9a-f]{40}", sha), "Invalid PR revision")
            if subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], cwd=ROOT,
                              env=git_environment(), stderr=subprocess.DEVNULL).returncode:
                output("git", "fetch", "--no-tags", "--no-write-fetch-head", url, sha)
    return chain


def check_pr(base, number, expected=None):
    """Run only self-tests. Never turn one PR's merge authority into another's."""
    try:
        chain = open_chain(number, base)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        raise SystemExit(
            f"Cannot select a selftest.sh run for PR {number}. "
            f"Check GitHub access and retry tools/merge.sh --check-pr {number}. "
            f"Stack discovery failed: {error}"
        ) from error
    heads = [row["headRefOid"] for row in chain]
    require(all(re.fullmatch("[0-9a-f]{40}", h) for h in heads), "Invalid PR revision")
    require(len(set(heads)) == len(heads), "Duplicate branch revision")
    if expected:
        require(any(row["number"] == number and row["headRefOid"] == expected for row in chain),
                "Requested PR moved")
    if len(chain) == 1:
        print("No unique continuation from this PR on the default branch")
    print("Self-test path:", " -> ".join(str(row["number"]) for row in chain), flush=True)
    common = (ROOT / output("git", "rev-parse", "--git-common-dir")).resolve()
    locks = common / "stack-checks"
    locks.mkdir(exist_ok=True)
    with contextlib.ExitStack() as stack:
        for head in sorted(set(heads)):
            handle = stack.enter_context((locks / head).open("a"))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit("Overlapping stack check in progress. Follow it before resuming.")
        require(rev("HEAD") == base, "Base changed before self-test")
        requested = next(i for i, row in enumerate(chain, 1) if row["number"] == number)
        verify(base, heads, False, required=requested)
        require(rev("HEAD") == base and open_chain(number, base) == chain,
                "PR path changed during checks. Refresh the stack.")
    if expected and len(chain) > 1:
        raise SystemExit("Shared self-test complete. Use --stack with separate reports for landing.")


def main(mode, *args):
    if mode == "--check-lower" and len(args) == 4:
        return check_lower(*args[:3], Path(args[3]))
    if mode == "--link-stack":
        return link(args)
    base = rev("HEAD")
    if mode == "--check-pr" and len(args) in (1, 2):
        return check_pr(base, int(args[0]), *args[1:])
    if mode == "--gate" and len(args) in (2, 3):
        return gate(*args, pull_number=os.getenv("STACK_RETRY_PR"))
    if mode == "--check-merge" and len(args) == 2:
        return gate(*args, pull_number=os.getenv("STACK_RETRY_PR"))
    if mode == "--check-stack" and args:
        verify(base, [rev(arg + "^{commit}") for arg in args], False)
        return
    if mode == "--stack" and len(args) > 8 and len(args) % 4 == 0:
        with landing(ROOT / output("git", "rev-parse", "--git-common-dir")):
            return long_stack(base, args)
    require(mode == "--stack" and len(args) == 8,
            "usage: merge.sh --check-stack rev [rev ...] | --stack PR SHA ISSUE RESULT PR SHA ISSUE RESULT [...] (longer chains link checked predecessor branches into a GitHub Stack)")
    p, a, i, f, q, b, j, g = args
    require(all(x.isdecimal() and x == str(int(x)) for x in (p, q, i, j))
            and p != q and i != j and not Path(f).samefile(g)
            and all(Path(x).read_text().strip() for x in (f, g)), "Expected two distinct steps")
    common = ROOT / output("git", "rev-parse", "--git-common-dir")
    folder = Path(tempfile.mkdtemp(prefix="ordered-results-", dir=common))
    first, second = folder / "first.md", folder / "second.md"
    keep = False
    try:
        first.write_bytes(Path(f).read_bytes())
        second.write_bytes(Path(g).read_bytes())
        try:
            with landing(common):
                ordered(base, p, a, i, first, q, b, j, second)
        except (SystemExit, OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt):
            # A pending publication still needs the original reports to find its continuation.
            try:
                keep = (first.read_bytes() != Path(f).read_bytes()
                        or second.read_bytes() != Path(g).read_bytes())
            except OSError:
                keep = True
            if keep:
                print(f"Retry with the original reports: {first} and {second}", file=sys.stderr)
            raise
    finally:
        if not keep:
            shutil.rmtree(folder)


def ordered(base, p, a, i, f, q, b, j, g):
    branch = output("git", "symbolic-ref", "--short", "HEAD")
    url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
    require(not output("git", "status", "--porcelain"), "Update the base")
    current = tip(url, branch)
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-continuations"
    folder.mkdir(exist_ok=True)
    inputs = [url, branch, p, a, i, Path(f).read_text(), q, b, j, Path(g).read_text()]
    saved = folder / hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    # The caller may have fast-forwarded HEAD while the remote job completed.
    checks = False
    if saved.is_file():
        with saved.with_suffix(".lock").open("a") as record:
            fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
            original, second, checks, tracker = json.loads(saved.read_text())
            if current != original:
                base = recovery_parent(base, current, original, saved)
                require(tip(url, branch) == current, "Base changed again")
                joined_record = saved.with_suffix(".joined")
                if joined_record.is_file():
                    first_merge, joined = json.loads(joined_record.read_text())
                    if current != first_merge:
                        confirmed_squash(url, branch, p, base, a, first_merge)
                        confirmed_squash(url, branch, q, first_merge, joined, current)
                        require(tree(joined) == tree(b), "Second tree changed")
                        close_late(current, tracker, j, g)
                        return
                merged = confirmed_squash(url, branch, p, base, a, current)
                close_late(merged, tracker, i, f)
                next_native(url, branch, q, b, j, g, second, merged, checks, saved)
                return
    require(current == base, "Update the base")
    first, _ = pull(p, a, branch)
    target = output("gh", "pr", "view", q, "--json", "baseRefName", "-q", ".baseRefName")
    require(target in (branch, first), "Unexpected parent branch")
    second, checks = pull(q, b, target, expected_checks=checks)
    require(first != second, "Expected distinct branches")
    verify(base, [a, b], True)
    gate(a, f, base, p)
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "first", a) as root:
        subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate", b, Path(g).resolve()],
                       cwd=root, check=True, env=dict(os.environ, STACK_RETRY_PR=q))
    name, seen = pull(q, b, target, expected_checks=checks)
    require(pull(p, a, branch)[0] == first and name == second, "Branches changed")
    checks = checks or seen
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    native = native_pair(repo, branch, base, (p, first, a), (q, second, b))
    if native is not None:
        tracker = output("git", "config", "--get", "standards.issues")
        with saved.with_suffix(".lock").open("a") as record:
            fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
            remember_checks(saved, base, second, checks, tracker)
            land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()), b)
            merged = confirmed_squash(url, branch, p, base, a, tip(url, branch))
            next_native(url, branch, q, b, j, g, second, merged, checks, saved)
        return
    land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()), b)
    merged = confirmed_squash(url, branch, p, base, a, tip(url, branch))
    if target == first and output("gh", "pr", "view", q, "--json", "baseRefName",
                                  "-q", ".baseRefName") == first:
        name, seen = pull(q, b, first, expected_checks=checks)
        require(name == second, "Second PR changed")
        checks = checks or seen
        output("gh", "pr", "edit", q, "--base", branch)
    name, base_checks = pull(q, b, branch)
    require(name == second, "Second PR changed")
    checks = checks or base_checks
    # Integrate the squash without rewriting the reviewed branch or accepting a different tree.
    # The first tree is exactly the squash tree, even when both changes edit one line.
    joined = output("git", "commit-tree", tree(b), "-p", b, "-p", merged, "-m", "Integrate " + branch)
    require(tip(url, second) == b and tip(url, branch) == merged, "Branches moved")
    subprocess.run(["git", "push", url, joined + ":refs/heads/" + second], cwd=ROOT, check=True)
    require(pull(q, joined, branch, b, checks)[0] == second, "Second branch changed")
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
        land(root, merged, joined, branch, second, (q, j, Path(g).resolve()))


if __name__ == "__main__":
    for key in local_names():
        os.environ.pop(key, None)
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Stack stopped: {error}")
