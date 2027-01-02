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
import types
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
    require((folder / name).is_file() and (folder / "steps" / name).is_file(),
            f"{head}: missing or incomplete independent comparison")
    lines = (folder / name).read_text().splitlines()
    require(len(lines) == 2 and lines[0].strip() and lines[1] in ("provider=claude", "provider=codex")
            and (folder / lines[1].split("=")[1] / name).is_file()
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


def group_runner(roots, trusted=None):
    """Use only the base runner. Changed execution machinery needs its own full run."""
    trusted = trusted or ROOT
    lib = Path("templates/review/lib")
    runner = lib / "selftest_groups.py"
    for path in (runner, Path("tools/selftest_context.py"), Path("tools/scripts-key.sh"),
                 *SOURCE_CHECKS):
        if not (trusted / path).is_file():
            return None
        original = (trusted / path).read_bytes()
        if any((root / path).is_symlink() or not (root / path).is_file()
               or (root / path).stat().st_mode & 0o111 != (trusted / path).stat().st_mode & 0o111
               or (path == runner and not same_runner(original, (root / path).read_bytes()))
               or (path != runner and path not in SOURCE_CHECKS and (root / path).read_bytes() != original)
               for root in roots):
            return None
    script = lib / "selftest.sh"
    launcher = None
    for root in (trusted, *roots):
        path = root / script
        if not path.is_file() or path.is_symlink() or not os.access(path, os.X_OK):
            return None
        prefix, marker, _ = path.read_bytes().partition(b"\n# suite: fixtures\n")
        prefix = launcher_program(prefix)
        if not marker or (launcher is not None and prefix != launcher):
            return None
        launcher = prefix
    workers = Path("tools/check_workers.py")
    if (trusted / workers).exists():
        for root in roots:
            if ((root / workers).is_symlink() or not (root / workers).is_file()
                    or (root / workers).read_bytes() != (trusted / workers).read_bytes()):
                return None
    spec = importlib.util.spec_from_file_location("groups", trusted / runner)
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
                                  Path(tmp).resolve(strict=True), cache, env, *options), "Intermediate group failed")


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


@contextlib.contextmanager
def integration_report(reports):
    """Forward replay reasons only after each member passed its own transition."""
    earlier = [line for path in reports[:-1] for line in Path(path).read_text().splitlines()
               if re.search(r"\brevise [\w-]+\s*[—:-]", line)]
    if not earlier:
        yield reports[-1]
        return
    with tempfile.TemporaryDirectory() as folder:
        combined = Path(folder, "integration.md")
        combined.write_text(Path(reports[-1]).read_text() + "\n\n" + "\n".join(earlier) + "\n")
        yield combined


def batch_identity(steps, reports):
    if len(steps) != len(reports):
        raise ValueError("one report is required for each stack member")
    return scope_key([[number, head, hashlib.sha256(report).hexdigest()]
                      for (number, head), report in zip(steps, reports)])


def integration_scope(origin, members, reports, runtime, batches):
    """Describe the exact tested chain. Each member is (PR, issue, tree)."""
    require(len(members) > 1 and len(members) == len(reports), "Incomplete stack integration")
    require(all(report.strip() for report in reports), "Empty integration report")
    shared = [i for batch in batches if len(batch) > 1 for i in batch]
    return dict(origin=origin, runtime=runtime, shared=shared, steps=[
        [number, issue, revision, hashlib.sha256(report).hexdigest()]
        for (number, issue, revision), report in zip(members, reports)])


def scope_key(scope):
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def publish_scope(folder, scope):
    """Only after a successful combined check. Never create an individual gate pass."""
    folder = folder / "chains"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as out:
        json.dump(scope, out)
    os.replace(out.name, folder / scope_key(scope))


def covered_step(folder, key, origin, parent_tree, remaining, report, runtime):
    """After a squash the commits can change but the checked trees must match."""
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or not remaining:
        return False
    path = folder / "chains" / key
    try:
        if path.is_symlink() or not path.is_file():
            return False
        scope = json.loads(path.read_bytes())
        if key != scope_key(scope) or scope["runtime"] != runtime or scope["origin"] != origin:
            return False
        steps = scope["steps"]
        index = len(steps) - len(remaining)
        if index < 0 or len(steps) < 2 or index not in scope['shared']:
            return False
        parent = steps[index - 1][2] if index else origin[1]
        return (parent_tree == parent and [step[:3] for step in steps[index:]] == remaining
                and hashlib.sha256(report).hexdigest() == steps[index][3])
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False


def integration_runtime():
    return [bool(not os.getenv("EVAL_PROVIDER") and os.getenv("CODEX_THREAD_ID")),
            platform.platform(), sys.version,
            [output(tool, "--version").splitlines()[0] for tool in ("git", "bash", "jq")],
            [os.getenv(key) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                        "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]]


def variable_shell_target(data):
    """Treat a computed shell invocation as an unknown reader in either direction."""
    # Recognize simple literal lines. Everything else may construct a
    # path through a shell expansion, quoting or an arbitrary interpreter.
    for raw in data.splitlines():
        line = raw.strip()
        if not line or line.startswith(b"#"):
            continue
        if re.fullmatch(rb'(?:source|[.]) +"\$LIB_DIR/[a-zA-Z0-9_-]+[.]sh"', line):
            continue
        if re.fullmatch(rb'echo +"\$[0-9]"', line):
            continue
        if not re.fullmatch(rb"[a-zA-Z0-9_./:=,+@% -]+", line):
            return True
    return False


def shell_imports(data, source):
    """Match Python module launches with either a qualified or a local name."""
    if source.suffix != ".py":
        return False
    for module in re.findall(rb"(?:^|\s)-[a-zA-Z]*m[ \t]*([\w.]+)", data):
        if source.stem.encode() in module.split(b"."):
            return True
    return False


def prior_inputs(root, changed, commands, prior):
    """Trace dependencies introduced after a provider was checked."""
    local = {Path(key).stem for key in commands if key.endswith(".py")}
    pending, seen = set(changed), set()
    while pending:
        key = pending.pop()
        seen.add(key)
        file = root / key
        if not file.is_file() or file.is_symlink():
            continue
        data = file.read_bytes()
        if file.suffix == ".py":
            imports = imported_modules(data)
            if imports is None or computed_import(data, local, root):
                return prior
            literals = literal_filenames(data)
            pending.update(name for name in commands - seen if Path(name).stem in imports
                           or any(Path(name).name in text or Path(name).stem == text for text in literals))
        else:
            if variable_shell_target(data):
                return prior
            pending.update(name for name in commands - seen
                           if Path(name).name.encode() in data or shell_imports(data, Path(name)))
    return prior & seen


def standalone_addition(paths, parent, child, readers):
    """Audit the complete set of new commands against both trees and each other."""
    if not paths or not readers:
        return False
    targets = {child / name for name in paths}
    try:
        for name in paths:
            target = child / name
            if (not re.fullmatch(r"(?:tools|templates/review/lib)/[a-zA-Z][a-zA-Z0-9_-]*[.](py|sh)", name)
                    or target.is_symlink() or not target.is_file() or os.path.lexists(parent / name)):
                return False
            if target.suffix == ".sh":
                # Only independent shell leaves. Unknown expansion, redirection or
                # another executable can introduce a dependency without a filename.
                data = target.read_bytes()
                if (data.startswith(b"#!") or target.stat().st_mode & 0o111) and data.split(b"\n", 1)[0] not in (
                        b"#!/bin/bash", b"#!/bin/sh", b"#!/usr/bin/env bash"):
                    return False
                # A library command must install the shared exit handler. The
                # parent audit covers common.sh. Do not admit other sources.
                if name.startswith("templates/review/lib/"):
                    handler = b'. "$LIB_DIR/common.sh"\nnames_next_step\n'
                    if data.count(handler) != 1 or not (parent / "templates/review/lib/common.sh").is_file():
                        return False
                    data = data.replace(b"\n" + handler, b"\n")
                if shell_reads_inputs(data):
                    return False
                continue
            if (target.stem in getattr(sys, "stdlib_module_names", ())
                    or target.stem in {"sitecustomize", "usercustomize"}
                    or importlib.util.find_spec(target.stem) is not None):
                return False
            compile(target.read_bytes(), name, "exec")
        before = readers(parent)
        if not before or readers(child) != before | paths:
            return False
        # A new command can shadow an import in either command directory.
        # Existing callers and new peers must all be independent of it.
        existing = {path for folder in ("tools", "templates/review/lib")
                    for extension in ("*.py", "*.sh") for path in (parent / folder).glob(extension)}
        for path in existing | targets:
            if path.is_symlink():
                return False
            data = path.read_bytes()
            if path.suffix == ".sh":
                if any(target.name.encode() in data or shell_imports(data, target) for target in targets):
                    return False
                continue
            imports = imported_modules(data)
            peers = targets - {path}
            if imports is None or any(target.stem in imports or any(
                    target.name in literal or target.stem == literal for literal in literal_filenames(data))
                    for target in peers):
                return False
            if path in targets and peers and computed_import(data):
                return False
    except (ImportError, OSError, SyntaxError, ValueError):
        return False
    return True


def refreshed_readers(parent, child, audit, *, transition=False, readers=()):
    """Keep the original policy and command set across a reviewed reader refresh."""
    policies = []
    drivers = []
    try:
        for root in (parent, child):
            manifest = root / "tools/project-inputs.json"
            if manifest.is_symlink() or not manifest.is_file():
                return False
            spec = json.loads(manifest.read_text())
            if not isinstance(spec, dict) or "standalone" in spec:
                return False
            if spec.pop("readers") != spec.pop("independent_data"):
                return False
            reviewed = dict(spec["fixed_paths"])
            for name in (("tools/integration_gate.py",) if transition else readers):
                path = root / name
                if path.is_symlink() or not path.is_file():
                    return False
                source = path.read_bytes()
                if spec["fixed_paths"].pop(name) != hashlib.sha256(source).hexdigest():
                    return False
            if transition:
                tree = ast.parse(source)
                # Only discard bodies called on each member. If another
                # consumer starts using a helper, keep its body in the
                # comparison so its behaviour cannot cross this boundary.
                for name in ("check_transition", "verify_runner", "verified_revision",
                             "check_full_replay"):
                    if name != "check_transition" and any(
                            isinstance(node, ast.Name) and node.id == name
                            for node in ast.walk(tree)):
                        continue
                    rule, = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                             and node.name == name]
                    rule.body = []
                drivers.append(ast.dump(tree))
            # Use the original reader on both inventories. A refreshed
            # fingerprint still requires identical policies and command sets.
            commands = audit(root, reviewed=reviewed) if transition or readers else audit(root)
            if commands is None:
                return False
            policies.append((spec, commands))
    except (OSError, KeyError, ValueError, TypeError, SyntaxError, AttributeError):
        return False
    return policies[0] == policies[1] and (not transition or drivers[0] == drivers[1])


def local_check_suffix(base, heads):
    """Replan existing guides and unit modules under the updated checker.

    Check every intermediate tree against its parent. The new driver then
    selects its own inputs and reassesses each local reader.
    """
    for head in heads:
        rows = output("git", "diff", "--no-renames", "--name-status", base, head).splitlines()
        if not rows or not all(re.fullmatch(r"M\t(?:tools/test_[a-zA-Z0-9_]+[.]py|[^\t]+[.]md)", row)
                               for row in rows):
            return False
        base = head
    return True


def changes_gate(name, parent, child, audit=None):
    if name == "tools/project-inputs.json" and audit:
        return not refreshed_readers(parent, child, audit)
    # Shell utilities run as separate commands. Only the merge launcher
    # controls admission; an isolated utility change still gets its own gate.
    if name.endswith(".sh"):
        return name == "tools/merge.sh"
    return not name.endswith(".py") or not same_checker(parent / name, child / name)


def same_checker(before, after):
    """Comments alone do not introduce new rules for later steps."""
    import ast
    if before.is_symlink() or after.is_symlink():
        return False
    if not before.exists() and not after.exists():
        return True
    try:
        return ast.dump(ast.parse(before.read_bytes())) == ast.dump(ast.parse(after.read_bytes()))
    except (OSError, SyntaxError, ValueError):
        return False


def sample_data(root, name):
    """Only passive samples may proceed to the reader and transition checks."""
    path = root / name
    if (path.suffix != ".json" or Path(name).parts[0] not in {"examples", "samples", "cases", "fixtures"}
            or any(part.startswith(".") for part in Path(name).parts)
            or path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o111):
        return False
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), (dict, list))
    except (OSError, ValueError, RecursionError):
        return False


def distinct_document(root, source, paths):
    """A reviewed path must be distinct even after resolving aliases."""
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        return False
    try:
        return all((root / p).resolve() != source.resolve() for p in paths)
    except (OSError, RuntimeError, ValueError):
        return False


def reader_program(source):
    """Ignore positive scheduling constants only. Retain all calls, paths and conditions."""
    tree = ast.parse(source)
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        target = ast.unparse(call.func)
        for option in call.keywords:
            value = option.value
            if target == "dict" and option.arg == "capacity" and isinstance(value, ast.Lambda):
                value = value.body
            elif option.arg != "timeout" or target not in {
                    "subprocess.run", "subprocess.check_call", "subprocess.check_output"}:
                continue
            if isinstance(value, ast.Constant) and type(value.value) is int and value.value > 0:
                value.value = 1
    return tree


def same_reader(before, after, name):
    """Allow extra literal mutations of scripts without authorizing new reader code."""
    old, new = reader_program(before), reader_program(after)
    if name != "faults.py":
        return ast.dump(old) == ast.dump(new)

    def table(tree):
        entries = [node.value for node in tree.body if isinstance(node, ast.Assign)
                   and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                   and node.targets[0].id == "FAULTS" and isinstance(node.value, ast.Dict)]
        return entries[0] if len(entries) == 1 else None
    original, edited = table(old), table(new)
    if original is None or edited is None:
        return False
    known = {key.value for key in original.keys if isinstance(key, ast.Constant)}
    if len(known) != len(original.keys):
        return False
    for i in reversed(range(len(edited.keys))):
        key = edited.keys[i]
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return False
        if key.value in known:
            continue
        row = ast.literal_eval(edited.values[i])
        if not (isinstance(row, tuple) and len(row) == 4 and all(isinstance(v, str) for v in row)
                and re.fullmatch(r"[a-zA-Z0-9_-]+[.]sh", row[1])):
            return False
        del edited.keys[i], edited.values[i]
    return ast.dump(old) == ast.dump(new)


def shared_data_reader(root, inputs, changed_readers=(), trusted=None):
    """Only an independently reviewed reader inventory can exempt data edits.

    The command inventory alone says nothing about document comparisons.
    Pin that separate conclusion to the same executable snapshot. Keep reader
    changes isolated even after a refresh unless only scheduling or literal faults changed.
    """
    trusted = trusted or ROOT
    try:
        manifest = trusted / "tools/project-inputs.json"
        if manifest.is_symlink():
            return True
        review = json.loads(manifest.read_text())
        if not review.get("readers") or review.get("independent_data") != review["readers"]:
            return True
        # The base signature has already been checked by audited_commands.
        # Check the active drivers too after an isolated change in this stack.
        drivers = {"whole-way.py", "integration_gate.py", "faults.py"}
        for path in changed_readers:
            if Path(path).parent != Path("tools"):
                return True
            drivers.add(Path(path).name)
        for name in sorted(drivers):
            reader = root / "tools" / name
            if reader.is_symlink():
                return True
            data = reader.read_bytes()
            expected = review["fixed_paths"]["tools/" + name]
            if hashlib.sha256(data).hexdigest() != expected:
                if not all(item.endswith(".md") for item in inputs):
                    return True
                original = (trusted / "tools" / name).read_bytes()
                if hashlib.sha256(original).hexdigest() != expected or not same_reader(original, data, name):
                    return True
            # Keep the checker's own directory conservative. Elsewhere,
            # match audited paths just as command_checks does. References
            # are checked on each intermediate revision by check_references.
            local = trusted / "tools" / name
            driver = "tools/" + name
            for item in inputs:
                basename = Path(item).name
                if basename.encode() not in data:
                    continue
                if data != local.read_bytes() or item.startswith("tools/"):
                    return True
                if item == "README.md" and name in {"integration_gate.py", "whole-way.py"}:
                    continue
                references = review.get("reference_only", {}).get(driver, [])
                if isinstance(references, list) and item in references:
                    continue
                paths = review.get("document_paths", {}).get(basename, {}).get(driver)
                if not distinct_document(root, root / item, paths):
                    return True
        return False
    except (AttributeError, OSError, KeyError, TypeError, ValueError, SyntaxError, RecursionError):
        return True


SELFTEST = "templates/review/lib/selftest.sh"


def changed_sections(parent, child, trusted=None):
    """Compare programs assembled by the base runner, not diff line numbers."""
    try:
        groups = group_runner([parent, child], trusted)
        if groups is None:
            return set()
        programs = []
        for root in (parent, child):
            groups.ROOT = root
            prefix, parts = groups.pieces()
            jobs = groups.sections(parts)
            programs.append(((prefix, parts["fixtures"], parts["finish"]), jobs))
        (before, left), (after, right) = programs
        # A new part has its own program. Existing workers must remain
        # in order, and check_transition still verifies the new assertions.
        if before == after and list(left) == [key for key in right if key in left]:
            return {key for key in right if key not in left or left[key] != right[key]}
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    return set()


def section_batches(batches, sections):
    """Join only consecutive single-suite steps with disjoint worker programs."""
    result = []
    used = set()
    for batch in batches:
        changed = sections.get(batch.start) if len(batch) == 1 else None
        if changed and used and used.isdisjoint(changed):
            result[-1] = range(result[-1].start, batch.stop)
            used.update(changed)
        else:
            result.append(batch)
            used = set(changed or ())
    return result


def resolved_steps(code, namespace, closure):
    """Check all step operands, including those next to a known command."""
    import inspect
    import textwrap
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(code)))
    except (OSError, SyntaxError, TypeError):
        return False
    nodes = list(ast.walk(tree))
    calls = [node for node in nodes if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "step"]
    if not calls or sum(isinstance(n, ast.Attribute) and n.attr == "step" for n in nodes) != len(calls):
        return False

    def literal(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in code.co_varnames:
                writes = [n for n in nodes if isinstance(n, ast.Name) and n.id == node.id
                          and isinstance(n.ctx, ast.Store)]
                if len(writes) == 1:
                    for assignment in tree.body[0].body:
                        if (isinstance(assignment, ast.Assign) and assignment.targets == writes
                                and assignment.lineno < node.lineno and isinstance(assignment.value, ast.Constant)):
                            return assignment.value.value
                return None
            return closure.get(node.id, namespace.get(node.id))
        if isinstance(node, ast.Subscript):
            table = literal(node.value)
            key = literal(node.slice)
            if type(table) in (dict, list, tuple) and type(key) in (int, str):
                try:
                    return table[key]
                except (KeyError, TypeError, IndexError):
                    return None
        return None

    return all(call.args and type(literal(call.args[0])) is str for call in calls)


def scenario_commands(entry):
    """Follow literals through the reviewed driver's helpers without running them."""
    found = set()
    seen = set()

    def visit(value, closure=None):
        if id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, types.FunctionType):
            captures = dict(zip(value.__code__.co_freevars,
                                (cell.cell_contents for cell in value.__closure__ or ())))
            visit(value.__code__, captures)
            visit(value.__defaults__)
            visit(value.__kwdefaults__)
            for cell in value.__closure__ or ():
                visit(cell.cell_contents)
        elif isinstance(value, types.CodeType):
            if "step" in value.co_names and not resolved_steps(value, namespace, closure or {}):
                raise ValueError("unresolved driver step")
            for item in value.co_consts:
                visit(item)
            for name in value.co_names:
                visit(namespace.get(name))
                for methods in classes:
                    visit(methods.get(name))
        elif isinstance(value, (staticmethod, classmethod)):
            visit(value.__func__)
        elif isinstance(value, str):
            found.update(re.findall(r"[\w-]+[.](?:sh|py)\b", value))
        elif isinstance(value, dict):
            for key, item in value.items():
                visit(key)
                visit(item)
        elif isinstance(value, (tuple, list, set, frozenset)):
            for item in value:
                visit(item)

    namespace = entry.__globals__
    classes = [vars(cls) for cls in namespace.values()
               if isinstance(cls, type) and cls.__module__ == entry.__module__]
    visit(entry)
    return found


def library_callers(root, command):
    """Trace back through the pinned library, retaining every possible literal edge."""
    lib = root / "templates/review/lib"
    scripts = {path.name: path for path in lib.iterdir()
               if path.suffix in (".sh", ".py") and path.name != "selftest.sh"}
    scripts["update.sh"] = root / "update.sh"
    callers = {command}
    edges = {}
    for key, path in scripts.items():
        if path.is_symlink() or not path.is_file():
            raise ValueError("unverified library reader")
        source = path.read_text()
        edges[key] = {name for name in scripts if name in source or (
            name.endswith(".py") and path.suffix == ".py"
            and re.search(r"\b" + re.escape(name[:-3]) + r"\b", source))}
    while True:
        more = {key for key, names in edges.items() if names & callers} - callers
        if not more:
            return callers
        callers.update(more)


def launch_inventory(root, command, ways, compare):
    """Bind the coverage review to all possible callers, including dynamic ones.

    Review this independently of preflight's reader refresh. A script need not
    mention the command by name to dispatch it. Only the command under review
    and separately checked local test programs are outside the caller set.
    """
    linked = compare["project_test_inputs"](root)
    records = {}
    def fail(error):
        raise error

    # A launcher can be extensionless, or read its command from data.
    # Only the checkout's own Git metadata is outside the project.
    for folder, dirs, files in os.walk(root, onerror=fail):
        directory = Path(folder)
        for part in dirs + files:
            path = directory / part
            key = path.relative_to(root).as_posix()
            if key == ".git":
                if part in dirs:
                    dirs.remove(part)
                continue
            if path.is_symlink():
                target = os.readlink(path)
                if (directory != root / ".claude/skills" or target != "../../.agents/skills/" + part
                        or not (root / ".agents/skills" / part).is_dir()):
                    raise ValueError("unverified launch source")
                records[key] = ["skill", target]
                continue
            if path.is_dir() or key in {command, "tools/project-inputs.json"}:
                continue
            if (path.parent == root / "tools" and compare["local_test"](path)
                    and key not in linked):
                continue
            if not path.is_file():
                raise ValueError("unreadable launch source")
            records[key] = [stat.S_IMODE(path.stat().st_mode) & 0o111,
                            hashlib.sha256(path.read_bytes()).hexdigest()]
    payload = json.dumps([command, sorted(ways), records], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def command_scenarios(checks, name, root=None):
    """Add evidence to a reviewed scope. Absence of a literal never grants sharing."""
    command = Path(name).name
    root = root or ROOT
    callers = library_callers(root, command)
    try:
        scenarios = {key for key, entry in checks["WAYS"].items()
                     if key not in checks["SOURCE_PROBES"] and callers & scenario_commands(entry)}
    except ValueError:
        return set()
    if not scenarios:
        return set()
    faults = checks["load"](str(root / "tools/faults.py"), "workflow_faults").FAULTS
    scenarios.update(item[0] for item in faults.values() if item[1] in callers
                     and item[0] not in checks["SOURCE_PROBES"])
    return scenarios


def workflow_scope(start, parent, child, paths, modules, checks, compare, *, trusted):
    """Only the original checker can say which project scenarios run a command."""
    manifest = "tools/project-inputs.json"
    commands = paths - {manifest} - modules
    if (manifest not in paths or not commands
            or not all(re.fullmatch(r"templates/review/lib/[\w-]+[.](?:sh|py)", name)
                       and name not in {SELFTEST, "templates/review/lib/selftest_groups.py"} for name in commands)):
        return None
    try:
        # A replanned suffix must not certify its own launcher or checker.
        # Read the original evidence with the original inventory functions.
        if start != trusted:
            import runpy
            compare = runpy.run_path(str(trusted / "tools/integration_gate.py"))
            checks = runpy.run_path(str(trusted / "tools/whole-way.py"))
        baseline = json.loads((trusted / manifest).read_text())
        scope = baseline["workflow_scenarios"]
        ways = set()
        for name in commands:
            # The command itself is verified below against both inventories.
            # Only changes to potential callers invalidate its scenario map.
            callers = compare["scenario_signature"](trusted, {name})
            if not callers or scope[name]["callers"] != callers:
                return None
            selected = scope[name]["ways"]
            if not isinstance(selected, list) or not selected:
                return None
            # Neither a partial literal match nor refreshing ordinary hashes
            # certifies that a new dispatcher cannot reach the command.
            review = baseline["launch_reviews"][name]
            if any(launch_inventory(root, name, selected, compare) != review
                   for root in dict.fromkeys((trusted, start, parent, child))):
                return None
            observed = command_scenarios(checks, name, trusted)
            if not observed:
                return None
            ways.update(observed)
            ways.update(selected)
        if not ways <= checks["WAYS"].keys() - checks["SOURCE_PROBES"]:
            return None
        # The same command may have changed earlier. Its digest can move,
        # but the reviewed policy and every potential caller must survive.
        if parent != trusted and not reviewed_workflow_inputs(trusted, trusted, parent, commands | {manifest}, compare):
            return None
        return ways if reviewed_workflow_inputs(parent, parent, child, paths, compare, modules) else None
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return None


def fixture_change(parent, child, name):
    """Recognize versioned test inputs covered by the original scenario signature."""
    path = Path(name)
    if path.parts[0] != "tools" or any(part.startswith(".") or part == "__pycache__" for part in path.parts):
        return False
    command = path.parent == Path("tools/stand-ins") and path.suffix != ".md"
    data = (any(part in {"fixtures", "testdata", "responses"} for part in path.parts[1:-1])
            and path.suffix in {".json", ".txt", ".csv", ".xml"})
    if not (command or data):
        return False
    # The full gate still runs on this revision. Missing on one side covers
    # additions and removals, including the two halves of a rename.
    modes = set()
    for root in (parent, child):
        source = root / path
        if source.is_symlink():
            return False
        if not source.exists():
            continue
        if not source.is_file():
            return False
        modes.add(source.stat().st_mode)
        if data:
            if source.stat().st_mode & 0o111:
                return False
            text = source.read_text(encoding="utf-8")
            if "\0" in text:
                return False
            if path.suffix == ".json":
                json.loads(text)
    return len(modes) == 1


def reviewed_workflow_inputs(start, parent, child, paths, compare, modules=()):
    """Reuse the original reader policy after checking each changed executable."""
    manifest = "tools/project-inputs.json"
    # Local tests are checked on each checkout, including the isolated
    # one. They may accompany a command only if both inventories keep
    # them out of the project and the original checker recognizes them.
    local = set(modules)
    commands = paths - {manifest} - local
    if manifest not in paths or not commands:
        return False
    try:
        baseline = json.loads((start / manifest).read_text())
        # The new command can change its own behaviour. It cannot broaden
        # the reviewed scope, replace a runner or change test discovery.
        old = json.loads((parent / manifest).read_text())
        new = json.loads((child / manifest).read_text())
        if old != baseline or "standalone" in old:
            return False
        for name in local:
            before, after = parent / name, child / name
            if (not compare["local_test"](after) or before.is_symlink()
                    or (before.exists() and (not compare["local_test"](before)
                        or before.stat().st_mode != after.stat().st_mode))):
                return False
        for name in commands | {manifest}:
            if name != manifest and name.startswith("tools/"):
                if not fixture_change(parent, child, name):
                    return False
                continue
            if name != manifest and not re.fullmatch(r"templates/review/lib/[\w-]+[.](?:sh|py)", name):
                return False
            left, right = parent / name, child / name
            if (left.is_symlink() or right.is_symlink() or not left.is_file()
                    or not right.is_file() or left.stat().st_mode != right.stat().st_mode):
                return False
            if name == manifest or name == SELFTEST:
                # The inventory binds the launcher. The isolated gate checks the suite.
                continue
            pins = [group for group in ("shell_readers", "fixed_paths") if name in old[group]]
            for spec, path in ((old, left), (new, right)):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if not pins or any(spec[group].get(name) != digest for group in pins):
                    return False
            for group in pins:
                old[group].pop(name)
                new[group].pop(name)
        for spec in (old, new):
            if spec.pop("independent_data") != spec.pop("readers"):
                return False
        if old != new:
            return False
        audit = compare["audited_commands"]
        original = audit(start)
        if original is None or (parent != start and audit(parent) != original) or audit(child) != original:
            return False
        linked = compare["project_test_inputs"]
        original_tests = linked(parent)
        if original_tests & local or original_tests != linked(child):
            return False
        return True
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return False


def check_workflow(root, checks, start, ways):
    """Prove the prefix before a later edit can hide a failure."""
    faults = checks["load"](str(start / "tools/faults.py"), "workflow_faults").FAULTS
    affected = {key: fault for key, fault in faults.items() if fault[0] in ways}
    with tempfile.TemporaryDirectory() as work:
        for name in sorted(ways):
            with checks["check_workers"]()["worker"]() as acquired:
                require(acquired is not None, "No worker for the intermediate workflow")
                problems = checks["try_way"](str(root), work, name)
                require(not problems, f"Intermediate workflow failed in {name}: {problems}")
    if affected:
        require(not checks["prove"](str(root), affected, clean_ways=ways),
                "Missed a broken intermediate workflow")


def workflow_batches(batches, changes, scopes, linked, refreshed=()):
    """Keep local checks and the command's scenarios on every intermediate tree."""
    result = []
    carry = None
    touched = set()
    readers = set()
    for batch in batches:
        paths = set().union(*(changes[i][0] for i in batch))
        # Only the grouping comparison discounts a verified derived file.
        # This member still ends the batch unless it has its own coverage.
        derived = len(batch) == 1 and batch.start in refreshed
        if derived:
            paths.discard("tools/project-inputs.json")
        if carry and not any(linked[batch.start:batch.stop+1]) and paths.isdisjoint(touched):
            shared = set().union(*(changes[i][3] for i in batch)) - {"unaudited reader"}
            # A changed workflow suspended the general audit. Its reviewed
            # scenario set is replayed below for each intermediate checkout.
            # Do not extend that exception to installed text or other drivers.
            local = readers.isdisjoint(shared) and all(
                files and files <= modules | docs and effects and "integration data" not in effects
                and all(p.endswith(".md") for p in docs)
                and not any(p.startswith(("templates/", ".agents/", ".claude/")) for p in docs)
                for files, modules, docs, effects in changes[batch.start:batch.stop])
            command = derived or (all(changes[i][3] for i in batch) and SELFTEST not in paths
                       and all(p.startswith("templates/review/lib/") and p.endswith(".sh") for p in paths))
            if local or command:
                result[-1] = range(result[-1].start, batch.stop)
                touched.update(paths)
                if local:
                    readers.update(shared)
                    for i in batch:
                        scopes[i] = carry
                else:
                    carry = None
                continue
        result.append(batch)
        carry = scopes.get(batch.start) if len(batch) == 1 else None
        touched = set(paths)
        readers.clear()
    return result


def integration_ranges(base, heads, snapshots):
    """Plan against the same Git contents that the shared gate will execute."""
    with tempfile.TemporaryDirectory() as folder:
        start = Path(folder)
        unpack(base, start)
        return plan_ranges(base, heads, snapshots, start, trusted=start)


def plan_ranges(base, heads, snapshots, start, inherited=(), changed_readers=(), *, trusted):
    """Use the base's own fixture reader. A shared file or unknown input stays separate."""
    separate = [range(i, i+1) for i in range(len(heads))]
    driver = start / "tools/integration_gate.py"
    if not driver.is_file():
        return separate
    import runpy
    try:
        checks = runpy.run_path(str(start / "tools/whole-way.py"))
        compare = runpy.run_path(str(driver))
    except SystemExit as error:
        raise SystemExit("Stack checker exited while loading its rules") from error
    required = {"snapshot_key", "USER_ASKS", "asks_of_user", "cases_of", "lost_cases", "says_why"}
    if "verified_revision" in compare:
        required.update(("load", "check_workers"))
    if (not required.issubset(checks) or "integration_batches" not in compare
            or "check_transition" not in compare):
        return separate
    # Discover edits across the entire chain before a checker change can
    # split it. A later test rewrite must not hide an earlier failure.
    transitions = []
    previous = base
    for head in heads:
        paths = set(output("git", "diff", "--no-renames", "--name-only", previous, head).splitlines())
        modules = {p for p in paths if re.fullmatch(
            r"tools/(test_[a-zA-Z0-9_]+[.]py|test-[a-zA-Z0-9_-]+[.]sh)", p)}
        transitions.append((paths, modules))
        previous = head
    suffix = []
    changes = []
    commands = compare.get("standalone_commands")
    audit = compare.get("audited_commands", commands)
    inventory = audit(start) if audit else None
    audited = inventory or set()
    eligible = audited
    independent_modules = bool(audited) or ("audited_commands" in compare and inventory is not None)
    independent_docs = independent_modules
    command_tests = {}
    sections = {}
    scopes = {}
    refreshed = set()
    separate_remaining = False
    # Remember the last trusted parent. An isolated transition need not
    # disable batching forever when its changes have been fully undone.
    trusted_revision = base
    suspended = False
    with tempfile.TemporaryDirectory() as tmp:
        parent = start
        # A link outside the snapshot can change between checking the tip
        # and landing a member. Use the same exclusions as publication.
        has_link = runpy.run_path(str(trusted / "tools/integration_gate.py"))["has_link"]
        linked = [has_link(start)]
        for index, (head, report) in enumerate(zip(heads, snapshots)):
            child = Path(tmp, str(index))
            child.mkdir()
            unpack(head, child)
            linked.append(has_link(child))
            # Both the checker edit and its reversal keep their own gates.
            # Only the next step sees the original checker and all its inputs.
            if suspended and tree(base) == tree(trusted_revision):
                eligible, independent_modules, independent_docs = prior_permissions
                suspended = False
                separate_remaining = False
            paths, modules = transitions[index]
            shell_tests = {p for p in modules if p.endswith(".sh")}
            # Every document still goes through reference and local reader
            # checks. Installed templates can additionally change project behaviour.
            docs = {p for p in paths if p.endswith(".md")}
            # Only ordinary data files outside installed or executable paths
            # can use the same local-reader checks. Keep configuration separate.
            docs.update(p for p in paths if p.endswith((".txt", ".csv"))
                        and not p.startswith(("templates/", "tools/", ".", "requirements"))
                        and not Path(p).name.startswith(("requirements", "CMakeLists"))
                        and (child / p).is_file() and not (child / p).is_symlink()
                        and not (child / p).stat().st_mode & 0o111)
            docs.update(p for p in paths if sample_data(child, p))
            # Separate command entry points are checked locally like documentation.
            # Both readers must still match the same base audit. A new path, changed
            # loader or mode, or a new file in the project invalidates this shortcut.
            # Start from the audited base. New and changed test modules run on
            # their own step and each subsequent checkout. They cannot silently
            # alter a reader. A change outside these checked inputs ends sharing.
            # Recompute the audited command set before classifying a new
            # tool as a workflow change. Keep the transition and all local
            # readers on its own checkout, and share only the heavy work.
            addition = set()
            # New unit tests travel with the command they exercise. The
            # original driver still checks the entire child inventory, and
            # every changed test runs locally on this and later checkouts.
            # Data files have their own reader and overlap checks below.
            # Existing commands and worker edits have separate checks below.
            # Check every remaining path together for additions and shadowing.
            proposed = paths - modules - docs - eligible - {SELFTEST}
            if (eligible and proposed
                    and standalone_addition(proposed, parent, child, commands)):
                addition = proposed
                eligible = eligible | addition
            # Losing an audited command is itself an input change. Keep
            # its readers on this transition even when it cannot be compiled.
            unavailable = {name for name in paths & eligible
                           if (child / name).is_symlink() or not (child / name).is_file()
                           or (parent / name).is_symlink()
                           or (name not in addition and not (parent / name).is_file())}
            # Revoking permission to share must not erase the earlier
            # commands when checking what this step reads.
            known_commands = eligible
            unknown = (paths - modules - docs - eligible) | unavailable
            # A command often ships with its tests. The base worker assembles
            # the actual programs including their shared setup. Only their
            # bodies may vary without invalidating the project reader audit.
            programs = set()
            if (unknown == {SELFTEST} and not suspended and inventory is not None
                    and not unavailable and not inherited and not linked[index]
                    and not linked[index+1] and audit(child) == eligible):
                programs = changed_sections(parent, child, trusted)
                if programs:
                    unknown.clear()
            # A separate transition outside the project readers need not
            # revoke the audit for every later step. The transition still
            # runs alone. Reuse only the original, unchanged inventory.
            stable = (unknown and not suspended and inventory is not None
                      and not unavailable and all(Path(name).parent == Path(".")
                          and not name.startswith(".") and name != "update.sh"
                          and all((root / name).is_file() and not (root / name).is_symlink()
                                  and not (root / name).stat().st_mode & 0o111
                                  for root in (parent, child)) for name in unknown)
                      and audit(child) == inventory)
            if unknown and not stable:
                if not suspended:
                    trusted_revision = base
                    prior_permissions = eligible, independent_modules, independent_docs
                    suspended = True
                # Keep the workflow step separate. Authorize later local
                # tests only if the base checker still recognizes its own
                # reader inventory. Never trust a replacement manifest.
                literal = compare.get("literal_library")
                independent_modules = bool(
                    independent_modules and literal and not unavailable
                    and all(literal(child, name) for name in unknown)
                    and audit(child) == inventory)
                eligible = set()
                # A standalone library command still has its own gate. If
                # it cannot read files, it adds no reader of later guides.
                independent_docs = independent_docs and all(
                    re.fullmatch(r"templates/review/lib/[a-zA-Z0-9_-]+[.]sh", name)
                    and (child / name).is_file() and not (child / name).is_symlink()
                    and not shell_reads_inputs((child / name).read_bytes())
                    for name in unknown)
            # Losing permission to share does not remove a command's
            # local checks. The next edit could hide a failure here.
            # A local test can read any changed input, including a
            # settings file with no command of its own. An isolated
            # integration pass alone does not run that local test.
            for name in (paths - modules - docs - eligible):
                for root in (parent, child):
                    command_tests.setdefault(index, set()).update(
                        command_checks(root, root / name, trusted=trusted))
            consumers = set()
            if eligible:
                for name in paths & eligible:
                    old, new = parent / name, child / name
                    if ((name in addition or old.is_file()) and new.is_file()
                            and not old.is_symlink() and not new.is_symlink()):
                        if name.endswith(".sh"):
                            subprocess.run(["bash", "-n", str(new)], check=True)
                        else:
                            compile(new.read_bytes(), name, "exec")
                        docs.add(name)
                        # A preceding edit may have introduced or removed an
                        # import. Walk the two actual graphs at this transition.
                        for root in (parent, child):
                            command_tests.setdefault(index, set()).update(
                                command_checks(root, root / name, consumers, standalone=eligible, trusted=trusted))
            scripts = paths - modules - docs
            # The self-test body is checked by verify and transition checks.
            # It is not executed by the project scenarios. Any number of
            # other library edits can share only if no scenario reads both.
            # Keep the transition itself separate. The following batch
            # runs from this step's checkout, with its own checker.
            isolate = not paths or any(not p.startswith("templates/review/lib/") for p in scripts)
            # A changed test is executed on every following checkout. Its
            # presence alone cannot hide an intervening command failure.
            # Unchanged readers shared by two commands still split the run.
            carried = set(inherited).union(*(row[1] for row in changes))
            readers = command_tests.get(index, set()) - carried
            effects = modules | docs | readers | (consumers & eligible)
            # A newly introduced reader did not exist when the provider
            # was checked. Follow its imports back to earlier steps too.
            prior = known_commands & set().union(*(row[0] for row in changes))
            if prior:
                changed = (paths & known_commands) | (scripts - {SELFTEST})
                for root in (parent, child):
                    effects.update(prior_inputs(root, changed, known_commands, prior))
            # A test may compare two documents even when their commands
            # never change. Select its existing version before a later edit
            # can repair the first one and conceal the disagreement.
            data_paths = docs - eligible
            if data_paths and shared_data_reader(parent, data_paths, changed_readers, trusted):
                effects.add("integration data")
            for name in data_paths:
                for root in (parent, child):
                    affected = set(command_checks(root, root / name, trusted=trusted))
                    effects.update(affected)
                    command_tests.setdefault(index, set()).update(affected)
            for name in modules:
                # A changed helper can affect another test before its own PR.
                for root in (parent, child):
                    affected = set(command_checks(root, root / name, trusted=trusted))
                    effects.update(affected)
                    command_tests.setdefault(index, set()).update(affected)
                for earlier_name in set().union(*(row[1] for row in changes)):
                    if name in command_checks(child, child / earlier_name, trusted=trusted):
                        effects.add(earlier_name)
            # Locally executed readers cannot hide failures on the
            # intermediate checkout. Keep dependencies between changed
            # modules and shared readers of executable commands.
            if paths and paths <= modules | docs:
                effects.difference_update(
                    name for name in command_tests.get(index, ())
                    if (name.endswith(".sh") or paths <= modules or
                        all(path.endswith(".md") for path in paths))
                    and name not in modules and name not in carried and
                    (parent / name).is_file() and (child / name).is_file() and
                    (parent / name).read_bytes() == (child / name).read_bytes())
            # An unknown checker can compare modules as well as documents.
            # A workflow edit invalidates the original audit for the suffix.
            if (modules and not independent_modules) or (docs and not independent_docs):
                effects.add("unaudited reader")
            # Only audited standalone commands can enter docs from templates/.
            # Their actual consumers above determine overlap. All remaining
            # library scripts still share the installed project below.
            for path in scripts:
                if path == "templates/review/lib/selftest.sh":
                    effects.add("self-test")
                else:
                    effects.add("project")
            if modules and "project_test_inputs" in compare:
                helpers = compare["project_test_inputs"]
                if modules & (helpers(parent) | helpers(child)):
                    isolate = True
                    effects.add("unaudited reader")
            ignored = {Path(path) for path in modules | docs}
            # A new regular test or document has no previous contents.
            # Only omit the new name from the shape comparison; the file
            # itself still passes transition, module and reference checks.
            added = {p for p in ignored if not (parent / p).exists()}
            if any((parent / p).is_symlink() or (child / p).is_symlink()
                   or not (child / p).is_file() for p in ignored):
                isolate = True
            elif any(not (parent / p).is_file() or
                     (parent / p).stat().st_mode != (child / p).stat().st_mode
                     for p in ignored - added):
                isolate = True
            elif any((child / p).stat().st_mode & 0o111 for p in added
                     if str(p) not in shell_tests and not (str(p) in addition and p.suffix == ".sh")):
                isolate = True
            if not scripts and not isolate:
                snapshot = checks["snapshot_key"]
                # Git creates missing parent directories for a new file.
                # Still visit their contents and compare every unrelated entry.
                added |= {folder for path in added for folder in path.parents
                          if not (parent / folder).exists() and not (parent / folder).is_symlink()}
                if added:
                    match = compare.get("matching_snapshot")
                    isolate = not match or not match(snapshot, parent, child, ignored, added)
                else:
                    isolate = snapshot([parent], ignore_content=ignored) != snapshot(
                        [child], ignore_content=ignored)
            # A repeated command must finish its own gate. Replan from
            # that checkout instead of extending coverage across the overlap.
            workflow_files = paths - modules - {"tools/project-inputs.json"}
            if (isolate and not separate_remaining and index + 1 < len(heads)
                    and not linked[index] and not linked[index+1]
                    and workflow_files.isdisjoint(transitions[index+1][0])):
                selected = workflow_scope(start, parent, child, paths, modules, checks, compare, trusted=trusted)
                if selected:
                    scopes[index] = selected
                    isolate = False
            # Validate the refresh with the original checker. It can follow
            # a covered command, but never authorizes sharing with a successor.
            # Keep the original isolation and suffix planning below.
            if (isolate and scopes and not separate_remaining
                    and not linked[index] and not linked[index+1]
                    and "tools/project-inputs.json" in paths
                    and SELFTEST not in paths and "templates/review/lib/selftest_groups.py" not in paths
                    and all(p.startswith("templates/review/lib/") for p in workflow_files)
                    and reviewed_workflow_inputs(parent, parent, child, paths, compare, modules)):
                refreshed.add(index)
            if (not isolate and not separate_remaining) or index in refreshed:
                problems = []
                workers = (checks["load"], checks["check_workers"]) if "verified_revision" in compare else ()
                compare["check_transition"](parent, child, report.read_text(), problems,
                    checks["USER_ASKS"], checks["asks_of_user"], checks["cases_of"],
                    checks["lost_cases"], checks["says_why"], *workers)
                require(not problems, f"Step {index+1}: " + "\n".join(problems))
            if isolate or separate_remaining:
                # The changed checker owns each subsequent report. Continue
                # collecting modules here so the local checks below still run
                # on each checkout, before any later repair can hide a failure.
                changes.append((paths, modules, set(), set()))
                if separate_remaining:
                    base, parent = head, child
                    continue
                if any(name.startswith("tools/") for name in scripts):
                    # The next batch is judged by the checker that will
                    # actually run its gate, including its report rules.
                    offset = index + 1
                    if offset < len(heads):
                        # A new gate can enforce a cross-file invariant that
                        # the current transition checks do not know about.
                        # Never let a later edit hide its first failure.
                        audit_reader = compare.get("audited_commands")
                        per_step = (scripts == {"tools/integration_gate.py", "tools/project-inputs.json"}
                                    and audit_reader and refreshed_readers(
                                        parent, child, audit_reader, transition=True))
                        # Replan only beyond an isolated, reviewed change. The
                        # original audit must recognize every changed reader
                        # on both sides. The new reader determines which tests
                        # are inputs, so those cannot share a local-only batch.
                        manifest = "tools/project-inputs.json"
                        readers = paths - {manifest}
                        replan = (manifest in paths and readers and audit_reader
                                  and all(re.fullmatch(r"tools/[\w-]+[.]py", p) for p in readers)
                                  and local_check_suffix(head, heads[offset:])
                                  and refreshed_readers(parent, child, audit_reader, readers=readers))
                        # The changed command and its double keep their own full
                        # gate. Only the remaining members use the new checkout.
                        workflow = (not linked[index] and not linked[index+1]
                                    and reviewed_workflow_inputs(start, parent, child, paths, compare, modules))
                        if not (per_step or replan or workflow) and any(changes_gate(name, parent, child, audit_reader)
                                                for name in scripts if name.startswith("tools/")):
                            separate_remaining = True
                            base, parent = head, child
                            continue
                        else:
                            active = set(inherited).union(*(row[1] for row in changes))
                            # Carry every changed helper across boundaries. A refreshed
                            # inventory alone cannot exclude new document dependencies.
                            updated = set(changed_readers).union(readers)
                            rest = plan_ranges(head, heads[offset:], snapshots[offset:],
                                                      child, active, updated, trusted=trusted)
                        suffix = [range(offset + batch.start, offset + batch.stop) for batch in rest]
                    break
                base, parent = head, child
                continue
            # A combined gate reads the last report. A removal must keep
            # its own explanation even when later reports say nothing.
            if "self-test" in effects:
                cases = checks["cases_of"]
                if programs:
                    # check_transition has already required every changed
                    # assertion to be retained or verified by replay.
                    docs.add(SELFTEST)
                    effects.remove("self-test")
                    effects.update("worker:" + key for key in programs)
                elif any(checks["lost_cases"](cases(parent), cases(child))):
                    effects.clear()
                elif (paths == {SELFTEST} and not linked[index] and not linked[index+1]
                      and not inherited):
                    sections[index] = changed_sections(parent, child, trusted)
            changes.append((paths, modules, docs, effects))
            base, parent = head, child
        # Documents outside the installed project have their own transition
        # and reference checks below. Project inputs remain shared hazards.
        local = [docs if "project" not in effects else set() for _, _, docs, effects in changes]
        batches = compare["integration_batches"](
            [(paths, set() if linked[i] or linked[i+1] else effects)
             for i, (paths, _, _, effects) in enumerate(changes)], checked_locally=local)
        batches = section_batches(batches, sections)
        batches = workflow_batches(batches, changes, scopes, linked, refreshed)
        earlier = set(inherited)
        for index, (files, modules, docs, effects) in enumerate(changes):
            root = Path(tmp, str(index))
            earlier = {p for p in earlier if (root / p).is_file() and not (root / p).is_symlink()}
            # Tests share the checkout. Even adding a file can break an
            # earlier test, and a later step can hide that failure again.
            # A later test edit can mask a failure even if its call target
            # is computed dynamically. Exercise the version still in force.
            future = set().union(*(row[1] for row in transitions[index + 1:]))
            existing = {p for p in future if (root / p).is_file() and not (root / p).is_symlink()}
            # Carry changed tests forward. A pre-existing reader selected
            # for one command is selected again by command_checks whenever
            # another command affects it. Do not promote it to a changed test.
            # A removal gets its own integration decision. Execute the
            # retiring test up to its last checkout, never after deletion.
            earlier.update(p for p in modules if (root / p).is_file() and not (root / p).is_symlink())
            # The parent can select a retiring test. It ran above as
            # a future edit on earlier steps and cannot run after removal.
            retired = {name for name in modules if not (root / name).exists()
                       and not (root / name).is_symlink()}
            needed = earlier | (command_tests.get(index, set()) - retired) | existing
            needed.update(linked_tests(root))
            if needed:
                check_modules(root, needed)
            tip = next((batch[-1] for batch in batches if index in batch[:-1]), None)
            if index in scopes and tip is not None:
                check_workflow(root, checks, start, scopes[index])
            if (docs or "project" in effects) and tip is not None:
                previous = Path(tmp, str(index-1)) if index else start
                check_references(previous, root, checks, start, audited, Path(tmp, str(tip)))
    return batches + suffix


def check_references(previous, root, checks, start, audited, tip):
    """Check references here. Share mutations whose inputs survive to the tip."""
    faults = checks["load"](str(start / "tools/faults.py"), "local_faults").FAULTS
    # The shell source checks read the library even when no project
    # launches the changed command. Preserve those intermediate failures.
    for probe in checks.get("SHELL_PROBES", ()):
        inputs = checks["shell_inputs"]
        first = inputs(previous, probe)
        if first is not None and first == inputs(root, probe):
            continue
        failures = checks["try_way"](str(root), None, probe)
        require(not failures, f"Broken shell contract: {probe}: {failures}")
        affected = {k: v for k, v in faults.items() if v[0] == probe}
        # Each audited shell rule scans individual files. A clean local
        # scan excludes a masked violation. Unchanged mutation targets are
        # exercised at the tip, even when another shell file changed.
        if audited and first is not None:
            lib = Path("templates/review/lib")
            affected = {k: v for k, v in affected.items()
                        if not (previous / lib / v[1]).is_file()
                        or not (root / lib / v[1]).is_file()
                        or (previous / lib / v[1]).read_bytes() != (root / lib / v[1]).read_bytes()}
        if affected:
            require(not checks["prove"](str(root), affected), "Missed a broken shell contract")
    inputs = checks["reference_inputs"]
    before = inputs(previous, faults)
    after = inputs(root, faults)
    if before is not None and before == after:
        return
    if audited and before is not None and after is not None:
        def commands(rows):
            return [(name, tuple(checks["command_spans"](data.decode("utf-8")))
                     if name.endswith(".md") else data) for name, data in rows]
        if commands(before) == commands(after):
            return
    for name in checks["TEXT_PROBES"]:
        require(not checks["try_way"](str(root), None, name), "Broken command reference")
    affected = {k: v for k, v in faults.items() if v[0] in checks["TEXT_PROBES"]}
    final = inputs(tip, faults) if audited else None
    if after is not None and final is not None:
        def relevant(rows, script):
            for name, data in rows:
                if not name.endswith(".md"):
                    yield name, data
                    continue
                for span, flag in checks["document_commands"](data.decode("utf-8")):
                    if flag is not None or script in span:
                        yield name, span, flag
        affected = {key: fault for key, fault in affected.items()
                    if list(relevant(after, fault[1])) != list(relevant(final, fault[1]))
                    and (before is None or list(relevant(before, fault[1])) != list(relevant(after, fault[1])))}
    if affected:
        require(not checks["prove"](str(root), affected), "Missed a broken command reference")


DATA_MODULES = {"unittest", "math", "re", "json", "typing", "collections", "dataclasses",
                "functools", "itertools", "operator", "enum", "__future__", "decimal",
                "fractions", "numbers", "statistics", "cmath", "bisect", "heapq", "array",
                "string", "textwrap", "difflib", "struct", "binascii", "base64"}
DYNAMIC_READERS = {"__loader__", "get_data", "patch", "patch_object", "find_spec", "resolveName","__builtins__", "__dict__", "globals", "locals", "vars", "getattr",
                   "loadTestsFromName", "loadTestsFromNames", "discover", "resolve_name",
                   "__import__", "import_module", "run_path", "run_module",
                   "spec_from_file_location", "SourceFileLoader", "glob", "rglob", "iterdir",
                   "filecmp", "cmpfiles", "stat", "lstat", "listdir", "scandir", "walk",
                   "read_text", "read_bytes", "open", "subprocess", "Popen",
                   "check_output", "check_call", "system", "popen", "exec", "eval"}


def computed_import(source, local=(), root=None):
    """Treat runtime module and path selection as shared inputs."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return True
    # Unknown libraries may load files indirectly. Exempt only imports
    # tracked in this checkout, pure computations and lexical operations.
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    def spelling(node):
        while isinstance(parents.get(node), ast.Attribute) and parents[node].attr == "parent":
            node = parents[node]
        outer = parents.get(node)
        return isinstance(outer, ast.Attribute) and outer.attr in {"name", "stem", "suffix", "parts"}

    def own_metadata(call, usage):
        # A test checking its own existence cannot observe another PR's
        # files. Reject path construction, indirect calls and shadowing.
        if not (len(call.args) == 1 and not call.keywords and
                isinstance(call.args[0], ast.Name) and call.args[0].id == "__file__" and
                isinstance(usage, ast.Attribute) and usage.attr in {"is_file", "exists"}):
            return False
        probe = parents.get(usage)
        if not (isinstance(probe, ast.Call) and probe.func is usage and
                not probe.args and not probe.keywords):
            return False
        return all(not (isinstance(item, ast.Name) and item.id == "__file__" and
                        not isinstance(item.ctx, ast.Load)) and
                   not (isinstance(item, ast.arg) and item.arg == "__file__") and
                   not (isinstance(item, ast.alias) and (item.asname or item.name) == "__file__") and
                   getattr(item, "name", None) != "__file__" for item in parents)

    def local_file(call):
        return (call.args and isinstance(call.args[0], ast.Constant)
                and isinstance(call.args[0].value, str)
                and re.fullmatch(r"[a-zA-Z0-9_-]+[.](?:txt|json|csv|ya?ml|toml|xml|ini)", call.args[0].value)
                # A symlink can hide another name, even when dangling.
                and (root is None or not any((folder / call.args[0].value).is_symlink()
                                              for folder in (root / "tools", root))))

    for node in parents:
        if isinstance(node, ast.Name) and node.id in {"os", "sys"}:
            access = parents[node]
            if not (isinstance(access, ast.Attribute) and (node.id, access.attr) in {
                    ("os", "name"), ("sys", "version"), ("sys", "version_info"), ("sys", "platform")}):
                return True
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in DATA_MODULES or alias.name in local:
                    continue
                if alias.asname or alias.name not in {"os", "sys"}:
                    return True
        if isinstance(node, ast.ImportFrom):
            if node.module in DATA_MODULES or node.module in local:
                continue
            if node.module != "pathlib" or any(a.name != "Path" or a.asname for a in node.names):
                return True
        if not isinstance(node, ast.Name) or node.id not in {"Path", "open"}:
            continue
        call = parents[node]
        if not isinstance(call, ast.Call) or call.func is not node:
            return True
        if node.id == "open":
            if not local_file(call):
                return True
            node.id = "literal_data_open"
            continue
        usage = parents[call]
        if spelling(call) or own_metadata(call, usage):
            continue
        if (isinstance(usage, ast.Assign) and len(usage.targets) == 1
                and isinstance(usage.targets[0], ast.Name)
                and all(spelling(ref) for ref in parents if isinstance(ref, ast.Name)
                        and ref.id == usage.targets[0].id and isinstance(ref.ctx, ast.Load))):
            continue
        if not (isinstance(usage, ast.Attribute) and usage.attr in {"read_text", "read_bytes"}
                and len(call.args) == 1 and not call.keywords and local_file(call)):
            return True
        usage.attr = "literal_data_read"
    # A loader may be assigned to an alias or passed as an argument.
    return any(isinstance(node, ast.Name) and node.id in DYNAMIC_READERS
               or isinstance(node, ast.Attribute) and node.attr in DYNAMIC_READERS
               or isinstance(node, (ast.alias, ast.ImportFrom)) and getattr(node, "module", getattr(node, "name", None)) in DYNAMIC_READERS
               for node in ast.walk(tree))


def shell_reads_inputs(data, changed=None, root=None):
    from integration_gate import shell_reads_inputs as reads
    return reads(data, changed, root)


@functools.lru_cache(maxsize=256)
def imported_modules(data):
    """Use Python's grammar for aliases, relative imports and continued statements."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return None
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(node.module.split("."))
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                names.update(alias.name.split("."))
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            loader = getattr(node.func, "id", getattr(node.func, "attr", None))
            if loader in {"__import__", "import_module"} and isinstance(node.args[0].value, str):
                names.update(node.args[0].value.split("."))
    return names


@functools.lru_cache(maxsize=256)
def literal_filenames(data):
    """The parser decodes escapes and joins adjacent string literals."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return frozenset()
    return frozenset(node.value for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str))


def command_checks(root, command, consumers=None, *, standalone=(), trusted=None):
    """Run existing tests before a later PR can weaken their assertions."""
    trusted = trusted or ROOT
    tools = root / "tools"
    helpers = {path: path.read_bytes() for folder in (tools, root / "templates/review/lib")
               for path in folder.glob("*") if path.suffix in {".py", ".sh"}
               and path.is_file() and not path.is_symlink()}
    # The base audit covers existing loaders of fixed scripts and fixture
    # directories. Never trust a candidate declaration. A new or edited
    # loader is a potential reader of every command until reviewed.
    try:
        audit = json.loads((trusted / "tools/project-inputs.json").read_text())
    except (OSError, ValueError):
        audit = {}
    reviewed = audit.get("fixed_paths", {}) if isinstance(audit, dict) else {}
    library_reads = audit.get("library_reads", {}) if isinstance(audit, dict) else {}
    non_inputs = audit.get("non_inputs", {}) if isinstance(audit, dict) else {}
    if not isinstance(reviewed, dict):
        reviewed = {}
    # These exact scripts have no computed reads of the base's standalone
    # commands or unit modules. Literal dependencies are always followed.
    shell_readers = audit.get("shell_readers", {}) if isinstance(audit, dict) else {}
    documents = audit.get("document_paths", {}) if isinstance(audit, dict) else {}
    if not isinstance(shell_readers, dict):
        shell_readers = {}
    # These tests create their own projects. Use the base's reviewed list of
    # library inputs only while the entire chain still matches that review.
    # An edited or missing dependency can introduce a new indirect read.
    def unchanged(item):
        relative = item.relative_to(root)
        if item not in helpers or item.resolve() != root.resolve() / relative:
            return False
        original = trusted / relative
        if not original.is_file() or original.is_symlink() or item.stat().st_mode != original.stat().st_mode:
            return False
        digest = hashlib.sha256(helpers[item]).hexdigest()
        return digest in (reviewed.get(str(relative)), shell_readers.get(str(relative)))

    isolated = audit.get("isolated_shell_tests", {}) if isinstance(audit, dict) else {}
    if command.suffix in {".md", ".sh"} and isinstance(isolated, dict):
        for test, names in isolated.items():
            path = root / test
            if (path.parent != tools or not path.match("test-*.sh") or not names
                    or not isinstance(names, list) or not all(isinstance(n, str) for n in names)):
                continue
            inputs = [path, *(root / "templates/review/lib" / n for n in names)]
            if command not in inputs and all(map(unchanged, inputs)):
                del helpers[path]
    # A shell loop can generate both filenames without naming either.
    # Unreviewed shell tests stay on every transition. For known scripts
    # follow literal calls transitively below, including calls to helpers.
    for path, data in helpers.items():
        if (path.parent == tools and path.match("test-*.sh") and
                not ((command.relative_to(root).as_posix() in standalone or
                      command.parent == tools and command.match("test_*.py")) and
                     shell_readers.get("tools/" + path.name) == hashlib.sha256(data).hexdigest()) and
                shell_reads_inputs(data, command, root)):
            yield "tools/" + path.name
    local = {path.stem for path in helpers if path.suffix == ".py"}
    pending = [command]
    pending.extend(path for path, data in helpers.items() if path.suffix == ".py"
                   and reviewed.get(path.relative_to(root).as_posix()) != hashlib.sha256(data).hexdigest()
                   and computed_import(data, local, root))
    for path in pending[1:]:
        if path.parent == tools and path.match("test_*.py"):
            yield "tools/" + path.name
    while pending:
        source = pending.pop()
        for path, data in list(helpers.items()):
            # A bare filename inside a Python example cannot load a module.
            # Static imports are parsed below. Real dynamic reads (including
            # patched module dictionaries) participate even without a literal.
            # These audited files name callers in help text. Their actual
            # library reads are fixed. Any changed reader loses this shortcut.
            relative = path.relative_to(root).as_posix()
            # Only the reviewed version of a reader can distinguish a
            # root guide from another document with the same basename.
            if source.suffix == ".md" and isinstance(documents, dict):
                readers = documents.get(source.name, {})
                paths = readers.get(relative) if isinstance(readers, dict) else None
                digest = reviewed.get(relative) or shell_readers.get(relative)
                if (paths is not None and digest == hashlib.sha256(data).hexdigest()
                        and distinct_document(root, source, paths)):
                    continue
            if (source.relative_to(root).as_posix() in non_inputs.get(relative, {})
                    and reviewed.get(relative) == hashlib.sha256(data).hexdigest()):
                continue
            if (source.suffix in {".sh", ".py"} and path.parent != tools
                    and path.name in library_reads
                    and reviewed.get(relative) == hashlib.sha256(data).hexdigest()
                    and source.name not in library_reads[path.name]):
                continue
            literal = source.name.encode() in data
            if (literal and relative == "templates/review/lib/autotests.sh"
                    and reviewed.get(relative) == hashlib.sha256(data).hexdigest()):
                from integration_gate import executable_lines
                literal = source.name in executable_lines(data.decode())
            if not literal and path.suffix == ".py":
                literal = source.name in literal_filenames(data)
            if (not literal and path.suffix == ".sh" and source.suffix in {".sh", ".py"}
                    and path != source and not path.match("test-*.sh")
                    and reviewed.get(relative) != hashlib.sha256(data).hexdigest()):
                known = ((source.parent == tools and (source.match("test_*.py")
                                                       or source.match("test-*.sh"))
                          or source.relative_to(root).as_posix() in standalone)
                         and shell_readers.get(relative) == hashlib.sha256(data).hexdigest())
                literal = shell_imports(data, source) or (not known and variable_shell_target(data))
            if (literal and source.match("test_*.py") and path.suffix == ".py"
                    and (not computed_import(data, local, root)
                         or (path.parent == tools and path.match("test_*.py")
                             and reviewed.get(path.relative_to(root).as_posix())
                             == hashlib.sha256(data).hexdigest()))):
                literal = False
            if not literal:
                if source.suffix != ".py":
                    continue
                if path.suffix == ".py":
                    modules = imported_modules(data)
                    if modules is not None and source.stem not in modules:
                        continue
                elif source.stem.encode() not in data:
                    continue
            del helpers[path]
            if consumers is not None:
                consumers.add(path.relative_to(root).as_posix())
            if path.parent == tools and (path.match("test_*.py") or path.match("test-*.sh")):
                yield "tools/" + path.name
            if path not in (root / "templates/review/lib/selftest.sh", tools / "merge.sh"):
                # Merge and self-test drivers run separately at their own steps.
                pending.append(path)


def linked_tests(root):
    """Linked tests can read arbitrary checkout inputs through their targets."""
    tools = root / "tools"
    require(not tools.is_symlink(), "Cannot check a linked tools directory")
    for pattern in ("test_*.py", "test-*.sh"):
        for path in tools.glob(pattern):
            if not path.is_symlink():
                continue
            name = path.relative_to(root).as_posix()
            require(re.fullmatch(r"tools/(test_[a-zA-Z0-9_]+[.]py|test-[a-zA-Z0-9_-]+[.]sh)", name)
                    and path.resolve().is_relative_to(root.resolve()) and path.is_file(),
                    f"Cannot verify linked test in this checkout: {name}")
            yield name


def check_modules(root, paths):
    before = checkout_stamp(root)
    modules = sorted(Path(p).stem for p in paths if p.endswith(".py"))
    if modules:
        subprocess.run([sys.executable, "-B", "-m", "unittest", *modules],
                       cwd=root / "tools", check=True)
    for path in sorted(p for p in paths if p.endswith(".sh")):
        subprocess.run(["bash", path], cwd=root, check=True, timeout=180)
    require(before == checkout_stamp(root), "Unit tests changed their checkout")


def chain_pass(folder, base, head, report, member, runtime):
    chain = json.loads(os.environ.get("STACK_CHAIN") or "null")
    if not chain or not chain.get("integration"):
        return False
    number, issue, target, repo = member
    steps = chain["steps"]
    require(steps[0] == [number, head] and chain["issues"][0] == issue
            and len(steps) == len(chain["issues"]) and os.getenv("STACK_BASE") == base
            and os.getenv("STACK_HEAD") == head and os.getenv("STACK_BRANCH") == target
            and os.getenv("STACK_UPPER") == ",".join(h for _, h in steps[1:]),
            "Unexpected stack member")
    origin = [chain["origin"], tree(chain["origin"]), repo, chain["tracker"], target, chain["id"]]
    remaining = [[n, task, tree(h)] for (n, h), task in zip(steps, chain["issues"])]
    return covered_step(folder, chain["integration"], origin, tree(base), remaining, report, runtime)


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


def gate(head, result, expected=None, *member, pull_number=None, batch=None):
    """Reuse only a complete base-owned full gate for these two trees and this result."""
    base, head = rev("HEAD"), rev(head + "^{commit}")
    require(expected is None or base == expected, "The checked base changed")
    result = Path(result).absolute()
    report = result.read_bytes()
    require(report.strip(), "Expected a nonempty result")
    environment = integration_runtime()
    inputs = [environment[0], tree(base), tree(head), hashlib.sha256(report).hexdigest(), *environment[1:]]
    digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-gates"
    if batch is not None:
        require(re.fullmatch(r"[a-f0-9]{64}", batch), "Invalid integration batch")
        # No standalone verdict, partial run or input receipt can come
        # from a combined comparison, even for the final member itself.
        folder = folder / "batches" / batch
    folder.mkdir(parents=True, exist_ok=True)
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
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as contexts:
            checker = ROOT
            if batch is not None:
                checker = contexts.enter_context(checkout(Path(tmp), "base", base))
                checker_stamp = checkout_stamp(checker)
            change = Path(tmp) / "change"
            change.mkdir()
            unpack(head, change)
            import runpy
            rules = checker / "tools/integration_gate.py" if batch else Path(__file__).with_name("integration_gate.py")
            has_link = runpy.run_path(str(rules))["has_link"]
            linked = has_link(checker) or has_link(change)
            if not linked and member and chain_pass(folder, base, head, report, member, environment):
                print(f"{head}: covered by the checked stack")
                return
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
                                "--fault-cache", cache, "--retry-history", history], cwd=checker, check=True)
            finally:
                try:
                    clean_base()
                    if batch is not None:
                        require(checkout_stamp(checker) == checker_stamp, "The committed checker changed")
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


def check_review_history(number, *, expect_reviews):
    """A later comment can hide a request in GitHub's latest review summary."""
    pages = json.loads(output("gh", "api", f"repos/{{owner}}/{{repo}}/pulls/{number}/reviews",
                              "--paginate", "--slurp"))
    error = f"PR {number}: cannot confirm review history"
    require(isinstance(pages, list) and pages and all(isinstance(p, list) for p in pages)
            and (any(pages) or not expect_reviews), error)
    decisions = {}
    for page in pages:
        for review in page:
            require(isinstance(review, dict), error)
            state = review.get("state")
            if state == "COMMENTED":
                continue
            user = review.get("user")
            require(isinstance(user, dict) and user.get("login") and
                    state in ("APPROVED", "DISMISSED", "CHANGES_REQUESTED"), error)
            decisions[user["login"]] = state
    require("CHANGES_REQUESTED" not in decisions.values(), f"PR {number}: changes requested")


def check_reviews(number, info):
    """Branch rules and reviewers can both stop a member, even on a green tip."""
    decision = info.get("reviewDecision")
    reviews = info.get("latestReviews")
    require(isinstance(reviews, list) and all(isinstance(item, dict) for item in reviews),
            f"PR {number}: cannot read reviews")
    states = [item.get("state") for item in reviews]
    require("CHANGES_REQUESTED" not in states and decision != "CHANGES_REQUESTED",
            f"PR {number}: changes requested")
    require(decision != "REVIEW_REQUIRED", f"PR {number}: approval required")
    require(decision in ("", "APPROVED") and all(
        state in ("APPROVED", "COMMENTED", "DISMISSED") for state in states),
        f"PR {number}: cannot confirm review status")
    check_review_history(number, expect_reviews=bool(reviews))


def pull(number, head, branch, previous=None, expected_checks=False):
    fields = "headRefName,headRefOid,baseRefName,isCrossRepository,isDraft,state"
    fields += ",statusCheckRollup,reviewDecision,latestReviews"
    for attempt in range(61):
        info = json.loads(output("gh", "pr", "view", number, "--json", fields))
        if previous and info["headRefOid"] == previous:
            time.sleep(2)
            continue
        require(info["headRefOid"] == head, f"PR {number} moved")
        check_reviews(number, info)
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


def matches_parent(repo, pr, branch, revision, previous=None):
    """Only an upper member may report an old commit on its parent's branch."""
    if pr["base"]["ref"] != branch:
        return False
    old = pr["base"]["sha"]
    if old == revision:
        return True
    child = pr["head"]
    if (previous is None or child["ref"] == branch
            or not all(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha)
                       for sha in (previous, old, revision, child["sha"]))):
        return False
    # The stack endpoint can omit repository identities. Bind the
    # individual open PR to the two refs before consulting branch tips.
    current = json.loads(output("gh", "api", f"repos/{repo}/pulls/{pr['number']}"))
    if (current["number"] != pr["number"] or current["state"] != "open"
            or current["base"]["ref"] != branch or current["base"]["sha"] not in (old, revision)
            or (current["head"]["repo"] or {}).get("full_name") != repo
            or current["head"]["ref"] != child["ref"] or current["head"]["sha"] != child["sha"]):
        return False
    # The stale commit must belong to this step, not the shared history.
    # Require both exact refs from one live snapshot. No cached evidence
    # can authorize a different parent or a child rewritten after review.
    refs = {"refs/heads/" + branch: revision, "refs/heads/" + child["ref"]: child["sha"]}
    url = output("gh", "repo", "view", repo, "--json", "url", "-q", ".url")
    lines = output("git", "ls-remote", "--refs", "--exit-code", url, *refs).splitlines()
    return (len(lines) == 2 and set(lines) == {sha + "\t" + ref for ref, sha in refs.items()}
            and output("git", "merge-base", old, revision) == old
            and output("git", "merge-base", old, previous) != old
            and output("git", "merge-base", revision, child["sha"]) == revision)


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
    previous = None
    for pr, expected in zip(opened, (lower, upper)):
        require((str(pr["number"]), pr["head"]["ref"], pr["head"]["sha"]) == expected
                and matches_parent(repo, pr, branch, base, previous),
                "Reviewed PRs no longer match the bottom of the stack")
        previous = base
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
        # A missing receipt can force a long check inside merge.sh after the
        # stack was inspected. Refresh readiness before either submission path.
        if os.environ.get("STACK_HEAD"):
            name, _ = pull(number, head, pr["base"]["ref"])
            require(name == pr["head"]["ref"], f"PR {number}: branch changed")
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
                    and all(matches_parent(repo, child, parent["head"]["ref"], parent["head"]["sha"],
                                           base if i == 0 else prefix[i-1]["head"]["sha"])
                            for i, (parent, child) in enumerate(zip(prefix, prefix[1:]))), "The checked chain changed")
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
        previous = None
        for pr, (name, _, head) in zip(pulls, members):
            require(not pr["draft"] and matches_parent(repo, pr, parent, revision, previous)
                    and (pr["head"]["ref"], pr["head"]["sha"]) == (name, head),
                    "Checked stack changed before linking")
            previous, parent, revision = revision, name, head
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


def next_pair(url, branch, q, b, j, g, second, merged, checks, saved, chain):
    # Even on recovery the second member needs its own independent proof.
    # A squash preserves the original parent tree used by the comparison.
    receipt(saved.parent.parent, merged, b)
    path = saved.with_suffix(".joined")
    if chain:
        require(tip(url, branch) == merged, "Base changed after the first squash")
        if path.is_file():
            parent, joined = json.loads(path.read_text())
            require(parent == merged and tree(joined) == tree(b)
                    and output("git", "show", "-s", "--format=%P", joined) == b + " " + merged,
                    "Unexpected prepared join")
        else:
            joined = output("git", "commit-tree", tree(b), "-p", b, "-p", merged, "-m", "Integrate " + branch)
        remote = tip(url, second)
        require(remote in (b, joined), "Second branch moved")
    else:
        joined = retargeted(url, q, branch, second, b, merged, checks)
        require(joined, "Wait for GitHub to finish updating the remaining stack")
    with tempfile.NamedTemporaryFile("w", dir=saved.parent, delete=False) as tmp:
        json.dump([merged, joined], tmp)
    os.replace(tmp.name, path)
    if chain:
        if remote == b:
            require(pull(q, b, branch, expected_checks=checks)[0] == second, "Second branch changed")
            subprocess.run(["git", "push", url, joined + ":refs/heads/" + second], cwd=ROOT, check=True)
        require(pull(q, joined, branch, b, checks)[0] == second, "Second branch changed")
        chain = dict(chain, steps=[[q, joined]], issues=[j])
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
        land(root, merged, joined, branch, second, (q, j, Path(g).resolve()), chain=chain)


def remember_checks(saved, base, second, checks, tracker, chain=None):
    """Preserve the strongest check requirement seen for these immutable inputs."""
    if saved.is_file():
        parent, name, previous, issues, *proof = json.loads(saved.read_text())
        require(bool(proof) == bool(chain), "Pair membership changed")
        require((parent, name, issues) == (base, second, tracker), "Stack inputs changed")
        require(not previous or checks, "Previously observed checks are missing")
        if previous == checks and not chain:
            return
    with tempfile.NamedTemporaryFile("w", dir=saved.parent, delete=False) as tmp:
        json.dump([base, second, checks, tracker] + ([chain] if chain else []), tmp)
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
    prior = None
    for pr, (number, old, _, _), seen in zip(opened, steps, previous):
        name, head = pr["head"]["ref"], pr["head"]["sha"]
        require(str(pr["number"]) == number and matches_parent(repo, pr, branch, base, prior),
                "Stack order or parent changed")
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
        prior, branch, base = base, name, head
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
        if len(steps) == 2 and not state.exists() and not pending.exists():
            # Keep outstanding submissions and two PRs targeting the same
            # base on their original path. Link predecessor branches only
            # after both members and the complete ordered chain pass.
            p, a, i, f, q, b, j, g = args
            legacy = pair_record(folder.parent, url, branch, p, a, i, f, q, b, j, g)
            if legacy.exists():
                return ordinary_pair(base, args)
            if native_stack(repo, p) is None:
                target = output("gh", "pr", "view", q, "--json", "baseRefName", "-q", ".baseRefName")
                if target == branch:
                    return ordinary_pair(base, args)
        tracker = output("git", "config", "--get", "standards.issues")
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
            # A rejected attempt may have left materialized reports. Retire
            # those copies while the previous complete payload is recoverable.
            if pending.exists():
                for path in snapshots:
                    path.unlink(missing_ok=True)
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
            batches = integration_ranges(base, heads, snapshots)
            shared = any(len(batch) > 1 for batch in batches)
            environment = integration_runtime() if shared else None
            for batch in batches:
                index = batch[-1]
                identity = batch_identity([(steps[i][0], heads[i]) for i in batch],
                                          [snapshots[i].read_bytes() for i in batch]) if len(batch) > 1 else None
                with integration_report([snapshots[i] for i in batch]) as report:
                    if not batch.start:
                        gate(heads[index], report, base, pull_number=steps[index][0], batch=identity)
                    else:
                        with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "parent", heads[batch.start-1]) as root:
                            subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate",
                                            heads[index], report], cwd=root, check=True,
                                            env=dict(os.environ, STACK_RETRY_PR=steps[index][0], STACK_GATE_BATCH=identity or ""))
                if shared:
                    require(environment == integration_runtime(), "Integration environment changed")
            check_reports()
            if record["stack"] is None:
                require(tip(url, branch) == base, "Update the base")
                record["stack"] = link([row[0] for row in steps],
                                       checked=(repo, branch, base, record["members"]))
                require(record["stack"] is not None and
                        record["members"] == native_members(repo, url, record["stack"], branch,
                                                            base, steps, record["members"]),
                        "Cannot confirm the checked chain after linking")
            if shared:
                check_reports()
                origin = [base, tree(base), repo, tracker, branch, record["stack"]]
                members = [[n, task, tree(h)] for n, h, task, _ in steps]
                scope = integration_scope(origin, members, [p.read_bytes() for p in snapshots], environment, batches)
                publish_scope(common / "stack-gates", scope)
                record["integration"] = scope_key(scope)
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
                              integration=record.get("integration"), issues=[s[2] for s in steps[i:]],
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
    if mode == "--gate" and len(args) in (2, 3, 7):
        return gate(*args, pull_number=os.getenv("STACK_RETRY_PR"), batch=os.getenv("STACK_GATE_BATCH") or None)
    if mode == "--check-merge" and len(args) == 2:
        return gate(*args, pull_number=os.getenv("STACK_RETRY_PR"))
    if mode == "--check-stack" and args:
        verify(base, [rev(arg + "^{commit}") for arg in args], False)
        return
    if mode == "--stack" and len(args) >= 8 and len(args) % 4 == 0:
        with landing(ROOT / output("git", "rev-parse", "--git-common-dir")):
            return long_stack(base, args)
    raise SystemExit(
            "usage: merge.sh --check-stack rev [rev ...] | --stack PR SHA ISSUE RESULT PR SHA ISSUE RESULT [...] (longer chains link checked predecessor branches into a GitHub Stack)")


def ordinary_pair(base, args):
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


def pair_record(folder, url, branch, p, a, i, f, q, b, j, g):
    inputs = [url, branch, p, a, i, Path(f).read_text(), q, b, j, Path(g).read_text()]
    return folder / hashlib.sha256(json.dumps(inputs).encode()).hexdigest()


def ordered(base, p, a, i, f, q, b, j, g):
    branch = output("git", "symbolic-ref", "--short", "HEAD")
    url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
    require(not output("git", "status", "--porcelain"), "Update the base")
    current = tip(url, branch)
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-continuations"
    folder.mkdir(exist_ok=True)
    saved = pair_record(folder, url, branch, p, a, i, f, q, b, j, g)
    # The caller may have fast-forwarded HEAD while the remote job completed.
    checks = False
    if saved.is_file():
        with saved.with_suffix(".lock").open("a") as record:
            fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
            original, second, checks, tracker, *proof = json.loads(saved.read_text())
            chain = proof[0] if proof else None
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
                receipt(folder.parent, merged, b)
                close_late(merged, tracker, i, f)
                next_pair(url, branch, q, b, j, g, second, merged, checks, saved, chain)
                return
    require(current == base, "Update the base")
    first, _ = pull(p, a, branch)
    target = output("gh", "pr", "view", q, "--json", "baseRefName", "-q", ".baseRefName")
    require(target in (branch, first), "Unexpected parent branch")
    second, checks = pull(q, b, target, expected_checks=checks)
    require(first != second, "Expected distinct branches")
    verify(base, [a, b], True)
    # A cumulative pair can target the same branch without belonging to
    # a GitHub stack. Share only its check, keeping the publication path.
    shared = target == branch and integration_ranges(base, [a, b], [Path(f), Path(g)]) == [range(2)]
    if shared:
        environment = integration_runtime()
        reports = [Path(f).read_bytes(), Path(g).read_bytes()]
        with integration_report([f, g]) as report:
            gate(b, report, base, pull_number=q, batch=batch_identity([(p, a), (q, b)], reports))
        require(environment == integration_runtime() and
                reports == [Path(f).read_bytes(), Path(g).read_bytes()], "Pair inputs changed")
    else:
        gate(a, f, base, pull_number=p)
        with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "first", a) as root:
            subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate", b, Path(g).resolve()],
                           cwd=root, check=True, env=dict(os.environ, STACK_RETRY_PR=q))
    name, seen = pull(q, b, target, expected_checks=checks)
    require(pull(p, a, branch)[0] == first and name == second, "Branches changed")
    checks = checks or seen
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    native = native_pair(repo, branch, base, (p, first, a), (q, second, b))
    chain = None
    if shared:
        require(native is None, "A shared pair acquired a different stack")
        tracker = output("git", "config", "--get", "standards.issues")
        scope = integration_scope([base, tree(base), repo, tracker, branch, None],
                                  [[p, i, tree(a)], [q, j, tree(b)]], reports, environment, [range(2)])
        publish_scope(folder.parent / "stack-gates", scope)
        chain = dict(id=None, tracker=tracker, origin=base, integration=scope_key(scope),
                     steps=[[p, a], [q, b]], issues=[i, j])
    elif native is None and target == branch:
        # Keep recovery independent of whether the two gates could be combined.
        tracker = output("git", "config", "--get", "standards.issues")
        chain = dict(id=None, tracker=tracker, origin=base,
                     steps=[[p, a], [q, b]], issues=[i, j])
    if native is not None or chain:
        tracker = output("git", "config", "--get", "standards.issues")
        with saved.with_suffix(".lock").open("a") as record:
            fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
            remember_checks(saved, base, second, checks, tracker, chain)
            land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()), b, chain)
            merged = confirmed_squash(url, branch, p, base, a, tip(url, branch))
            next_pair(url, branch, q, b, j, g, second, merged, checks, saved, chain)
        return
    land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()), b, chain)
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
