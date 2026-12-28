"""Test the repeat plan without executing a project's builds or a full gate."""
import os
import sys
import threading
import textwrap
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CHECK = Path(__file__).with_name('whole-way.py').resolve()
ways = runpy.run_path(str(CHECK))
SOURCE = CHECK.read_text()


class SharedSlots(unittest.TestCase):
    def test_waiting_for_identical_work_needs_no_slot(self):
        run = runpy.run_path(str(CHECK.parents[1] / "templates/review/lib/selftest_groups.py"))["run"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = root / "setup-key"
            stop = threading.Event()
            def finish_elsewhere(_):
                record.write_bytes(b"key")
            with patch.dict(run.__globals__, {"prepare": lambda *_: "test",
                                              "fingerprint": lambda *_: "key", "STOP": stop}), \
                    patch("fcntl.flock", side_effect=[BlockingIOError(), None, None]), \
                    patch.object(stop, "wait", side_effect=finish_elsewhere):
                for _ in range(2):
                    self.assertTrue(run("setup", root, root, "", self.fail))


class Repeat(unittest.TestCase):
    def plan(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp)/'old.py', Path(tmp)/'new.py'
            before.write_text(old)
            after.write_text(new)
            return ways['changed_ways'](str(before), str(after), ways['WAYS'])

    def test_process_effects_in_either_version_need_full_pass(self):
        for effect in ('os.environ.update(PATH="")', 'os.chdir("/")', 'sys.path.clear()',
                       'Path("shared").touch()', 'p = Path("file"); p.write_text("changed")',
                       'fd = 0\n    with open(fd) as stream:\n        stream.read()',
                       'open(0).close()', 'handle = 1; open(handle).close()',
                       'open("shared", "a")', 'Path("file").parents[0].mkdir()'):
            header = "def failed_qa(world):"
            new = SOURCE.replace(header, header + "\n    " + effect)
            self.assertIsNone(self.plan(SOURCE, new))
            self.assertIsNone(self.plan(new, SOURCE))

    def test_shared_interpreter_services_are_not_local_inputs(self):
        local = SOURCE.replace("def failed_qa(world):",
                               "def failed_qa(world):\n    if isinstance(1, complex): raise KeyError()")
        self.assertEqual(self.plan(SOURCE, local), ["stops: failed /qa"])
        for effect in ("input()", "read = input; read()", "breakpoint()", "help()"):
            changed = SOURCE.replace("def failed_qa(world):", "def failed_qa(world):\n    " + effect)
            with self.subTest(effect=effect):
                self.assertIsNone(self.plan(SOURCE, changed))
                self.assertIsNone(self.plan(changed, SOURCE))

    def test_omitted_callback_may_invalidate_a_process_descriptor(self):
        for write in ("os.close(0)", "close = os.close; close(0)", "os.dup2(1, 0)"):
            old = SOURCE.replace("def no_review(world):", "def no_review(world):\n    " + write)
            new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    print(os.stat(0))")
            with self.subTest(write=write):
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_unchanged_callback_reading_the_checker_depends_on_every_edit(self):
        for reader in ("Path(__file__).read_text()", "source()", "Path(location).stat()"):
            old = f"""from pathlib import Path
location: str = __file__
def source(): return Path(location).read_bytes()
def no_review(world): assert {reader}
def failed_qa(world): pass
WAYS = {{"first": no_review, "second": failed_qa}}
"""
            new = old.replace("pass", "print(1)")
            with self.subTest(reader=reader):
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_factory_can_capture_the_checker_before_dispatch(self):
        old = SOURCE.replace("def level(name, otherwise=False):",
                             "def level(name, otherwise=False):\n    snapshot = Path(__file__).read_bytes()")
        self.assertIsNone(self.plan(old, old.replace("def failed_qa(world):",
                                                      "def failed_qa(world):\n    print(1)")))

    def test_omitted_file_writer_requires_full_repeat(self):
        old = """import os
from pathlib import Path
def no_review(world): Path("marker").touch()
def failed_qa(world): pass
WAYS = {"first": no_review, "second": failed_qa}
"""
        for read in ('Path("marker").read_text()', 'os.path.exists("marker")',
                     'os.path.isfile("marker")', 'os.listdir(".")', 'list(os.walk("."))'):
            with self.subTest(read=read):
                new = old.replace("pass", f"assert not {read}")
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_source_reader_cannot_change_its_input_or_escape(self):
        old = SOURCE.replace("def no_review(world):",
                             'def no_review(world):\n    Path("marker").touch()')
        for new in (old.replace("Path(script).read_text", 'Path("marker").read_text'),
                    old.replace("def failed_qa(world):",
                                'def failed_qa(world):\n    accepts_option("marker", "x")')):
            self.assertIsNone(self.plan(old, new))
            self.assertIsNone(self.plan(new, old))

    def test_read_only_file_discovery_keeps_text_checks_local(self):
        header = "def texts_name_what_is_there(world):"
        new = SOURCE.replace(header, header + "\n    print(1)")
        self.assertEqual(self.plan(SOURCE, new), ['the texts name what is there'])

    def test_registered_source_reader_does_not_depend_on_helper_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before, after = root / CHECK.name, root / "new.py"
            planner = CHECK.with_name("check_reach.py")
            (root / planner.name).write_text(planner.read_text())
            source = SOURCE.replace("reference_texts", "document_paths").replace(
                "accepts_option", "supports_flag").replace("texts_name_what_is_there", "inspect_docs")
            before.write_text(source)
            header = "def inspect_docs(world):"
            after.write_text(source.replace(header, header + "\n    print('checking')"))
            runner = runpy.run_path(str(before))
            self.assertEqual(runner["changed_ways"](before, after, runner["WAYS"]),
                             [runner["TEXT_WAY"]])

    def test_partial_command_enumeration_is_not_a_complete_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / CHECK.name
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (lib / "first.sh").write_text("true")
            (lib / "second.sh").write_text("true")
            (root / "AGENTS.md").write_text("Run `first.sh` and `second.sh`")
            name = ways["TEXT_WAY"]
            command = [sys.executable, str(script), "--standards", tmp, "--text-probe", name]
            script.write_text(SOURCE)
            self.assertEqual(ways["run_candidate"](command, [name]), 0)
            script.write_text(SOURCE.replace("            yield span\n",
                                             "            yield span\n            return\n"))
            self.assertEqual(ways["run_candidate"](command, [name]), 1)

    def test_omitted_callback_may_close_an_output_descriptor(self):
        for expression in ('open(1, "w")', 'open(channel, "w")'):
            old = SOURCE.replace("def no_review(world):",
                                 "def no_review(world):\n    with " + expression + ": pass")
            new = old.replace("def failed_qa(world):",
                              'def failed_qa(world):\n    print("checked", flush=True)')
            self.assertIsNone(self.plan(old, new))

    def test_source_checks_need_no_project(self):
        check = ways["try_way"]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                check.__globals__, World=lambda *_: self.fail("unexpected project setup")):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "update.sh").write_text('\n. "$LIB_DIR/common.sh"\nnames_next_step\n')
            (root / "AGENTS.md").write_text("See `update.sh`")
            for name in ways["SHELL_PROBES"] | ways["TEXT_PROBES"]:
                self.assertEqual(check(tmp, tmp, name), [])
            (lib / "bad.sh").write_text("git diff --name-only\n")
            (root / "AGENTS.md").write_text("Run `missing.sh`")
            for name in ways["SHELL_PROBES"] | ways["TEXT_PROBES"]:
                failure, = check(tmp, tmp, name)
                self.assertEqual(failure[0], name)
                self.assertIn("missing.sh" if name in ways["TEXT_PROBES"] else "bad.sh", failure[1])

    def test_real_source_checks_record_activity(self):
        for name in ways["SHELL_PROBES"] | ways["TEXT_PROBES"]:
            option = "--shell-probe" if name in ways["SHELL_PROBES"] else "--text-probe"
            command = [sys.executable, str(CHECK), "--standards", str(CHECK.parents[1]), option, name]
            self.assertEqual(ways["run_candidate"](command, [name]), 0, name)

    def test_source_reads_do_not_replace_a_nested_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, CHECK.name)
            read = SOURCE.index("            text = file.read()", SOURCE.index("def every_stop("))
            start = SOURCE.index("        if ", read)
            end = SOURCE.index("        for trap ", start)
            tail = SOURCE.index("def one_source_of_names(", end)
            moved = textwrap.indent(textwrap.dedent(SOURCE[start:end]), "    ")
            name = ways["STOP_WAY"]
            command = [sys.executable, str(script), "--standards", str(CHECK.parents[1]),
                       "--shell-probe", name]
            script.write_text(SOURCE[:start] + '        assert isinstance(text, str)\n' + SOURCE[start:])
            self.assertEqual(ways["run_candidate"](command, [name]), 0)
            hidden = "        def skipped():\n" + textwrap.indent(SOURCE[start:end], "    ")
            script.write_text(SOURCE[:start] + hidden + SOURCE[end:])
            self.assertEqual(ways["run_candidate"](command, [name]), 1)
            for replacement in ("", moved):
                script.write_text(SOURCE[:start] + SOURCE[end:tail] + replacement + "\n" + SOURCE[tail:])
                self.assertEqual(ways["run_candidate"](command, [name]), 1)

            script.write_text(SOURCE[:start] + '        if name == "autotests.sh":\n            continue\n'
                              + SOURCE[start:])
            self.assertEqual(ways["run_candidate"](command, [name]), 1)

    def test_missing_diagnostic_cannot_pass_on_clean_texts(self):
        with tempfile.TemporaryDirectory() as tmp:
            checker = Path(tmp, CHECK.name)
            lines = SOURCE.splitlines(keepends=True)
            index, = [i for i, line in enumerate(lines) if "and there is no such script" in line]
            del lines[index]
            checker.write_text("".join(lines))
            name = ways["TEXT_WAY"]
            command = [sys.executable, str(checker), "--standards", str(CHECK.parents[1]),
                       "--text-probe", name]
            self.assertEqual(ways["run_candidate"](command, [name]), 1)

    def test_deferred_callback_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            name = ways["TEXT_WAY"]
            Path(tmp, "input.md").write_text("ok")
            script.write_text(f"""from pathlib import Path
def check():
    assert Path(__file__).with_name("input.md").read_text() == "ok"
    return (x for x in range(1))
WAYS = {{"{name}": check}}
def halved(): return []
def main(): WAYS["{name}"]()
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], [name]), 1)

    def test_indirect_shared_writes_need_full_pass(self):
        for statement in ('setattr(World, "qa", None)', 'delattr(World, "qa")',
                          'type.__setattr__(World, "qa", None)', 'subprocess.os.environ.clear()',
                          'shlex.os.environ.clear()', 'ast.sys.path.clear()'):
            header = "def failed_qa(world):"
            new = SOURCE.replace(header, header + "\n    " + statement)
            self.assertIsNone(self.plan(SOURCE, new))
            self.assertIsNone(self.plan(new, SOURCE))

    def test_callback_that_does_no_work_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            for name in ("records stay", "the texts name what is there"):
                script.write_text(f'WAYS = {{"{name}": lambda: None}}\ndef halved(): return []\n'
                                  f'def main(): WAYS["{name}"]()\n'
                                  'if __name__ == "__main__": main()\n')
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], [name]), 1)

    def test_transitive_writer_requires_full_pass(self):
        old = SOURCE.replace("def records_stay(world):", """def reset():
    global stopped
    stopped = None

def helper():
    reset()

def records_stay(world):""")
        new = old.replace("def records_stay(world):", "def records_stay(world):\n    helper()")
        self.assertIsNone(self.plan(old, new))
        self.assertIsNone(self.plan(new, old))

    def test_global_writer_needs_full_pass(self):
        new = SOURCE.replace("def failed_qa(world):",
                             "def failed_qa(world):\n    global goes\n    goes = None")
        self.assertIsNone(self.plan(SOURCE, new))

    def test_shared_writes_require_all_readers_in_both_revisions(self):
        for binding in ("state: list = []", "state, other = [], 0", "alias = (state := [])"):
            with self.subTest(binding=binding):
                old = binding + """
def failed_qa(world): pass
def no_review(world): assert not state
WAYS = {"stops: failed /qa": failed_qa, "second": no_review}
"""
                new = old.replace("pass", "state.append(1)")
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_class_body_can_read_a_global_before_binding_it(self):
        old = """state = []
def failed_qa(world):
    class C:
        state = state
        pass
def no_review(world): assert not state
WAYS = {"stops: failed /qa": failed_qa, "second": no_review}
"""
        new = old.replace("pass", "state.append(1)")
        self.assertIsNone(self.plan(old, new))
        self.assertIsNone(self.plan(new, old))

    def test_local_list_and_annotated_constant_remain_isolated(self):
        old = """state: list = []
limit: int = 1
def failed_qa(world):
    state: list = []
    state.append(limit)
def no_review(world): pass
WAYS = {"stops: failed /qa": failed_qa, "second": no_review}
"""
        self.assertEqual(self.plan(old, old.replace("append(limit)", "append(limit + 1)")),
                         ["stops: failed /qa"])

    def test_mutating_shared_table_needs_full_pass(self):
        new = SOURCE.replace("def records_stay(world):",
                             "def records_stay(world):\n    ACTS.update(edit=None)")
        self.assertIsNone(self.plan(SOURCE, new))

    def test_mutating_literal_dictionary_needs_full_pass(self):
        new = SOURCE.replace("def records_stay(world):",
                             "def records_stay(world):\n    SETTINGS.clear()")
        self.assertIsNone(self.plan(SOURCE, new))
        self.assertIsNone(self.plan(new, SOURCE))

    def test_missing_stop_postcondition_is_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            script.write_text("""from types import SimpleNamespace
from pathlib import Path
import subprocess
world = SimpleNamespace(merged_files=lambda: {})
def goes(step, result):
    assert result[0] == 0
def merge(world):
    done = subprocess.run([str(Path(__file__).with_name("step.sh"))], check=True)
    goes("script", (done.returncode, ""))
    world.merged_files = lambda: {"extra": "file"}
WAYS = {"stops: test": merge}
def halved(*args): return []
def main(): WAYS["stops: test"](world)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["stops: test"]), 1)

    def test_each_required_path_keeps_both_git_states(self):
        verify = runpy.run_path(str(CHECK.with_name("observe_checks.py")))["require_changes"]
        start = {"tool": "100644 blob x", "old": "a", "edit": "one"}
        staged = dict(start, edit="two")
        files = {"tool": "100755 blob x", "new": "a", "edit": "three"}
        verify(start, staged, files, staged, files)
        for index, tree in ((start, files), (files, files), (staged, dict(files, tool=start["tool"])),
                            (staged, dict(files, old="a")), (staged, dict(files, edit="two")),
                            (dict(staged, new="a"), files), (staged, {**files, "new": None})):
            with self.assertRaisesRegex(RuntimeError, "file operation"):
                verify(start, staged, files, index, tree)

    def test_file_list_must_reach_callback_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            from types import SimpleNamespace
            required = ways["every_file"](SimpleNamespace(shell=lambda _: ""))
            for generated, work, execute, expected in (
                    (required, "items", True, 0), (required, "items", False, 1),
                    (required, "[]", True, 1), (required, "items[:1]", True, 1),
                    (required[:1], "items", True, 1)):
                script.write_text(f"""from types import SimpleNamespace
import os, runpy, tempfile
base = runpy.run_path({str(CHECK)!r})
WAYS = {{}}
def every_file(world): return {generated!r}
def files_way(root, folder, work):
    merged = {{}}
    world = object.__new__(base["World"])
    world.root = tempfile.mkdtemp(dir={tmp!r})
    world.project = os.path.join(world.root, "project")
    os.mkdir(world.project)
    world.env = {{k:v for k,v in os.environ.items() if not k.startswith("GIT_")}}
    world.git("init", "-q")
    for act, path in work:
        if act != "add":
            world.put(path + ("/in.txt" if act == "file again" else ""), path)
    world.git("add", "-A")
    world.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test",
              "commit", "-qm", "before")
    base["apply_actions"](world, work)
    world.merged_files = lambda: merged
    def execute():
        merged.update(world.tree())
        world.git = lambda *_: ""
    return world, execute
def halved(root, folder, work):
    if {execute}: files_way(root, folder, work)[1]()
    return []
def main():
    items = every_file(SimpleNamespace(shell=lambda _: ""))
    halved(".", ".", {work})
if __name__ == "__main__": main()
""")
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["files"]), expected)
            marker = Path(tmp, "isolated")
            script.write_text(f"""from types import SimpleNamespace
from pathlib import Path
WAYS = {{}}
def every_file(world): return {required!r}
def halved(root, folder, work):
    if len(work) > 1: return halved(root, folder, work[:1])
    Path({str(marker)!r}).write_text("isolated")
    return ["bad file"]
def main():
    halved(".", ".", every_file(SimpleNamespace(shell=lambda _: "")))
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["files"]), 1)
            self.assertTrue(marker.exists())

    def test_opaque_helper_can_share_state_across_scenarios(self):
        old = SOURCE.replace("def no_review(world):", """def share(state=[]):
    state.append(1)
    return len(state)

def no_review(world):""").replace("def failed_qa(world):",
                                    "def failed_qa(world):\n    assert share() == 1")
        new = old.replace("def no_review(world):", "def no_review(world):\n    share()")
        self.assertIsNone(self.plan(old, new))
        self.assertIsNone(self.plan(new, old))

    def test_scenario_command_can_affect_other_workers(self):
        intro = "def failed_qa(world):"
        changed = SOURCE.replace(intro, intro + '\n    world.shell("touch /tmp/shared-marker")')
        self.assertIsNone(self.plan(SOURCE, changed))
        self.assertIsNone(self.plan(changed, SOURCE))

    def test_unchanged_caller_can_publish_a_changed_value(self):
        old = SOURCE.replace("def failed_qa(world):", """def instruction():
    return "true"

def failed_qa(world):
    world.shell(instruction())""")
        new = old.replace('return "true"', 'return "touch /tmp/shared-marker"')
        self.assertIsNone(self.plan(old, new))
        self.assertIsNone(self.plan(new, old))

    def test_second_landing_must_reach_the_final_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "land.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def again(world):
    done = subprocess.run([{str(step)!r}])
    goes("the landing", (done.returncode, ""))
    goes("the check of the work", (0, ""))
WAYS = {{"a second landing": again}}
def halved(): return []
def main(): WAYS["a second landing"](None)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["a second landing"]), 1)

            script.write_text(script.read_text().replace("WAYS =", """    whole(world)
def whole(world): pass
WAYS ="""))
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["a second landing"]), 1)

    def test_partial_nested_scenario_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def level():
    def way(world):
        done = subprocess.run([{str(step)!r}])
        goes("the landing", (done.returncode, ""))
    return way
WAYS = {{"the level pr": level()}}
def halved(): return []
def main(): WAYS["the level pr"](None)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["the level pr"]), 1)

            # The original factory has a legitimate early return for the off mode.
            # Exercise both paths without invoking a project or a remote.
            factory = SOURCE[SOURCE.index("def level("):SOURCE.index("STOP_EXCLUDED =")]
            script.write_text(f"""import subprocess
from unittest.mock import Mock
def goes(step, result): assert result[0] == 0
NAMES = ("a", "b", "c")
{factory}
world = Mock(remote_branch="origin/main")
world.git.return_value = "same"
world.tree.side_effect = lambda: {{"PLAN.md": "plan"}}
world.files.return_value = {{}}
def run(*args):
    return subprocess.run([{str(step)!r}]).returncode, ""
world.land = world.check_work = world.step = run
WAYS = {{"the level pr": level("pr"), "the level off": level("off")}}
def halved(): return []
def main():
    for check in WAYS.values(): check(world)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)],
                                                   ["the level off", "the level pr"]), 0)

            script.write_text(script.read_text().replace('level("pr")', 'level("off")'))
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)],
                                                   ["the level off", "the level pr"]), 1)

    def test_isolated_function(self):
        new = SOURCE.replace('def failed_qa(world):', 'def failed_qa(world):\n    raise Broken("new")')
        self.assertEqual(self.plan(SOURCE, new), ['stops: failed /qa'])

    def test_unknown_import_bindings_can_hide_process_writes(self):
        for binding, write in (("from os import chdir as move", 'move("/")'),
                               ("from os import *", 'os_move = chdir; os_move("/")'),
                               ("from contextlib import chdir as move", 'with move("/"): pass')):
            with self.subTest(binding=binding):
                old = f"""import os
{binding}
def no_review(world):
    {write}
def failed_qa(world): pass
WAYS = {{"first": no_review, "second": failed_qa}}
"""
                new = old.replace("def failed_qa(world): pass", "def failed_qa(world): print(os.getcwd())")
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_unmodelled_module_state_requires_both_passes(self):
        for module, write in (("warnings", 'warnings.simplefilter("error")'),
                              ("decimal", "decimal.setcontext(decimal.BasicContext)")):
            old = SOURCE.replace("import sys", f"import sys\nimport {module}").replace(
                "def no_review(world):", "def no_review(world):\n    " + write)
            new = old.replace("def failed_qa(world):",
                              'def failed_qa(world):\n    re.search("[[]", "x")')
            self.assertIsNone(self.plan(old, new))
            self.assertIsNone(self.plan(new, old))

    def test_omitted_scenario_changes_process_state(self):
        source = SOURCE.replace("import sys\n", "import sys\nimport sys as runtime\n")
        header = "def failed_qa(world):"
        def change(text):
            return text.replace(header, header + "\n    print(os.getcwd())")

        self.assertEqual(self.plan(source, change(source)), ["stops: failed /qa"])
        for write in ('os.chdir("/")', 'os.environ["TEST_MARKER"] = "changed"', 'os.umask(18)',
                      'sys.set_int_max_str_digits(640)', 'sys.setrecursionlimit(500)',
                      'runtime.setswitchinterval(0.1)', 'sys.stderr.close()', 'sys.stdout = None',
                      'alias = sys.stdout', 'sys.stdout.flush()', 'sys.dont_write_bytecode = False',
                      'os.sys.setrecursionlimit(500)', 'Broken.marker = True', 're.M = 0',
                      'alias = Broken; alias.marker = True'):
            old = source.replace('def no_review(world):', 'def no_review(world):\n    ' + write)
            new = change(old)
            self.assertIsNone(self.plan(old, new))
            self.assertIsNone(self.plan(new, old))

    def test_fixture_name_does_not_prove_ownership(self):
        for write in ("def mark(world): world.marker = 1\n    mark(Broken)",
                      "world = Broken; world.marker = 1",
                      "match Broken:\n        case world: world.marker = 1",
                      "import sys as world; world.marker = 1"):
            old = SOURCE.replace("def no_review(world):", "def no_review(world):\n    " + write)
            new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    print(Broken.marker)")
            with self.subTest(write=write):
                self.assertIsNone(self.plan(old, new))

    def test_default_argument_is_not_a_private_fixture(self):
        for params, args in (("*, world=Broken", ""), ("world=Broken", ""), ("x, /, world", "0, Broken")):
            old = SOURCE.replace("def no_review(world):",
                                 f"def mark({params}): world.marker = 1\n\ndef no_review(world):\n    mark({args})")
            new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    print(Broken.marker)")
            self.assertIsNone(self.plan(old, new))

    def test_helper_can_receive_shared_state_as_its_first_argument(self):
        for arg in ("world", "self"):
            old = SOURCE.replace("def no_review(world):",
                f"def mark({arg}): {arg}.marker = 1\n\ndef no_review(world):\n    mark(Broken)")
            new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    print(Broken.marker)")
            self.assertIsNone(self.plan(old, new))

    def test_unbound_method_can_write_shared_state(self):
        for receiver in ("World", "type(world)", "world.__class__"):
            old = SOURCE.replace("class World:", "class World:\n    def mark(self): self.marker = 1")
            old = old.replace("def no_review(world):", f"def no_review(world):\n    {receiver}.mark(Broken)")
            new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    print(Broken.marker)")
            with self.subTest(receiver=receiver):
                self.assertIsNone(self.plan(old, new))

    def test_unchanged_loop_with_fewer_inputs(self):
        import ast
        preserves = runpy.run_path(str(CHECK.with_name("observe_checks.py")))["preserves_steps"]
        def checks(source):
            factory = next(n for n in ast.parse(source).body if getattr(n, "name", "") == "finding")
            return factory.body[0]
        before = checks(SOURCE)
        start = SOURCE.index("        tried =")
        end = SOURCE.index("        for number,", start)
        after = checks(SOURCE[:start] + '        tried = [("reject", "blocker")]\n' + SOURCE[end:])
        self.assertFalse(preserves(before, after))
        self.assertTrue(preserves(before, checks(SOURCE.replace("What the review", "What a review"))))

    def test_one_iteration_cannot_replace_the_findings_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            name = "findings, minor, merge"
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def finding(threshold, level):
    def way(world):
        for verdict in [threshold]:
            goes(level, (subprocess.run([{str(step)!r}]).returncode, ""))
    return way
WAYS = {{{name!r}: finding("minor", "merge")}}
def halved(): return []
def main(): WAYS[{name!r}](None)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], [name]), 1)

    def test_batch_stages_only_first_edit_of_literal_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = object.__new__(ways["World"])
            world.project = tmp
            world.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            world.git("init", "-q")
            paths = ["[a]*.txt", "two words", "-dash"]
            for name in paths + ["also.txt"]:
                Path(tmp, name).write_text("start")
            world.git("add", "-A")
            work = [("edit", "also.txt"), *(("staged", name) for name in paths)]
            with patch.object(world, "git", wraps=world.git) as commands:
                ways["apply_actions"](world, work)
                self.assertEqual(commands.call_count, 1)
            self.assertEqual(world.git("show", ":also.txt"), "start")
            for name in paths:
                self.assertEqual(world.git("show", ":" + name), "start\nmore")
                self.assertEqual(Path(tmp, name).read_text(), "start\nmore\n\nmore\n")

    def test_repeated_path_keeps_edit_order(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            world = object.__new__(ways["World"])
            world.project = tmp
            world.git = Mock()
            file = Path(tmp, "same")
            file.write_text("before")
            world.git.side_effect = lambda *_: self.assertEqual(file.read_text(), "before\nmore\n")
            ways["apply_actions"](world, [("staged", "same"), ("empty", "same")])
            world.git.assert_called_once()
            self.assertEqual(file.read_text(), "")

    def test_one_project_per_file_scenario(self):
        from unittest.mock import Mock
        check = ways["try_way"]
        actions = [("add", "src/example"), ("add", "src/other")]
        seen = []

        def project(*_):
            world = Mock()
            world.git.return_value = ""
            seen.append(world)
            return world

        names = ways["WITH_EVERY_FILE"]
        self.assertTrue({"an update after a task", "a second landing", "two tasks",
                         "the base moves", "the base is taken in", "no network at the landing",
                         "no network at the check", "no network at the merge"}.issubset(names))
        callbacks = {name: Mock() for name in names}
        discover = Mock(return_value=actions)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                check.__globals__, World=project, every_file=discover, WAYS=callbacks):
            for name in names:
                self.assertEqual(check(".", tmp, name), [])
                callbacks[name].assert_called_once_with(seen[-1])
                self.assertEqual(discover.call_args.args, (seen[-1],))
                for _, path in actions:
                    seen[-1].put.assert_any_call(path, "new\n")
        self.assertEqual(len(seen), len(names))

    def test_file_diagnostics_preserve_control_name(self):
        from types import SimpleNamespace
        def fail():
            raise ways["Broken"]("failed")
        def setup(root, folder, work):
            return SimpleNamespace(log=[]), fail if len(work) == 2 or singles else lambda: None
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                ways["halved"].__globals__, files_way=setup):
            for singles in (True, False):
                result = ways["halved"](".", tmp, [("edit", "a"), ("add", "b")])
                self.assertEqual([x[0] for x in result], ["files"] * (2 if singles else 1))
                self.assertIn("edit: a" if singles else "2 files together", result[0][1])

    def test_scenario_must_delegate_to_base_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def pretend(world):
    goes("the landing", (subprocess.run([{str(step)!r}]).returncode, ""))
WAYS = {{"the base is taken in": pretend}}
def halved(): return []
def main(): WAYS["the base is taken in"](None)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["the base is taken in"]), 1)

    def test_omitted_global_writer_can_affect_changed_reader(self):
        old = SOURCE.replace("def no_review(world):", "def no_review(world):\n    global flag\n    flag = True")
        new = old.replace("def failed_qa(world):", "def failed_qa(world):\n    if flag: raise Broken('flag')")
        self.assertIsNone(self.plan(old, new))
        self.assertIsNone(self.plan(new, old))

    def test_one_result_cannot_stand_in_for_another_operation(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            original = SOURCE[SOURCE.index("def records_stay("):SOURCE.index("# The ways that must end")]
            script.write_text(f"""import os, subprocess
from unittest.mock import Mock
def goes(step, result): assert result[0] == 0
{original}
world = Mock(project={tmp!r})
world.merged_files.return_value = []
def run(): return subprocess.run([{str(step)!r}]).returncode, ""
world.land = world.check_work = world.merge = run
WAYS = {{"records stay": records_stay}}
def halved(): return []
def main(): records = WAYS["records stay"](world)
if __name__ == "__main__": main()
""")
            Path(tmp, "PLAN.md").touch()
            def verify():
                return ways["run_candidate"]([sys.executable, str(script)], ["records stay"])
            self.assertEqual(verify(), 0)
            script.write_text(script.read_text().replace('goes("the landing", world.land())',
                'result = world.land()\n    goes("the landing", result)').replace(
                'world.check_work()', 'result').replace('world.merge()', 'result'))
            self.assertEqual(verify(), 1)

    def test_report_and_scenario_failures_retain_independent_diagnostics(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        with patch.dict(gate.__globals__, asks_of_user=lambda _: ways["USER_ASKS"] + 1,
                        try_all=lambda *_: [("case", "failed", None)],
                        prove=lambda *_: self.fail("no probes without a clean control")):
            failures = gate(root)
            self.assertIn("case: failed", failures)
            self.assertTrue(any("turn to the user" in reason for reason in failures))
            with patch.dict(gate.__globals__, cases_of=lambda path: {"missing"} if isinstance(path, str) else set()):
                failures = gate(Path(root))
                self.assertIn("case: failed", failures)
                self.assertIn("missing", failures[0])
                self.assertTrue(any("turn to the user" in reason for reason in failures))

    def test_failed_scenario_blocks_only_its_own_probes(self):
        gate = ways["gate"]
        bad, good = list(ways["WAYS"])[:2]
        attempted = []
        def check(root, faults, *args):
            attempted.extend(faults)
            return list(faults)
        with patch.dict(gate.__globals__, try_all=lambda *_: [(bad, "failed", None)], prove=check):
            from types import SimpleNamespace
            faults = {"blocked": (bad, "common.sh", "ok", "bad"),
                      "independent": (good, "common.sh", "ok", "bad")}
            with patch.dict(gate.__globals__, load=lambda *_: SimpleNamespace(FAULTS=faults)):
                failures = gate(str(CHECK.parents[1]))
        self.assertIn(bad + ": failed", failures)
        self.assertEqual(attempted, ["independent"])
        self.assertIn("a fault is not seen: independent", failures)

    def test_shared_helper(self):
        new = SOURCE.replace('def to_merge(world):', 'def to_merge(world):\n    print(1)')
        expected = ["stops: another task's file", "stops: a red check", "stops: a red test",
                    "stops: not what was asked"]
        self.assertEqual(self.plan(SOURCE, new), expected)

    def test_literal_reader_needs_every_writer(self):
        for write in ("SHARED_ARGUMENTS.clear()", "alias = SHARED_ARGUMENTS; alias.clear()",
                      "global SHARED_ARGUMENTS; SHARED_ARGUMENTS = {}",
                      "del SHARED_ARGUMENTS['option']"):
            old = SOURCE.replace("def no_review(world):", "def no_review(world):\n    " + write)
            new = old.replace("def failed_qa(world):",
                              "def failed_qa(world):\n    print(list(SHARED_ARGUMENTS.items()))")
            with self.subTest(write=write):
                self.assertIsNone(self.plan(old, new))
                self.assertIsNone(self.plan(new, old))

    def test_failed_candidate_batch_keeps_independent_controls(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "tree")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools" / CHECK.name).write_text(SOURCE + "\nEXTRA = 1\n")
            attempted = {}
            def probe(tree, faults, *args):
                attempted[args[2]] = {item[0] for item in faults.values()}
                return ["missing detection"]
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe,
                            run_candidate=lambda *_, **kw: 1):
                result = gate(str(root))
            summary = next(line for line in result if "does not pass" in line)
            self.assertEqual(summary.split(": ", 1)[1], ", ".join(["files", *ways["WAYS"]]))
            self.assertIn("a fault is not seen: missing detection", result)
            self.assertIn("the changed check does not see: missing detection", result)
            self.assertTrue(attempted["candidate faults"])
            self.assertLessEqual(attempted["candidate faults"], ways["SHELL_PROBES"] | ways["TEXT_PROBES"])

            def mixed(command, names, *, passed_controls, confirmed, priority):
                confirmed.add(ways["STOP_WAY"])
                passed_controls.update(set(names) - confirmed)
                return 1
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe, run_candidate=mixed):
                gate(str(root))
            self.assertNotIn(ways["STOP_WAY"], attempted["candidate faults"])
            self.assertIn("one source of names", attempted["candidate faults"])

    def test_dropped_callback_preserves_independent_faults(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "tree")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools" / CHECK.name).write_text(SOURCE + '\nWAYS.pop("stops: failed /qa")\n')
            def probe(tree, faults, *args):
                self.assertNotIn("stops: failed /qa", {v[0] for v in faults.values()})
                return ["another fault"] if str(tree) == str(root) else []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe,
                            run_candidate=lambda *_, **kw: 0):
                result = gate(str(root))
            self.assertTrue(any("tries less" in error for error in result))
            self.assertIn("a fault is not seen: another fault", result)

    def test_source_assignment_cannot_disable_a_single_file_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, CHECK.name)
            name, = ways["SHELL_PROBES"] - {ways["STOP_WAY"]}
            command = [sys.executable, str(script), "--standards", str(CHECK.parents[1]),
                       "--shell-probe", name]
            start = SOURCE.index("        if found:", SOURCE.index("def one_source_of_names("))
            for override in ('if name.endswith("update.sh"): found = None',
                             'if name.endswith("update.sh") and (found := None): pass'):
                with self.subTest(override=override):
                    script.write_text(SOURCE[:start] + "        " + override + "\n" + SOURCE[start:])
                    self.assertEqual(ways["run_candidate"](command, [name]), 1)

    def test_new_literal_table_and_reader_only_repeat_their_scenario(self):
        old = SOURCE
        candidate = old.replace('def command_spans(text):',
                                'NEW_OPTIONS = {"a": ("b",)}\ndef command_spans(text):')
        candidate = candidate.replace('SHARED_ARGUMENTS.items()', 'NEW_OPTIONS.items()')
        self.assertEqual(self.plan(old, candidate), ['the texts name what is there'])

    def test_indirect_call(self):
        new = SOURCE.replace('def command_spans(text):', 'def command_spans(text):\n    print(1)')
        self.assertEqual(self.plan(SOURCE, new), ['the texts name what is there'])

    def test_dynamic_lookup_forces_full_repeat(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    globals()["to_merge"](world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        new = new.replace('def to_merge(world):', 'def to_merge(world):\n    raise Broken("changed")')
        self.assertIsNone(self.plan(old, new))

    def test_module_lookup_forces_full_repeat(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    getattr(sys.modules.get(__name__), "to_merge")(world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        new = new.replace('def to_merge(world):', 'def to_merge(world):\n    raise Broken("changed")')
        self.assertIsNone(self.plan(old, new))

    def test_registry_dispatch_forces_full_repeat(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    WAYS["stops: failed /qa"](world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        self.assertIsNone(self.plan(old, new))

    def test_implicit_module_state_requires_full_pass(self):
        for state in ("__builtins__", "__annotations__"):
            with self.subTest(state=state):
                old = SOURCE.replace("def no_review(world):",
                                     f"def no_review(world):\n    print({state})")
                new = old.replace("def failed_qa(world):",
                                  f"def failed_qa(world):\n    {state}.update(marker=True)")
                self.assertIsNone(self.plan(old, new))

    def test_helper_must_keep_postconditions(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "land.sh")
            step.write_text("#!/bin/sh\nexit 1\n")
            step.chmod(0o700)
            helper = SOURCE[SOURCE.index("def before_review("):SOURCE.index("def red_gate(")]
            scenario = SOURCE[SOURCE.index("def red_gate("):SOURCE.index("def red_test(")]
            script.write_text(f"""import subprocess
from pathlib import Path
from types import SimpleNamespace
GATES = {ways['GATES']!r}
def put(name, text, executable=False):
    path = Path(__file__).parent / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    if executable: path.chmod(0o700)
def stopped(result, step): assert result[0]
def to_merge(world): return subprocess.run([{str(step)!r}]).returncode, ""
{helper}
{scenario}
WAYS = {{"stops: a red check": red_gate}}
def halved(): return []
def main(): WAYS["stops: a red check"](SimpleNamespace(log=[], put=put, merged_files=lambda: []))
if __name__ == "__main__": main()
""")
            def verify():
                return ways["run_candidate"]([sys.executable, str(script)], ["stops: a red check"])
            self.assertEqual(verify(), 0)
            script.write_text(script.read_text().replace(helper, helper.split("    if any")[0]))
            self.assertEqual(verify(), 1)

    def test_partial_scenario_cannot_supply_a_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "land.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def check():
    done = subprocess.run([{str(step)!r}])
    goes("the landing", (done.returncode, ""))
    return
WAYS = {{"records stay": check}}
def halved(): return []
def main(): WAYS["records stay"]()
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["records stay"]), 1)

            script.write_text(script.read_text().replace("    return\n", """    goes("the check of the work", (0, ""))
    goes("the merge", (0, ""))
"""))
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["records stay"]), 1)

    def test_exit_zero_is_not_a_complete_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            for names in ([], ["a"], ["a", "a"], ["a", "b"]):
                script.write_text("import subprocess\n"
                                  "def goes(step, result): assert result[0] == 0\n"
                                  "def check():\n"
                                  f"    done = subprocess.run([{str(step)!r}])\n"
                                  "    goes('script', (done.returncode, ''))\n"
                                  "WAYS = dict(a=check, b=check)\n"
                                  "def halved(): return []\n"
                                  "def main():\n"
                                  "    print('ok    a\\nok    b')\n"
                                  f"    for name in {names!r}: WAYS[name]()\n"
                                  "    raise SystemExit(0)\n"
                                  "if __name__ == '__main__': main()\n")
                result = ways["run_candidate"]([sys.executable, str(script)], ["a", "b"])
                self.assertEqual(result, int(names != ["a", "b"]))

            script.write_text(script.read_text().replace("goes('script', (done.returncode, ''))", "pass"))
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["a", "b"]), 1)

    def test_failure_line_without_callback_is_not_a_detected_fault(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            script.write_text('WAYS = {"test": lambda: None}\ndef halved(): return []\n'
                              'def main():\n    print("FAIL  test")\n    raise SystemExit(1)\n'
                              'if __name__ == "__main__": main()\n')
            with script.open() as handle:
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)],
                                                       ["test"], handle.fileno()), 1)

    def test_successful_callback_with_fabricated_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            script.write_text('WAYS = {"test": lambda: None}\ndef halved(): return []\n'
                              'def main():\n    WAYS["test"]()\n    print("FAIL  test")\n    raise SystemExit(1)\n'
                              'if __name__ == "__main__": main()\n')
            with script.open() as handle:
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)],
                                                       ["test"], handle.fileno()), 1)

    def test_selective_repeat_preserves_normal_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            script.write_text("""import sys
class Broken(Exception): pass
def check():
    if "--only" not in sys.argv: raise Broken("normal invocation failed")
WAYS = {"test": check}
def halved(): return []
def try_all(root, names, quick):
    try: WAYS[names[0]]()
    except Broken: raise SystemExit(1)
def main(): try_all(".", None, False)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script), "--only", "test"], ["test"]), 1)

    def test_comment_only_change_does_not_repeat_scenarios(self):
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "templates").symlink_to(CHECK.parents[1] / "templates")
            for name in ("stand-ins", "check_workers.py", "faults.py"):
                (root / "tools" / name).symlink_to(CHECK.parent / name)
            checker = root / "tools/whole-way.py"
            checker.write_text(SOURCE + "\n# A spelling correction.\n")
            checker.chmod(CHECK.stat().st_mode)
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: [],
                            run_candidate=lambda *_: self.fail("duplicate pass")):
                self.assertFalse(gate(str(root)))

    def test_module_self_reference(self):
        old = 'import operator\n' + SOURCE.replace('def no_review(world):',
            'def no_review(world):\n    operator.attrgetter("modules")(sys)[__name__].failed_qa(world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        self.assertIsNone(self.plan(old, new))

    def test_computed_lookup_forces_full_repeat(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    getattr(getattr(sys, "modules")[__name__], "failed_qa")(world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        self.assertIsNone(self.plan(old, new))

    def test_execution_mode_and_progress_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'progress'
            roots = [Path(tmp) / name for name in ('base', 'candidate')]
            for root in roots:
                root.mkdir()
                (root / 'gh').write_text('stub')
            def key(result="first"):
                return ways['progress_for'](directory, roots, result)
            original = key()
            self.assertTrue(ways['same'](*roots, 'gh'))
            path = roots[1] / 'gh'
            path.chmod(0o755)
            self.assertFalse(ways['same'](*roots, 'gh'))
            mode = key()
            path.write_text('other')
            self.assertEqual(len({original, mode, key(), key('changed')}), 4)

    def test_imported_alias_requires_full_pass(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    from __main__ import failed_qa as run\n    run(world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        self.assertIsNone(self.plan(old, new))

    def test_mutation_change_alone_preserves_old_fault(self):
        gate = ways['gate']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Keep the actual input trees identical. Vary only the loaded definition.
            root = CHECK.parents[1]
            def load(path, module):
                result = ways["load"](path, module)
                if module == "its":
                    result.FAULTS[next(iter(result.FAULTS))] = ("changed",) * 4
                return result
            calls = []
            def prove(root, faults, *args):
                calls.append(faults)
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=prove, load=load):
                self.assertFalse(gate(str(root)))
            original, candidate = calls
            self.assertEqual(len(original), 1)
            key = next(iter(original))
            self.assertNotEqual(original[key], candidate[key])

    def test_report_checked_before_work_even_after_a_pass(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            cache, progress, root = (Path(tmp, name) for name in ("cache", "progress", "tree"))
            cache.mkdir()
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            test = root / "templates/review/lib/selftest.sh"
            case = sorted(ways["cases_of"](root))[0]
            test.write_text(test.read_text().replace(case, "renamed case"))
            reason = case + " — covered under another name"
            calls = []
            def run(tree, only, quick, progress, history):
                def execute():
                    calls.append("run")
                    return []
                return ways["checked"](progress, "base checker", "fixture", execute, [])
            with patch.dict(gate.__globals__, try_all=run, prove=lambda *_: []):
                self.assertIn(case, gate(str(root), "missing", progress, cache)[0])
                self.assertEqual(calls, ["run"])
                self.assertFalse((progress / "verified-inputs").exists())
                self.assertFalse(gate(str(root), reason, progress, cache))
                staged = progress / "verified-inputs"
                key = staged.read_text()
                record = cache / ("inputs-" + key)
                staged.replace(record)
                self.assertIn(case, gate(str(root), "missing", progress, cache)[0])
                self.assertFalse(gate(str(root), reason + " revised", progress, cache))
                self.assertEqual(calls, ["run"])
                record.write_text("partial")
                from shutil import rmtree
                rmtree(progress)
                self.assertFalse(gate(str(root), reason, progress, cache))
                record.write_text(key)
                test.write_text(test.read_text() + "\n# another revision\n")
                self.assertFalse(gate(str(root), reason, progress, cache))
                self.assertEqual(len(calls), 3)

    def test_update_dependency_requires_previous_probe_until_verified(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp, "cache")
            cache.mkdir()
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            with (root / "update.sh").open("a") as out:
                out.write("\n# changed input\n")
            calls = []
            separate = []
            def probe(source, faults, check, progress, phase, shared, changed, clean, history):
                calls.append((source, faults))
                separate.append(changed)
                return ["missed"] if Path(source) == CHECK.parents[1] else []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe):
                self.assertTrue(gate(str(root), fault_cache=cache))
                self.assertIn("an update of the standards", {f[0] for f in calls[0][1].values()})
                key = ways["fault_key"](CHECK.parents[1], root / "tools/whole-way.py",
                                        ways["load"](str(CHECK.with_name("faults.py")), "base").FAULTS)
                (cache / key).write_text("broken")
                self.assertTrue(gate(str(root), fault_cache=cache))
                (cache / key).write_text(key)
                calls.clear()
                self.assertFalse(gate(str(root), fault_cache=cache))
                self.assertEqual([path for path, _ in calls], [str(root)])
                # A verified base leaves no counterpart to hash project copies for.
                projects = {f[0] for f in calls[0][1].values()} - ways["SHELL_PROBES"] - ways["TEXT_PROBES"]
                self.assertTrue(projects)
                self.assertLessEqual(projects, separate[-1])
                (root / "tools/check_workers.py").write_text("# changed runner")
                with patch.dict(gate.__globals__, run_candidate=lambda *_, **kw: 0):
                    self.assertTrue(gate(str(root), fault_cache=cache))

    def test_moving_imports_or_bindings_requires_full_pass(self):
        new = SOURCE.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        for line in ('import shlex', 'import os'):
            moved = new.replace(line + '\n', '', 1) + '\n' + line + '\n'
            self.assertIsNone(self.plan(SOURCE, moved))
        reordered = new.replace('import ast\nimport shlex', 'import shlex\nimport ast')
        self.assertIsNone(self.plan(SOURCE, reordered))

    def test_shared_or_unknown(self):
        for old, replacement in [
            ('class World:', 'class World:\n    version = 2'),
            ('def main():', 'def main():\n    print(1)'),
            ('def try_way(', '@decorator\ndef try_way('),
            ('def try_all(', 'def other('),
            ('def finding(threshold, level):', 'def finding(threshold, level):\n    print(1)'),
            ('def try_way(standards, folder, name):', 'def try_way(standards, folder, name):\n    print(1)'),
            ('"stops: failed /qa": failed_qa', '"stops: failed /qa": no_review'),
        ]:
            with self.subTest(old=old):
                self.assertIn(old, SOURCE)
                self.assertIsNone(self.plan(SOURCE, SOURCE.replace(old, replacement)))

    def test_same_name_changed_callback_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'tools').mkdir()
            (root/'tools/whole-way.py').write_text(SOURCE.replace(
                'def failed_qa(world):', 'def failed_qa(world):\n    raise Broken("new")'))
            (root/'tools/stand-ins').symlink_to(CHECK.parent/'stand-ins')
            (root/'tools/check_workers.py').symlink_to(CHECK.with_name('check_workers.py'))
            (root/'tools/faults.py').symlink_to(CHECK.with_name('faults.py'))
            (root/'templates').symlink_to(CHECK.parents[1]/'templates')
            gate = ways['gate']
            from unittest.mock import Mock
            cmd = Mock()
            controls = []
            def probe(tree, faults, check, progress, phase, shared, changed, clean, history):
                if str(tree) == str(root):
                    controls.extend(clean)
                    self.assertNotIn("stops: failed /qa", {item[0] for item in faults.values()})
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe), \
                    patch.dict(gate.__globals__, run_candidate=cmd):
                cmd.return_value = 1
                self.assertTrue(gate(str(root)))
                self.assertEqual(cmd.call_count, 1)
                self.assertEqual(cmd.call_args.args[0][-2:], ['--only', 'stops: failed /qa'])
                self.assertIn('stops: a red check', controls)


    def test_gate_selects_the_same_callbacks_it_asks_the_observer_to_run(self):
        from unittest.mock import Mock
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "templates").symlink_to(CHECK.parents[1] / "templates")
            for name in ("stand-ins", "check_workers.py", "faults.py"):
                (root / "tools" / name).symlink_to(CHECK.parent / name)
            checker = root / "tools" / CHECK.name
            for header, expected in [
                ("def no_review(world):", ["stops: no review"]),
                ("def command_spans(text):", [ways["TEXT_WAY"]]),
                ("def try_way(", None),
            ]:
                with self.subTest(header=header):
                    start = SOURCE.index(header)
                    body = SOURCE.index("\n", start)
                    checker.write_text(SOURCE[:body] + '\n    print("diagnostic")' + SOURCE[body:])
                    run = Mock(return_value=0)
                    with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: [],
                                    run_candidate=run):
                        self.assertFalse(gate(str(root)))
                    run.assert_called_once()
                    command, names = run.call_args.args
                    self.assertEqual(names, expected or ["files", *ways["WAYS"]])
                    self.assertEqual(command[4:], ["--only", *expected] if expected else [])

                    # Exercise the actual CLI and worker dispatch. Replace only the
                    # project fixture and the bodies that would operate on a project.
                    main = runpy.run_path(str(checker))["main"]
                    calls = []
                    callbacks = {key: (lambda world, name=key: calls.append(name))
                                 for key in ways["WAYS"]}
                    def files(*args):
                        calls.append("files")
                        return []

                    with patch.dict(main.__globals__, WAYS=callbacks, World=Mock(),
                                    every_file=lambda world: [], prepare_files=lambda *_: None,
                                    halved=files), patch.object(sys, "argv", command[1:]), \
                            patch.dict(os.environ, HOME=tmp), patch("builtins.print"), \
                            self.assertRaises(SystemExit) as exit_status:
                        main()
                    self.assertEqual(exit_status.exception.code, 0)
                    self.assertCountEqual(calls, names)

    def test_multiple_changes_run_together(self):
        names = ["stops: a red check", "stops: a red test"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'tools').mkdir()
            source = SOURCE
            for fn in ('red_gate', 'red_test'):
                header = f'def {fn}(world):'
                source = source.replace(header, header + '\n    print(1)')
            (root / 'tools/whole-way.py').write_text(source)
            for name in ('stand-ins', 'check_workers.py', 'faults.py'):
                (root / 'tools' / name).symlink_to(CHECK.parent / name)
            (root / 'templates').symlink_to(CHECK.parents[1] / 'templates')
            gate = ways['gate']
            from unittest.mock import Mock
            cmd = Mock()
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: []), \
                    patch.dict(gate.__globals__, run_candidate=cmd):
                cmd.return_value = 0
                self.assertFalse(gate(str(root)))
                self.assertEqual(cmd.call_count, 1)
                self.assertEqual(cmd.call_args.args[0][4:], ['--only', names[0], '--only', names[1]])
            def mixed(command, selected, *, passed_controls, confirmed, priority):
                self.assertEqual(selected, names)
                passed_controls.add(names[0])
                confirmed.add(names[1])
                return 1
            attempts = []
            def probe(tree, faults, *args):
                if str(tree) == str(root):
                    attempts.extend(fault[0] for fault in faults.values())
                return []
            from types import SimpleNamespace
            original_load = ways["load"]
            def prepared(path, label):
                if label == "new":
                    return original_load(path, label)
                return SimpleNamespace(FAULTS={n: (n, "common.sh", "ok", "bad") for n in names})
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe,
                            load=prepared, run_candidate=mixed):
                errors = gate(str(root))
            self.assertTrue(any(names[1] in error for error in errors))
            self.assertEqual(attempts, [names[0]])
            main = ways['main']
            with patch.dict(main.__globals__, try_all=lambda _, selected, quick: self.assertEqual(
                    selected, names) or []), patch('sys.argv', cmd.call_args.args[0][1:]):
                with self.assertRaises(SystemExit) as result:
                    main()
                self.assertEqual(result.exception.code, 0)


class Mutation(unittest.TestCase):
    def test_unavailable_target_keeps_the_other_probes_running(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp, "input")
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (lib / "present.sh").write_text("ok")
            outside = Path(tmp, "unrelated")
            outside.write_text("ok")
            (lib / "link.sh").symlink_to(outside)
            faults = {key: ("files", key, "ok", "broken")
                      for key in ("missing.py", "link.sh", "present.sh")}
            from unittest.mock import Mock
            run = Mock(return_value=0)
            with patch.dict(ways["prove"].__globals__, run_candidate=run):
                self.assertEqual(ways["prove"](str(root), faults, clean_ways={"files"}),
                                 ["missing.py", "link.sh"])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(outside.read_text(), "ok")

    def test_clean_and_mutated_projects_use_the_same_mode(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            lib = Path(tmp, "templates/review/lib")
            lib.mkdir(parents=True)
            (lib / "sample.sh").write_text("ok")
            modes = []

            def run(command, names, *args, **kwargs):
                modes.append("--quick" in command)
                # The checker ignores the injection. Only quick mode fails.
                return int(bool(args) != modes[-1])

            with patch.dict(ways["prove"].__globals__, run_candidate=run):
                for name in ("files", "stops: failed /qa"):
                    faults = {"example": (name, "sample.sh", "ok", "broken")}
                    self.assertEqual(ways["prove"](tmp, faults), ["example"])
                    self.assertEqual(modes[-2:], [False, False])

    def test_python_option_probe_detects_vacuous_parser(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "AGENTS.md").write_text("Run `sample.py --check`")
            (lib / "sample.py").write_text('parser.add_argument("--check")')
            faults = {"option": (ways["TEXT_WAY"], "sample.py", "--check", "--other")}
            checker = root / CHECK.name
            checker.write_text(SOURCE)
            self.assertEqual(ways["prove"](tmp, faults, str(checker), shared=set()), [])
            checker.write_text(SOURCE.replace("return option in python_options", "return True or option in python_options"))
            self.assertEqual(ways["prove"](tmp, faults, str(checker), shared=set()), ["option"])

    def test_failed_clean_scenario_cannot_detect_two_faults(self):
        prove = ways["prove"]
        faults = {key: ("a second landing", "sample.sh", "ok", key) for key in ("a", "b")}
        with patch.dict(prove.__globals__, run_candidate=lambda cmd, names, **kw: seen.append(names) or 1):
            seen = []
            self.assertEqual(prove(".", faults), ["a", "b"])
            self.assertEqual(seen, [["a second landing"]])

    def test_failed_control_does_not_hide_independent_probe(self):
        prove = ways["prove"]
        faults = {"blocked": ("bad", "file.sh", "ok", "bad"),
                  "ready": ("good", "file.sh", "ok", "bad")}
        calls = []

        def run(command, names, *args, **kwargs):
            calls.extend(names)
            return int(names == ["bad"])

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(prove.__globals__, run_candidate=run, broken=lambda *_: tmp):
            self.assertEqual(prove(tmp, faults, clean_ways={"good"}), ["blocked"])
            self.assertEqual(calls, ["bad", "good"])

    def test_real_source_failure_preserves_the_other_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (lib / "sample.sh").write_text("true")
            (root / "update.sh").write_text("true")
            checker = root / CHECK.name
            checker.write_text(SOURCE[:SOURCE.index("def main():")] + """
def main():
    world = SimpleNamespace(lib=str(Path(HERE, "templates/review/lib")))
    failed = False
    for name in sorted(SHELL_PROBES):
        try:
            WAYS[name](world)
        except Broken:
            failed = True
    sys.exit(int(failed))

main()
""")
            passed, confirmed = set(), set()
            result = ways["run_candidate"]([sys.executable, str(checker)],
                                           sorted(ways["SHELL_PROBES"]), passed_controls=passed, confirmed=confirmed)
            self.assertEqual(confirmed, {ways["STOP_WAY"]})
            self.assertEqual(result, 1)
            self.assertEqual(passed, {"one source of names"})

    def test_candidate_exception_keeps_observed_sibling_and_retry(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "templates/review/lib").mkdir(parents=True)
            (root / "update.sh").write_text("true")
            (root / "AGENTS.md").write_text("No commands.")
            script = root / CHECK.name
            shutil.copy(CHECK.with_name("check_workers.py"), root)
            variants = [
                SOURCE.replace("def python_options(tree):",
                    '    raise RuntimeError("exception after inspection")\n\ndef python_options(tree):'),
                SOURCE.replace("def one_source_of_names(world):",
                    'def one_source_of_names(world):\n    raise RuntimeError("before inspection")'),
            ]
            names = [ways["TEXT_WAY"], "one source of names"]
            command = [sys.executable, str(script), "--standards", tmp]
            for name in names:
                command.extend(["--only", name])
            for index, variant in enumerate(variants):
                script.write_text(variant)
                history = root / str(index)
                confirmed = set()
                failed = ways["failed_controls"](None, "candidate checker", command, names, confirmed, history)
                self.assertEqual(failed, {names[1]})
                self.assertEqual(confirmed, failed)
                self.assertTrue(ways["retry_hint"](history, "candidate checker", names[1]))
                self.assertFalse(ways["retry_hint"](history, "candidate checker", names[0]))

    def test_mixed_control_batch_uses_only_complete_unique_results(self):
        import json
        from types import SimpleNamespace
        prove = ways["prove"]
        faults = {way: (way, "sample.sh", "ok", "bad") for way in ("bad", "good")}
        for passed, missed, calls in ((["good"], ["bad"], 2), ([], ["bad", "good"], 1),
                                      (["good", "good"], ["bad", "good"], 1)):
            def launch(command, **kwargs):
                probe = "pass_fds" in kwargs
                Path(command[3]).write_text(json.dumps([[], ["good"]] if probe else [passed, ["bad"]]))
                return SimpleNamespace(returncode=1, stderr="", stdout="FAIL  good\n")
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                    patch.dict(prove.__globals__, broken=lambda *_: tmp), \
                    patch("subprocess.run", side_effect=launch) as run:
                self.assertEqual(prove(tmp, faults), missed)
                self.assertEqual(run.call_count, calls)

    def test_opening_a_document_is_not_validation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "AGENTS.md").write_text("Run `sample.sh --check`")
            (lib / "sample.sh").write_text("case $1 in --check) ;; esac")
            checker = root / "reader.py"
            header = "def texts_name_what_is_there(world):"
            checker.write_text(SOURCE.replace(header, header + """
    Path(world.lib).parents[2].joinpath("AGENTS.md").read_text()
    return"""))
            issue = {"missing": (ways["TEXT_WAY"], "sample.sh", "--check", "--other")}
            self.assertEqual(ways["prove"](tmp, issue, str(checker), shared=set()), ["missing"])

    def test_unrelated_failure_cannot_detect_a_mutation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "AGENTS.md").write_text("Run `sample.sh --check`")
            (lib / "sample.sh").write_text("case $1 in --check) ;; esac")
            checker = root / "reader.py"
            header = "def texts_name_what_is_there(world):"
            checker.write_text(SOURCE.replace(header, header + """
    Path(world.lib).parents[2].joinpath("AGENTS.md").read_text()
    raise Broken("unrelated")"""))
            issue = {"missing": (ways["TEXT_WAY"], "sample.sh", "--check", "--other")}
            self.assertEqual(ways["prove"](tmp, issue, str(checker), shared=set()), ["missing"])

            checker.write_text(SOURCE.replace(header, header + """
    Path(world.lib, "sample.sh").read_text()
    raise Broken("sample.sh: unrelated")"""))
            self.assertEqual(ways["prove"](tmp, issue, str(checker), shared=set()), ["missing"])

    def test_reference_probe_compares_documents_and_scripts(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "AGENTS.md").write_text("Run `sample.sh --check`")
            (lib / "sample.sh").write_text("case $1 in --check) ;; esac")
            shared = set()
            faults = {"example": (ways["TEXT_WAY"], "sample.sh", "--check", "--check-long")}
            with patch("subprocess.run", wraps=subprocess.run) as called:
                self.assertEqual(ways["prove"](tmp, faults, shared=shared), [])
                (root / "README.md").write_text("outside agent texts")
                self.assertEqual(ways["prove"](tmp, faults, shared=shared), [])
                self.assertEqual(called.call_count, 1)
                (root / "AGENTS.md").write_text("No command")
                self.assertEqual(ways["prove"](tmp, faults, shared=shared), ["example"])
                self.assertEqual(called.call_count, 2)


    def test_identical_broken_script_does_not_certify_another_control(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "update.sh").write_text("true")
            shared = set()

            def run(clean):
                (lib / "sample.sh").write_text(clean)
                fault = ("one source of names", "sample.sh", clean, "git diff --name-only")
                return ways["prove"](tmp, {"example": fault}, shared=shared)

            self.assertEqual(run("echo ok"), [])
            self.assertEqual(run("git diff --name-only HEAD"), ["example"])

    def test_repeat_only_the_control_when_full_mutations_converge(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            lib = Path(tmp, "templates/review/lib")
            lib.mkdir(parents=True)
            shared = set()
            calls = []

            def run(clean):
                (lib / "sample.sh").write_text(clean)
                fault = ("stops: failed /qa", "sample.sh", clean, "broken")
                return ways["prove"](tmp, {"example": fault}, shared=shared)

            def candidate(command, names, *args, **kwargs):
                calls.append("probe" if args else "control")
                return 0

            with patch.dict(ways["prove"].__globals__, run_candidate=candidate):
                self.assertEqual(run("first"), [])
                self.assertEqual(run("second"), [])
                self.assertEqual(calls, ["control", "probe", "control"])
                (lib / "peer.sh").write_text("different")
                self.assertEqual(run("second"), [])
                self.assertEqual(calls[-2:], ["control", "probe"])

    def test_only_identical_detected_mutations_are_shared(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "update.sh").write_text("true")
            (lib / "sample.sh").write_text("echo ok")
            way = "one source of names"
            shared = set()

            def run(bad):
                faults = {"example": (way, "sample.sh", "echo ok", bad)}
                return ways["prove"](tmp, faults, shared=shared, changed_probes=ways["TEXT_PROBES"])

            with patch("subprocess.run", wraps=subprocess.run) as called:
                self.assertEqual(run("git diff --name-only"), [])
                (root / "README.md").write_text("outside the probe")
                (lib / "common.sh").write_text("not read by this check")
                (lib / "selftest.sh").write_text("not read either")
                self.assertEqual(run("git diff --name-only"), [])
                self.assertEqual(called.call_count, 1)
                (root / "update.sh").write_text("echo changed")
                self.assertEqual(run("git diff --name-only"), [])
                self.assertEqual(called.call_count, 2)
                self.assertEqual(run("true"), ["example"])
                self.assertEqual(run("true"), ["example"])
                self.assertEqual(called.call_count, 4)


class Resume(unittest.TestCase):
    def test_late_fault_reports_before_slow_earlier_probe(self):
        prove = ways["prove"]
        announced = threading.Event()
        faults = {key: (key, "file.sh", "ok", "bad") for key in ("slow", "fast")}
        def run(command, names, *args, **kwargs):
            if names == ["slow"]:
                self.assertTrue(announced.wait(2), "fast failure hidden behind slow probe")
            return 1

        def report(line, **kwargs):
            if "FAIL" in line and "fast" in line:
                announced.set()

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(prove.__globals__, run_candidate=run, broken=lambda *_: tmp, print=report):
            with patch("os.cpu_count", return_value=4):
                self.assertEqual(prove(tmp, faults, clean_ways=set(faults)), ["slow", "fast"])

    def test_changed_tree_retries_failure_first_without_dropping_checks(self):
        run = ways["try_all"]
        calls = []
        def execute(root, folder, name):
            calls.append(name)
            return [(name, "failed", "")] if len(calls) == 3 else []

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(run.__globals__, WAYS=dict.fromkeys("abc"), try_way=execute), \
                patch("os.cpu_count", return_value=1):
            for tree in ("old", "new", "next"):
                run(tmp, list("abc"), progress=Path(tmp) / tree, history=Path(tmp) / "history")
            self.assertEqual(calls, list("abccababc"))

    def test_child_retries_confirmed_failure_without_selecting_a_subset(self):
        import json
        from types import SimpleNamespace
        controls = ways["failed_controls"]
        names = ["first", "last"]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch("os.cpu_count", return_value=1):
            def launch(command, **options):
                receipt = Path(command[3])
                self.assertNotIn("--only", command)
                if "env" not in options:
                    receipt.write_text(json.dumps([["first"], ["last"]]))
                    return SimpleNamespace(returncode=1)
                order = []
                def execute(root, folder, name):
                    order.append(name)
                    return []
                run = ways["try_all"]
                with patch.dict(os.environ, options["env"]), \
                        patch.dict(run.__globals__, WAYS=dict.fromkeys(names), try_way=execute):
                    run(tmp, names)
                self.assertEqual(order, ["last", "first"])
                receipt.write_text(json.dumps([names, []]))
                return SimpleNamespace(returncode=0)

            args = None, "candidate checker", [sys.executable, "checker"], names
            with patch("subprocess.run", side_effect=launch):
                self.assertEqual(controls(*args, set(), tmp), {"last"})
                self.assertEqual(controls(*args, set(), tmp), set())
            self.assertFalse(any(Path(tmp).glob("retry-*")))

    def test_only_completed_scenarios_survive_interruption(self):
        run = ways["try_all"]
        calls = []
        def execute(root, folder, name):
            calls.append(name)
            if calls == ["a", "b"]:
                raise InterruptedError
            return []

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(run.__globals__, WAYS={"a": None, "b": None}, try_way=execute), \
                patch("os.cpu_count", return_value=1):
            progress = Path(tmp) / "same.partial"
            with self.assertRaises(InterruptedError):
                run(tmp, ["a", "b"], progress=progress)
            self.assertEqual(run(tmp, ["a", "b"], progress=progress), [])
            self.assertEqual(calls, ["a", "b", "b"])
            self.assertEqual(run(tmp, ["a", "b"], progress=Path(tmp) / "new.partial"), [])
            self.assertEqual(calls[-2:], ["a", "b"])

    def test_corrupt_misplaced_and_failed_results_never_pass(self):
        checked = ways["checked"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'first.partial'
            args = root, "base faults", "same name"
            self.assertEqual(checked(*args, lambda: "missed", None), "missed")
            self.assertIsNone(checked(*args, lambda: None, None))
            self.assertIsNone(checked(*args, lambda: self.fail("duplicate"), None))
            record, = root.iterdir()
            other = Path(tmp) / 'other.partial'
            other.mkdir()
            (other / record.name).write_bytes(record.read_bytes())
            self.assertEqual(checked(other, *args[1:], lambda: "missed", None), "missed")
            self.assertEqual(checked(root, "candidate faults", args[2], lambda: "new", None), "new")
            record.write_bytes(record.read_bytes()[:-1])
            self.assertEqual(checked(*args, lambda: "damaged", None), "damaged")


    def test_candidate_write_discards_partial_success_even_on_interrupt(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "report"
            report.write_text("first")
            def launch(command, **kwargs):
                candidate = command[command.index("--gate") + 1]
                pending = command[command.index("--progress") + 1]
                pending.mkdir()
                (pending / "passed").touch()
                (candidate / "input").write_text("different")
                raise InterruptedError

            with patch.object(stack, "ROOT", root), patch.object(stack, "rev", return_value="base"), \
                    patch.object(stack, "tree", return_value="tree"), \
                    patch.object(stack, "output", side_effect=lambda *a: "" if "status" in a else "."), \
                    patch("platform.platform", return_value="test"), patch.object(stack, "unpack"), \
                    patch("subprocess.run", side_effect=launch):
                with self.assertRaisesRegex(SystemExit, "candidate changed"):
                    stack.gate("tip", report)
                self.assertFalse(list((root / "stack-gates").glob("*.partial")))

    def test_report_edit_during_check_keeps_work_without_granting_a_pass(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "report"
            report.write_text("first")
            checks, reports = [], []

            def launch(command, **kwargs):
                arg = lambda option: command[command.index(option) + 1]
                reports.append(arg("--result").read_text())
                folder = arg("--progress")
                folder.mkdir(exist_ok=True)
                ways["checked"](folder, "controls", "one", lambda: checks.append("one"), None)
                if len(reports) == 1:
                    report.write_text("second")

            with patch.object(stack, "ROOT", root), patch.object(stack, "output", return_value=""), \
                    patch.object(stack, "rev", side_effect=lambda name: name), \
                    patch.object(stack, "tree", side_effect=lambda name: name), \
                    patch.object(stack, "unpack"), patch("platform.platform", return_value="test"), \
                    patch("subprocess.run", side_effect=launch):
                stack.output.side_effect = lambda *args: "" if "status" in args else "."
                with self.assertRaises(SystemExit):
                    stack.gate("tip", report)
                stack.gate("tip", report)
                stack.gate("tip", report)
                report.write_text("first")
                stack.gate("tip", report)
                self.assertEqual(reports, ["first", "second", "first"])
                # The completed second report clears its scratch records.
                self.assertEqual(checks, ["one", "one"])

    def test_stack_reuses_only_exact_inputs_and_drops_dirty_progress(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / 'report'
            report.write_text("pass")
            attempts = []
            dirty = False

            def output(*args):
                if args[1] == "status":
                    return "dirty" if dirty else ""
                if "rev-parse" in args:
                    return "." if args[-1] == "--git-common-dir" else args[-1].removesuffix("^{commit}")
                self.assertEqual(args[-1], "--version")
                return "version"

            def launch(command, **kwargs):
                folder = command[command.index("--progress") + 1]
                attempts.append(folder)
                folder.mkdir(exist_ok=True)
                for name in ("candidate-faults", "verified-inputs"):
                    (folder / name).write_text(str(len(attempts)) * 64)
                if len(attempts) == 1:
                    raise InterruptedError
                if len(attempts) == 5:
                    nonlocal dirty
                    dirty = True

            with patch.object(stack, "ROOT", root), patch.object(stack, "output", output), \
                    patch("platform.platform", return_value="test"), \
                    patch.object(stack, "unpack") as unpack, \
                    patch("subprocess.run", side_effect=launch):
                with self.assertRaises(InterruptedError):
                    stack.gate("tip", report)
                self.assertTrue(attempts[0].is_dir())
                self.assertFalse(list(root.glob("stack-gates/faults-*/*")))
                report.write_text("revised after interruption")
                stack.gate("tip", report)
                stack.gate("tip", report)
                self.assertEqual(len(attempts), 2)
                self.assertEqual(attempts[0], attempts[1])
                self.assertFalse(attempts[0].exists())
                stack.gate("other", report)
                report.write_text("different report")
                stack.gate("other", report)
                with patch.dict(os.environ, LANG="synthetic-locale"), self.assertRaises(SystemExit):
                    stack.gate("other", report)
                self.assertEqual([call.args[0] for call in unpack.call_args_list],
                                 ["tip", "tip", "other", "other", "other"])
                self.assertEqual(len(set(attempts)), 3)
                self.assertEqual(attempts[2], attempts[3])
                self.assertFalse(attempts[-1].exists())
                self.assertEqual({p.name for p in root.glob("stack-gates/faults-*/*")},
                                 {prefix + digit * 64 for prefix in ("", "inputs-")
                                  for digit in "234"})


class SharedLimit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = patch.dict(os.environ, HOME=tmp.name)
        home.start()
        self.addCleanup(home.stop)
        self.pool = ways["check_workers"]()
        self.pool["capacity"].__globals__["capacity"] = lambda: 1

    def test_limit_across_copies_and_interruption(self):
        other = ways["check_workers"]()
        other["capacity"].__globals__["capacity"] = lambda: 1
        stop = threading.Event()
        with patch.object(stop, "wait", side_effect=lambda _: stop.set()):
            with self.assertRaises(KeyboardInterrupt):
                with self.pool["worker"]():
                    with other["worker"](stop) as slot:
                        self.assertIsNone(slot)
                    self.assertTrue(stop.is_set())
                    raise KeyboardInterrupt
            stop.clear()
            with other["worker"](stop) as slot:
                self.assertIsNotNone(slot)

    def test_normal_mode_single_probe_uses_its_parent_slot(self):
        run = ways["try_all"]
        seen = []
        def check(standards, folder, name):
            seen.append(name)
            return []
        with self.pool["worker"]() as slot, patch.dict(os.environ, STANDARDS_PROBE_FD=str(slot.fileno())):
            with patch.dict(self.pool, worker=lambda: self.fail("attempted to reacquire the only slot")), \
                    patch.dict(run.__globals__, try_way=check, check_workers=lambda: self.pool):
                self.assertEqual(run(".", ["stops: failed /qa"]), [])
        self.assertEqual(seen, ["stops: failed /qa"])

    def test_probe_needs_open_slot(self):
        with self.pool["worker"]() as slot:
            with patch.dict(os.environ, STANDARDS_PROBE_FD=str(slot.fileno())):
                self.assertTrue(self.pool["inherited"]())
            with patch.dict(os.environ, STANDARDS_PROBE_FD="0"):
                self.assertFalse(self.pool["inherited"]())


if __name__ == '__main__':
    unittest.main()
