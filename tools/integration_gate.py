"""Coordinate the comparison from the base checkout. Scenario workers never load this module."""
from pathlib import Path
from types import SimpleNamespace
import ast
import hashlib
import json
import os
import re
import sys
import subprocess
import tempfile


def label_change(before, after, name):
    """Only the displayed label may differ. Never excuse changed control flow."""
    found = False
    for section, rows in before.items():
        if isinstance(section, str) or not any(label == name for label, _ in rows):
            continue
        revised = after.get(section, [])
        if len(revised) != len(rows):
            return False
        for (old, call), (new, replacement) in zip(rows, revised):
            if (old, call) == (new, replacement):
                continue
            if old != name or not new or new in before or not new.replace(" ", "").isalnum():
                return False
            if len(call) < 2 or call[1] != f'"{old}"' or call[0] not in {"check", "holds", "says", "never_says"}:
                return False
            expected = [call[0], f'"{new}"', *call[2:]]
            # The inventory keeps both shell spelling and parsed arguments.
            # Only replace the display label in each representation.
            if "argv:" in call:
                label = call.index("argv:") + 2
                if label >= len(call) or call[label] != old:
                    return False
                expected[label] = new
            if replacement != tuple(expected):
                return False
            found = True
    return found


ASSIGNMENT = re.compile(r'([a-z][a-z0-9_]*)=([a-zA-Z0-9_.-]+)')
VALUE_CHECK = re.compile(r'holds "([^"$`\\]+)" test "\$([a-z][a-z0-9_]*)" = ([a-zA-Z0-9_.-]+)')


def added_assertions(left, right):
    """Inserted setup must not be able to change any existing observation."""
    # Matching traces cannot prove which operands ran inside a command.
    # Only literal variable comparisons are independent of new directories,
    # command status and line numbers. Unknown programs require review.
    for raw in left:
        line = raw.strip(" \t")
        if line and not ASSIGNMENT.fullmatch(line) and not VALUE_CHECK.fullmatch(line):
            return []
    pending = iter(left)
    expected = next(pending, None)
    names = []
    for line in right:
        if line == expected:
            expected = next(pending, None)
            continue
        if re.fullmatch(r' *mkdir -p [a-zA-Z0-9_-]+', line):
            continue
        match = re.fullmatch(r' *holds "([^"$`\\]+)" test (-[defsr] )?"?([a-zA-Z0-9_./$-]+)"?( = [a-zA-Z0-9_.-]+)?', line)
        if not match or line.count('"') not in (2, 4):
            return []
        names.append(match[1])
    return names if expected is None else []


def expectation(line):
    """Only literal expectations may vary. Preserve the observed exit code and log."""
    quoted = r'"([^"$`\\]+)"'
    match = re.fullmatch(r' *(check|says|never_says) +' + quoted +
                         r' +(?:(\d+) +)?' + quoted + r'( +.*)?', line)
    if not match:
        return None
    helper, name, status, message, source = match.groups()
    if (helper == "check") != bool(status) or not message.strip():
        return None
    if status and (int(status) > 255 or not source or not source.strip().startswith(("$? ", '"$?" '))):
        return None
    return helper, name, source, message


def revised_groups(old, new):
    """Recognize literal fixture changes without permitting a different command."""
    if old.keys() != new.keys():
        return {}
    result = {}
    for group, body in old.items():
        if body == new[group]:
            continue
        left, right = body.split("\n"), new[group].split("\n")
        if len(left) < len(right):
            names = added_assertions(left, right)
            if not names:
                return {}
            result[group] = names
            continue
        if len(left) != len(right):
            return {}
        names = []
        changed = set()
        revised_setup = False
        outputs = {}
        for one, two in zip(left, right):
            # A later compound test can take a different short-circuit
            # path even if the command and its exit status are identical.
            if revised_setup and one.strip() and not VALUE_CHECK.fullmatch(one.strip()):
                return {}
            # A change in setup can justify only the immediate observations
            # of its output. Any other operation may replace the file.
            if one == two and re.fullmatch(r' *grep -q [a-zA-Z0-9._-]+ "\$WORK/[a-zA-Z0-9._-]+"', one):
                continue
            if one != two:
                before = expectation(one)
                after = expectation(two)
                if before and after and before[:3] == after[:3]:
                    # Only a matching change to the fixture can justify
                    # a new expected output. Absence has no such witness.
                    source = (before[2] or "").split()
                    if before[0] == "check":
                        if not source or source.pop(0) not in ("$?", '"$?"'):
                            return {}
                    if (before[0] == "never_says" or len(source) != 1 or
                            outputs.get(source[0]) != (before[3], after[3])):
                        return {}
                    names.append(before[1])
                    continue
                write = r' *echo "([^"$`\\]+)" >("\$WORK/[a-zA-Z0-9._-]+")'
                fixture, replacement = re.fullmatch(write, one), re.fullmatch(write, two)
                if fixture and replacement and fixture[2] == replacement[2]:
                    outputs = {fixture[2]: (fixture[1], replacement[1])}
                    continue
            # Once the log changes, a later command may skip a check
            # without changing its trace. Only the literal reads above
            # are known to exercise the same operations on both files.
            if outputs and (one.strip() or two.strip()):
                return {}
            first, last = ASSIGNMENT.fullmatch(one.strip()), ASSIGNMENT.fullmatch(two.strip())
            if first and last and first[1] == last[1]:
                if one != two:
                    revised_setup = True
                    changed.add(first[1])
                continue
            first, last = VALUE_CHECK.fullmatch(one.strip()), VALUE_CHECK.fullmatch(two.strip())
            if first and last and first.groups()[:2] == last.groups()[:2]:
                if one != two or first[2] in changed:
                    names.append(first[1])
                    changed.discard(first[2])
            elif one != two:
                return {}
        if changed or not names:
            return {}
        result[group] = names
    return result


def completed_assertions(names, output):
    rows = [re.sub(r" \(exit [0-9]+\)$", "", row) for row in output.splitlines()]
    return all(rows.count("ok    " + name) == names.count(name) for name in set(names))


def record_assertions(program):
    """Observe the original helper arguments, including duplicate labels on different paths."""
    # Compare control flow as well as helper calls. This includes direct
    # shell tests and short-circuit conditions that never print a label.
    # Trace functions and subshells too. The six assertion helpers have
    # their own argument trace. A line number alone cannot distinguish
    # the branches of a one-line conditional.
    source = r"""set -T; trap 'case "${FUNCNAME[0]:-}" in holds|check|says|never_says|record_holds|run_records) ;; *) builtin printf "%s\0%s\0" "$LINENO" "$BASH_COMMAND" >>"$SITE_LOG" || exit 1 ;; esac' DEBUG; """ + program.read_text()
    helper = r'^(holds|check|says|never_says|record_holds|run_records)\(\) \{$'
    def record(match):
        return match[0] + r""" builtin printf '%s\0' "${FUNCNAME[0]}" "${BASH_LINENO[0]}" "$#" "$@" >>"$ASSERTION_LOG" || exit 1"""
    program.write_text(re.sub(helper, record, source, flags=re.M))
    return source.split("\n")


def executed_sites(log, program, original, added):
    entries = log.read_bytes().split(b"\0")
    if len(entries) < 3 or len(entries) % 2 != 1 or entries[-1]:
        raise ValueError("incomplete command trace")
    events = [(int(n), command) for n, command in zip(entries[::2], entries[1::2])]
    if not added:
        active = {n for n, _ in events}
        if len(program) != len(original) or any(
                n not in active for n, (old, new) in enumerate(zip(original, program), 1)
                if old != new):
            raise ValueError("inactive revision")
        return events
    # Align retained commands across insertions before comparing paths.
    mapping = {}
    for n, line in enumerate(program, 1):
        if len(mapping) < len(original) and line == original[len(mapping)]:
            mapping[n] = len(mapping) + 1
    if len(mapping) != len(original):
        raise ValueError("old command lost")
    return [(mapping[n], cmd) for n, cmd in events if n in mapping]


def operations(trace, program, target, added, names):
    # Compare only within this ephemeral pair. Never store arguments in a receipt.
    fields = iter(trace.read_bytes().replace(os.fsencode(target), b"<worker>").split(b"\0"))
    calls, exercised = [], []
    while helper := next(fields):
        number, count = int(next(fields)), int(next(fields))
        args = [next(fields) for _ in range(count)]
        line = program[number - 1].strip()
        if helper in {b"check", b"says", b"never_says"} and args and args[0].decode() in names:
            spec = expectation(line)
            if not spec or spec[:2] != (helper.decode(), args[0].decode()):
                raise ValueError("unverified assertion source")
            exercised.append(spec[1])
            if helper == b"check":
                if len(args) != 5 or args[1] != args[3]:
                    raise ValueError("exit status not observed")
                args = [args[0], args[-1]]
            else:
                args = args[:1] + args[2:]
            line = spec[:3]
        elif helper == b"holds" and args and args[0].decode() in names:
            exercised.append(args[0].decode())
            if added:
                continue
            if (len(args) != 5 or args[1] != b"test" or args[3] != b"=" or args[2] != args[4]
                    or not line.startswith('holds "' + args[0].decode() + '" test "$')):
                raise ValueError("unverified fixture revision")
            # Only the verified literal and its matching expectation may change.
            args[2] = args[4] = b"<fixture>"
            line = line.rsplit(" = ", 1)[0]
        # A revised expectation is interchangeable only at the same
        # invocation site. Insertions shift line numbers but may never
        # revise an existing expectation.
        site = None if added else number
        calls.append((helper, site, line, args))
    if sorted(exercised) != sorted(names):
        raise ValueError("missing or duplicate assertion")
    return calls


def verify_runner(base, candidate):
    """Compare both launchers on the same candidate shell source."""
    path = Path("templates/review/lib/selftest_groups.py")
    old, new = Path(base) / path, Path(candidate) / path
    if not old.exists() and not new.exists():
        return
    if not old.is_file() or not new.is_file() or new.is_symlink():
        raise ValueError("unverified group launcher")
    if old.read_bytes() == new.read_bytes():
        return
    # Keep module globals and imports separate. Include the bodies and
    # common setup so preserving just the group names is insufficient.
    probe = """
import hashlib, json, runpy, sys
from pathlib import Path
runner = runpy.run_path(sys.argv[1])
runner["pieces"].__globals__["ROOT"] = Path(sys.argv[2])
prefix, parts = runner["pieces"]()
jobs = runner["sections"](parts)
if not jobs:
    raise ValueError("empty group inventory")
import os, tempfile
from unittest.mock import patch
programs = {}
scope = runner["main"].__globals__
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    for name, body in jobs.items():
        program = root / "run-group"
        program.unlink(missing_ok=True)
        runner["write_program"](root, parts, body)
        programs[name] = hashlib.sha256(program.read_bytes()).hexdigest()
    from contextlib import nullcontext, redirect_stdout
    import io
    # Exercise the actual preparation, receipts and dispatch with tiny
    # shell bodies in a disposable library. No real project is loaded.
    (root / scope["LIB"]).mkdir(parents=True)
    scope.update(ROOT=root, inputs=lambda suite: ([], ["selftest.sh"]))
    wait = scope["STOP"].wait
    scope["STOP"].wait = lambda seconds: wait(min(seconds, 0.005))
    scope["selftest_context"].contexts = lambda: ("", "")
    scope["context"] = lambda: ""
    def exercise(folder, publish, failure):
        target = folder / ("a" * 64)
        target.unlink(missing_ok=True)
        os.environ["SELFTEST_PASS"] = str(target) if publish else ""
        result = runner["main"]()
        if bool(result) != bool(failure):
            sys.exit(0)
        if publish and not failure:
            expected = hashlib.sha256((target.name + ":").encode()).hexdigest().encode()
            if not target.is_file() or target.is_symlink() or target.read_bytes() != expected + bytes([10]):
                sys.exit(0)
        elif os.path.lexists(target):
            sys.exit(0)
    workers = dict(capacity=lambda: 4, worker=lambda stop: nullcontext(True))
    with patch.object(runpy, "run_path", return_value=workers), redirect_stdout(io.StringIO()):
        import shutil
        names = tuple(jobs)
        # Complementary partial runs must cover every job, regardless of scheduling order.
        # Also invalidate a previously passing command alongside other missing results.
        even, odd = set(names[::2]), set(names[1::2])
        trials = [("0", None, None), ("1", None, None), ("1", None, {names[0]}),
                  ("1", None, even), ("1", None, odd),
                  ("1", names[-1], even - {names[-1]}),
                  ("1", names[0], odd), ("1", names[0], None)]
        # Every command must also propagate its own failure through the
        # actual worker and publication path when all siblings have passed.
        trials.extend(("1", name, set()) for name in names)
        for mode, failing, missing in trials:
            parent = Path(tempfile.mkdtemp(dir=folder))
            required = set(names) if missing is None else set(missing)
            if missing is not None:
                shutil.copytree(success, parent / "groups")
                for record in (parent / "groups").iterdir():
                    if record.name.rpartition("-")[0] in missing and not record.suffix:
                        record.unlink()
            if failing:
                required.add(failing)
            sys.argv = ["probe", str(parent)]
            os.environ.update(SELFTEST_COPY=folder, SELFTEST_STACK=mode)
            lines = ["# suite: fixtures", ":"]
            for suite in scope["GROUPS"]:
                lines.append("# suite: " + suite)
                for name in jobs:
                    if name.split("-")[0] != suite:
                        continue
                    if "-" in name:
                        lines.append("# part: " + name.split("-", 1)[1])
                    lines.append('echo ran > "$WORK/ran"')
                    if name == failing:
                        lines.append('echo passed > "$WORK/finished"; exit 7')
            lines.extend(["# suite: finish", ":", ""])
            (root / scope["SCRIPT"]).write_text(chr(10).join(lines))
            exercise(parent, missing is not None, failing)
            ran = {name for name in jobs if (parent / (name+"-work") / "ran").is_file()}
            if missing is None and not failing:
                success = parent / "groups"
            if ran != required:
                sys.exit(0)
        # Cover every remaining count independently of shell execution.
        # Keep the actual scheduler and worker queue; only replace the body
        # and the expensive input scan. Every missing command must run once.
        os.environ["SELFTEST_STACK"] = "1"
        parent = Path(tempfile.mkdtemp(dir=folder))
        sys.argv = ["probe", str(parent)]
        cache = parent / "groups"
        cache.mkdir()
        keys = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
        def attempt(name, *args):
            calls.append(name)
            return name != failure
        scope.update(inventory=lambda env: keys, attempt=attempt)
        # Check the pool verdict separately. The final coverage check
        # can mask a worker reporting success after a failed attempt.
        import inspect
        pool = runner["run_groups"]
        extra = {"acquire": workers["worker"]} if "acquire" in inspect.signature(pool).parameters else {}
        calls, failure = [], names[0]
        if pool(names[:1], 1, parent, cache, "", **extra) or calls != [failure]:
            sys.exit(0)
        for count in range(len(names), -1, -1):
            required = names[:count]
            for failure in ([None, required[-1]] if count else [None]):
                for publish in (False, True):
                    calls = []
                    exercise(parent, publish, failure)
                    if sorted(calls) != sorted(required):
                        sys.exit(0)
            if count:
                name = required[-1]
                (cache / (name + "-" + keys[name])).write_text(keys[name])
print(hashlib.sha256(json.dumps([prefix, parts, jobs, programs], sort_keys=True).encode()).hexdigest())
"""
    def inventory(runner):
        return subprocess.check_output(
            [sys.executable, "-IB", "-c", probe, str(runner.resolve()), str(Path(candidate).resolve())],
            cwd=runner.parent, timeout=30, text=True).strip()

    expected = inventory(old)
    if not re.fullmatch("[0-9a-f]{64}", expected) or inventory(new) != expected:
        raise ValueError("group launcher changed the declared self-test program")


def verified_revision(here, change, load, workers):
    """Use the original group launcher on both checkouts. Never publish a suite pass."""
    runner = Path(here, "templates/review/lib/selftest_groups.py")
    if runner.is_symlink() or not runner.is_file():
        return False
    path = sys.path[:]
    try:
        groups = load(runner, "original_groups")
    finally:
        sys.path[:] = path
    try:
        prefix, old = groups.pieces()
        groups.ROOT = Path(change).resolve()
        launcher, new = groups.pieces()
    except ValueError:
        # A partial or malformed suite cannot prove a revision.
        return False
    if prefix != launcher or any(old[key] != new[key] for key in ("fixtures", "finish")):
        return False
    # A DEBUG event describes a compound command, not the operands
    # actually reached. Only the standard failure counter is independent
    # of the revised inputs. Never excuse a line-sensitive revision.
    counter = '[ "$FAILURES" -eq 0 ] || { echo "$FAILURES case(s) failed"; exit 1; }'
    if old["finish"].strip() != counter:
        return False
    if any("LINENO" in section for parts in (old, new) for section in parts.values()):
        return False
    previous, current = groups.sections(old), groups.sections(new)
    revised = revised_groups(previous, current)
    if not revised:
        return False
    observed = {}
    originals = {}
    failures = []
    for root in (here, change):
        groups.ROOT = Path(root).resolve()
        for group, names in revised.items():
            version = "original" if root == here else "candidate"
            try:
                with tempfile.TemporaryDirectory() as folder, workers()["worker"]() as acquired:
                    if not acquired:
                        return False
                    target = Path(folder).resolve()
                    worker, work = target / "copy", target / "work"
                    groups.prepare(group, worker)
                    work.mkdir()
                    home = target / "home"
                    (home / ".claude").mkdir(parents=True)
                    env = dict(groups.selftest_context.worker_environment(), TMPDIR=str(target),
                               HOME=str(home), CLAUDE_CONFIG_DIR=str(home / ".claude"), GIT_CONFIG_NOSYSTEM="1")
                    program = record_assertions(worker / "run-group")
                    sites = target / "sites"
                    sites.touch(mode=0o600)
                    env["SITE_LOG"] = str(sites)
                    originals.setdefault(group, program)
                    trace = target / "assertions"
                    trace.touch(mode=0o600)
                    env["ASSERTION_LOG"] = str(trace)
                    run = subprocess.run(["bash", worker / "run-group", work], cwd=work, env=env,
                                         stdout=subprocess.PIPE, text=True, timeout=600, umask=0o022)
                    # Changing one fixture can disable other checks behind a
                    # conditional. Preserve their order and multiplicity as well.
                    rows = [row for row in run.stdout.splitlines() if row.startswith("ok    ")]
                    added = len(previous[group].split("\n")) < len(current[group].split("\n"))
                    expected = [] if added and root == here else names
                    if (run.returncode or not (work / "finished").is_file()
                            or (work / "finished").read_bytes() != b"passed\n"
                            or not completed_assertions(expected, run.stdout)):
                        failures.append(f"{version} {group}: group failed or assertions missing")
                        continue
                    try:
                        path = executed_sites(sites, program, originals[group], added)
                        calls = operations(trace, program, target, added, expected)
                    except (ValueError, StopIteration, IndexError):
                        failures.append(f"{version} {group}: cannot verify assertion arguments")
                        continue
                    rows = [row for row in rows if row not in {"ok    " + name for name in expected}
                            and not any(row.startswith("ok    " + name + " (exit ") for name in expected)]
                    before_rows, before_calls, before_path = observed.setdefault(group, (rows, calls, path))
                    # revised_groups accepted only single literal edits.
                    # Every unchanged line must execute the same commands.
                    changed_path = len(path) != len(before_path) or any(
                        n != old or (cmd != prior and (added or program[n-1] == originals[group][n-1]))
                        for (n, cmd), (old, prior) in zip(path, before_path))
                    if changed_path or rows != before_rows or calls != before_calls:
                        failures.append(f"{version} {group}: executed checks differ")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                failures.append(f"{version} {group}: {type(error).__name__}")
    for failure in failures:
        print(failure, file=sys.stderr)
    return not failures


def has_link(root):
    """External targets can change while the Git tree remains identical."""
    def failed(error):
        raise error
    root = Path(root)
    for folder, dirs, names in os.walk(root, onerror=failed):
        dirs[:] = [name for name in dirs if name not in {".git", "__pycache__"}]
        for name in dirs + names:
            path = Path(folder, name)
            if path.is_symlink():
                # Standard Claude skill links point at the same tracked skill.
                if (path.parent == root / ".claude/skills" and
                        os.readlink(path) == "../../.agents/skills/" + name):
                    continue
                return True
    return False


def imported_names(source, *, audited=False):
    """Include aliases, relative imports and literal dynamic imports."""
    names = set()
    # A loader may be aliased, passed to a callback or given a name
    # computed at run time. A literal inventory cannot bound its reads.
    loaders = {"import_module", "__import__", "run_module"}
    tree = ast.parse(source)
    if not audited:
        # A script can read test modules as files instead of importing
        # them. Only a literal filename bounds an unaudited loader.
        fixed = {call.func for call in ast.walk(tree) if isinstance(call, ast.Call)
                 and call.args and isinstance(call.args[0], ast.Constant)
                 and isinstance(call.args[0].value, str)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.alias) and node.name == "run_path" or
                    node not in fixed and (isinstance(node, ast.Name) and node.id == "run_path" or
                                           isinstance(node, ast.Attribute) and node.attr == "run_path")):
                return None
    for node in ast.walk(tree):
        if ((isinstance(node, ast.Name) and node.id in loaders)
                or (isinstance(node, ast.Attribute) and node.attr in loaders)
                or (isinstance(node, ast.alias) and node.name in loaders)):
            return None
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(node.module.split("."))
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                names.update(alias.name.split("."))
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.update(Path(node.value).name.split("."))
    return names


def command_inputs(root, *, dependencies=None):
    """Trace commands from the integration driver and the installed project.

    This is a conservative inventory for the reader audit, not permission to
    skip a test. Indirect reads are guarded by the audited driver fingerprint.
    """
    import re
    sources = {}
    for folder in ("tools", "templates/review/lib"):
        for path in (root / folder).iterdir():
            if path.suffix in (".py", ".sh"):
                sources[path.relative_to(root).as_posix()] = path
    tests = {key for key, path in sources.items() if path.name.startswith(("test_", "test-"))}
    names = {path.name: key for key, path in sources.items()}
    if len(names) != len(sources) or any(p.is_symlink() for p in sources.values()):
        return set()
    active = {key for key, path in sources.items() if path.name in {
        "whole-way.py", "integration_gate.py", "faults.py", "check_workers.py",
        "observe_checks.py", "check_reach.py", "stack.py", "selftest_context.py",
        "selftest_groups.py", "preflight.py", "merge.sh", "scripts-key.sh"}}
    # Publication helpers are checked independently by merge.sh at each
    # step. They are not dependencies of the common project scenarios.
    # The driver parses the self-test inventory. Only the separate
    # self-test runner executes the commands appearing inside its cases.
    active.add("templates/review/lib/selftest.sh")
    todo = [key for key in active if key not in {"templates/review/lib/selftest.sh", "tools/merge.sh"}]
    for folder in ("templates/review/project", "templates/agents", ".githooks"):
        todo.extend(p.relative_to(root).as_posix() for p in (root / folder).rglob("*")
                    if p.is_file() and p.suffix != ".md")
    todo.append("update.sh")
    try:
        # The executing checker owns this audit. An incoming PR cannot
        # approve its own new file reads.
        audit = json.loads(Path(__file__).with_name("project-inputs.json").read_text())
        reviewed = audit.get("fixed_paths", {})
    except (OSError, ValueError):
        reviewed = {}
    while todo:
        key = todo.pop()
        data = (root / key).read_bytes()
        source = data.decode()
        audited = reviewed.get(key) == hashlib.sha256(data).hexdigest()
        imports = imported_names(source, audited=audited) if key.endswith(".py") else set()
        for name, child in names.items():
            if child in active:
                continue
            if imports is None or name in source or Path(name).stem in imports or (name.endswith(".py") and
                                  re.search(r"\b(?:from|import)\s+" + re.escape(name[:-3]) + r"\b", source)):
                active.add(child)
                todo.append(child)
    if dependencies is not None:
        dependencies.update(active & tests)
    return set(sources) - active - tests


def project_test_inputs(root):
    root = Path(root)
    if not (root / "update.sh").is_file() or not (root / "templates/review/lib").is_dir():
        return set()
    linked = set()
    command_inputs(root, dependencies=linked)
    return linked


def local_test(path):
    if path.is_symlink() or not path.is_file():
        return False
    if re.fullmatch(r"test-[a-zA-Z0-9_-]+[.]sh", path.name):
        return True
    return (re.fullmatch(r"test_[a-zA-Z0-9_]+[.]py", path.name)
            and not path.stat().st_mode & 0o111)


def scenario_signature(root, commands):
    """Fingerprint the audited readers, including dynamic loaders and the project scripts."""
    digest = hashlib.sha256()
    linked = project_test_inputs(root)
    for folder in ("tools", "templates", ".githooks", "update.sh"):
        top = root / folder
        for path in sorted(top.rglob("*") if top.is_dir() else [top]):
            key = path.relative_to(root)
            if "__pycache__" in key.parts or key.as_posix() in commands:
                continue
            if key.as_posix() == "tools/project-inputs.json":
                continue
            if path.is_symlink():
                return None
            if not path.is_file() or path.suffix == ".md":
                continue
            # Only unreferenced test modules are local. Each
            # revision is scanned for consumers and executed separately.
            # A change in the driver that discovers them still invalidates
            # the audit, as does a symlink or an executable replacement.
            if path.parent == root / "tools" and local_test(path) and key.as_posix() not in linked:
                continue
            digest.update(os.fsencode(key) + b"\0")
            data = path.read_bytes()
            # Match same_checker for subsequent steps. The edited checker
            # itself still runs in isolation with both raw versions.
            if key.as_posix() == "tools/whole-way.py":
                try:
                    data = ast.dump(ast.parse(data)).encode()
                except SyntaxError:
                    return None
            digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def audited_commands(root):
    """An old audit cannot authorize a different workflow, even for an indirect read."""
    try:
        manifest = root / "tools/project-inputs.json"
        if not manifest.is_file() or manifest.is_symlink():
            return None
        spec = json.loads(manifest.read_text())
        commands = (set(spec["standalone"]) if "standalone" in spec else command_inputs(root))
        signature = scenario_signature(root, commands)
        if signature and signature == spec["readers"]:
            return commands
        print("Integration readers changed. Recheck command dependencies before sharing.", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def standalone_commands(root):
    return audited_commands(root) or set()


def same_project_readers(base, candidate, snapshot_key):
    """Share only audited commands and independent additions. Shell and text probes
    compare their own inputs independently of this decision."""
    base, candidate = Path(base), Path(candidate)
    commands = standalone_commands(base)
    if not commands:
        return False
    # The audited project runner never discovers unit modules. A newly
    # added test still runs locally. Require every other file (including
    # the checker, scripts and audit itself) to match the base exactly.
    added, existing = set(), set()
    for path in (candidate / "tools").iterdir():
        if not local_test(path):
            continue
        key = path.relative_to(candidate)
        if os.path.lexists(base / key):
            if local_test(base / key):
                existing.add(key)
        else:
            added.add(key)
    inventory = standalone_commands(candidate)
    if inventory != commands:
        from stack import standalone_addition
        additions = inventory - commands
        if not standalone_addition(additions, base, candidate, standalone_commands):
            return False
        added.update(map(Path, additions))
    if added or existing:
        # Top-level README is not installed. Keep its file type, mode,
        # presence and all other data in the comparison.
        notes = {Path("README.md")} if all((r / "README.md").is_file() and
                not (r / "README.md").is_symlink() for r in (base, candidate)) else set()
        notes.update(existing | {Path(name) for name in commands})
        return snapshot_key([base], ignore_content=notes) == snapshot_key(
            [candidate], added=added, ignore_content=notes)
    ignored = {Path(key) for key in commands}
    return snapshot_key([base], ignore_content=ignored) == snapshot_key(
        [candidate], ignore_content=ignored)


def integration_batches(changes, checked_locally=()):
    """Use a shared tip only within a contiguous run of independent changes.

    Each entry holds touched paths and affected behaviours determined by the
    base. Unknown effects and checker changes must stand alone. Keep both
    sides of a collision observable even when a later change restores a file.
    """
    paths, effects = set(), set()
    has_workflow = has_document = has_module = False
    start = 0
    for index, (files, behaviours) in enumerate(changes):
        local = checked_locally[index] if checked_locally else ()
        uncertain = {"unaudited reader", "integration data"}.intersection(behaviours)
        alone = (not files or not behaviours or uncertain or any(p.startswith("tools/") and p not in local
                 and not Path(p).name.startswith(("test_", "test-")) for p in files))
        # Repeated document edits get individual reference probes. Compiling a
        # helper alone cannot rule out a behaviour change hidden by a later edit.
        # A later edit to an installed prompt can hide broken behaviour
        # even if both versions contain valid command references.
        documents = {path for path in local if path.endswith(".md")
                     and not path.startswith(("templates/", ".agents/skills/", ".claude/skills/"))}
        # A workflow can read an ordinary document at runtime. Reference
        # checks alone cannot prove that the earlier checkout worked.
        workflow = any(p not in local and p.startswith("templates/review/lib/") and not p.endswith(".md")
                       for p in files)
        document = any(p.endswith(".md") for p in files)
        module = any(p.startswith(("tools/test_", "tools/test-")) for p in files)
        if (alone or (workflow and has_workflow) or paths.intersection(files) or effects.intersection(behaviours)
                or (workflow and (has_document or has_module))
                or ((document or module) and has_workflow)):
            if start < index:
                yield range(start, index)
            paths.clear()
            effects.clear()
            has_workflow = has_document = has_module = False
            start = index
        if alone:
            yield range(index, index + 1)
            start += 1
        else:
            has_workflow |= workflow
            has_document |= document
            has_module |= module
            paths.update(files.difference(documents))
            effects.update(behaviours.difference(documents))
    if start < len(changes):
        yield range(start, len(changes))


def check_transition(here, change, result, diagnostics, USER_ASKS, asks_of_user, cases_of,
                     lost_cases, says_why, load=None, check_workers=None):
    """Check one member against its immediate parent and its own report."""
    inventory_unknown = False
    try:
        verify_runner(here, change)
        before, after = cases_of(here), cases_of(change)
        silent = sorted({case for case in lost_cases(before, after)
                         if not (says_why(result, case) and label_change(before, after, case))})
        if (silent and load and check_workers and "multiline shell source" not in silent
                and verified_revision(here, change, load, check_workers)):
            silent = []
        if "multiline shell source" in silent:
            inventory_unknown = True
        if silent:
            diagnostics.append("restore missing self-test checks or explain a verified revision "
                               "(<case> — <why>): " + "; ".join(silent))
    except Exception as error:
        # Comparison only authorizes reuse. Its failure must not stop
        # independent checks. Interrupts still propagate to the caller.
        diagnostics.append(f"self-test coverage unverified: {type(error).__name__}: {error}")
        inventory_unknown = True
    asks = asks_of_user(change)
    if asks > USER_ASKS:
        diagnostics.append(f"the scripts turn to the user in {asks} places, and may in {USER_ASKS}: a "
                       "new stop is the loop's own, and says what the loop does next")
    return inventory_unknown


def isolated_runner(root):
    """A local import can change a scenario without changing its source."""
    # The worker is loaded explicitly and compared separately. For any
    # additional local import we cannot certify its transitive inputs.
    folders = (Path(root), Path(root, "tools"))
    local = {item.name if item.is_dir() else item.name.split(".")[0]
             for folder in folders for item in folder.iterdir()}
    for name in ("whole-way.py", "check_workers.py"):
        script = folders[1] / name
        if not script.exists():
            continue
        for node in ast.walk(ast.parse(script.read_bytes())):
            if isinstance(node, ast.ImportFrom):
                if node.level or node.module.split(".")[0] in local:
                    return False
            if isinstance(node, ast.Import) and any(
                    alias.name.split(".")[0] in local for alias in node.names):
                return False
            if isinstance(node, ast.Name) and node.id == "__import__":
                return False
            if isinstance(node, ast.Attribute) and node.attr == "import_module":
                return False
    return True


def control_diagnostics(rejected, confirmed, description):
    if rejected & confirmed:
        yield description + " (confirmed failures): " + ", ".join(sorted(rejected & confirmed))
    if rejected - confirmed:
        yield description + " (unfinished checks): " + ", ".join(sorted(rejected - confirmed))


def run_gate(change, result, progress, fault_cache, full, history, failures, diagnostics, against, errors, *,
        HERE, USER_ASKS, ACTS, NAMES, WAYS, SHELL_PROBES, SOURCE_PROBES, TEXT_PROBES, announce,
        asks_of_user, cases_of, changed_ways, check_workers, failed_controls, fault_key, load,
        lost_cases, only_unit_tests_changed, progress_for, prove, reference_inputs, same, says_why,
        shell_inputs, snapshot_key, trusted_probe_tools, try_all, verified_faults,
):
    here = os.path.dirname(HERE)
    inventory_unknown = check_transition(here, change, result, diagnostics, USER_ASKS,
                                          asks_of_user, cases_of, lost_cases, says_why, load, check_workers)
    if inventory_unknown:
        progress = fault_cache = None
    # Only the explanation above depends on the report. The outer decision
    # still binds its exact bytes. Share work only for identical input trees
    # under the runtime-specific cache owned by the base.
    inputs = None
    linked = True
    try:
        linked = has_link(here) or has_link(change)
        if linked:
            progress = fault_cache = None
            inventory_unknown = True
        if progress and fault_cache:
            inputs = snapshot_key([here, change])
            record = Path(fault_cache) / ("inputs-" + inputs)
            if record.is_file() and record.read_bytes() == inputs.encode():
                announce("These trees passed earlier. Rechecked the report.", flush=True)
                return diagnostics
        # stack.py scopes its scratch folder to the runtime and both Git trees.
        # Reuse the snapshot already computed above. Standalone callers retain
        # their own report-specific namespace.
        if inputs:
            progress = Path(progress) / inputs
            progress.mkdir(parents=True, exist_ok=True)
        else:
            progress = progress_for(progress, (here, change), result)
    except Exception as error:
        diagnostics.append(f"fixture snapshot unavailable: {type(error).__name__}: {error}")
        inventory_unknown = True
        progress = fault_cache = None
    if history is None and fault_cache:
        try:
            history = Path(fault_cache) / "retries" / (inputs or snapshot_key([here, change]))
        except Exception as error:
            announce(f"Retry order unavailable: {type(error).__name__}: {error}", diagnostic=True)
    its_check = os.path.join(change, "tools/whole-way.py")
    announce("── the ways, by the check as it was", flush=True)
    mode = SimpleNamespace(quick=False, full=full, errors=errors)
    failures.extend(try_all(change, None, mode, progress, history))
    failures.extend((name, f"{type(error).__name__}: {error}", []) for name, error in errors.items())
    failed = {name for name, _, _ in failures}
    confirmed = set()
    against += [f"{what}: {why}" for what, why, _ in failures]
    def unchanged(name):
        return (os.path.isfile(os.path.join(here, name))
                and os.path.isfile(os.path.join(change, name)) and same(here, change, name))

    shared = None
    original = Path(HERE, "whole-way.py")
    repeat = None
    share_probes = False
    try:
        helper = "tools/check_workers.py"
        absent = all(not os.path.exists(os.path.join(root, helper)) for root in (here, change))
        runner_same = (unchanged("tools/stand-ins/gh") and (absent or unchanged(helper))
                       and isolated_runner(here) and isolated_runner(change))
        checker_changed = (inventory_unknown or not runner_same
                           or original.stat().st_mode != Path(its_check).stat().st_mode)
        different_source = not checker_changed and original.read_bytes() != Path(its_check).read_bytes()
    except Exception as error:
        diagnostics.append(f"runner comparison unavailable: {error}")
        runner_same = different_source = False
        checker_changed = True
        progress = fault_cache = None
    if different_source:
        try:
            repeat = changed_ways(original, its_check, WAYS, sharing=True)
            share_probes = repeat is not None
            if not share_probes:
                # A changed input reader can invalidate mutation sharing without
                # affecting which ordinary scenarios need another execution.
                repeat = changed_ways(original, its_check, WAYS) or None
        except Exception as error:
            # Planning is optional. Do not lose independent failure reports
            # or grant any cached credit when the planner itself failed.
            diagnostics.append(f"repeat analysis failed: {type(error).__name__}: {error}")
            progress = fault_cache = None
        checker_changed = repeat != []
    revised = set()
    if checker_changed:
        new = load(its_check, "new")
        revised = {name for name, old in getattr(new, "REVISED_WAYS", {}).items()
                   if old not in WAYS}
        gone_callbacks = [name for mine, its in ((WAYS, new.WAYS), (ACTS, new.ACTS), (NAMES, new.NAMES))
                for name in mine if name not in its]
        if gone_callbacks:
            against.append("the check tries less than before: " + ", ".join(gone_callbacks))
        announce("── the ways, by the changed check", flush=True)
        if gone_callbacks or failed - {"files", *WAYS}:
            repeat = None
        if repeat:
            announce(f"Repeat {len(repeat)} of {len(WAYS)+1} ways: {', '.join(repeat)}", flush=True)
        command = [sys.executable, its_check, "--standards", change]
        for name in repeat or ():
            command.extend(["--only", name])
        expected = repeat or ["files", *new.WAYS]
        # A selective pass supplies no new verdict on the omitted controls.
        inherited = failed - set(expected)
        confirmed.update(inherited)
        failed = failed_controls(progress, "candidate checker", command, expected, confirmed, history,
                                 bool(repeat))
        against.extend(control_diagnostics(failed, confirmed, "candidate project checks"))
        failed |= inherited
    def inventory(directory, label, phase):
        try:
            entries = load(os.path.join(directory, "faults.py"), label).FAULTS
            if not isinstance(entries, dict):
                raise ValueError("expected named fault probes")
            for name, spec in entries.items():
                if not (isinstance(name, str) and name and isinstance(spec, (list, tuple))
                        and len(spec) == 4 and all(isinstance(field, str) for field in spec)
                        and spec[0] and spec[1]):
                    raise ValueError(f"invalid fault probe {name!r}")
            return entries
        except Exception as error:
            diagnostics.append(f"{phase} inventory unavailable: {error}")
            return None

    faults = inventory(HERE, "mine", "base")
    its_faults = inventory(os.path.join(change, "tools"), "its", "candidate")
    incomplete = faults is None or its_faults is None
    if incomplete:
        progress = fault_cache = None
        repeat = None
        faults = faults or {}
        its_faults = its_faults or {}
    # A fault goes only with its script.
    if not incomplete and (gone := sorted(name for name in set(faults) - set(its_faults) if os.path.exists(
            os.path.join(change, "templates/review/lib", faults[name][1])))):
        diagnostics.append("faults are no longer looked for: " + ", ".join(gone))
    # An unattributed failure leaves the entire batch unverified.
    clean = {"files", *(new.WAYS if checker_changed else WAYS)}
    # A removed original scenario is still a known failure. Report it
    # without treating unrelated, retained controls as unverified.
    if failed - clean - set(WAYS):
        return diagnostics + against
    clean -= failed
    # Missing callbacks are already reported. Independent controls still count.
    absent_ways = set(WAYS) - set(new.WAYS) if checker_changed else set()
    # Even a fault-only edit must still catch the old mutation. An unchanged checker
    # already tries identical mutations on the candidate below.
    # A missing inventory affects every probe. An unreadable input of
    # one source check invalidates only that comparison. Report the error
    # and keep both executions for that check without publishing receipts.
    full_batches = checker_changed or incomplete
    same_project = False
    unreadable = set()

    def equal_inputs(way, read, argument):
        try:
            old = read(here, argument)
            return old is not None and old == read(change, argument)
        except Exception as error:
            unreadable.add(way)
            diagnostics.append(f"{way}: probe inventory unverified: {error}")
            return False

    try:
        if not full_batches:
            same_shell = {way for way in SHELL_PROBES if equal_inputs(way, shell_inputs, way)}
            same_text = all(equal_inputs(way, reference_inputs, faults) for way in TEXT_PROBES)
            if unreadable:
                progress = fault_cache = None
        same_fixture = not linked and snapshot_key([here]) == snapshot_key([change])
        same_tools = trusted_probe_tools(HERE, change)
        # A proven non-executable edit counts as the same checker only for
        # selecting jobs. Stored evidence still requires the exact source.
        # A project edit can accompany an unrelated unit test. Compare
        # only the actual readers here. Never use this for saved evidence.
        same_readers = (same_tools or only_unit_tests_changed(here, change)
                        or trusted_probe_tools(HERE, change, ignore_units=True)
                        or (share_probes and repeat == [] and
                            trusted_probe_tools(HERE, change, equivalent=Path(original.name),
                                                ignore_units=True)))
        # Installed scripts source each other. An identical mutation target
        # does not prove that the rest of the library behaved identically.
        if same_readers and not same_fixture:
            libraries = [Path(root, "templates") for root in (here, change)]
            skills = [Path(root, ".agents/skills") for root in (here, change)]
            hooks = [Path(root, ".githooks") for root in (here, change)]
            attributes = [Path(root, ".gitattributes") for root in (here, change)]
            same_readers = (not any(path.is_symlink() for path in hooks + attributes)
                            and (not any(path.exists() for path in hooks) or
                                 (all(path.is_dir() for path in hooks) and
                                  snapshot_key(hooks[:1]) == snapshot_key(hooks[1:])))
                            and (not any(path.exists() for path in attributes) or unchanged(".gitattributes"))
                            and all(path.is_dir() and not path.is_symlink() for path in libraries)
                            and all(unchanged(name) for name in ("update.sh", "VERSION"))
                            and not any(path.is_symlink() or path.parent.is_symlink() for path in skills)
                            and (not any(path.exists() for path in skills) or
                                 (all(path.is_dir() for path in skills) and
                                  snapshot_key(skills[:1]) == snapshot_key(skills[1:])))
                            and snapshot_key(libraries[:1]) == snapshot_key(libraries[1:]))
        if not same_readers and not full_batches:
            same_readers = same_project_readers(here, change, snapshot_key)
        # A failed local callback still needs separate controls below.
        # It does not change inputs for callbacks outside the repeat set.
        local_edit = (repeat and share_probes and failed.issubset(repeat) and not absent_ways
                      and not diagnostics and not inventory_unknown
                      and only_unit_tests_changed(here, change, scenario_file=original.relative_to(here)))
        # Equal installed files permit a shared clean control. Only a
        # proven local checker edit can also share the injected faults.
        if (checker_changed and (repeat is None or share_probes) and not inventory_unknown
                and runner_same and not failed and not diagnostics and not against
                and not absent_ways and original.is_file() and not original.is_symlink()
                and not Path(its_check).is_symlink() and original.read_bytes() != Path(its_check).read_bytes()
                and original.stat().st_mode == Path(its_check).stat().st_mode):
            # local_edit already compared the complete project inventory,
            # modes and executable inputs. Documentation and unit bodies are
            # read separately. Never use this equivalence for a saved result.
            omitted = {original.relative_to(here)}
            same_project = local_edit or (
                snapshot_key([here], ignore_content=omitted)
                == snapshot_key([change], ignore_content=omitted))
        helpers = project_test_inputs(here) | project_test_inputs(change)
        if linked or any(not unchanged(name) for name in helpers):
            same_readers = same_project = local_edit = False
            progress = fault_cache = None
        old_key = fault_key(here, its_check, faults) if fault_cache and same_tools else None
        new_key = fault_key(change, its_check, its_faults)
        # Classify each target once, before filtering either batch.
        # Changed fault definitions also participate in the pairing below.
        identical = set()
        if not full_batches or (repeat and share_probes):
            identical = {name for name in {fault[1] for fault in faults.values()}
                         if unchanged("templates/review/lib/" + name)}
        # A previous successful candidate often becomes the next base. Retain the
        # earlier result only for that same fixture and pair of checker versions.
        prior = faults if full_batches else {
            key: fault for key, fault in faults.items()
            if its_faults.get(key) != fault or fault[1] not in identical
            or (fault[0] in SHELL_PROBES and fault[0] not in same_shell)
            or (fault[0] in TEXT_PROBES and not same_text)
            # Test the candidate project in full. An unchanged checker does not
            # also owe a baseline project run solely because the project changed.
            # Changed fault definitions and targets are handled above.
            or (fault[0] not in SOURCE_PROBES and not same_readers and not same_fixture)}
    except Exception as error:
        diagnostics.append(f"probe inventory unverified: {type(error).__name__}: {error}")
        full_batches = True
        same_project = False
        local_edit = False
        same_fixture = False
        old_key = new_key = None
        progress = fault_cache = None
        repeat = None
        prior = faults
    # Both mutation batches use the candidate executable. For a proven
    # local scenario edit, unchanged project scenarios still run on the
    # candidate. Only drop their duplicate baseline when the project inputs
    # agree. Full receipts above always include the original source bytes.
    base_controls = set(clean) if same_fixture else set()
    if same_project:
        # The installed project excludes whole-way.py. Only a proven
        # local edit can use its successful candidate control here.
        # Unknown checker behaviour still needs the old checkout.
        common = {key for key, fault in prior.items()
                  if fault[0] not in SOURCE_PROBES and fault[0] not in revised and its_faults.get(key) == fault}
        controls = sorted({prior[key][0] for key in common
                           if not local_edit or prior[key][0] in repeat})
        if local_edit:
            matched = set(controls) & clean & set(expected)
            base_controls.update(matched)
            controls = sorted(set(controls) - matched)
        blocked = set()
        if controls:
            command = [sys.executable, its_check, "--standards", here]
            for name in controls:
                command.extend(["--only", name])
            base_confirmed = set()
            blocked = failed_controls(progress, "base faults clean", command, controls,
                                      base_confirmed, history)
            base_controls.update(set(controls) - set(blocked))
            against.extend(control_diagnostics(blocked, base_confirmed, "original project checks"))
        # The original failure is already reported. A mutation cannot
        # establish a verdict when that scenario fails without it.
        reusable = common if share_probes and repeat is not None else set()
        prior = {key: fault for key, fault in prior.items()
                 if key not in reusable and fault[0] not in blocked}
    if local_edit:
        prior = {key: fault for key, fault in prior.items()
                 if fault[0] in SOURCE_PROBES or fault[0] in revised or fault[0] in repeat
                 or its_faults.get(key) != fault}
    if absent_ways:
        prior = {key: fault for key, fault in prior.items() if fault[0] not in absent_ways}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in absent_ways}
    if failed:
        # Source probes carry their own controls. An interrupted batch
        # supplies none for projects. Recover only the controls needed to
        # diagnose mutations, never the overall verdict or a known failure.
        unavailable = failed
        if checker_changed:
            targets = {fault[0] for fault in its_faults.values()}
            if same_fixture:
                targets.update(fault[0] for fault in prior.values())
            needed = (failed & targets) - confirmed - SHELL_PROBES - TEXT_PROBES
            unavailable = set(confirmed)
            for name in sorted(needed):
                isolated = [sys.executable, its_check, "--standards", change, "--only", name]
                if failed_controls(progress, "isolated control", isolated, [name], set(), history):
                    unavailable.add(name)
                else:
                    clean.add(name)
        if same_fixture:
            prior = {key: fault for key, fault in prior.items() if fault[0] not in unavailable}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in unavailable}
    # The same base can serve many independent PRs. Bind its exact subset
    # to the entire fixture, fault definitions and both checker versions.
    # A subset must never become evidence for the full set.
    batch_key = None
    if prior and old_key and fault_cache:
        batch_key = hashlib.sha256(json.dumps(["base-faults", old_key, sorted(prior)]).encode()).hexdigest()
    def published():
        return batch_key and (verified_faults(fault_cache, old_key)
                              or verified_faults(fault_cache, batch_key))

    if published():
        announce("Previous fixture passed these fault probes with this checker", flush=True)
        prior = {}
    if (not full_batches and not unreadable) or (repeat and share_probes
                               and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES
                               and new.TEXT_PROBES == TEXT_PROBES):
        shared = set()
    separate = set(repeat or ()) | revised
    # A partial plan touching source readers already verifies their
    # input contract. Both batches use the candidate reader. prove compares
    # pristine inputs and the mutated target before sharing a result.
    if shared is not None:
        separate.difference_update(SOURCE_PROBES)
        # Only paired probes can share a result. When the target is identical
        # but the trees differ, the mutation cannot remove that difference.
        paired = {(way, script) for way, script, *_ in prior.values()} & {
            (way, script) for way, script, *_ in its_faults.values()}
        reusable = {way for way, script in paired if way not in SHELL_PROBES | TEXT_PROBES
                    and (same_fixture or script not in identical)}
        separate.update(way for way, *_ in (*prior.values(), *its_faults.values())
                        if way not in SHELL_PROBES | TEXT_PROBES and way not in reusable)
    elif (repeat and not share_probes and not incomplete and not linked and not diagnostics
          and not failed and not absent_ways and not revised
          and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES and new.TEXT_PROBES == TEXT_PROBES):
        # The ordinary planner proved that the omitted readers are unchanged.
        # Only those readers may compare exact source bytes across executions.
        # A changed parser and every project mutation still run independently.
        unaffected = SOURCE_PROBES - set(repeat)
        if unaffected:
            shared = set()
            separate.update(way for way, *_ in (*prior.values(), *its_faults.values())
                            if way not in unaffected)

    def probes(root, batch, phase, controls, reason):
        errors = {}
        try:
            missed = prove(root, batch, its_check, progress, phase, shared, separate, controls,
                           history, errors, faults if phase == "base faults" else {})
        except Exception as error:
            errors.setdefault("batch", error)
        else:
            against.extend(f"{reason}: {name}" for name in missed)
        for name, error in errors.items():
            mode.errors.setdefault(phase, error)
            against.append(f"{phase}: {name}: {type(error).__name__}: {error}")

    # Different candidates can share exactly the same base probes. Keep all
    # candidate work independent. A lock alone never supplies a passing result.
    def candidate():
        announce("── the faults put back into the changed standards")
        probes(change, its_faults, "candidate faults", clean, "a fault is not seen")
    deferred = (prior and batch_key and progress
                and check_workers()["run_during_base_check"](fault_cache, batch_key, progress,
                                                              candidate, published))
    # Publication may have raced acquisition of the base claim.
    if prior and published():
        prior = {}
    if prior:
        announce("── the faults of before, by the changed check")
        probes(here, prior, "base faults", base_controls, "the changed check does not see")
    if not deferred and its_faults:
        candidate()
    if not diagnostics and not against and fault_cache and progress:
        # Only stack.py publishes this staged receipt after the clean-tree check.
        if inputs != snapshot_key([here, change]) or new_key != fault_key(change, its_check, its_faults):
            against.append("candidate changed during fault checks")
        else:
            if prior and batch_key:
                (progress.parent / "base-faults").write_text(batch_key)
            (progress.parent / "candidate-faults").write_text(new_key)
            (progress.parent / "verified-inputs").write_text(inputs)
    return diagnostics + against
