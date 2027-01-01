"""Run a candidate's own entry point, recording callbacks that actually returned."""
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
import ast
import copy
import dis
import inspect
import json
import os
import runpy
import sys
import threading
import subprocess
import tempfile


def synchronous_result(name, result):
    """Do not advance an iterator to manufacture a missing synchronous call."""
    if inspect.isawaitable(result) or isinstance(result, (Iterator, AsyncIterator)):
        if inspect.iscoroutine(result):
            result.close()
        sys.exit(f"{name}: deferred result instead of a completed check")
    return result


def label_locals(fn):
    """Match simple locals by binding order, preserving every use and reassignment."""
    nodes = list(ast.walk(fn))
    # Nested scopes, implicit bindings and name lookup can observe spelling.
    scopes = (ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda, ast.comprehension,
              ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom, ast.ExceptHandler)
    for node in nodes:
        if isinstance(node, scopes) or type(node).__name__ == "Match":
            return
        if isinstance(node, ast.FunctionDef) and node is not fn:
            return
        if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) != "world":
            return
        if isinstance(node, ast.Call) and not (
                isinstance(node.func, ast.Name) and node.func.id in ("goes", "stopped")
                or isinstance(node.func, ast.Attribute) and node.func.attr in ("land", "merge", "check_work")):
            return
    parameters = {n.arg for n in nodes if isinstance(n, ast.arg)}
    labels = {}
    for statement in fn.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id not in parameters:
                    labels.setdefault(target.id, f"<local {len(labels)}>")
    for statement in fn.body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Name) and node.id in labels:
                node.id = labels[node.id]


def comparison_tree(source):
    """Ignore diagnostic wording only where the failure leaves the scenario."""
    tree = ast.parse(source)

    def message(node):
        if isinstance(node, ast.JoinedStr):
            node.values = [part for part in node.values if isinstance(part, ast.FormattedValue)]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = "<message>"

    def visit(node):
        # A handler or context manager can consume an exception's text.
        if isinstance(node, (ast.Try, ast.With, ast.AsyncWith)) or type(node).__name__ == "TryStar":
            return
        if isinstance(node, ast.Assert):
            message(node.msg)
        if isinstance(node, ast.Raise):
            call = node.exc
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id in ("Broken", "AssertionError")
                    and len(call.args) == 1 and not call.keywords):
                message(call.args[0])
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            label_locals(node)
    return tree


def extended_test(old, new, scalar_names):
    """Only append conditions after the complete original short-circuit test."""
    if type(old) is not type(new):
        return False
    if isinstance(old, ast.Assert):
        operator = ast.And
    elif (isinstance(old, ast.If) and not old.orelse
          and len(old.body) == 1 and isinstance(old.body[0], ast.Raise)):
        operator = ast.Or
    else:
        return False
    if not isinstance(new.test, ast.BoolOp) or not isinstance(new.test.op, operator):
        return False
    terms = new.test.values
    count = len(old.test.values) if isinstance(old.test, ast.BoolOp) and isinstance(
        old.test.op, operator) else 1
    if len(terms) <= count or any(
            not isinstance(node, (ast.Name, ast.Load, ast.Constant, ast.Compare, ast.cmpop))
            for clause in terms[count:] for node in ast.walk(clause)):
        return False
    if scalar_names is not None and any(
            isinstance(node, ast.Name) and node.id not in scalar_names
            for clause in terms[count:] for node in ast.walk(clause)):
        return False
    prefix = copy.copy(new)
    prefix.test = terms[0] if count == 1 else ast.BoolOp(operator(), terms[:count])
    return ast.dump(prefix) == ast.dump(old)


def setting_edit(values):
    if (not values or not all(type(k) is str and k.isidentifier()
                              and type(v) is str and v.strip() and len(v.splitlines()) == 1
                              and v == v.strip() and "#" not in v and not v.startswith(('"', "'"))
                              and not v.endswith(('"', "'")) for k, v in values.items())):
        return None
    return tuple(values), tuple(values.values())


def settings_effect(before, data, edit):
    keys, values = edit

    def entries(blob):
        for line in blob.decode().splitlines():
            key, _, value = line.lstrip().partition("=")
            if key in keys:
                yield key, value

    if sorted(entries(data)) != sorted(zip(keys, values)):
        return False
    old = dict(entries(before))
    return all(old.get(key, "").partition("#")[0].strip().strip("\"'") != value
               for key, value in zip(keys, values))


def data_file(name):
    path = Path(name)
    return (not path.is_absolute() and (path.parent == Path("src") or path.suffix in {".txt", ".md"})
            and all(not part.startswith(".") for part in path.parts))


def qa_edit(items):
    if (type(items) is list and items and all(type(item) is dict
            and set(item) == {"case", "what"}
            and all(type(value) is str and value.strip() for value in item.values()) for item in items)):
        return ("qa", tuple(item["case"] for item in items)), tuple(item["what"] for item in items)


def application_edits(definition):
    # Only direct literal edits to application files can vary. Match the
    # writes in order, even when several operations edit the same file.
    for index, statement in enumerate(definition.body):
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            continue
        call = statement.value
        if (ast.unparse(call.func) == "world.settings" and not call.args
                and all(isinstance(k.value, ast.Constant) for k in call.keywords)):
            edit = setting_edit({k.arg: k.value.value for k in call.keywords})
            if edit:
                yield index, *edit
        if (ast.unparse(call.func) == "world.put" and not call.keywords
                and len(call.args) == 2 and all(isinstance(arg, ast.Constant)
                and type(arg.value) is str for arg in call.args)):
            path, text = (arg.value for arg in call.args)
            if data_file(path) and text.strip():
                yield index, path, text.encode()
        if ast.unparse(call.func) == "world.qa" and not call.keywords and len(call.args) == 1:
            raw = call.args[0]
            if (isinstance(raw, ast.List) and all(isinstance(item, ast.Dict)
                    and len(item.keys) == 2 and all(isinstance(n, ast.Constant)
                    for n in item.keys + item.values) for item in raw.elts)):
                edit = qa_edit(ast.literal_eval(raw))
                if edit:
                    yield index, *edit


def verified_edits(reference, expanded, observed):
    """Credit a revised input only if every edit of that file reached an operation."""
    actual = list(application_edits(expanded))
    original = list(application_edits(reference))
    if [a[1] for a in actual] != [a[1] for a in original]:
        return False
    revised = {a[1] for a, b in zip(actual, original) if a[2] != b[2]}
    writes = {path: [] for path in revised}
    for path, data, line, changed in observed:
        if path in revised:
            writes[path].append((data, line, changed))
    for path, events in writes.items():
        edits = [(edit, old) for edit, old in zip(actual, original) if edit[1] == path]
        if len(events) != len(edits):
            return False
        for position, ((edit, old), event) in enumerate(zip(edits, events)):
            index, _, data = edit
            if event[:2] != (data, expanded.body[index].lineno):
                return False
            # Only the original opening value can already be in the fixture.
            if not event[2] and (position or data != old[2]):
                return False
            expanded.body[index] = reference.body[old[0]]
    return True


def relocated_code(code):
    """Compare nested helper bodies independently of earlier lines in the module."""
    constants = tuple(relocated_code(item) if inspect.iscode(item) else item for item in code.co_consts)
    return code.replace(co_firstlineno=1, co_consts=constants)


class InputPairs(set):
    """Preserve shared objects in both directions, including cyclic inputs."""
    def __init__(self, scripts=None):
        super().__init__()
        self.scripts = scripts
        self.forward = {}
        self.reverse = {}

    def invocation(self):
        # Re-read mutable inputs on every invocation, but keep aliases
        # shared with the caller and all previous calls in this scenario.
        current = InputPairs(self.scripts)
        current.forward = self.forward
        current.reverse = self.reverse
        return current

    def matches(self, before, after):
        return (self.forward.setdefault(id(before), after) is after and
                self.reverse.setdefault(id(after), before) is before)


def same_policy(name, before, after, monitored, seen):
    """Inspect class state without invoking descriptors or user-defined equality."""
    if type(before) is not type(after):
        return False
    # Any value can participate in an identity guard, even an immutable
    # scalar. Record both directions before the object-identity fast path.
    if not seen.matches(before, after):
        return False
    pair = (id(before), id(after))
    if before is after or pair in seen:
        return True
    seen.add(pair)
    if type(before) is type:
        if before.__qualname__ != after.__qualname__ or len(before.__bases__) != len(after.__bases__):
            return False
        if not all(same_policy(name, left, right, monitored, seen)
                   for left, right in zip(before.__bases__, after.__bases__)):
            return False
        metadata = {"__module__", "__dict__", "__weakref__", "__firstlineno__"}
        fields = [key for key in vars(before) if key not in metadata]
        return fields == [key for key in vars(after) if key not in metadata] and all(
            same_policy(name, vars(before)[key], vars(after)[key], monitored, seen)
            for key in fields)
    if type(before) in (staticmethod, classmethod):
        return same_policy(name, before.__func__, after.__func__, monitored, seen)
    if type(before) is property:
        return all(same_policy(name, left, right, monitored, seen)
                   for left, right in zip((before.fget, before.fset, before.fdel),
                                          (after.fget, after.fset, after.fdel)))
    if inspect.isfunction(before):
        if relocated_code(before.__code__) != relocated_code(after.__code__):
            return False
        check_scenario_inputs(name, before, after, monitored, seen)
        return True
    if type(before) is float:
        return before.hex() == after.hex()
    if type(before) in (str, bytes, int, bool):
        return before == after
    if type(before) in (tuple, list):
        return len(before) == len(after) and all(same_policy(name, a, b, monitored, seen)
                                                 for a, b in zip(before, after))
    if type(before) is dict:
        # Iteration order and exact types affect control flow even for
        # dictionaries that Python considers equal (True == 1).
        return same_policy(name, tuple(before.items()), tuple(after.items()), monitored, seen)
    return False


def executable_inputs(code):
    """Include comprehensions, lambdas and local functions in the same scope."""
    for instruction in dis.get_instructions(code):
        if instruction.opname in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_CONST", "RETURN_CONST"):
            yield instruction
    for inner in code.co_consts:
        if inspect.iscode(inner):
            yield from executable_inputs(inner)


def read_inputs(fn):
    instructions = list(executable_inputs(fn.__code__))
    names = {op.argval for op in instructions if op.opname in ("LOAD_GLOBAL", "LOAD_NAME")}
    globals_read = {k: fn.__globals__[k] for k in names if k in fn.__globals__}
    builtins_read = {k: fn.__builtins__[k] for k in names - globals_read.keys() if k in fn.__builtins__}
    # A caller can pass a literal to a helper that compares identity.
    # Record both sides in the same graph regardless of where the
    # comparison executes. None and booleans are singletons.
    literals = [op.argval for op in instructions if op.opname in ("LOAD_CONST", "RETURN_CONST")
                and not inspect.iscode(op.argval) and op.argval is not None
                and type(op.argval) is not bool]
    return globals_read, builtins_read, literals


def documentation_only(before, after, key):
    """Require the same driver, allowing only added, independently checked reads."""
    def normalize(tree):
        result = copy.copy(tree)
        result.body = list(tree.body)
        matches = [i for i, fn in enumerate(tree.body)
                   if isinstance(fn, ast.FunctionDef) and fn.name == key and not fn.decorator_list]
        if len(matches) != 1:
            return None
        index, = matches
        fn = result.body[index] = copy.copy(tree.body[index])
        if ast.get_docstring(fn, clean=False) is not None:
            fn.body = fn.body[1:]
        return result, index

    if any((isinstance(node, ast.Attribute) and node.attr in {"__doc__", "getdoc"})
           or (isinstance(node, ast.Constant) and node.value == "__doc__") for node in ast.walk(before)):
        return False
    old, new = normalize(before), normalize(after)
    if not old or not new or old[1] != new[1]:
        return False
    source, i = old
    revised, _ = new
    if ast.dump(source) == ast.dump(revised):
        return True
    planner = runpy.run_path(str(Path(__file__).with_name("check_reach.py")))
    if not planner["inspections_added"](source.body[i], revised.body[i]):
        return False
    revised.body[i] = source.body[i]
    return ast.dump(source) == ast.dump(revised)


def driver_directory(name, key, value, other, original, candidate, scripts):
    """Match only the two driver directories supplied by the observer."""
    def bound(path, script):
        return path in (os.path.dirname(script), os.path.dirname(os.path.realpath(script)))

    if key != "HERE" and not os.path.isabs(value):
        return False
    if key != "HERE" and not bound(value, scripts[0]):
        return False
    for fn, directory, script in zip((original, candidate), (value, other), scripts):
        source = os.path.abspath(fn.__code__.co_filename)
        if not bound(directory, script) or source not in (script, os.path.realpath(script)):
            sys.exit(f"{name}: scenario input {key} changed")
    return True


def membership_only(fn, key):
    """Only direct membership tests can ignore a mutable set's hidden pop position."""
    # Do not infer direct access across another scope or namespace lookup.
    if any(inspect.iscode(code) for code in fn.__code__.co_consts):
        return False
    if set(fn.__code__.co_names) & {"globals", "locals", "vars", "eval", "exec", "__import__",
                                  "__globals__", "__dict__", "f_globals", "getattr", "_getframe",
                                  "currentframe", "getmodule", "import_module"}:
        return False
    ops = list(dis.get_instructions(fn))
    reads = [i for i, op in enumerate(ops) if op.opname == "LOAD_GLOBAL" and op.argval == key]
    return bool(reads) and all(ops[i + 1].opname == "CONTAINS_OP" for i in reads)


def check_scenario_inputs(name, original, candidate, monitored=(), seen=None, *, description=False):
    """Check data read at invocation, including module flags that guard assertions."""
    if not inspect.isfunction(original) or not inspect.isfunction(candidate):
        sys.exit(f"{name}: scenario is not a function")
    if seen is None:
        seen = InputPairs()
    if not seen.matches(original, candidate):
        sys.exit(f"{name}: function sharing changed")
    if (original, candidate) in seen:
        return
    seen.add((original, candidate))
    for field in ("__doc__", "__dict__", "__defaults__", "__kwdefaults__", "__annotations__"):
        if field == "__doc__" and description:
            continue
        if not same_policy(name, getattr(original, field), getattr(candidate, field), monitored, seen):
            sys.exit(f"{name}: scenario {field} changed")
    old = inspect.getclosurevars(original)
    new = inspect.getclosurevars(candidate)
    globals_read, builtins_read, literals = read_inputs(original)
    # Setup can gain operations or move into its own helper. Match common
    # constants by exact type and representation, never by instruction index.
    # The operation observer separately enforces setup order and effects.
    if literals:
        current_literals = {(type(item), repr(item)): item for item in read_inputs(candidate)[2]}
        for literal in literals:
            key = type(literal), repr(literal)
            if key in current_literals and not same_policy(
                    name, literal, current_literals[key], monitored, seen):
                sys.exit(f"{name}: literal sharing changed")
    for key, value in builtins_read.items():
        if candidate.__globals__.get(key, candidate.__builtins__.get(key)) is not value:
            sys.exit(f"{name}: builtin {key} replaced")
    for previous, current in ((globals_read, candidate.__globals__), (old.nonlocals, new.nonlocals)):
        for key, value in previous.items():
            other = current.get(key)
            if (previous is globals_read and seen.scripts and type(value) is type(other) is str
                    and driver_directory(name, key, value, other, original, candidate, seen.scripts)):
                if not seen.matches(value, other):
                    sys.exit(f"{name}: scenario input {key} changed")
                continue
            if (previous is globals_read and type(value) is type(other) is set
                    and all(type(item) is str for names in (value, other) for item in names)
                    and membership_only(original, key) and membership_only(candidate, key)
                    and seen.matches(value, other) and value == other):
                continue
            if inspect.isfunction(value):
                if key not in current:
                    continue  # Missing calls are diagnosed by the required-step check.
                # Instrumented helpers are checked when invoked. Other functions
                # can silently disable a conditional assertion by changing a guard.
                if key in monitored and other is monitored[key]:
                    continue
            if key not in current or not same_policy(name, value, other, monitored, seen):
                sys.exit(f"{name}: scenario input {key} changed")


def scenario_arguments(callback, *args, **kwargs):
    """The runner supplies the fixture. All other arguments must match the base call."""
    bound = inspect.signature(callback, follow_wrapped=False).bind(*args, **kwargs)
    bound.apply_defaults()
    return [(name, type(value), value) for name, value in list(bound.arguments.items())[1:]]


def preserves_steps(before, after):
    def suspends(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return False
        return isinstance(node, (ast.Yield, ast.YieldFrom)) or any(
            suspends(child) for child in ast.iter_child_nodes(node))

    if not isinstance(after, ast.FunctionDef) or any(map(suspends, after.body)):
        return False

    # Identical statements may execute different branches when a parameter
    # changes its default, position or binding.
    if ast.dump(before.args) != ast.dump(after.args):
        return False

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

    # Match the same statement in both the sequence and scope checks.
    # A preceding condition might consume an iterator needed by the original.
    if len(before.body) == len(after.body):
        actual = after.body
        after = copy.copy(after)
        after.body = []
        scalars = set()
        for i, (old, new) in enumerate(zip(before.body, actual)):
            # An extra membership test may exhaust a later input. Until the last
            # statement only consume the primitive result of a verified step.
            for node in ast.walk(new):
                if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                    scalars.discard(node.id)
                if isinstance(node, (ast.alias, ast.ExceptHandler, ast.FunctionDef, ast.ClassDef,
                                     ast.AsyncFunctionDef)) or type(node).__name__ == "Match":
                    scalars.clear()
            allowed = scalars if i + 1 < len(actual) else None
            after.body.append(old if extended_test(old, new, allowed) else new)
            if (isinstance(new, ast.Assign) and len(new.targets) == 1
                    and isinstance(new.targets[0], ast.Tuple) and len(new.targets[0].elts) == 2
                    and all(isinstance(n, ast.Name) for n in new.targets[0].elts)
                    and isinstance(new.value, ast.Call) and isinstance(new.value.func, ast.Attribute)
                    and new.value.func.attr == "step" and isinstance(new.value.func.value, ast.Name)
                    and new.value.func.value.id == "world"):
                scalars.update(n.id for n in new.targets[0].elts)
    remaining = steps(after)
    if not all(step in remaining for step in steps(before)):
        return False
    # Extra statements must not bypass a check or change its inputs.
    def returns(fn):
        return sum(isinstance(node, ast.Return) for node in ast.walk(fn))

    return returns(after) == returns(before) and not (source_guards(before) - source_guards(after, before))


def type_builtins(fn):
    # A local, closure or module binding may run user code with the probe input.
    code = fn.__code__
    bound = set(code.co_varnames + code.co_freevars + code.co_cellvars) | fn.__globals__.keys()
    return {f.__name__ for f in (isinstance, str, bytes, int, float, bool, list, tuple, dict, set)
            if f.__name__ not in bound and fn.__builtins__.get(f.__name__) is f}


def source_guards(fn, reference=None, trusted=frozenset()):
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
        # Never count checks inside deferred code as executed. Its defaults,
        # decorators and iterable can already run at definition time. Keep
        # the full expression when it can affect a reference input.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.GeneratorExp)):
            affects_input = any(isinstance(part, ast.Call) or binds(part)
                                or isinstance(part, ast.Name) and part.id in reads
                                for part in ast.walk(node))
            if affects_input:
                prefix.append((scope, ast.dump(node)))
            return ast.dump(node), affects_input
        # Source probes can accumulate diagnostics and raise once at the end.
        action = isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
        if isinstance(node, (ast.Assert, ast.Raise)) or action:
            found[scope, tuple(prefix), ast.dump(node)] += 1
        # Follow each suite by its field and the syntax that selects it.
        # Earlier patterns and guards can take files away from a later case.
        # Sibling statements, including extra checks, are not selectors.
        header = (type(node),)
        # Calls inside conditions and other expressions can also mutate
        # a later check's inputs. Propagate them to their enclosing statement.
        # Only a plain type test against an unshadowed concrete builtin
        # can be ignored. Still visit every argument and condition below.
        pure = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance" and "isinstance" in trusted
                and not node.keywords and len(node.args) == 2
                and all(isinstance(arg, ast.Name) for arg in node.args)
                and node.args[1].id in trusted - {"isinstance"})
        # Aliases need not share a name to reach the same file, process
        # or global. Only proven pure calls can be ignored before a check.
        writes = binds(node) or (isinstance(node, ast.Call) and not pure)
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


def require_probe_execution(name, world, target, executed):
    """A failure before a relevant script ran is not detection of a mutation."""
    lib = getattr(world, "lib", None)
    if not lib or not target:
        sys.exit(f"{name}: missing project probe input")
    entries = {
        "common.sh": ("land.sh", "publish.sh", "autotests.sh", "review.sh", "pr-post.sh"),
        "e2e-gate.sh": ("autotests.sh",),
        "task-run.sh": ("autotests.sh", "review.sh"),
    }.get(target, (target,))
    if not any((Path(lib) / entry).resolve() in executed for entry in entries):
        sys.exit(f"{name}: failure before running the affected project step")


def revised_failure(before, after, observed):
    """Allow a renamed replacement with actual new application inputs only."""
    if not isinstance(after, ast.FunctionDef):
        return None
    checked = copy.copy(after)
    checked.name = before.name
    checked.body = list(after.body)
    previous = {index: path for index, path, _ in application_edits(before)}
    for index, path, data in application_edits(after):
        if (isinstance(previous.get(index), str) and isinstance(path, str)
                and Path(previous[index]).parent == Path("src")
                and Path(path).parent == Path("src") and Path(path).name != ".."
                and (path, data, after.body[index].lineno, True) in observed):
            checked.body[index] = before.body[index]
    return checked if ast.dump(checked) == ast.dump(before) else None


def same_failure_path(reference, current, line):
    """Do not credit a changed assertion for catching the injected fault."""
    if reference.name != current.name or len(reference.body) != len(current.body):
        return False
    checked = copy.copy(current)
    checked.body = [
        old if new.lineno > line and extended_test(old, new, None) else new
        for old, new in zip(reference.body, current.body)
    ]
    return ast.dump(reference) == ast.dump(checked)


def verify_failure_frames(name, error, script, candidate, base_sources, world=None):
    """Credit only a failure from the reference workflow, including file probes."""
    trace = error.__traceback__
    workflow = []
    while trace:
        code = trace.tb_frame.f_code
        if code.co_filename == script:
            current = candidate.get(code.co_firstlineno)
            if code.co_name == "<lambda>":
                # files_way returns a closure. Verify its complete definition,
                # not just the line containing the call to whole.
                current = next((node for node in candidate.values()
                                if node.name == "files_way" and any(
                                    isinstance(child, ast.Lambda) and child.lineno == code.co_firstlineno
                                    for child in ast.walk(node))), None)
            if current is None or not any(
                    same_failure_path(ref, current, trace.tb_lineno)
                    for ref in base_sources.values()):
                sys.exit(f"{name}: changed failure path needs independent verification")
            workflow.append(code.co_name)
            if name == "files" and len(workflow) <= 2:
                values = trace.tb_frame.f_locals
                if values.get("world") is not world or values.get("beside", ()) != ():
                    sys.exit("files: changed landing inputs")
        elif code.co_filename != __file__:
            sys.exit(f"{name}: failure outside checked scenario")
        trace = trace.tb_next
    if name == "files" and workflow[:2] != ["<lambda>", "whole"]:
        sys.exit("files: failure outside the reference landing")


def observe(script, arguments, receipt):
    selected = None
    if "--only" in arguments and "--quick" not in arguments:
        start = arguments.index("--only")
        selected = arguments[start+1::2]
        arguments = arguments[:start]
    # The parent selects the standards tree, including any injected mutation.
    # Snapshot it before the candidate can substitute its own entry scripts.
    root = (Path(arguments[arguments.index("--standards") + 1]) if "--standards" in arguments
            else Path(__file__).resolve().parents[1])
    library = root / "templates/review/lib"
    entries = [library / name for name in ("land.sh", "publish.sh", "autotests.sh", "review.sh", "pr-post.sh")]
    entries.append(root / "update.sh")
    scripts = {path.name: path.read_bytes() if path.is_file() else None for path in entries}
    sys.argv = [script, *arguments]
    sys.path[0] = str(Path(script).resolve().parent)
    probe = "STANDARDS_PROBE_FD" in os.environ
    completed, failures, errors = [], [], []
    checkpoint = threading.Lock()
    expected = threading.local()

    # Only this disposable child observes the candidate. Keep evidence local to
    # the invoking worker and exclude setup and the observer's own postconditions.
    def activity(event, args):
        if event not in ("open", "subprocess.Popen") or not getattr(expected, "active", False):
            return
        if event == "open":
            if isinstance(args[0], str) and args[1] == "w" and Path(args[0]).name in ("qa.json", "report.md"):
                expected.reports[len(expected.work)] = Path(args[0]).resolve()
                expected.work.append(Path(args[0]).name)
            if selected and isinstance(args[0], int) and sys._getframe(1).f_code.co_filename == script:
                sys.exit("shared descriptor in a selective run")
            if isinstance(args[0], str) and args[0].endswith((".md", ".sh", ".py")) and args[1] in ("r", "rb"):
                expected.opened.add(os.path.abspath(args[0]))
        elif str(args[0]).endswith(".sh"):
            launched = Path(args[0])
            if launched.name in scripts:
                if not launched.is_absolute() or launched.read_bytes() != scripts.get(launched.name):
                    sys.exit(f"{launched.name}: not the script from the selected standards")
            expected.work.append(launched.name)

    # In this disposable process, pair each launch with its actual outcome.
    original_run = subprocess.run
    def measured(*args, **kwargs):
        if not getattr(expected, "active", False):
            return original_run(*args, **kwargs)
        index = len(expected.work)
        done = original_run(*args, **kwargs)
        if len(expected.work) == index + 1 and expected.work[index].endswith(".sh"):
            expected.exit_codes[index] = done.returncode
            if isinstance(done.args, (list, tuple)) and done.args:
                expected.executed.add(Path(done.args[0]).resolve())
        return done

    subprocess.run = measured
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

    def verify_options(accepts):
        # A true result on a valid script alone cannot distinguish a check
        # from a constant answer. Challenge each accepted pair once against
        # empty and nonempty scripts without an option declaration.
        def checked(script, option):
            accepted = synchronous_result(option, accepts(script, option))
            if accepted and getattr(expected, "active", False):
                pair = (script, option)
                if pair not in expected.options:
                    with tempfile.TemporaryDirectory() as folder:
                        sample = Path(folder, Path(script).name)
                        for text in ("", "pass\n" if sample.suffix == ".py" else "true\n"):
                            sample.write_text(text)
                            if accepts(str(sample), option):
                                sys.exit(f"{script}: accepted undeclared option {option}")
                    expected.options.add(pair)
            return accepted
        return checked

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
                # Files are a full landing, review and publication. A candidate's
                # in-memory copy of its tree cannot prove a real merge.
                expected.active = True
                try:
                    with ExitStack() as checks:
                        observe_operations(checks, world)
                        execute()
                except broken as error:
                    if "STANDARDS_PROBE_FD" in os.environ:
                        require_probe_execution("files", world, os.environ.get("STANDARDS_PROBE_TARGET"),
                                                expected.executed)
                        verify_failure_frames("files", error, script, candidate, base_sources, world)
                    expected.outcomes.append("failed")
                    raise
                finally:
                    expected.active = False
                if expected.operations != ["land", "check_work", "merge"]:
                    raise RuntimeError("missing file workflow")
                reference = object.__new__(base["World"])
                reference.__dict__.update(vars(world))
                for method in ("git", "files", "merged_files"):
                    reference.__dict__.pop(method, None)
                base["is_whole"](reference, tree)
                expected.outcomes.append("passed")
            return world, check
        return prepare

    candidate = {fn.lineno: fn for fn in ast.walk(comparison_tree(Path(script).read_bytes()))
                 if isinstance(fn, ast.FunctionDef)}
    required = {}
    source = comparison_tree(Path(__file__).with_name("whole-way.py").read_bytes())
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
            # Include helpers nested in assertions, such as stopped(to_merge(world), ...).
            for nested in ast.walk(call):
                if isinstance(nested, ast.Call) and getattr(nested.func, "id", None) in helpers:
                    steps[nested.func.id, None] += 1
            if key in ("goes", "stopped") and len(call.args) == 2:
                label = call.args[int(key == "stopped")]
                if isinstance(label, ast.Constant):
                    steps[key, label.value] += 1
        required[fn.lineno] = steps

    # A helper call is evidence only when its own required steps ran inside it.
    # A prior assertion in the parent cannot satisfy a second landing.
    # Conditional and loop calls have no unconditional count. Instrument the
    # helpers themselves so every invocation must still keep its postconditions.
    calls = {node.func.id for node in ast.walk(source)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
             and node.func.id in helpers}

    def record_setup(check, definition):
        # Credit only a completed call from this exact statement on the same
        # fixture. A matching declaration alone says nothing about execution.
        def run(*args, **kwargs):
            result = check(*args, **kwargs)
            if (getattr(expected, "active", False) and len(args) == 1
                    and args[0] is expected.fixture and not kwargs):
                caller = sys._getframe(1)
                expected.setup[caller.f_code, caller.f_lineno] = definition
            return result
        return run

    def observe_edit(checks, world):
        put = getattr(world, "put", None)
        project = getattr(world, "project", None)
        if not callable(put) or not isinstance(project, (str, Path)) or not project:
            return

        def write(*args, **kwargs):
            if (len(args) != 2 or kwargs or not all(type(a) is str for a in args)
                    or not data_file(args[0])):
                return put(*args, **kwargs)
            path = Path(world.project).resolve() / args[0]
            before = path.read_bytes() if path.resolve() == path and path.is_file() else None
            result = put(*args)
            data = args[1].encode()
            expected.pending.pop(path, None)
            if (path.resolve() == path
                    and path.is_file() and path.read_bytes() == data):
                expected.pending[path] = data, (args[0], data, sys._getframe(1).f_lineno, before != data)
            return result
        checks.enter_context(patch.object(world, "put", write))

        qa = getattr(world, "qa", None)
        if callable(qa):
            def report(*args, **kwargs):
                edit = qa_edit(args[0]) if len(args) == 1 and not kwargs else None
                if not edit:
                    return qa(*args, **kwargs)
                folder = Path(world.project).resolve() / ".review/runs"
                old = {path: path.read_bytes() for path in folder.glob("qa-*/qa.json")
                       if path.resolve() == path and path.is_file()}
                result = qa(*args)
                created = {path for path in folder.glob("qa-*/qa.json")
                           if path.resolve() == path and path.is_file()
                           and old.get(path) != path.read_bytes()}
                if len(created) == 1:
                    path = created.pop()
                    if path.is_file() and path.resolve() == path:
                        data = path.read_bytes()
                        record = json.loads(data)
                        if (qa_edit(record.get("failures")) == edit
                                and record.get("counts", {}).get("fail") == len(edit[1])):
                            expected.pending[path] = data, (*edit, sys._getframe(1).f_lineno, True)
                return result
            checks.enter_context(patch.object(world, "qa", report))

        settings = getattr(world, "settings", None)
        if not callable(settings):
            return

        def configure(*args, **kwargs):
            path = Path(world.project).resolve() / ".review/land.conf"
            before = path.read_bytes() if path.resolve() == path and path.is_file() else None
            result = settings(*args, **kwargs)
            edit = setting_edit(kwargs)
            expected.pending.pop(path, None)
            if not args and edit and before is not None and path.resolve() == path and path.is_file():
                data = path.read_bytes()
                if settings_effect(before, data, edit):
                    evidence = (*edit, sys._getframe(1).f_lineno, True)
                    expected.pending[path] = (data, evidence)
            return result
        checks.enter_context(patch.object(world, "settings", configure))

    def postconditions(name, line, fn):
        code = getattr(fn, "__code__", None)
        definition = candidate.get(getattr(code, "co_firstlineno", None))
        if definition and preserves_steps(base_sources[line], definition):
            return definition
        if definition and code.co_filename == script:
            # Only trust the base planner for the actual candidate, including
            # its World implementation. The operation receipts still apply.
            if name in base["WAYS"] and name not in source_checks:
                planner = runpy.run_path(str(Path(__file__).with_name("check_reach.py")))
                if planner["inspections_added"](base_sources[line], definition):
                    selected = base["changed_ways"](Path(__file__).with_name("whole-way.py"),
                                                    Path(script), base["WAYS"], sharing=True)
                    if selected and name in selected:
                        return definition
            expanded = copy.copy(definition)
            expanded.body = []
            for statement in definition.body:
                helper = expected.setup.pop((code, statement.lineno), None)
                call = statement.value if isinstance(statement, ast.Expr) else None
                if (helper and isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                        and call.func.id == helper.name and len(call.args) == 1
                        and getattr(call.args[0], "id", None) == "world" and not call.keywords):
                    expanded.body.extend(helper.body)
                else:
                    expanded.body.append(statement)
            reference = base_sources[line]
            if verified_edits(reference, expanded, expected.changed) and preserves_steps(reference, expanded):
                return expanded
        sys.exit(f"{name}: required setup or checks missing or skipped")

    monitored = {}

    def checked_helper(key, check):
        line = base[key].__code__.co_firstlineno
        steps = required[line]

        def verify(*args, **kwargs):
            if not getattr(expected, "active", False):
                return check(*args, **kwargs)
            check_scenario_inputs(key, base[key], check, monitored, expected.inputs.invocation())
            prior = expected.asserted.copy()
            result = synchronous_result(key, check(*args, **kwargs))
            if steps - (expected.asserted - prior):
                sys.exit(f"{key}: required helper steps missing")
            postconditions(key, line, check)
            expected.asserted[key, None] += 1
            return result
        return verify

    def assertion(key, check):
        def verify(*args, **kwargs):
            if getattr(expected, "verify_result", False) and expected.active:
                index = int(key == "goes")
                actual = args[index] if len(args) > index else kwargs.get("result")
                if expected.operation_result is None or actual is not expected.operation_result:
                    sys.exit(f"{key}: assertion did not use the observed operation result")
                expected.operation_result = None
            result = synchronous_result(key, check(*args, **kwargs))
            # An exit code alone is not a verdict. Recheck the asserted outcome
            # with the base version before accepting a successful scenario.
            base[key](*args, **kwargs)
            if getattr(expected, "active", False):
                index = int(key == "stopped")
                label = args[index] if len(args) > index else kwargs["step"]
                expected.asserted[key, label] += 1
            return result
        return verify

    def published_tree(remote, branch):
        # Read the disposable bare repository independently of the candidate's
        # World methods. A successful command need not have changed anything.
        return subprocess.check_output(
            ["git", "--git-dir", remote, "rev-parse", "--verify", f"refs/heads/{branch}^{{tree}}"],
            text=True, timeout=15).strip()

    def operation(world, name, method):
        def run(*args, **kwargs):
            for path, (data, evidence) in expected.pending.items():
                if path.resolve() == path and path.is_file() and path.read_bytes() == data:
                    expected.changed.append(evidence)
            expected.pending.clear()
            start = len(expected.work)
            if name == "merge":
                remote = Path(world.remote).resolve()
                branch = world.remote_branch.split("/", 1)[1]
                before = published_tree(remote, branch)
            result = synchronous_result(name, method(*args, **kwargs))
            required = {"land": ["land.sh"], "merge": ["publish.sh"],
                        "check_work": ["autotests.sh", "review.sh", "qa.json", "report.md"]}[name]
            if name == "check_work" and (world.level in ("pr", "merge") or
                                         "pr-post.sh" in expected.work[start:]):
                required.append("pr-post.sh")
            observed = expected.work[start:]
            if not observed or observed != required[:len(observed)]:
                sys.exit(f"{name}: required operation steps missing")
            status = 0
            for index, event in enumerate(observed, start):
                if event.endswith(".sh"):
                    status = expected.exit_codes.get(index)
                    if status is None or status and index != start + len(observed) - 1:
                        sys.exit(f"{name}: unverified step outcome")
            if status != result[0] or not status and observed != required:
                sys.exit(f"{name}: result differs from observed steps")
            reports = [expected.reports[i] for i in range(start, len(expected.work))
                       if i in expected.reports]
            if reports:
                if len({file.parent for file in reports}) != 1:
                    sys.exit(f"{name}: reports from different runs")
                for file in reports:
                    text = file.read_text(encoding="utf-8")
                    if not text.strip() or (file.suffix == ".json" and not isinstance(json.loads(text), dict)):
                        sys.exit(f"{name}: incomplete report")
            if name == "merge" and not status and published_tree(remote, branch) == before:
                sys.exit("merge: no change in the published tree")
            expected.operations.append(name)
            expected.operation_result = result
            return result
        return run

    def observe_operations(checks, world):
        step = getattr(world, "step", None)
        if callable(step):
            def checked_step(*args, **kwargs):
                result = step(*args, **kwargs)
                if (type(result) is not tuple or len(result) != 2 or type(result[0]) is not int
                        or type(result[1]) is not str):
                    sys.exit("expected the script exit code and its text output")
                expected.operation_result = result
                return result
            checks.enter_context(patch.object(world, "step", checked_step))
        for method in ("land", "check_work", "merge"):
            action = getattr(world, method, None)
            if callable(action):
                checks.enter_context(patch.object(world, method, operation(world, method, action)))

    def verify_project_failure(name, original, fn, error):
        # A mutation can stop at an early assertion. Requiring all later
        # steps would reject genuine detections. Check the failing call
        # chain against the independent reference instead.
        if original is None:
            sys.exit(f"{name}: no reference for project failure")
        line = original.__code__.co_firstlineno
        verified = None
        if name in new_probes and fn.__code__.co_filename == script:
            verified = revised_failure(base_sources[line], candidate.get(fn.__code__.co_firstlineno),
                                       expected.changed)
        if verified is None:
            verified = postconditions(name, line, fn)
        frames = dict(candidate)
        frames[fn.__code__.co_firstlineno] = verified
        verify_failure_frames(name, error, script, frames, base_sources)

    # A rewritten scenario may keep the public name if its previous implementation
    # still runs under a fresh name. The parent must receive both actual outcomes.
    retained = {}
    revised = set()
    new_probes = set()
    extra = {}

    def observed(name, fn):
        reference = retained.get(name, name)
        def run(*args, **kwargs):
            try:
                return checked_call(*args, **kwargs)
            except (Exception, SystemExit):
                # The observer can reject a callback before it executes, or
                # after it returns. Neither is a confirmed product failure.
                if name not in failures:
                    errors.append(name)
                raise

        def checked_call(*args, **kwargs):
            original = None if name in revised else base["WAYS"].get(reference)
            if reference in base["WITH_EVERY_FILE"]:
                world = args[0] if args else None
                if world is None or getattr(expected, "world", None) is not world:
                    sys.exit(f"{name}: file preparation missing")
            if original:
                # The same code can read a changed global default or be called
                # with an explicit override. Check both source and project ways.
                try:
                    actual = scenario_arguments(fn, *args, **kwargs)
                    required_args = scenario_arguments(original, None)
                except (TypeError, ValueError):
                    sys.exit(f"{name}: incompatible scenario arguments")
                inputs = InputPairs((os.path.abspath(Path(__file__).with_name("whole-way.py")),
                                     os.path.abspath(script)))
                if not same_policy(name, required_args, actual, monitored, inputs):
                    sys.exit(f"{name}: scenario arguments changed")
            if original and name in source_checks:
                before = base_sources[original.__code__.co_firstlineno]
                after = candidate.get(fn.__code__.co_firstlineno)
                if not after or source_guards(before, trusted=type_builtins(original)) - source_guards(
                        after, before, type_builtins(fn)):
                    sys.exit(f"{name}: required source assertions missing")
            if original and original.__closure__:
                def bindings(callback):
                    return {k: (type(c.cell_contents), c.cell_contents)
                            for k, c in zip(callback.__code__.co_freevars, callback.__closure__ or ())}
                if bindings(original) != bindings(fn):
                    sys.exit(f"{name}: scenario parameters changed")
            if reference in base["WITH_EVERY_FILE"]:
                required_files = base["every_file"](world)
                if Counter(required_files) - Counter(expected.files):
                    raise RuntimeError(f"{name}: missing file cases")
                verify_file_changes(base, world, required_files, world.tree())
            if original:
                description = (original.__doc__ != fn.__doc__ and name in base["WAYS"]
                               and fn.__code__.co_filename == script
                               and documentation_only(ast.parse(Path(__file__).with_name("whole-way.py").read_bytes()),
                                                      ast.parse(Path(script).read_bytes()), original.__name__))
                check_scenario_inputs(name, original, fn, monitored, inputs, description=description)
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
            check_merge = reference.startswith("stops")
            if check_merge:
                before = args[0].merged_files()
            expected.inputs = inputs if original else InputPairs()
            expected.active = name != "files"
            expected.opened = set()
            expected.commands = Counter()
            expected.options = set()
            expected.work = []
            expected.reports = {}
            expected.operations = []
            expected.operation_result = None
            expected.verify_result = name in revised or name in new_probes
            expected.exit_codes = {}
            expected.executed = set()
            expected.fixture = args[0] if args else None
            expected.setup = {}
            expected.changed = []
            expected.pending = {}
            expected.asserted = Counter()
            try:
                with ExitStack() as checks:
                    if expected.active and name not in source_checks and args:
                        observe_edit(checks, args[0])
                        observe_operations(checks, args[0])
                    result = synchronous_result(name, fn(*args, **kwargs))
            except broken as error:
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
                elif name == "files":
                    if expected.outcomes != ["failed"]:
                        raise RuntimeError("failure outside the observed file workflow")
                elif "STANDARDS_PROBE_FD" in os.environ:
                    require_probe_execution(name, args[0] if args else None,
                                            os.environ.get("STANDARDS_PROBE_TARGET"), expected.executed)
                    verify_project_failure(name, original, fn, error)
                failures.append(name)
                raise
            finally:
                expected.active = False
                if name == "files":
                    expected.bisecting = False
            # A missing-activity diagnostic must never mask a callback exception.
            if name != "files" and not (expected.opened if name in source_checks else any(
                    item.endswith(".sh") for item in expected.work)):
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
                with checkpoint:
                    completed.append(name)
                    # Only independent returns are resumable. A revised pair
                    # must be checked together, including on an interrupted run.
                    if "STANDARDS_PROBE_FD" not in os.environ:
                        done = [item for item in completed if item not in retained and item not in revised
                                and item not in extra and item not in extra.values() and item not in failures]
                        pending = Path(receipt).with_suffix(".writing")
                        pending.write_text(json.dumps(done))
                        pending.replace(Path(receipt).with_suffix(".partial"))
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
        if "World" in module:
            # Successful scripts alone do not exercise the failure branches.
            # Require the actual bound method to retain the base checks too.
            method = getattr(module["World"], "step", None)
            code = getattr(method, "__code__", None)
            previous = base_sources[base["World"].step.__code__.co_firstlineno]
            current = candidate.get(getattr(code, "co_firstlineno", None))
            if not current or code.co_filename != script or not preserves_steps(previous, current):
                sys.exit("project step lost required outcome checks")
        for key in module.keys() - base.keys():
            fn = module[key]
            if not inspect.isfunction(fn) or inspect.isgeneratorfunction(fn):
                continue
            code = fn.__code__
            definition = candidate.get(getattr(code, "co_firstlineno", None))
            if (definition and definition.name == key and code.co_filename == script
                    and not definition.decorator_list and code.co_argcount == 1
                    and code.co_varnames == ("world",) and not code.co_freevars
                    and all(isinstance(item, ast.Expr) and isinstance(item.value, ast.Call)
                            for item in definition.body)):
                module[key] = record_setup(fn, definition)
        for key in calls.intersection(module):
            monitored[key] = module[key] = checked_helper(key, module[key])
        for key in ("goes", "stopped"):
            if key in module:
                monitored[key] = module[key] = assertion(key, module[key])
        if selected:
            original = module["try_all"]
            def subset(standards, only, quick):
                return original(standards, selected, quick)
            monitored["try_all"] = module["try_all"] = subset
        registry = dict(module["WAYS"])
        for name, previous in module.get("REVISED_WAYS", {}).items():
            if previous in base["WAYS"]:
                continue  # Both are ordinary protected scenarios after adoption.
            if (name not in base["WAYS"] or name in source_checks or name not in registry
                    or previous not in registry or previous in retained or previous == "files"
                    or registry[name] is registry[previous]):
                sys.exit("invalid scenario revision")
            if "STANDARDS_PROBE_FD" in os.environ:
                # A base mutation belongs to the preserved callback. Its actual
                # execution, failure frames and script are still checked below.
                if os.environ.get("STANDARDS_PROBE_ORIGINAL") == "1":
                    registry[name] = registry[previous]
                else:
                    new_probes.add(name)
            elif selected is None or name in selected or previous in selected:
                # A selective clean control still needs both versions. The
                # inherited single-worker mutation path above must stay single.
                if selected is not None:
                    for member in (name, previous):
                        if member not in selected:
                            selected.append(member)
                            extra[member] = previous if member == name else name
                retained[previous] = name
                revised.add(name)
        module["WAYS"] = registry
        module["WAYS"] = {name: observed(name, fn) for name, fn in module["WAYS"].items()}
        if "accepts_option" in module:
            monitored["accepts_option"] = module["accepts_option"] = verify_options(module["accepts_option"])
        if "command_spans" in module:
            monitored["command_spans"] = module["command_spans"] = track_commands(module["command_spans"])
        if "every_file" in module:
            monitored["every_file"] = module["every_file"] = track(module["every_file"])
        if "files_way" in module:
            monitored["files_way"] = module["files_way"] = track_execution(module["files_way"])
        monitored["halved"] = module["halved"] = observed("files", module["halved"])

    def save_results(failed):
        # Both forms of a requested control must have a unique outcome.
        # An extra control never gets independent credit or a separate retry.
        done = list(completed)
        for member, requested in extra.items():
            if any(done.count(key) + failed.count(key) != 1 for key in (member, requested)):
                return False
            if member in failed:
                failed.remove(member)
                if requested in done:
                    done.remove(requested)
                    failed.append(requested)
            else:
                done.remove(member)
        results = [sorted(done), sorted(failed)]
        if errors:
            unfinished = {extra.get(name, name) for name in errors}
            if any(failed.count(name) != 1 for name in unfinished):
                return False
            results = [sorted(done), sorted(n for n in failed if n not in unfinished),
                       sorted(unfinished)]
        Path(receipt).write_text(json.dumps(results))
        return True

    # Observe startup only. The candidate runs its normal CLI, including its entry point.
    code = 0
    sys.setprofile(entry)
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        if errors:
            if not probe:
                save_results(failures + errors)
            raise SystemExit(error.code or "Incomplete check") from error
        code = error.code
    except Exception:
        # Keep observed sibling results for a failed control batch. A crash
        # can never demonstrate detection of an injected fault.
        if errors and not probe:
            try:
                save_results(failures + errors)
            except OSError:
                pass  # The missing receipt fails the batch. Keep the original exception.
        raise
    finally:
        sys.setprofile(None)
    if errors:
        sys.exit("Candidate suppressed a check exception")
    if not save_results(list(failures)):
        sys.exit(code or "missing original or revised scenario")
    sys.exit(code)


if __name__ == "__main__":
    if sys.flags.optimize:
        sys.exit("Cannot verify assertions with Python optimization enabled")
    observe(sys.argv[2], sys.argv[3:], sys.argv[1])
