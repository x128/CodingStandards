"""Select candidate scenarios only when their dependencies are statically recoverable."""
import ast
import builtins
import copy
import re
import sys
import symtable
import tokenize
from pathlib import Path


def local_inspection(stmt):
    if isinstance(stmt, ast.Assert):
        if stmt.msg is not None and not isinstance(stmt.msg, ast.Constant):
            return False
        call = stmt.test
        if isinstance(call, ast.Compare) and len(call.ops) == 1:
            left, right = call.left, call.comparators[0]
            if isinstance(left, ast.Constant):
                call = right
            elif isinstance(right, ast.Constant):
                call = left
    elif isinstance(stmt, ast.Expr):
        call = stmt.value
    else:
        return False
    if not isinstance(call, ast.Call):
        return False
    if (call.keywords or not isinstance(call.func, ast.Attribute)
            or getattr(call.func.value, "id", None) != "world"
            or not all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in call.args)):
        return False
    words = tuple(a.value for a in call.args)
    if call.func.attr == "shell" and len(words) == 1 and words[0].startswith("git "):
        words = tuple(words[0].split(" "))
    elif call.func.attr == "git":
        words = ("git", *words)
    else:
        return False
    return words in {("git", "ls-files"), ("git", "rev-parse", "HEAD"),
                     ("git", "status", "--porcelain")}

def only_assertion_messages(before, after):
    """Literal failure messages cannot change a successful scenario's operations."""
    if not before or not after:
        return False

    # Skip the command fallback only for known read-only calls.
    for node in ast.walk(before):
        if isinstance(node, ast.Attribute) and node.attr in {"git", "shell", "step"}:
            if not any(isinstance(call, ast.Call) and call.func is node
                       and local_inspection(ast.Expr(value=call)) for call in ast.walk(before)):
                return False

    def operations(fn):
        fn = copy.deepcopy(fn)
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assert) and isinstance(node.msg, ast.Constant)
                    and isinstance(node.msg.value, str)):
                node.msg = None
        return ast.dump(fn)

    return operations(before) == operations(after)


def inspections_added(before, after):
    """Allow only extra literal reads. Every existing statement must stay in order."""
    before, after = copy.copy(before), copy.copy(after)
    for fn in (before, after):
        if ast.get_docstring(fn, clean=False) is not None:
            fn.body = fn.body[1:]
    if len(before.body) >= len(after.body):
        return False
    kept = copy.copy(after)
    kept.body = []
    for statement in after.body:
        index = len(kept.body)
        if index < len(before.body) and ast.dump(statement) == ast.dump(before.body[index]):
            kept.body.append(statement)
        elif not local_inspection(statement):
            return False
    return ast.dump(before) == ast.dump(kept)


def appended_observations(before, after):
    """Only direct observations after a complete, unchanged callback body."""
    if not isinstance(before, ast.FunctionDef) or not isinstance(after, ast.FunctionDef):
        return False
    kept = copy.copy(after)
    kept.body = after.body[:len(before.body)]
    if ast.dump(kept) != ast.dump(before) or len(kept.body) == len(after.body):
        return False
    scope = symtable.symtable(ast.unparse(before), "<callback>", "exec").get_children()[0]
    local = set(scope.get_locals())
    for stmt in after.body[len(before.body):]:
        if local_inspection(stmt) and "world" in scope.get_parameters():
            continue
        if not isinstance(stmt, ast.Assert) or (stmt.msg is not None and not isinstance(stmt.msg, ast.Constant)):
            return False
        # Identity tests never call user-defined equality or truth methods.
        test = stmt.test
        if isinstance(test, ast.Constant):
            continue
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1
                and isinstance(test.ops[0], (ast.Is, ast.IsNot))
                and isinstance(test.left, ast.Name) and test.left.id in local
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None):
            return False
    return True


def changed_ways(previous, candidate, ways, text_probes=(), *, sharing=False):
    """Repeat only isolated scenario bodies and their callers. None means the full second pass."""
    def names(node):
        return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)} | {
            part.attr for part in ast.walk(node) if isinstance(part, ast.Attribute)}

    read_methods = {"read_text", "read_bytes", "open", "read", "readlines", "readline"}
    # Only the gate manages whole snapshots, receipts and mutation targets.
    # Scenario reads use a project path or the registered source inspection.
    # Describe the input of each controller, not an exemption for its body.
    gate_inputs = {
        "main": ("Path(options.result)",),
        "snapshot_key": ("path",), "verified_faults": ("record",), "checked": ("record",),
        "broken": ("path",), "reference_inputs": ("path", "script"), "shell_inputs": ("path",),
        "prove": ("target",), "asks_of_user": ("Path(lib, name)",),
        "same": ("Path(one, name)", "Path(other, name)", "first", "two"),
        "cases_of": ('Path(standards, "templates/review/lib/selftest.sh")',),
        "run_candidate": ("receipt", 'receipt.with_suffix(".partial")'),
        "run_gate": ("original", "Path(its_check)", "record"),
    }
    fixture_paths = {ast.dump(ast.parse(expr, mode="eval").body) for expr in (
        "Path(world.shown)", "Path(world.project, path)", "Path(world.lib, name)",
        'Path(world.project, ".review/land.conf")')}
    text_inputs = {ways[name].__name__ for name in text_probes if name in ways}

    def signature(fn):
        # Literal output adds no input, unless print is rebound.
        fn = copy.copy(fn)
        fn.body = [stmt for stmt in fn.body if not (
            isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
            and getattr(stmt.value.func, "id", None) == "print"
            and not stmt.value.keywords
            and all(isinstance(arg, ast.Constant) for arg in stmt.value.args))]
        return ast.dump(fn)

    source = Path(__file__).with_name("whole-way.py").read_text(encoding="utf-8")
    base = {node.name: node for node in ast.parse(source).body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef))}

    def split(path):
        with tokenize.open(path) as file:
            if file.encoding.lower() not in ("utf-8", "utf-8-sig"):
                return None
            source = file.read()
        module = ast.parse(source, path)
        if any(isinstance(item, ast.Constant) and item.value == "__main__"
               for statement in module.body if not isinstance(statement, ast.If)
               for item in ast.walk(statement)):
            return None
        # Certify the complete uses of module paths, not path fragments that
        # can become input to a different file operation in a surrounding call.
        # The gate is a distinct invocation, not part of a scenario replay.
        safe_statements = {
            ast.dump(ast.parse(statement).body[0])
            for statement in (
                'spec = importlib.util.spec_from_file_location(name, path)',
                'module = importlib.util.module_from_spec(spec)',
                'add(str(path.lstat().st_mode).encode())',
                'return (os.fstat(first.fileno()).st_mode == os.fstat(two.fileno()).st_mode'
                ' and first.read() == two.read())',
                'HERE = os.path.dirname(os.path.abspath(__file__))',
                'shutil.copy(os.path.join(HERE, "stand-ins/gh"), bin_folder)',
                'workers = load(os.path.join(HERE, "check_workers.py"), "workers")',
                'parser.add_argument("--standards", default=os.path.dirname(HERE))',
                'context = runpy.run_path(str(Path(__file__).with_name("selftest_context.py")))',
                'planner = runpy.run_path(str(Path(__file__).with_name("check_reach.py")))',
                'observer = Path(__file__).with_name("observe_checks.py").resolve()',
                'return snapshot_key([root, HERE, Path(checker).parent], json.dumps(faults, sort_keys=True))',
            )}
        # Module loaders expose file origins and can execute arbitrary code.
        # Only the gate's explicit fixture loader needs that capability.
        loaders = {alias.asname or alias.name.split(".")[0] for stmt in module.body
                   if isinstance(stmt, ast.Import) for alias in stmt.names
                   if alias.name in {"importlib.util", "runpy"}}
        for part in module.body:
            if isinstance(part, ast.FunctionDef) and part.name == "run_gate":
                continue
            exempt = set()
            # The installed fixture excludes the external driver. A candidate
            # must retain this exact function to claim the same project.
            if isinstance(part, ast.FunctionDef) and part.name == "project_ignores":
                if part.name not in base or ast.dump(part) != ast.dump(base[part.name]):
                    return None
                exempt.update(node for node in ast.walk(part)
                              if isinstance(node, ast.Constant) and node.value == "whole-way.py")
            if isinstance(part, ast.FunctionDef) and part.name == "prove":
                for arg, value in zip(reversed(part.args.args), reversed(part.args.defaults)):
                    if arg.arg == "check" and ast.dump(value) == ast.dump(
                            ast.parse("os.path.abspath(__file__)", mode="eval").body):
                        exempt.update(ast.walk(value))
            for node in ast.walk(part):
                if node in exempt:
                    continue
                if isinstance(node, (ast.Assign, ast.Expr, ast.Return)) and ast.dump(node) in safe_statements:
                    exempt.update(ast.walk(node))
                elif isinstance(node, ast.Name) and node.id in loaders:
                    return None
                elif isinstance(node, ast.Attribute) and node.attr in {
                        "stat", "lstat", "fstat", "getsize", "getmtime", "getctime", "find_spec"}:
                    return None
                elif isinstance(node, ast.Name) and node.id in {"HERE", "__file__"}:
                    return None
                elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
                      and node.value.endswith("whole-way.py")):
                    return None
        # Argument converters may open streams. Only the reviewed parser
        # construction belongs to the command line, never a scenario.
        parser_modules = {a.asname or a.name for stmt in module.body if isinstance(stmt, ast.Import)
                          for a in stmt.names if a.name == "argparse"}
        for part in module.body:
            refs = {node for node in ast.walk(part) if isinstance(node, ast.Name) and node.id in parser_modules}
            if not refs:
                continue
            if not isinstance(part, ast.FunctionDef) or part.name != "main":
                return None
            constructors = {node.func.value for node in ast.walk(part) if isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute) and node.func.attr == "ArgumentParser"}
            if refs - constructors or signature(part) != signature(base["main"]):
                return None
        # Only known filesystem operations belong to the fixture. Passing the
        # module itself or reaching process launchers invalidates the proof.
        os_names = {a.asname or a.name for stmt in module.body if isinstance(stmt, ast.Import)
                    for a in stmt.names if a.name == "os"}
        allowed = {"chmod", "environ", "fsencode", "fstat", "getcwd", "listdir", "makedirs",
                   "path", "readlink", "remove", "rename", "replace", "symlink", "walk"}
        direct = {node.value for node in ast.walk(module) if isinstance(node, ast.Attribute)
                  and node.attr in allowed}
        for node in ast.walk(module):
            if isinstance(node, ast.Name) and node.id in os_names and node not in direct:
                return None
            if isinstance(node, ast.Attribute) and node.attr in {"os", "argv", "orig_argv"}:
                return None
        # External commands can read arbitrary files, including the checker.
        # Only the existing fixture and child launcher own that capability.
        processes = {a.asname or a.name for stmt in module.body if isinstance(stmt, ast.Import)
                     for a in stmt.names if a.name == "subprocess"}
        for part in module.body:
            if isinstance(part, ast.ImportFrom) and part.module == "subprocess":
                return None
            if isinstance(part, ast.FunctionDef) and part.name == "run_candidate":
                continue
            if isinstance(part, ast.ClassDef) and part.name == "World":
                if any(names(member) & processes for member in part.body
                       if getattr(member, "name", None) not in {"git", "shell", "step", "tree"}):
                    return None
            elif names(part) & processes:
                # A subprocess exception class in a handler cannot launch a
                # command. Keep every other module reference disqualifying.
                exceptions = set()
                for handler in ast.walk(part):
                    if not isinstance(handler, ast.ExceptHandler):
                        continue
                    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
                    exceptions.update(t.value for t in types if isinstance(t, ast.Attribute)
                                      and t.attr == "SubprocessError" and isinstance(t.value, ast.Name))
                if any((isinstance(n, ast.Name) and n.id in processes and n not in exceptions)
                       or (isinstance(n, ast.Attribute) and n.attr in processes) for n in ast.walk(part)):
                    return None
        # The entry point may dispatch the gate and select a mode. Never assume
        # an additional read in it is independent of the checker itself.
        for part in module.body:
            if isinstance(part, ast.FunctionDef) and part.name == "main":
                if names(part) & {"read_text", "read_bytes", "readlines", "readline"}:
                    return None
        # A scan can reach the source without any module or filename reference.
        # Only known non-Python patterns and the fixture directories are bounded.
        scans = {"rglob", "glob", "iterdir", "walk", "scandir", "listdir"}
        bounded = {ast.dump(ast.parse(expr, mode="eval").body) for expr in (
            'lib.glob("*.sh")', 'os.listdir(runs)', 'os.listdir(world.lib)', 'os.listdir(lib)',
            'os.walk(os.path.join(author, folder))', 'os.walk(os.path.join(standards, folder))',
            'os.walk(root, onerror=failed)')}
        direct = {node.func for node in ast.walk(module) if isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Attribute) and node.func.attr in scans
                  and (ast.dump(node) in bounded or (node.func.attr == "walk"
                       and getattr(node.func.value, "id", None) == "ast"))}
        if any(isinstance(node, ast.Attribute) and node.attr in scans and node not in direct
               for node in ast.walk(module)):
            return None
        # Tracebacks include the physical source line. Only the original diagnostic
        # on an already failed file batch uses this without deciding its outcome.
        for part in module.body:
            if "format_exception" in names(part) and ast.dump(part) != ast.dump(base["halved"]):
                return None
        # Format fields can inspect source positions without an attribute node.
        if names(module) & {"format", "format_map", "__code__", "__traceback__"}:
            return None
        # An unchanged case omitted from a partial replay can set up shared
        # process state for the changed case. Inspect both entire modules.
        if names(module) & {"chdir", "fchdir", "putenv", "unsetenv", "umask", "chroot", "dup2"}:
            return None
        # Inspect reads even for identical syntax. A caller constructing
        # its own path can observe a spelling-only change in the checker.
        definitions = {fn.name: fn for fn in module.body if isinstance(fn, ast.FunctionDef)}
        text_helpers = set(text_inputs)
        for key in text_inputs & definitions.keys():
            text_helpers.update(names(definitions[key]) & definitions.keys())
        for part in module.body:
            key = getattr(part, "name", None)
            # A local variable named file is not proof of what it reads.
            # Only a lexical binding to a checked Path.open may supply the stream.
            reads = set()
            for block in ast.walk(part):
                if not isinstance(block, ast.With) or len(block.items) != 1:
                    continue
                item = block.items[0]
                opened = item.context_expr
                if (getattr(item.optional_vars, "id", None) != "file" or not isinstance(opened, ast.Call)
                        or getattr(opened.func, "attr", None) != "open"):
                    continue
                body = [node for statement in block.body for node in ast.walk(statement)]
                if any(isinstance(node, ast.Name) and node.id == "file"
                       and not isinstance(node.ctx, ast.Load) for node in body):
                    return None
                reads.update(node for node in body if isinstance(node, ast.Attribute)
                             and getattr(node.value, "id", None) == "file" and node.attr == "read")
            # A temporary stream can consume a copy through iteration or any
            # binary reader. Only the receipt writer needs a named stream.
            writers = set()
            for block in ast.walk(part):
                if not isinstance(block, ast.With) or len(block.items) != 1:
                    continue
                item = block.items[0]
                if (ast.unparse(item.context_expr) == "tempfile.NamedTemporaryFile(dir=root, delete=False)"
                        and getattr(item.optional_vars, "id", None) == "out"
                        and len(block.body) == 1 and ast.unparse(block.body[0]) == "out.write(identity)"
                        and all(isinstance(n.ctx, ast.Store) or isinstance(parent, ast.Attribute)
                                and parent.attr in {"name", "write"}
                                for parent in ast.walk(part) for n in ast.iter_child_nodes(parent)
                                if isinstance(n, ast.Name) and n.id == "out")):
                    writers.add(item.context_expr.func)
            calls = {node.func: node for node in ast.walk(part) if isinstance(node, ast.Call)}
            for node in ast.walk(part):
                if (isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "tempfile"
                        and node.attr not in {"TemporaryDirectory", "mkdtemp"} and node not in writers):
                    return None
                if isinstance(node, ast.Name) and node.id == "open":
                    return None
                if not isinstance(node, ast.Attribute) or node.attr not in read_methods:
                    continue
                if node not in calls:
                    return None
                path = node.value
                constructor = isinstance(path, ast.Call) and getattr(path.func, "id", None) == "Path"
                if node.attr == "open" and not constructor:
                    return None
                if node in reads:
                    continue
                if any(ast.dump(path) == ast.dump(ast.parse(expr, mode="eval").body)
                       for expr in gate_inputs.get(key, ())):
                    continue
                if ast.dump(path) in fixture_paths:
                    # A receiver alone proves nothing about who bound its variables
                    # or the mode of open. Require the reviewed fixture operation.
                    if key not in base or signature(part) != signature(base[key]):
                        return None
                    continue
                if not constructor or len(path.args) != 1 or path.keywords:
                    return None
                arg = getattr(path.args[0], "id", None)
                if key in text_helpers and arg in {"text", "script", "shared"}:
                    # A registered reader can be handed an unrelated path by
                    # another caller, even before the scenario dispatch.
                    if key not in base or signature(part) != signature(base[key]):
                        return None
                    if key not in text_inputs and any(
                            key in names(caller) and getattr(caller, "name", None) not in text_inputs
                            for caller in module.body):
                        return None
                    continue
                if key in {"World", "write"} and arg in {"path", "meta"}:
                    # Check the method binding the path, not the spelling of
                    # the local variable. Other methods may change independently.
                    method = next((fn for fn in part.body if isinstance(fn, ast.FunctionDef)
                                   and node in ast.walk(fn)), None) if key == "World" else part
                    if method is None or key not in base:
                        return None
                    trusted = base[key] if key == "write" else next((
                        fn for fn in base[key].body if isinstance(fn, ast.FunctionDef)
                        and fn.name == method.name), None)
                    if trusted is None or signature(method) != signature(trusted):
                        return None
                    continue
                return None
        # A file descriptor belongs to the entire interpreter. An omitted
        # callback can close or move it even when the changed callback only reads.
        if names(module) & {"close", "closerange", "dup", "fdopen", "lseek", "set_inheritable",
                            "set_blocking", "ftruncate", "readv", "writev"}:
            return None
        # Interpreter settings survive between callbacks. Allow the checker's
        # direct metadata reads, diagnostics and exit, but no escaping module.
        runtime = {a.asname or a.name for stmt in module.body if isinstance(stmt, ast.Import)
                   for a in stmt.names if a.name == "sys"}
        safe = {node.value for node in ast.walk(module) if isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Load)
                and node.attr in {"version", "executable", "exit"}}
        # Reading the optimization level exposes neither sys nor its flags.
        safe.update(node.value.value for node in ast.walk(module)
                    if isinstance(node, ast.Attribute) and node.attr == "optimize"
                    and isinstance(node.ctx, ast.Load)
                    and isinstance(node.value, ast.Attribute) and node.value.attr == "flags"
                    and isinstance(node.value.value, ast.Name) and node.value.value.id in runtime)
        # An identity check neither invokes nor exposes the output stream.
        safe.update(test.left.value for test in ast.walk(module)
                    if isinstance(test, ast.Compare) and len(test.ops) == 1
                    and isinstance(test.ops[0], ast.Is)
                    and isinstance(test.left, ast.Attribute) and test.left.attr == "stdout"
                    and isinstance(test.comparators[0], ast.Constant)
                    and test.comparators[0].value is None)
        safe.update(kw.value.value for call in ast.walk(module) if isinstance(call, ast.Call)
                    and getattr(call.func, "id", None) == "print" for kw in call.keywords
                    if kw.arg == "file" and isinstance(kw.value, ast.Attribute)
                    and kw.value.attr == "stderr")
        safe.update(node.targets[0].value for node in ast.walk(module)
                    if isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Attribute)
                    and node.targets[0].attr == "dont_write_bytecode"
                    and isinstance(node.value, ast.Constant) and node.value.value is True)
        # Writes in an omitted callback can affect every later callback.
        # Only the fixture's own bound methods may write its fields.
        # A free function can be passed any object, including a shared class.
        constructors = {call.func for call in ast.walk(module) if isinstance(call, ast.Call)}
        if any(isinstance(node, ast.Name) and node.id == "World" and node not in constructors
               for node in ast.walk(module)):
            return None
        scopes = symtable.symtable(source, str(path), "exec").get_children()
        # A shared history belongs to one run. Never assume a scenario
        # can mutate it safely or that it can escape into another callback.
        if any("Snapshot" in names(part) and getattr(part, "name", None) not in
               {"World", "try_all"} for part in module.body):
            return None
        methods = {(method.get_lineno(), method.get_name())
                   for cls in scopes if cls.get_type() == "class" and cls.get_name() in {"World", "Snapshot"}
                   for method in cls.get_children() for symbol in method.get_symbols()
                   if symbol.get_name() == "self" and symbol.is_parameter()
                   and not symbol.is_assigned() and not symbol.is_imported()}

        def private_writes(node, bound=False):
            # A nested definition may shadow a method's receiver.
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bound = (isinstance(node, ast.FunctionDef) and not node.decorator_list
                         and (node.lineno, node.name) in methods and not node.args.posonlyargs
                         and len(node.args.args) > len(node.args.defaults)
                         and node.args.args[0].arg == "self")
            if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
                return node.value in safe or bound and getattr(node.value, "id", None) == "self"
            return all(private_writes(child, bound) for child in ast.iter_child_nodes(node))

        if not private_writes(module):
            return None
        # Treat aliases as possible writers. These direct reads cannot leak the mapping.
        reads = set()
        for node in ast.walk(module):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                reads.add(node.value)
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"items", "get", "copy"}:
                    reads.add(node.func.value)
                if isinstance(node.func, ast.Name) and node.func.id == "dict":
                    reads.update(node.args)
        if any(isinstance(node, ast.Attribute) and node.attr in {"environ", "environb"}
               and node not in reads for node in ast.walk(module)):
            return None
        # Indirect lookup can hide a second caller of a changed helper.
        if names(module) & {"globals", "locals", "vars", "eval", "exec", "__import__",
                            "setattr", "delattr", "__class__"}:
            return None
        # A diagnostic can name the exception class without passing the
        # class object to another function or inspecting the checker.
        labels = {node for fn in module.body if isinstance(fn, ast.FunctionDef)
                  and fn.name in {"report_exception", "prove", "gate"}
                  for field in ast.walk(fn) if isinstance(field, ast.FormattedValue)
                  for node in (field.value,)
                  if isinstance(node, ast.Attribute) and node.attr == "__name__"
                  and isinstance(node.value, ast.Call) and len(node.value.args) == 1
                  and getattr(node.value.args[0], "id", None) == "error"
                  and not node.value.keywords and getattr(node.value.func, "id", None) == "type"}
        label_types = {node.value.func for node in labels}
        if any((isinstance(node, ast.Name) and node.id == "type" and node not in label_types)
               or (isinstance(node, ast.Attribute) and node.attr == "type") for node in ast.walk(module)):
            return None
        # A computed attribute can resolve a scenario or helper by name. Allow only
        # static metadata reads used by the parser and the checker itself.
        metadata = {node.func for node in ast.walk(module)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "getattr" and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in {"attr", "SHELL_PROBES"}}
        for node in ast.walk(module):
            if isinstance(node, (ast.Global, ast.Nonlocal)):
                return None
            # Implicit module bindings can expose mutable state shared by all cases.
            if isinstance(node, ast.Name) and node.id.startswith("__") and node.id not in {
                    "__name__", "__file__", "__doc__"}:
                return None
            if isinstance(node, ast.Name) and node.id in runtime and node not in safe:
                return None
            if isinstance(node, ast.Name) and node.id == "getattr" and node not in metadata:
                return None
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                # An omitted callback may change interpreter state through another
                # module even if the changed callback never imports it. Restrict
                # partial replay to the checker imports covered by this analysis.
                known = {"argparse", "ast", "shlex", "concurrent.futures", "fnmatch", "hashlib",
                         "importlib.util", "pathlib", "types", "json", "os", "re",
                         "shutil", "runpy", "subprocess", "sys", "tempfile"}
                if isinstance(node, ast.ImportFrom):
                    known.update(("threading", "traceback"))
                modules = ([node.module] if isinstance(node, ast.ImportFrom)
                           else [alias.name for alias in node.names])
                if node not in module.body or not known.issuperset(modules):
                    return None
                # A member imported under another name can hide a process
                # writer in an omitted callback. Only known constructors
                # have a direct binding that the checks below understand.
                if isinstance(node, ast.ImportFrom):
                    direct = {("pathlib", "Path"), ("types", "SimpleNamespace"),
                              ("threading", "Lock"), ("traceback", "format_exception")}
                    if node.level or any(alias.asname or (node.module, alias.name) not in direct
                                         for alias in node.names):
                        return None
            if isinstance(node, ast.Attribute):
                if node in labels:
                    continue
                # Frame, traceback and code-object metadata expose line
                # positions even when compilation gives identical syntax.
                if node.attr.startswith(("_", "tb_", "co_", "f_")) or node.attr in {
                        "f_globals", "import_module", "getmodule", "_getframe", "currentframe"}:
                    return None
                if node.attr in {"sys", "modules", "attrgetter", "methodcaller"}:
                    return None
        # Module self-reference lets a scenario dispatch by a computed name.
        if any("__name__" in {node.id for node in ast.walk(part) if isinstance(node, ast.Name)}
               for part in module.body if not isinstance(part, ast.If)):
            return None
        functions, imports, shared, order = {}, set(), [], []
        # Preserve execution order, including the position of declarations relative to
        # registry construction and main(). Only the import preamble may gain imports.
        preamble = True
        for index, part in enumerate(module.body):
            if index and not isinstance(part, (ast.Import, ast.ImportFrom)):
                preamble = False
            if isinstance(part, ast.If) and part is not module.body[-1]:
                return None
            if isinstance(part, ast.FunctionDef) and not (part.decorator_list or part.returns
                    or part.args.defaults or part.args.kwonlyargs or getattr(part, "type_params", ())
                    or any(arg.annotation for arg in ast.walk(part.args) if isinstance(arg, ast.arg))):
                if part.name in functions:
                    return None
                functions[part.name] = part
                order.append(("binding", part.name))
            elif (isinstance(part, ast.Assign) and len(part.targets) == 1
                  and isinstance(part.targets[0], ast.Name) and isinstance(part.value, ast.Dict)
                  and all(isinstance(item, (ast.Dict, ast.Tuple, ast.Constant, ast.Load))
                          for item in ast.walk(part.value))):
                key = part.targets[0].id
                if key in functions:
                    return None
                functions[key] = part
                order.append(("binding", key))
            elif (isinstance(part, ast.Import) and len(part.names) == 1
                  and not part.names[0].asname and part.names[0].name in sys.modules
                  and part.names[0].name in getattr(sys, "stdlib_module_names", ())):
                if not preamble or part.names[0].name in imports:
                    return None
                imports.add(part.names[0].name)
                order.append(("import", part.names[0].name))
            else:
                shared.append(part)
                order.append(("shared", ast.dump(part)))
        return functions, imports, shared, order, module

    old, new = split(previous), split(candidate)
    if not old or not new:
        return None
    left, before, common, original, prior_module = old
    right, after, updated, current, new_module = new
    additions = {}
    if len(common) != len(updated):
        return None
    for old_part, new_part in zip(common, updated):
        if ast.dump(old_part) == ast.dump(new_part):
            continue
        def registry(part):
            return (isinstance(part, ast.Assign) and len(part.targets) == 1
                    and getattr(part.targets[0], "id", None) == "WAYS"
                    and isinstance(part.value, ast.Dict))
        if additions or not registry(old_part) or not registry(new_part):
            return None
        # Removing only fresh direct registrations must restore the exact old
        # registry, including factory calls, unpacking and the order of entries.
        for key, value in zip(new_part.value.keys, new_part.value.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value not in ways:
                if (not key.value or key.value == "files" or key.value.startswith("-")
                        or key.value in additions or not isinstance(value, ast.Name)
                        or value.id not in right or value.id in left
                        or not isinstance(right[value.id], ast.FunctionDef)
                        or right[value.id].lineno >= new_part.lineno):
                    return None
                additions[key.value] = value.id
        if not additions:
            return None
        clean = copy.deepcopy(new_part)
        for i in reversed(range(len(clean.value.keys))):
            key = clean.value.keys[i]
            if isinstance(key, ast.Constant) and key.value in additions:
                del clean.value.keys[i], clean.value.values[i]
        if ast.dump(clean) != ast.dump(old_part):
            return None
        current[current.index(("shared", ast.dump(new_part)))] = ("shared", ast.dump(old_part))
    if not before <= after:
        return None
    existing = set(original)
    if original != [entry for entry in current if entry[0] == "shared" or entry in existing]:
        return None
    changed = {k for k in right if k not in left or ast.dump(left[k]) != ast.dump(right[k])}

    def referenced(scope):
        # A class body can read a global before binding the same name locally.
        class_body = scope.get_type() == "class"
        refs = {item.get_name() for item in scope.get_symbols()
                if item.is_referenced() and (item.is_global() or class_body)}
        for child in scope.get_children():
            refs.update(referenced(child))
        return refs

    def affected_callbacks():
        references = {part: referenced(symtable.symtable(ast.unparse(part), "<fixture>", "exec"))
                      for part in new_module.body}
        affected = changed.copy()
        while True:
            readers = {fn.name for fn in new_module.body
                       if isinstance(fn, ast.FunctionDef) and references[fn] & affected}
            if readers <= affected:
                break
            affected.update(readers)
        for part in new_module.body:
            if isinstance(part, ast.FunctionDef) and part.name in readers:
                continue
            if isinstance(part, ast.Assign) and getattr(part.targets[0], "id", None) in {"WAYS", "SETTINGS"}:
                continue
            if references[part] & affected:
                return None
        # Every changed path must end in a registered callback. A reader
        # shared with the runner (including the separate files check) is
        # not covered by selecting the registered callbacks alone.
        callbacks = {label: fn.__qualname__.split(".")[0] for label, fn in ways.items()}
        called = {name for part, refs in references.items()
                  if isinstance(part, ast.FunctionDef) and part.name in readers
                  for name in refs if name != part.name}
        if readers - called - set(callbacks.values()):
            return None
        return [label for label, name in callbacks.items() if name in affected] or None

    # Project settings are data for the disposable project. A factory
    # captures its arguments, so include every callback made by a reader,
    # even when some invocations take another branch.
    if changed == {"SETTINGS"} and not additions:
        def project_shape(module):
            clone = copy.deepcopy(module)
            tables = [part for part in clone.body if isinstance(part, ast.Assign)
                      and len(part.targets) == 1 and getattr(part.targets[0], "id", None) == "SETTINGS"]
            if len(tables) != 1 or not isinstance(tables[0].value, ast.Dict):
                return None
            table = tables[0].value
            for value in table.values:
                if not isinstance(value, ast.Constant) or type(value.value) is not str:
                    return None
                if re.fullmatch(r"[a-zA-Z0-9_.-]+", value.value):
                    value.value = "fixture"
            return ast.dump(clone)

        trusted = project_shape(ast.parse(source))
        if not trusted or any(project_shape(m) != trusted for m in (prior_module, new_module)):
            return None
        return affected_callbacks()

    def fixture_shape(module):
        # Keep the installed call graph, destinations, operations and assertions
        # exact. Only private data inside existing fixture calls may differ.
        def data_literal(node):
            return isinstance(node, ast.Constant) and type(node.value) is str and node.value.strip()

        def document(name):
            path = Path(name)
            return (not path.is_absolute() and (path.parent == Path("src") or path.suffix in {".txt", ".md"})
                    and all(not part.startswith(".") for part in path.parts))

        module = copy.deepcopy(module)
        direct = {fn.__name__ for fn in ways.values()}
        for definition in module.body:
            if not isinstance(definition, ast.FunctionDef) or definition.name not in direct:
                continue
            for statement in definition.body:
                if not isinstance(statement, ast.Expr):
                    continue
                call = statement.value
                if not isinstance(call, ast.Call):
                    continue
                method = ast.unparse(call.func)
                if method == "world.settings" and not call.args:
                    for setting in call.keywords:
                        if (setting.arg and data_literal(setting.value)
                                and re.fullmatch("[0-9]+", setting.value.value)):
                            setting.value.value = "0"
                if call.keywords:
                    continue
                if (method == "world.put" and len(call.args) == 2
                        and all(map(data_literal, call.args)) and document(call.args[0].value)):
                    call.args[1].value = "private fixture data"
                if method == "world.qa" and len(call.args) == 1 and isinstance(call.args[0], ast.List):
                    for case in call.args[0].elts:
                        if isinstance(case, ast.Dict):
                            for key, value in zip(case.keys, case.values):
                                if data_literal(key) and key.value == "what" and data_literal(value):
                                    value.value = "private failure description"
        return ast.dump(module)

    if additions or changed:
        # Even an existing scenario may be called through a second name.
        # Only the original dispatchers may read the callback dictionary.
        for node in [*updated, *right.values(), *left.values()]:
            if not any(isinstance(n, ast.Name) and n.id == "WAYS" and isinstance(n.ctx, ast.Load)
                       for n in ast.walk(node)):
                continue
            if (not isinstance(node, ast.FunctionDef)
                    or node.name not in {"try_way", "try_all", "run_gate", "main"}
                    or node.name not in base or ast.dump(node) != ast.dump(base[node.name])):
                return None
    # When the entire runner matches the reviewed one apart from fixture
    # bytes, a pre-existing command in that fixture is not a new effect.
    # Require the registry to be the only reference to each edited function.
    dispatchers = {"try_way", "try_all", "gate", "run_gate", "main", "prove"}
    # Assignments, decorators and class bodies can capture a dispatcher
    # without any reference to its original name in the calling function.
    entry = ast.dump(ast.parse('if __name__ == "__main__": main()').body[0])
    def external_dispatch(module):
        return any(names(part) & dispatchers and ast.dump(part) != entry
                   for part in module.body if not (isinstance(part, ast.FunctionDef)
                                                   and part.name in dispatchers))

    if changed and not additions and changed <= {fn.__name__ for fn in ways.values()}:
        if external_dispatch(prior_module) or external_dispatch(new_module):
            return None
        # An unchanged callback may already perform complex setup. When
        # only observations follow it, that setup gains no new effects.
        # Require the entire installed runner, including dispatch and helpers.
        direct = not any(names(part) & changed for part in new_module.body
                         if not (isinstance(part, ast.Assign) and len(part.targets) == 1
                                 and getattr(part.targets[0], "id", None) == "WAYS"))
        installed = ast.parse(source)
        if (ast.dump(prior_module) == ast.dump(installed)
                and all(k in left and appended_observations(left[k], right[k]) for k in changed)):
            return affected_callbacks()
        trusted = fixture_shape(installed)
        if direct and all(fixture_shape(module) == trusted for module in (prior_module, new_module)):
            return [name for name, fn in ways.items() if fn.__name__ in changed]

    added = after - before
    if added & (left.keys() | right.keys()) or (not changed and original != current):
        return None
    # A writer can change the behaviour of readers that never call it.
    tables = {key for key, binding in right.items() if isinstance(binding, ast.Assign)}
    globals_read = tables.copy()
    # Ask Python which names each shared statement binds, including unpacking
    # and assignments inside expressions. A later constant cannot erase a writer.
    for part in common:
        if isinstance(part, (ast.Assign, ast.AnnAssign)) and isinstance(part.value, ast.Constant):
            continue
        # A tuple of literals cannot carry mutable state between scenarios.
        # Other assignments to the same name still contribute their own bindings.
        if (isinstance(part, ast.Assign) and len(part.targets) == 1
                and isinstance(part.targets[0], ast.Name) and isinstance(part.value, ast.Tuple)
                and all(isinstance(item, ast.Constant) for item in part.value.elts)):
            continue
        scope = symtable.symtable(ast.unparse(part), "<shared>", "exec")
        globals_read.update(item.get_name() for item in scope.get_symbols()
                            if item.get_name() != getattr(part, "name", None)
                            and (item.is_assigned() or item.is_declared_global()))
    # A table is read-only only if no callback can mutate or leak it.
    # Check every use, including callbacks omitted from the second pass.
    def read_only(revision):
        flat = {key for key, binding in revision.items() if isinstance(binding, ast.Assign)
                and not any(isinstance(item, ast.Dict)
                            for value in binding.value.values for item in ast.walk(value))}
        for body in [*common, *revision.values()]:
            reads = {call.func.value for call in ast.walk(body)
                     if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                     and call.func.attr in {"items", "keys", "values"}}
            flat.difference_update(node.id for node in ast.walk(body) if isinstance(node, ast.Name)
                                   and isinstance(node.ctx, ast.Load) and node not in reads)
        return flat

    flat = read_only(right) & (read_only(left) | (tables - left.keys()))
    # A process-wide change can affect later workers even without a call edge.
    # Inspect removed effects too. Path calculations do not alter process state.
    # Follow newly activated helpers in both revisions.
    opaque = {part.name for part in common
              if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    # An empty Exception subclass is only a signal, with no user-defined effects.
    for part in common:
        if (isinstance(part, ast.ClassDef) and not part.decorator_list and not part.keywords
                and len(part.bases) == 1 and getattr(part.bases[0], "id", None) == "Exception"
                and all(isinstance(n, ast.Pass) or isinstance(n, ast.Expr)
                        and isinstance(n.value, ast.Constant) for n in part.body)):
            opaque.discard(part.name)
    # A caller can pass a changed return value to an otherwise unchanged
    # command. Include its effects before deciding which scenarios are isolated.
    edited = changed.copy()
    changed.update(added)
    def caller_inputs(fn):
        refs = names(fn)
        if not isinstance(fn, ast.FunctionDef) or not refs.intersection(right):
            return refs
        try:
            scope = symtable.symtable(ast.unparse(fn), "<caller>", "exec")
        except (ValueError, SyntaxError, RecursionError):
            return refs
        # A local variable does not read a same-named helper. Attribute
        # dispatch can still reach it, even through another object.
        return referenced(scope) | {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}

    dependencies = {key: caller_inputs(fn) for key, fn in right.items()}
    while True:
        callers = {k for k, refs in dependencies.items() if refs & changed}
        if callers <= changed:
            break
        changed.update(callers)
    effects = changed - tables - added
    inspected = {}
    # Unknown interpreter services may consume stdin or enter an interactive
    # session. Inspect references, including aliases, without invoking them.
    local_builtins = {
        "abs", "all", "any", "bool", "bytes", "chr", "complex", "dict", "enumerate", "filter",
        "float", "format", "frozenset", "int", "isinstance", "issubclass", "iter",
        "len", "list", "map", "max", "min", "next", "ord", "range", "repr", "reversed",
        "round", "set", "slice", "sorted", "str", "sum", "tuple", "zip",
        # File, metadata and diagnostic access are checked separately.
        "getattr", "open", "print",
    }
    exceptions = {name for name, value in vars(builtins).items()
                  if isinstance(value, type) and issubclass(value, BaseException)}
    external = vars(builtins).keys() - local_builtins - exceptions
    pending = list(effects)
    while pending:
        key = pending.pop()
        for revision in (left, right):
            if key not in revision:
                continue
            definition = revision[key]
            if key in changed - edited:
                # The caller is unchanged. Initial setup before its first use
                # of the changed value cannot depend on that value. Keep the
                # entire containing statement (including loops and handlers).
                start = next((i for i, stmt in enumerate(definition.body)
                              if not isinstance(stmt, ast.Expr) or names(stmt) & changed
                              or any(isinstance(n, ast.NamedExpr) for n in ast.walk(stmt))), 0)
                definition = copy.copy(definition)
                definition.body = definition.body[start:]
            scope = symtable.symtable(ast.unparse(definition), "<scenario>", "exec")
            refs = referenced(scope)
            inspected[revision[key]] = definition, refs & globals_read
            if refs & (opaque | external):
                return None
            reached = (refs & revision.keys()) - effects - tables
            effects.update(reached)
            pending.extend(reached)
    # Scenario objects expose commands with effects outside their own worktree.
    # An indirect reference can escape too. Compare uses in both directions.
    scenarios = {fn.__name__ for fn in ways.values()} | set(additions.values())
    # The scheduler loads a neighbouring module. Only the exact calls to its
    # slot API are independent of module metadata. Any additional read must
    # remain visible in the dependency graph, even in an unchanged driver.
    slot_binding = ast.dump(ast.parse('workers = check_workers()').body[0])
    slot_calls = {ast.dump(ast.parse(expr, mode="eval").body) for expr in (
        'workers["inherited"]()', 'workers["worker"]()', 'workers["capacity"]()',
        'check_workers()["inherited"]()')}

    def driver_names(fn):
        refs = names(fn)
        if fn.name not in {"try_all", "halved"}:
            return refs
        allowed = set()
        for node in ast.walk(fn):
            if ((isinstance(node, ast.Assign) and ast.dump(node) == slot_binding)
                    or (isinstance(node, ast.Call) and ast.dump(node) in slot_calls)):
                allowed.update(ast.walk(node))
        for node in ast.walk(fn):
            if isinstance(node, ast.Name) and node.id in {"workers", "check_workers"} and node not in allowed:
                return refs | {"__file__"}
        return refs - {"check_workers"}

    # A scenario may depend on the checker as data, including through a
    # module alias, a helper, or a method. Such a read crosses call boundaries.
    for revision in (left, right):
        sources = {"__file__"}
        class_inputs = set()
        dependencies = {key: driver_names(fn) if isinstance(fn, ast.FunctionDef) else names(fn)
                        for key, fn in revision.items()}
        for part in common:
            if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dependencies.setdefault(part.name, set()).update(driver_names(part))
            elif isinstance(part, ast.ClassDef):
                for member in part.body:
                    if isinstance(member, ast.FunctionDef):
                        dependencies.setdefault(member.name, set()).update(names(member))
                    else:
                        class_inputs.update(names(member))
            else:
                for binding in ast.walk(part):
                    if isinstance(binding, ast.Name) and isinstance(binding.ctx, ast.Store):
                        dependencies.setdefault(binding.id, set()).update(names(part))
        while True:
            readers = {key for key, refs in dependencies.items() if refs & sources}
            if readers <= sources:
                break
            sources.update(readers)
        if sources & class_inputs:
            return None
        if sources & (scenarios | {"try_all", "try_way", "WAYS", "ACTS", "every_file", "files_way"}):
            return None

    # Even spelling edits can affect a callback that reads this file.
    if not changed:
        return []

    methods = {method.name for cls in common if isinstance(cls, ast.ClassDef)
               for method in cls.body if isinstance(method, ast.FunctionDef)}

    def interactions(fn):
        if not fn:
            return []
        params = fn.args.posonlyargs + fn.args.args
        inputs = {arg.arg for arg in params} if fn.name in scenarios else set()
        return [ast.dump(stmt) for stmt in fn.body if any(
            (isinstance(n, ast.Name) and n.id in inputs) or
            (isinstance(n, ast.Attribute) and n.attr in methods) for n in ast.walk(stmt))]

    known = {stmt for name in scenarios if name in left and name in base
             and ast.dump(left[name]) == ast.dump(base[name]) for stmt in interactions(left[name])}
    for key in effects:
        if key in scenarios and only_assertion_messages(left.get(key), right.get(key)):
            continue
        if (key in scenarios and key in left and key in right and key in base
                and ast.dump(left[key]) == ast.dump(base[key])
                and inspections_added(left[key], right[key])
                and any(isinstance(c, ast.ClassDef) and c.name == "World"
                        and ast.dump(c) == ast.dump(base["World"]) for c in common)):
            continue
        if key in additions.values():
            if set(interactions(right[key])) - known:
                return None
        elif interactions(left.get(key)) != interactions(right.get(key)):
            return None
        if any(isinstance(n, ast.Attribute) and n.attr in {"shell", "git", "step"}
               for fn in (left.get(key), right.get(key)) if fn for n in ast.walk(fn)):
            return None
    imported = after | {alias.asname or alias.name.split(".")[0]
                        for part in common if isinstance(part, (ast.Import, ast.ImportFrom))
                        for alias in part.names}
    # The observer validates the registered text probes against their own checkout.
    # Only reuse the base runner's existing input chain, never an arbitrary reader
    # sharing a helper's name or a new caller that can pass it a shared path.
    probes = {ways[name].__name__ for name in text_probes if name in ways}
    readers = set()
    if effects & scenarios & probes:
        chain = effects & scenarios & probes
        pending = list(chain)
        while pending:
            key = pending.pop()
            if key not in base:
                return None
            dependencies = names(base[key]) & base.keys() - chain
            pending.extend(dependencies)
            chain.update(dependencies)
        readers = {key for key in chain if names(base[key]) & {"os", "Path"}}

        # Selecting a scenario for replay does not by itself prove that
        # its previous input inventory can identify the candidate's reads.
        if sharing and "SHARED_ARGUMENTS" in changed:
            return None
        required = chain if sharing else readers
        for revision in (left, right):
            definitions = {**revision, **{c.name: c for c in common if isinstance(c, ast.ClassDef)}}
            if "print" in definitions or "print" in imported | globals_read:
                return None
            for key in required | probes | {"World", "try_way"}:
                if key not in definitions or key not in base or signature(definitions[key]) != signature(base[key]):
                    return None
            if any(names(revision[key]) & readers for key in effects - readers if key in revision):
                return None

    parser_api = {
        "re": {"M", "S", "escape", "findall", "finditer", "fullmatch", "match", "search",
               "split", "sub", "subn"},
        "shlex": {"join", "split"},
        "fnmatch": {"fnmatchcase"},
        "ast": {"parse", "walk", "dump"} | {name for name, value in vars(ast).items()
                                            if isinstance(value, type) and issubclass(value, ast.AST)},
        "os": {"getcwd"},
    }
    for key in effects:
        for body in (left.get(key), right[key]):
            if body is None:
                continue
            body, shared_refs = inspected[body]
            # Even open(0) could close a descriptor shared by all callbacks.
            # Elsewhere allow only lexical path operations. Even a metadata
            # query can observe a file left by an omitted callback.
            permitted = {node for node in ast.walk(body) if key in readers
                         and isinstance(node, ast.Name) and node.id in {"os", "Path"}}
            for node in ast.walk(body):
                if not isinstance(node, ast.Attribute):
                    continue
                root = node
                while isinstance(root, ast.Attribute):
                    root = root.value
                if not isinstance(root, ast.Name) or root.id not in imported:
                    continue
                if node.value is root and node.attr in parser_api.get(root.id, ()):
                    permitted.add(root)
                elif (root.id == "os" and isinstance(node.value, ast.Attribute)
                      and node.value.value is root and node.value.attr == "path"
                      and node.attr in {"join", "relpath", "dirname", "basename"}):
                    permitted.add(root)
            if any(isinstance(part, ast.Name) and part.id in imported | {"open"} and part not in permitted
                   for part in ast.walk(body)):
                return None
            reads = {call.func.value for call in ast.walk(body)
                     if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                     and call.func.attr in {"items", "keys", "values"}
                     and isinstance(call.func.value, ast.Name) and call.func.value.id in flat}
            for node in ast.walk(body):
                if isinstance(node, ast.Name) and node.id in shared_refs and node not in reads:
                    return None
                if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    return None
    # A new binding must not shadow a builtin or any global the old code read.
    introduced = changed - left.keys()
    if any(introduced & names(node) for node in [*common, *left.values()]):
        return None
    # A name reaching setup, the runner, or a factory cannot be isolated by scenario.
    # Dispatch through a registry or another runner can hide any scenario as a callee.
    runners = {"main", "try_way", "try_all", "gate", "run_gate", "prove"}
    if any(names(fn) & (runners | {"WAYS", "SHELL_PROBES"}) for key, fn in right.items()
           if key not in runners):
        return None
    direct = {fn.__name__ for fn in ways.values() if fn.__name__ in left}
    if changed & (runners | {"halved", "broken"}):
        return None
    def scalar_calls(name):
        # A captured mutable argument can transmit effects to an unrelated
        # scenario. Check every reference, including calls inside helpers.
        for node in [*common, *left.values(), *right.values()]:
            calls = {item.func for item in ast.walk(node) if isinstance(item, ast.Call)
                     and isinstance(item.func, ast.Name) and item.func.id == name
                     and not item.keywords and all(isinstance(arg, ast.Constant)
                                                   for arg in item.args)}
            if any(isinstance(item, ast.Name) and item.id == name and item not in calls
                   for item in ast.walk(node)):
                return False
        return True

    selected = {key for key, fn in ways.items() if fn.__name__ in changed}
    for part in common:
        if not (isinstance(part, ast.Assign) and len(part.targets) == 1
                and getattr(part.targets[0], "id", None) == "WAYS"):
            if names(part) & changed:
                return None
            continue
        if not isinstance(part.value, ast.Dict):
            return None
        for key, value in zip(part.value.keys, part.value.values):
            if key and names(key) & changed:
                return None
            if isinstance(value, ast.Name) and value.id in direct:
                continue
            if not names(value) & changed:
                continue
            # Only direct calls returning a fresh closure. Preparation, parameters
            # and return must stay identical. Wrapping or aliasing needs a full pass.
            call = value.value if isinstance(value, ast.DictComp) else value
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                return None
            name = call.func.id
            if (name not in changed or name not in left or name not in right or not scalar_calls(name)
                    or sum(isinstance(n, ast.Name) and n.id in changed for n in ast.walk(value)) != 1):
                return None
            old, new = left[name], right[name]
            for fn in (old, new):
                if not (isinstance(fn, ast.FunctionDef) and len(fn.body) == 2
                        and isinstance(fn.body[0], ast.FunctionDef)
                        and not fn.body[0].decorator_list and not fn.body[0].args.defaults
                        and not fn.body[0].args.kwonlyargs and not fn.body[0].returns
                        and not any(a.annotation for a in ast.walk(fn.body[0].args) if isinstance(a, ast.arg))
                        and isinstance(fn.body[1], ast.Return)
                        and getattr(fn.body[1].value, "id", None) == fn.body[0].name):
                    return None
            if ast.dump(old.args) != ast.dump(new.args) or old.body[0].name != new.body[0].name:
                return None
            origin = f"{name}.<locals>.{old.body[0].name}"
            family = [label for label, fn in ways.items() if getattr(fn, "__qualname__", "") == origin]
            if not family:
                return None
            selected.update(family)
    selected = [k for k in ways if k in selected]
    return selected + list(additions) or None
