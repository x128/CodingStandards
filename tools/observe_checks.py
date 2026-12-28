"""Run a candidate's own entry point, recording callbacks that actually returned."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import ast
import json
import os
import runpy
import sys
import threading
import tempfile


def preserves_steps(before, after):
    # A fixture already present can make a check pass without its setup.
    # Match each original statement once, in order, allowing extra checks.
    def steps(fn):
        prefix = []
        for statement in fn.body:
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
                continue
            # Even an extra call can shorten the list a loop will check.
            if isinstance(statement, (ast.For, ast.While)):
                yield tuple(prefix)
            prefix.append(ast.dump(statement))
            yield prefix[-1]

    remaining = steps(after)
    if not all(step in remaining for step in steps(before)):
        return False
    # Extra statements must not bypass a check or change its inputs.
    def returns(fn):
        return sum(isinstance(node, ast.Return) for node in ast.walk(fn))

    return returns(after) == returns(before) and not (source_guards(before) - source_guards(after, before))


def source_guards(fn, reference=None):
    # A check inside a loop applies separately to every matching file.
    found, prefix = Counter(), []

    reads = {n.id for n in ast.walk(reference or fn)
             if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}

    def binds(node):
        if isinstance(node, ast.Name):
            return isinstance(node.ctx, ast.Store) and node.id in reads
        if isinstance(node, ast.alias):
            return (node.asname or node.name.split(".")[0]) in reads
        # Patterns, exception handlers and definitions bind plain strings.
        return getattr(node, "name", None) in reads or getattr(node, "rest", None) in reads

    def walk(node, scope):
        # Defining deferred code does not execute its assertions.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.GeneratorExp)):
            if binds(node):
                prefix.append((scope, ast.dump(node)))
            return ast.dump(node), False
        # Source probes can accumulate diagnostics and raise once at the end.
        action = isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
        if isinstance(node, (ast.Assert, ast.Raise)) or action:
            found[scope, tuple(prefix), ast.dump(node)] += 1
        # Follow each suite by its field and the syntax that selects it.
        # Earlier patterns and guards can take files away from a later case.
        # Sibling statements, including extra checks, are not selectors.
        header = (type(node),)
        # A standalone call can mutate a later assertion's inputs in place.
        # Include the call in the prefix even when no name is rebound.
        writes = binds(node) or (action and any(
            isinstance(part, ast.Name) and part.id in reads for part in ast.walk(node.value)))
        for field, value in ast.iter_fields(node):
            for child in value if isinstance(value, list) else (value,):
                if isinstance(child, ast.AST):
                    selector, bound = walk(child, scope + ((header, field),))
                    if not isinstance(child, ast.stmt):
                        header += ((field, selector),)
                        if not (isinstance(node, ast.comprehension) and field == "target"):
                            writes |= bound
                else:
                    header += ((field, child),)
        # A loop target precedes its iterable in the tree. Keep the whole
        # header so changing the input also changes the binding.
        if (writes and isinstance(node, ast.stmt)) or isinstance(node, (
                ast.Break, ast.Continue, ast.Return, ast.Assign, ast.AnnAssign,
                ast.AugAssign, ast.NamedExpr, ast.Delete)):
            prefix.append((scope, header))
        return header, writes

    for statement in fn.body:
        walk(statement, ())
    return found


def require_changes(start, staged, files, actual_index, actual_files):
    # Compare both states even when only one was supposed to change.
    for path in start.keys() | staged.keys() | files.keys():
        expected = staged.get(path), files.get(path)
        if expected != (start.get(path),) * 2 and expected != (actual_index.get(path), actual_files.get(path)):
            raise RuntimeError(f"file operation missing or changed: {path}")


def verify_file_changes(base, world, work, tree):
    """Replay only the file operations, never the build or the merge."""
    # A disposable index and checkout share the fixture's objects, not its
    # staged state. A staged edit and a worktree edit can have the same end tree.
    with tempfile.TemporaryDirectory() as root:
        reference = object.__new__(base["World"])
        reference.root = root
        reference.project = os.path.join(root, "files")
        os.mkdir(reference.project)
        reference.env = dict(world.env, GIT_DIR=world.git("rev-parse", "--absolute-git-dir"),
                             GIT_WORK_TREE=reference.project, GIT_INDEX_FILE=os.path.join(root, "staged"))
        reference.git("read-tree", "HEAD")
        reference.git("checkout-index", "--all")
        base["apply_actions"](reference, work)
        require_changes(reference.files("HEAD"), reference.files(reference.git("write-tree")),
                        reference.tree(), world.files(world.git("write-tree")), tree)


def observe(script, arguments, receipt):
    selected = None
    if "--only" in arguments and "--quick" not in arguments:
        start = arguments.index("--only")
        selected = arguments[start+1::2]
        arguments = arguments[:start]
    sys.argv = [script, *arguments]
    sys.path[0] = str(Path(script).resolve().parent)
    probe = "STANDARDS_PROBE_FD" in os.environ
    completed, failures, errors = [], [], []
    expected = threading.local()

    # Only this disposable child observes the candidate. Keep evidence local to
    # the invoking worker and exclude setup and the observer's own postconditions.
    def activity(event, args):
        if event not in ("open", "subprocess.Popen") or not getattr(expected, "active", False):
            return
        if event == "open":
            if selected and isinstance(args[0], int) and sys._getframe(1).f_code.co_filename == script:
                sys.exit("shared descriptor in a selective run")
            if isinstance(args[0], str) and args[0].endswith((".md", ".sh", ".py")) and args[1] in ("r", "rb"):
                expected.opened.add(os.path.abspath(args[0]))
        elif str(args[0]).endswith(".sh"):
            expected.ran_script = True

    sys.addaudithook(activity)
    base = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))
    source_checks = base["SHELL_PROBES"] | base["TEXT_PROBES"]

    def source_inputs(name, world):
        lib = Path(world.lib)
        if name in base["TEXT_PROBES"]:
            return set(base["reference_texts"](str(lib.parents[2])))
        excluded = base["STOP_EXCLUDED" if name == base["STOP_WAY"] else "NAMES_EXCLUDED"]
        return {str(lib.parents[2] / "update.sh")} | {
            str(path) for path in lib.glob("*.sh") if path.name not in excluded}

    def verify_source(name, world):
        inputs = source_inputs(name, world) if world else set()
        if not world or inputs - expected.opened:
            sys.exit(f"{name}: required source inputs missing")
        if name in base["TEXT_PROBES"]:
            for path in inputs:
                text = Path(path).read_text(encoding="utf-8")
                for span in base["command_spans"](text):
                    expected.commands[text, span] -= 1
                    if expected.commands[text, span] < 0:
                        sys.exit(f"{name}: command omitted in {path}")

    def track_commands(generate):
        def spans(text):
            for span in generate(text):
                if getattr(expected, "active", False):
                    expected.commands[text, span] += 1
                yield span
        return spans

    def track(generator):
        def generate(world):
            items = generator(world)
            expected.files = tuple(items)
            expected.world = world
            return items
        return generate

    def track_execution(build):
        def prepare(standards, root, work):
            world, execute = build(standards, root, work)
            if not getattr(expected, "bisecting", False) or tuple(work) != expected.files:
                return world, execute

            def check():
                tree = world.tree()
                if not tree or tree == world.merged_files():
                    raise RuntimeError("no file changes to check")
                verify_file_changes(base, world, expected.required_files, tree)
                try:
                    execute()
                except broken:
                    expected.outcomes.append("failed")
                    raise
                base["is_whole"](world, tree)
                expected.outcomes.append("passed")
            return world, check
        return prepare

    candidate = {fn.lineno: fn for fn in ast.walk(ast.parse(Path(script).read_bytes()))
                 if isinstance(fn, ast.FunctionDef)}
    required = {}
    source = ast.parse(Path(__file__).with_name("whole-way.py").read_bytes())
    base_sources = {fn.lineno: fn for fn in ast.walk(source) if isinstance(fn, ast.FunctionDef)}
    helpers = {fn.name for fn in source.body if isinstance(fn, ast.FunctionDef)
               and fn.args.args and fn.args.args[0].arg == "world"}
    for fn in base_sources.values():
        steps = Counter()
        for statement in fn.body:
            if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
                continue
            call = statement.value
            key = getattr(call.func, "id", None)
            if key in helpers:
                steps[key, None] += 1
            if key in ("goes", "stopped") and len(call.args) == 2:
                label = call.args[int(key == "stopped")]
                if isinstance(label, ast.Constant):
                    steps[key, label.value] += 1
        required[fn.lineno] = steps

    # A helper call is evidence only when its own required steps ran inside it.
    # A prior assertion in the parent cannot satisfy a second landing.
    calls = {key for steps in required.values() for key, label in steps if key in helpers}

    def postconditions(name, line, fn):
        definition = candidate.get(getattr(getattr(fn, "__code__", None), "co_firstlineno", None))
        if not definition or not preserves_steps(base_sources[line], definition):
            sys.exit(f"{name}: required setup or checks missing or skipped")

    def checked_helper(key, check):
        line = base[key].__code__.co_firstlineno
        steps = required[line]

        def verify(*args, **kwargs):
            if not getattr(expected, "active", False):
                return check(*args, **kwargs)
            prior = expected.asserted.copy()
            result = check(*args, **kwargs)
            if steps - (expected.asserted - prior):
                sys.exit(f"{key}: required helper steps missing")
            postconditions(key, line, check)
            expected.asserted[key, None] += 1
            return result
        return verify

    def assertion(key, check):
        def verify(*args, **kwargs):
            result = check(*args, **kwargs)
            # An exit code alone is not a verdict. Recheck the asserted outcome
            # with the base version before accepting a successful scenario.
            base[key](*args, **kwargs)
            if getattr(expected, "active", False):
                index = int(key == "stopped")
                label = args[index] if len(args) > index else kwargs["step"]
                expected.asserted[key, label] += 1
            return result
        return verify

    def observed(name, fn):
        def run(*args, **kwargs):
            original = base["WAYS"].get(name)
            if original and name in source_checks:
                before = base_sources[original.__code__.co_firstlineno]
                after = candidate.get(fn.__code__.co_firstlineno)
                if not after or source_guards(before) - source_guards(after, before):
                    sys.exit(f"{name}: required source assertions missing")
            if original and original.__closure__:
                def bindings(callback):
                    return {k: (type(c.cell_contents), c.cell_contents)
                            for k, c in zip(callback.__code__.co_freevars, callback.__closure__ or ())}
                if bindings(original) != bindings(fn):
                    sys.exit(f"{name}: scenario parameters changed")
            if name == "files":
                # Once the full list has failed, let the runner isolate the failing paths.
                if getattr(expected, "bisecting", False):
                    return fn(*args, **kwargs)
                items = args[2] if len(args) > 2 else kwargs.get("work")
                if not items or tuple(items) != getattr(expected, "files", None):
                    raise RuntimeError("file cases missing or changed")
                expected.required_files = base["every_file"](expected.world)
                if Counter(expected.required_files) - Counter(items):
                    raise RuntimeError("candidate omitted required file cases")
                expected.outcomes = []
                expected.bisecting = True
            check_merge = name.startswith("stops")
            if check_merge:
                before = args[0].merged_files()
            expected.active = name != "files"
            expected.opened = set()
            expected.commands = Counter()
            expected.ran_script = False
            expected.asserted = Counter()
            crashed = False
            try:
                result = fn(*args, **kwargs)
            except broken:
                # A source check may legitimately stop on the first broken script.
                # It must at least have reached the file changed by this probe.
                if name in source_checks and "STANDARDS_PROBE_FD" in os.environ:
                    target = os.environ.get("STANDARDS_PROBE_TARGET")
                    if not target or os.path.abspath(Path(args[0].lib) / target) not in expected.opened:
                        sys.exit(f"{name}: failure before reading the injected fault")
                    control = os.environ.get("STANDARDS_PROBE_CONTROL")
                    if not control:
                        sys.exit(f"{name}: no clean source control")
                    expected.opened.clear()
                    expected.commands.clear()
                    world = SimpleNamespace(lib=os.path.join(control, "templates/review/lib"),
                                            project=os.path.dirname(control))
                    try:
                        if fn(world) is not None:
                            sys.exit(f"{name}: incomplete source control")
                    except broken:
                        sys.exit(f"{name}: failure also present without the fault")
                    expected.active = False
                    verify_source(name, world)
                failures.append(name)
                raise
            except Exception:
                crashed = True
                errors.append(name)
                raise
            finally:
                expected.active = False
                if name == "files":
                    expected.bisecting = False
                elif not crashed and not (expected.opened if name in source_checks else expected.ran_script):
                    sys.exit(f"{name}: no source read or script execution for this check")
            if name in source_checks:
                verify_source(name, args[0] if args else None)
            # Scenario callbacks are synchronous assertions. A deferred computation
            # (including a generator or coroutine) has not performed its checks.
            if name != "files" and name not in source_checks and not any(
                    key in ("goes", "stopped") for key, label in expected.asserted):
                sys.exit(f"{name}: no outcome checked")
            if original and name not in source_checks:
                # Factory callbacks can share a name while implementing different checks.
                line = original.__code__.co_firstlineno
                if required.get(line, Counter()) - expected.asserted:
                    sys.exit(f"{name}: required scenario steps missing")
                postconditions(name, line, fn)
            if name != "files" and result is not None:
                failures.append(name)
                return result
            if name == "files" and expected.outcomes != ["failed" if result else "passed"]:
                raise RuntimeError("file checks did not execute or their outcome was lost")
            if (name == "files" and result) or (check_merge and args[0].merged_files() != before):
                failures.append(name)
            else:
                completed.append(name)
            return result
        return run

    broken = ()
    def entry(frame, event, arg):
        nonlocal broken
        if event != "call" or frame.f_code.co_name != "main" or frame.f_code.co_filename != script:
            return
        sys.setprofile(None)
        module = frame.f_globals
        broken = module.get("Broken", ())
        for key in calls.intersection(module):
            module[key] = checked_helper(key, module[key])
        for key in ("goes", "stopped"):
            if key in module:
                module[key] = assertion(key, module[key])
        if selected:
            original = module["try_all"]
            def subset(standards, only, quick):
                return original(standards, selected, quick)
            module["try_all"] = subset
        module["WAYS"] = {name: observed(name, fn) for name, fn in module["WAYS"].items()}
        if "command_spans" in module:
            module["command_spans"] = track_commands(module["command_spans"])
        if "every_file" in module:
            module["every_file"] = track(module["every_file"])
        if "files_way" in module:
            module["files_way"] = track_execution(module["files_way"])
        module["halved"] = observed("files", module["halved"])

    # Observe startup only. The candidate runs its normal CLI, including its entry point.
    code = 0
    sys.setprofile(entry)
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        code = error.code
    except Exception:
        # Keep observed sibling results for a failed control batch. A crash
        # can never demonstrate detection of an injected fault.
        if errors and not probe:
            try:
                Path(receipt).write_text(json.dumps([sorted(completed), sorted(failures + errors)]))
            except OSError:
                pass  # The missing receipt fails the batch. Keep the original exception.
        raise
    finally:
        sys.setprofile(None)
    if errors:
        sys.exit("Candidate suppressed a check exception")
    Path(receipt).write_text(json.dumps([sorted(completed), sorted(failures)]))
    sys.exit(code)


if __name__ == "__main__":
    observe(sys.argv[2], sys.argv[3:], sys.argv[1])
