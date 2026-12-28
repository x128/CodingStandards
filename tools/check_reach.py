"""Select candidate scenarios only when their dependencies are statically recoverable."""
import ast
import builtins
import copy
import sys
import symtable
from pathlib import Path


def changed_ways(previous, candidate, ways, text_probes=()):
    """Repeat only isolated scenario bodies and their callers. None means the full second pass."""
    def names(node):
        return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)} | {
            part.attr for part in ast.walk(node) if isinstance(part, ast.Attribute)}

    def split(path):
        with open(path, encoding="utf-8") as file:
            source = file.read()
        module = ast.parse(source, path)
        if any(isinstance(item, ast.Constant) and item.value == "__main__"
               for statement in module.body if not isinstance(statement, ast.If)
               for item in ast.walk(statement)):
            return None
        # An unchanged case omitted from a partial replay can set up shared
        # process state for the changed case. Inspect both entire modules.
        if names(module) & {"chdir", "fchdir", "putenv", "unsetenv", "umask", "chroot", "dup2"}:
            return None
        # Path construction rejects integer descriptors. Even an unchanged
        # callback using builtin open could close another callback's output.
        for node in ast.walk(module):
            if isinstance(node, ast.Name) and node.id == "open":
                return None
            if isinstance(node, ast.Attribute) and node.attr == "open":
                if not (isinstance(node.value, ast.Call) and
                        isinstance(node.value.func, ast.Name) and node.value.func.id == "Path"):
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
        methods = {(method.get_lineno(), method.get_name())
                   for cls in scopes if cls.get_type() == "class" and cls.get_name() == "World"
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
                            "setattr", "delattr", "type", "__class__"}:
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
                known = {"argparse", "ast", "shlex", "concurrent.futures", "hashlib",
                         "importlib.util", "pathlib", "types", "json", "os", "re",
                         "shutil", "runpy", "subprocess", "sys", "tempfile"}
                modules = ([node.module] if isinstance(node, ast.ImportFrom)
                           else [alias.name for alias in node.names])
                if node not in module.body or not known.issuperset(modules):
                    return None
                # A member imported under another name can hide a process
                # writer in an omitted callback. Only known constructors
                # have a direct binding that the checks below understand.
                if isinstance(node, ast.ImportFrom):
                    direct = {("pathlib", "Path"), ("types", "SimpleNamespace")}
                    if node.level or any(alias.asname or (node.module, alias.name) not in direct
                                         for alias in node.names):
                        return None
            if isinstance(node, ast.Attribute):
                if node.attr.startswith("__") or node.attr in {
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
        return functions, imports, shared, order

    old, new = split(previous), split(candidate)
    if not old or not new:
        return None
    left, before, common, original = old
    right, after, _, current = new
    if not before <= after:
        return None
    existing = set(original)
    if original != [entry for entry in current if entry[0] == "shared" or entry in existing]:
        return None
    changed = {k for k in right if k not in left or ast.dump(left[k]) != ast.dump(right[k])}
    added = after - before
    if added & (left.keys() | right.keys()) or not changed:
        return None
    # A writer can change the behaviour of readers that never call it.
    tables = {key for key, binding in right.items() if isinstance(binding, ast.Assign)}
    globals_read = tables.copy()
    # Ask Python which names each shared statement binds, including unpacking
    # and assignments inside expressions. A later constant cannot erase a writer.
    for part in common:
        if isinstance(part, (ast.Assign, ast.AnnAssign)) and isinstance(part.value, ast.Constant):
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
    # A new or removed call can activate a previously unused writer. Follow
    # helpers in both revisions, without treating unchanged helpers as edits.
    def referenced(scope):
        # A class body can read a global before binding the same name locally.
        class_body = scope.get_type() == "class"
        refs = {item.get_name() for item in scope.get_symbols()
                if item.is_referenced() and (item.is_global() or class_body)}
        for child in scope.get_children():
            refs.update(referenced(child))
        return refs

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
    while True:
        callers = {k for k, fn in right.items() if names(fn) & changed}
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
    scenarios = {fn.__name__ for fn in ways.values()}
    # A scenario may depend on the checker as data, including through a
    # module alias, a helper, or a method. Such a read crosses call boundaries.
    for revision in (left, right):
        sources = {"__file__"}
        dependencies = {key: names(fn) for key, fn in revision.items()}
        for part in common:
            if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dependencies.setdefault(part.name, set()).update(names(part))
            elif isinstance(part, ast.ClassDef):
                for member in part.body:
                    if isinstance(member, ast.FunctionDef):
                        dependencies.setdefault(member.name, set()).update(names(member))
                    elif names(member) & {"__file__"}:
                        return None
            else:
                for binding in ast.walk(part):
                    if isinstance(binding, ast.Name) and isinstance(binding.ctx, ast.Store):
                        dependencies.setdefault(binding.id, set()).update(names(part))
        while True:
            readers = {key for key, refs in dependencies.items() if refs & sources}
            if readers <= sources:
                break
            sources.update(readers)
        if sources & (scenarios | {"WAYS", "ACTS", "every_file", "files_way"}):
            return None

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

    for key in effects:
        if interactions(left.get(key)) != interactions(right.get(key)):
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
    if effects & scenarios and effects & scenarios <= probes:
        source = Path(__file__).with_name("whole-way.py").read_text(encoding="utf-8")
        base = {node.name: node for node in ast.parse(source).body
                if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        chain = set(effects & scenarios)
        pending = list(chain)
        while pending:
            key = pending.pop()
            if key not in base:
                return None
            dependencies = names(base[key]) & base.keys() - chain
            pending.extend(dependencies)
            chain.update(dependencies)
        readers = {key for key in chain if names(base[key]) & {"os", "Path"}}

        def signature(fn):
            # Literal output adds no input, unless print is rebound.
            fn = copy.copy(fn)
            fn.body = [stmt for stmt in fn.body if not (
                isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                and getattr(stmt.value.func, "id", None) == "print"
                and not stmt.value.keywords
                and all(isinstance(arg, ast.Constant) for arg in stmt.value.args))]
            return ast.dump(fn)

        for revision in (left, right):
            definitions = {**revision, **{c.name: c for c in common if isinstance(c, ast.ClassDef)}}
            if "print" in definitions or "print" in imported | globals_read:
                return None
            for key in readers | probes | {"World", "try_way"}:
                if key not in definitions or key not in base or signature(definitions[key]) != signature(base[key]):
                    return None
            if any(names(revision[key]) & readers for key in effects - readers if key in revision):
                return None

    parser_api = {
        "re": {"M", "S", "escape", "findall", "finditer", "fullmatch", "match", "search",
               "split", "sub", "subn"},
        "shlex": {"join", "split"},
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
    runners = {"main", "try_way", "try_all", "gate", "prove"}
    if any(names(fn) & (runners | {"WAYS", "SHELL_PROBES"}) for key, fn in right.items()
           if key not in runners):
        return None
    direct = {fn.__name__ for fn in ways.values() if fn.__name__ in left}
    if changed & {"main", "try_way", "try_all", "halved", "gate", "prove", "broken"}:
        return None
    for part in common:
        if isinstance(part, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WAYS"
                                                for t in part.targets):
            # A bare function value is a direct scenario. Factories and lambdas are shared.
            if not isinstance(part.value, ast.Dict):
                return None
            for value in part.value.values:
                if isinstance(value, ast.Name) and value.id in direct:
                    continue
                if names(value) & changed:
                    return None
        elif names(part) & changed:
            return None
    selected = [key for key, fn in ways.items() if fn.__name__ in changed]
    return selected or None
